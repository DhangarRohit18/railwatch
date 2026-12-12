"""In-process async SSE event bus for real-time rollout, telemetry, and policy updates."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import dataclass
from typing import Any

from app.database import now_utc


@dataclass(frozen=True)
class StreamEvent:
    """Serialized SSE event envelope."""

    id: int
    event_type: str
    timestamp: str
    payload: dict[str, Any]

    def format_sse(self) -> str:
        """Render as standard Server-Sent Events wire format."""
        body = json.dumps(
            {
                "id": self.id,
                "event_type": self.event_type,
                "timestamp": self.timestamp,
                "payload": self.payload,
            },
            default=str,
        )
        return f"id: {self.id}\ndata: {body}\n\n"


class EventBus:
    """Thread-safe publish/subscribe bus bridging sync endpoints to async SSE streams."""

    def __init__(self, history_limit: int = 60) -> None:
        self._subscribers: set[asyncio.Queue[StreamEvent]] = set()
        self._history: deque[StreamEvent] = deque(maxlen=history_limit)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._counter: int = 0

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Capture the running ASGI event loop during application startup."""
        self._loop = loop

    def _next_event(self, event_type: str, payload: dict[str, Any]) -> StreamEvent:
        self._counter += 1
        return StreamEvent(
            id=self._counter,
            event_type=event_type,
            timestamp=now_utc().isoformat() + "Z",
            payload=payload,
        )

    def _dispatch_nowait(self, event: StreamEvent) -> None:
        self._history.append(event)
        stale: list[asyncio.Queue[StreamEvent]] = []
        for queue in self._subscribers:
            try:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(event)
            except Exception:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    def publish_sync(self, event_type: str, payload: dict[str, Any]) -> StreamEvent:
        """Publish an event safely from synchronous FastAPI routes or background helpers."""
        event = self._next_event(event_type, payload)
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._dispatch_nowait, event)
        else:
            self._dispatch_nowait(event)
        return event

    async def publish(self, event_type: str, payload: dict[str, Any]) -> StreamEvent:
        """Publish an event from an async coroutine."""
        event = self._next_event(event_type, payload)
        self._dispatch_nowait(event)
        return event

    def subscribe(self) -> asyncio.Queue[StreamEvent]:
        """Register a new subscriber queue."""
        queue: asyncio.Queue[StreamEvent] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[StreamEvent]) -> None:
        """Remove a closed subscriber queue."""
        self._subscribers.discard(queue)

    def recent_events(self, limit: int = 20) -> list[StreamEvent]:
        """Return recent published events for initial stream hydration."""
        if limit <= 0:
            return []
        items = list(self._history)
        return items[-limit:]
