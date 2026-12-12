"""Comprehensive pytest suite for Railwatch control plane."""

from __future__ import annotations

from datetime import timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from app.database import now_utc
from app.factory import create_app
from app.models import Incident, Rollout, Service


@pytest.fixture()
def seeded_client() -> TestClient:
    """Provide a TestClient backed by an isolated seeded in-memory SQLite database."""
    app = create_app(database_url="sqlite:///:memory:", seed_on_startup=True)
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def clean_client() -> TestClient:
    """Provide a TestClient backed by an empty isolated in-memory SQLite database."""
    app = create_app(database_url="sqlite:///:memory:", seed_on_startup=False)
    with TestClient(app) as client:
        yield client


def test_seeded_fleet_and_dora_populated(seeded_client: TestClient) -> None:
    services_resp = seeded_client.get("/api/v1/services")
    assert services_resp.status_code == 200
    services = services_resp.json()
    names = {s["name"] for s in services}
    assert {"checkout-api", "auth-gateway", "ledger-worker", "search-indexer"}.issubset(names)

    auth = next(s for s in services if s["name"] == "auth-gateway")
    assert auth["active_rollout_status"] == "CANARY_25"
    assert auth["active_canary_weight"] == 25
    assert auth["slo"]["status"] == "HEALTHY"

    dora_resp = seeded_client.get("/api/v1/dora")
    assert dora_resp.status_code == 200
    dora = dora_resp.json()
    assert dora["promoted_deployments"] >= 5
    assert dora["rolled_back_deployments"] >= 1
    assert dora["change_failure_rate_pct"] > 0
    assert dora["lead_time_minutes_avg"] > 0
    assert dora["mttr_minutes_avg"] > 0


def test_progressive_canary_promotion_10_25_50_100(seeded_client: TestClient) -> None:
    services = seeded_client.get("/api/v1/services").json()
    checkout = next(s for s in services if s["name"] == "checkout-api")

    # Start in PENDING with auto_start=False to verify full state machine progression
    create_resp = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": checkout["id"],
            "target_version": "v2.15.0",
            "commit_sha": "deadbeef12",
            "triggered_by": "ci-pipeline",
            "synthetic_check_passed": True,
            "auto_promote": False,
            "auto_start": False,
        },
    )
    assert create_resp.status_code == 201
    rollout = create_resp.json()
    assert rollout["status"] == "PENDING"
    assert rollout["canary_weight"] == 0

    expected_stages = [
        ("CANARY_10", 10),
        ("CANARY_25", 25),
        ("CANARY_50", 50),
        ("PROMOTED", 100),
    ]
    for expected_status, expected_weight in expected_stages:
        adv_resp = seeded_client.post(f"/api/v1/rollouts/{rollout['id']}/advance")
        assert adv_resp.status_code == 200
        body = adv_resp.json()
        assert body["status"] == expected_status
        assert body["canary_weight"] == expected_weight

    # Verify service current_version updated after PROMOTED
    updated_services = seeded_client.get("/api/v1/services").json()
    updated_checkout = next(s for s in updated_services if s["id"] == checkout["id"])
    assert updated_checkout["current_version"] == "v2.15.0"
    assert updated_checkout["active_rollout_id"] is None

    # Advancing a terminal rollout must return 409
    terminal_resp = seeded_client.post(f"/api/v1/rollouts/{rollout['id']}/advance")
    assert terminal_resp.status_code == 409


def test_slo_auto_promotion_on_healthy_telemetry(seeded_client: TestClient) -> None:
    services = seeded_client.get("/api/v1/services").json()
    ledger = next(s for s in services if s["name"] == "ledger-worker")

    create_resp = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": ledger["id"],
            "target_version": "v1.23.0",
            "commit_sha": "cafe4321",
            "auto_promote": True,
            "auto_start": True,
        },
    )
    assert create_resp.status_code == 201
    rollout = create_resp.json()
    assert rollout["status"] == "CANARY_10"

    for expected_status, expected_weight in [("CANARY_25", 25), ("CANARY_50", 50), ("PROMOTED", 100)]:
        ingest_resp = seeded_client.post(
            "/api/v1/telemetry",
            json={
                "service_id": ledger["id"],
                "rollout_id": rollout["id"],
                "error_rate": 0.0002,
                "p99_latency_ms": 180.0,
                "rps": 340.0,
                "saturation_pct": 48.0,
            },
        )
        assert ingest_resp.status_code == 201
        data = ingest_resp.json()
        assert data["gate_action"] == "AUTO_PROMOTED"
        assert data["rollout"]["status"] == expected_status
        assert data["rollout"]["canary_weight"] == expected_weight


def test_slo_auto_rollback_on_error_rate_breach(seeded_client: TestClient) -> None:
    services = seeded_client.get("/api/v1/services").json()
    checkout = next(s for s in services if s["name"] == "checkout-api")
    original_version = checkout["current_version"]

    rollout_resp = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": checkout["id"],
            "target_version": "v2.15.1-leaky",
            "commit_sha": "bad12345",
            "auto_start": True,
        },
    )
    assert rollout_resp.status_code == 201
    rollout = rollout_resp.json()
    assert rollout["status"] == "CANARY_10"
    assert rollout["canary_weight"] == 10

    # checkout-api has 99.9% SLO -> allowed_error_rate = 0.001.
    # Injecting 2.5% error rate -> 25x burn rate (>= 14.4x fast-burn threshold).
    spike_resp = seeded_client.post(
        "/api/v1/telemetry",
        json={
            "service_id": checkout["id"],
            "rollout_id": rollout["id"],
            "error_rate": 0.025,
            "p99_latency_ms": 210.0,
            "rps": 850.0,
            "saturation_pct": 68.0,
            "source": "canary-simulator",
        },
    )
    assert spike_resp.status_code == 201
    spike = spike_resp.json()
    assert spike["gate_action"] == "AUTO_ROLLED_BACK"
    assert spike["slo"]["status"] == "CRITICAL_FAST_BURN"
    assert spike["slo"]["effective_burn_rate"] >= 14.4
    assert spike["rollout"]["status"] == "ROLLED_BACK"
    assert spike["rollout"]["canary_weight"] == 0
    assert "fast-burn breach" in spike["rollout"]["rollback_reason"].lower()

    # Verify service version remained unchanged
    refreshed_checkout = next(
        s for s in seeded_client.get("/api/v1/services").json() if s["id"] == checkout["id"]
    )
    assert refreshed_checkout["current_version"] == original_version

    # Verify an OPEN incident and AUTO_ROLLBACK audit event were persisted
    incidents = seeded_client.get("/api/v1/incidents").json()
    assert any(
        inc["rollout_id"] == rollout["id"] and inc["status"] == "OPEN"
        for inc in incidents
    )
    audits = seeded_client.get("/api/v1/audit-events").json()
    assert any(
        evt["rollout_id"] == rollout["id"] and evt["event_type"] == "AUTO_ROLLBACK"
        for evt in audits
    )


def test_freeze_window_blocks_start_and_promotion_with_409(seeded_client: TestClient) -> None:
    services = seeded_client.get("/api/v1/services").json()
    checkout = next(s for s in services if s["name"] == "checkout-api")
    auth = next(s for s in services if s["name"] == "auth-gateway")
    search = next(s for s in services if s["name"] == "search-indexer")

    # Create active production freeze window
    freeze_resp = seeded_client.post(
        "/api/v1/freeze-windows",
        json={
            "name": "Black Friday Lock",
            "environment": "production",
            "reason": "Peak revenue protection freeze",
            "active": True,
            "created_by": "vp-eng",
        },
    )
    assert freeze_resp.status_code == 201
    freeze = freeze_resp.json()

    # Starting a new production rollout must be blocked with 409
    blocked_start = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": checkout["id"],
            "target_version": "v2.16.0",
            "commit_sha": "11223344",
        },
    )
    assert blocked_start.status_code == 409
    detail = blocked_start.json()["detail"]
    assert detail["code"] == "DEPLOYMENT_FREEZE_ACTIVE"
    assert detail["environment"] == "production"
    assert detail["freeze_window_id"] == freeze["id"]

    # Advancing the existing active canary on auth-gateway (production) must also return 409
    active_rollout_id = auth["active_rollout_id"]
    assert active_rollout_id is not None
    blocked_advance = seeded_client.post(f"/api/v1/rollouts/{active_rollout_id}/advance")
    assert blocked_advance.status_code == 409
    assert blocked_advance.json()["detail"]["code"] == "DEPLOYMENT_FREEZE_ACTIVE"

    # Staging service should NOT be blocked by a production-only freeze window
    staging_resp = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": search["id"],
            "target_version": "v4.2.0-rc1",
            "commit_sha": "55667788",
        },
    )
    assert staging_resp.status_code == 201

    # Toggle freeze off -> production rollout should now succeed
    toggle_resp = seeded_client.post(f"/api/v1/freeze-windows/{freeze['id']}/toggle")
    assert toggle_resp.status_code == 200
    assert toggle_resp.json()["active"] is False

    unblocked_resp = seeded_client.post(
        "/api/v1/rollouts",
        json={
            "service_id": checkout["id"],
            "target_version": "v2.16.0",
            "commit_sha": "11223344",
            "synthetic_check_passed": False,
        },
    )
    # Pre-flight synthetic failure still blocks cleanly with structured JSON
    assert unblocked_resp.status_code == 409
    assert unblocked_resp.json()["detail"]["code"] == "PREFLIGHT_CHECK_FAILED"


def test_dora_metric_calculations_exact(clean_client: TestClient) -> None:
    app = clean_client.app
    session_factory = app.state.session_factory
    now = now_utc()

    with session_factory() as db:
        svc = Service(
            name="billing-core",
            environment="production",
            owner_team="payments",
            repo_url="https://github.com/railwatch/billing-core",
            current_version="v1.3.0",
            availability_target_pct=99.9,
            p99_latency_budget_ms=200.0,
        )
        db.add(svc)
        db.flush()

        # 3 PROMOTED rollouts with exact lead times: 20m, 40m, 60m -> avg=40.0, p50=40.0
        # 1 ROLLED_BACK rollout -> CFR = 1 / 4 = 25.0%
        rollouts = [
            Rollout(
                service_id=svc.id,
                previous_version="v1.0.0",
                target_version="v1.1.0",
                commit_sha="aaa111",
                commit_timestamp=now - timedelta(days=5, minutes=20),
                status="PROMOTED",
                canary_weight=100,
                started_at=now - timedelta(days=5, minutes=10),
                stage_updated_at=now - timedelta(days=5),
                completed_at=now - timedelta(days=5),
            ),
            Rollout(
                service_id=svc.id,
                previous_version="v1.1.0",
                target_version="v1.2.0",
                commit_sha="bbb222",
                commit_timestamp=now - timedelta(days=3, minutes=40),
                status="PROMOTED",
                canary_weight=100,
                started_at=now - timedelta(days=3, minutes=20),
                stage_updated_at=now - timedelta(days=3),
                completed_at=now - timedelta(days=3),
            ),
            Rollout(
                service_id=svc.id,
                previous_version="v1.2.0",
                target_version="v1.2.1-bad",
                commit_sha="ccc333",
                commit_timestamp=now - timedelta(days=2, minutes=30),
                status="ROLLED_BACK",
                canary_weight=0,
                rollback_reason="SLO fast-burn breach",
                started_at=now - timedelta(days=2, minutes=15),
                stage_updated_at=now - timedelta(days=2),
                completed_at=now - timedelta(days=2),
            ),
            Rollout(
                service_id=svc.id,
                previous_version="v1.2.0",
                target_version="v1.3.0",
                commit_sha="ddd444",
                commit_timestamp=now - timedelta(days=1, minutes=60),
                status="PROMOTED",
                canary_weight=100,
                started_at=now - timedelta(days=1, minutes=20),
                stage_updated_at=now - timedelta(days=1),
                completed_at=now - timedelta(days=1),
            ),
        ]
        db.add_all(rollouts)
        db.flush()

        # 2 resolved incidents: 15m and 45m -> MTTR avg = 30.0m
        db.add_all(
            [
                Incident(
                    service_id=svc.id,
                    rollout_id=rollouts[2].id,
                    title="Spike #1",
                    severity="SEV1",
                    status="RESOLVED",
                    detected_at=now - timedelta(days=2, minutes=30),
                    resolved_at=now - timedelta(days=2, minutes=15),
                    resolution_note="Auto rollback",
                ),
                Incident(
                    service_id=svc.id,
                    rollout_id=rollouts[2].id,
                    title="Follow-up degradation",
                    severity="SEV2",
                    status="RESOLVED",
                    detected_at=now - timedelta(days=1, minutes=45),
                    resolved_at=now - timedelta(days=1),
                    resolution_note="Patched in v1.3.0",
                ),
            ]
        )
        db.commit()

    resp = clean_client.get("/api/v1/dora?environment=production&lookback_days=30")
    assert resp.status_code == 200
    dora = resp.json()
    assert dora["total_deployments"] == 4
    assert dora["promoted_deployments"] == 3
    assert dora["rolled_back_deployments"] == 1
    assert dora["deployment_frequency_per_day"] == pytest.approx(0.1, abs=0.01)
    assert dora["lead_time_minutes_avg"] == pytest.approx(40.0, abs=0.1)
    assert dora["lead_time_minutes_p50"] == pytest.approx(40.0, abs=0.1)
    assert dora["change_failure_rate_pct"] == pytest.approx(25.0, abs=0.01)
    assert dora["mttr_minutes_avg"] == pytest.approx(30.0, abs=0.1)
    assert dora["resolved_incidents"] == 2
    assert dora["open_incidents"] == 0


def test_prometheus_metrics_and_gitops_and_sse(seeded_client: TestClient) -> None:
    # Verify /metrics output contains all required Prometheus metrics and live labels
    metrics_resp = seeded_client.get("/metrics")
    assert metrics_resp.status_code == 200
    text = metrics_resp.text
    for metric_name in (
        "railwatch_deployments_total",
        "railwatch_rollbacks_total",
        "railwatch_canary_weight_percent",
        "railwatch_service_p99_latency_ms",
        "railwatch_slo_burn_rate_1h",
        "railwatch_slo_burn_rate_6h",
        "railwatch_error_budget_remaining_pct",
    ):
        assert metric_name in text
    assert 'service="auth-gateway"' in text
    assert 'canary_weight_percent{environment="production",service="auth-gateway",version="v3.9.0"} 25.0' in text

    # Verify GitOps manifest generator renders valid YAML & unified diff
    rollouts = seeded_client.get("/api/v1/rollouts").json()
    active_auth = next(r for r in rollouts if r["service_name"] == "auth-gateway" and r["status"] == "CANARY_25")
    manifest_resp = seeded_client.get(f"/api/v1/rollouts/{active_auth['id']}/manifest")
    assert manifest_resp.status_code == 200
    manifest = manifest_resp.json()
    parsed_values = yaml.safe_load(manifest["helm_values_yaml"])
    assert parsed_values["canary"]["weightPercent"] == 25
    assert "canary-weight" in manifest["unified_diff"]
    assert "v3.9.0" in manifest["kubernetes_yaml"]

    # Verify SSE endpoint streams valid event frames
    with seeded_client.stream("GET", "/api/v1/stream?once=true") as sse_resp:
        assert sse_resp.status_code == 200
        assert "text/event-stream" in sse_resp.headers["content-type"]
        body = "".join(sse_resp.iter_text())
        assert '"event_type": "connected"' in body
