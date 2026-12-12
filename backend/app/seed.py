"""Startup database seeder for realistic Railwatch demo & control-plane state."""

from __future__ import annotations

import json
import math
from datetime import timedelta

from sqlalchemy.orm import Session

from app.database import now_utc
from app.models import (
    FreezeWindow,
    Incident,
    PolicyAuditEvent,
    Rollout,
    Service,
    TelemetryPoint,
)


def seed_initial_data(db: Session) -> bool:
    """Seed realistic services, historical rollouts, incidents, telemetry, and freeze windows if empty."""
    if db.query(Service).count() > 0:
        return False

    now = now_utc()

    checkout = Service(
        name="checkout-api",
        environment="production",
        owner_team="payments-core",
        repo_url="https://github.com/railwatch/checkout-api",
        current_version="v2.14.3",
        availability_target_pct=99.9,
        p99_latency_budget_ms=220.0,
        error_budget_window_hours=720,
        fast_burn_threshold=14.4,
        slow_burn_threshold=6.0,
        created_at=now - timedelta(days=45),
    )
    auth = Service(
        name="auth-gateway",
        environment="production",
        owner_team="identity-platform",
        repo_url="https://github.com/railwatch/auth-gateway",
        current_version="v3.8.1",
        availability_target_pct=99.95,
        p99_latency_budget_ms=120.0,
        error_budget_window_hours=720,
        fast_burn_threshold=14.4,
        slow_burn_threshold=6.0,
        created_at=now - timedelta(days=45),
    )
    ledger = Service(
        name="ledger-worker",
        environment="production",
        owner_team="finops-ledger",
        repo_url="https://github.com/railwatch/ledger-worker",
        current_version="v1.22.0",
        availability_target_pct=99.9,
        p99_latency_budget_ms=350.0,
        error_budget_window_hours=720,
        fast_burn_threshold=14.4,
        slow_burn_threshold=6.0,
        created_at=now - timedelta(days=30),
    )
    search = Service(
        name="search-indexer",
        environment="staging",
        owner_team="discovery-search",
        repo_url="https://github.com/railwatch/search-indexer",
        current_version="v4.1.0-rc2",
        availability_target_pct=99.5,
        p99_latency_budget_ms=400.0,
        error_budget_window_hours=720,
        fast_burn_threshold=14.4,
        slow_burn_threshold=6.0,
        created_at=now - timedelta(days=20),
    )

    db.add_all([checkout, auth, ledger, search])
    db.flush()

    # Historical rollouts across past 12 days for DORA metrics
    historical_rollouts = [
        Rollout(
            service_id=checkout.id,
            previous_version="v2.14.0",
            target_version="v2.14.1",
            commit_sha="8f3a11c9",
            commit_timestamp=now - timedelta(days=9, hours=4, minutes=42),
            status="PROMOTED",
            canary_weight=100,
            auto_promote=True,
            synthetic_check_passed=True,
            triggered_by="github-actions",
            started_at=now - timedelta(days=9, hours=4, minutes=30),
            stage_updated_at=now - timedelta(days=9, hours=4),
            completed_at=now - timedelta(days=9, hours=4),
        ),
        Rollout(
            service_id=checkout.id,
            previous_version="v2.14.1",
            target_version="v2.14.2-bad",
            commit_sha="4d91e07b",
            commit_timestamp=now - timedelta(days=4, hours=6, minutes=20),
            status="ROLLED_BACK",
            canary_weight=0,
            auto_promote=True,
            synthetic_check_passed=True,
            triggered_by="github-actions",
            rollback_reason="SLO fast-burn breach (19.20x >= 14.40x threshold, error_rate=1.92%)",
            started_at=now - timedelta(days=4, hours=6, minutes=12),
            stage_updated_at=now - timedelta(days=4, hours=6, minutes=5),
            completed_at=now - timedelta(days=4, hours=6, minutes=5),
        ),
        Rollout(
            service_id=checkout.id,
            previous_version="v2.14.1",
            target_version="v2.14.3",
            commit_sha="c72ab914",
            commit_timestamp=now - timedelta(days=4, hours=6, minutes=1),
            status="PROMOTED",
            canary_weight=100,
            auto_promote=False,
            synthetic_check_passed=True,
            triggered_by="m.chen@railwatch.io",
            started_at=now - timedelta(days=4, hours=5, minutes=55),
            stage_updated_at=now - timedelta(days=4, hours=5, minutes=45),
            completed_at=now - timedelta(days=4, hours=5, minutes=45),
        ),
        Rollout(
            service_id=auth.id,
            previous_version="v3.8.0",
            target_version="v3.8.1",
            commit_sha="19fe02da",
            commit_timestamp=now - timedelta(days=6, hours=2, minutes=35),
            status="PROMOTED",
            canary_weight=100,
            auto_promote=True,
            synthetic_check_passed=True,
            triggered_by="github-actions",
            started_at=now - timedelta(days=6, hours=2, minutes=25),
            stage_updated_at=now - timedelta(days=6, hours=2),
            completed_at=now - timedelta(days=6, hours=2),
        ),
        Rollout(
            service_id=ledger.id,
            previous_version="v1.21.4",
            target_version="v1.22.0",
            commit_sha="b044f61e",
            commit_timestamp=now - timedelta(days=2, hours=3, minutes=50),
            status="PROMOTED",
            canary_weight=100,
            auto_promote=False,
            synthetic_check_passed=True,
            triggered_by="a.patel@railwatch.io",
            started_at=now - timedelta(days=2, hours=3, minutes=38),
            stage_updated_at=now - timedelta(days=2, hours=3, minutes=10),
            completed_at=now - timedelta(days=2, hours=3, minutes=10),
        ),
        Rollout(
            service_id=search.id,
            previous_version="v4.0.8",
            target_version="v4.1.0-rc2",
            commit_sha="93aa71c2",
            commit_timestamp=now - timedelta(days=1, hours=5, minutes=24),
            status="PROMOTED",
            canary_weight=100,
            auto_promote=True,
            synthetic_check_passed=True,
            triggered_by="github-actions",
            started_at=now - timedelta(days=1, hours=5, minutes=18),
            stage_updated_at=now - timedelta(days=1, hours=5),
            completed_at=now - timedelta(days=1, hours=5),
        ),
    ]
    db.add_all(historical_rollouts)
    db.flush()

    failed_rollout = historical_rollouts[1]
    resolved_incident = Incident(
        service_id=checkout.id,
        rollout_id=failed_rollout.id,
        title="Canary rollback on checkout-api (v2.14.2-bad)",
        severity="SEV1",
        status="RESOLVED",
        detected_at=now - timedelta(days=4, hours=6, minutes=5),
        resolved_at=now - timedelta(days=4, hours=5, minutes=47),
        resolution_note="Auto-rolled back bad connection pool config; hotfix v2.14.3 promoted",
    )
    db.add(resolved_incident)

    # Active canary rollout in CANARY_25 on auth-gateway
    active_canary = Rollout(
        service_id=auth.id,
        previous_version="v3.8.1",
        target_version="v3.9.0",
        commit_sha="e61d8f30",
        commit_timestamp=now - timedelta(minutes=28),
        status="CANARY_25",
        canary_weight=25,
        auto_promote=False,
        healthy_ticks_in_stage=1,
        synthetic_check_passed=True,
        triggered_by="m.chen@railwatch.io",
        started_at=now - timedelta(minutes=20),
        stage_updated_at=now - timedelta(minutes=11),
    )
    db.add(active_canary)
    db.flush()

    # Seed 22 deterministic telemetry snapshots per service from -330m to -10m (15m intervals)
    service_baselines = [
        (checkout, 0.00035, 138.0, 820.0, 48.0),
        (auth, 0.00018, 76.0, 1450.0, 39.0),
        (ledger, 0.00042, 215.0, 310.0, 61.0),
        (search, 0.00140, 265.0, 190.0, 52.0),
    ]
    telemetry_rows: list[TelemetryPoint] = []
    for svc, base_err, base_p99, base_rps, base_sat in service_baselines:
        for idx in range(22):
            minutes_ago = 330 - (idx * 15)
            ts = now - timedelta(minutes=minutes_ago)
            wave = math.sin(idx * 0.65 + svc.id)
            err = max(0.00005, round(base_err * (1.0 + 0.25 * wave), 6))
            p99 = round(base_p99 + (base_p99 * 0.11 * math.cos(idx * 0.5 + svc.id)), 2)
            rps = round(base_rps + (base_rps * 0.08 * wave), 1)
            sat = round(min(92.0, max(12.0, base_sat + 6.5 * wave)), 1)
            rollout_ref = active_canary.id if (svc.id == auth.id and minutes_ago <= 20) else None
            telemetry_rows.append(
                TelemetryPoint(
                    service_id=svc.id,
                    rollout_id=rollout_ref,
                    timestamp=ts,
                    error_rate=err,
                    p99_latency_ms=p99,
                    rps=rps,
                    saturation_pct=sat,
                    source="prometheus-scraper",
                )
            )
    db.add_all(telemetry_rows)

    freeze_windows = [
        FreezeWindow(
            name="Peak Checkout Traffic Freeze",
            environment="production",
            reason="Scheduled release freeze during peak billing settlement window",
            active=False,
            created_by="platform-sre",
            created_at=now - timedelta(days=7),
        ),
        FreezeWindow(
            name="Staging Chaos Maintenance",
            environment="staging",
            reason="Optional staging chaos experiment gate",
            active=False,
            created_by="chaos-bot",
            created_at=now - timedelta(days=3),
        ),
    ]
    db.add_all(freeze_windows)

    audit_events = [
        PolicyAuditEvent(
            service_id=checkout.id,
            rollout_id=failed_rollout.id,
            event_type="AUTO_ROLLBACK",
            actor="railwatch-slo-gate",
            message="Rollout v2.14.2-bad rolled back from CANARY_25: SLO fast-burn breach (19.20x)",
            metadata_json=json.dumps({"burn_rate_1h": 19.2, "canary_weight": 25}),
            created_at=now - timedelta(days=4, hours=6, minutes=5),
        ),
        PolicyAuditEvent(
            service_id=checkout.id,
            rollout_id=historical_rollouts[2].id,
            event_type="INCIDENT_RESOLVED",
            actor="m.chen@railwatch.io",
            message="Incident #1 resolved in 18m after promoting checkout-api v2.14.3",
            metadata_json=json.dumps({"mttr_minutes": 18}),
            created_at=now - timedelta(days=4, hours=5, minutes=47),
        ),
        PolicyAuditEvent(
            service_id=auth.id,
            rollout_id=active_canary.id,
            event_type="STAGE_ADVANCED",
            actor="m.chen@railwatch.io",
            message="Rollout auth-gateway v3.9.0 advanced CANARY_10 -> CANARY_25 (25%)",
            metadata_json=json.dumps({"from": "CANARY_10", "to": "CANARY_25", "canary_weight": 25}),
            created_at=now - timedelta(minutes=11),
        ),
    ]
    db.add_all(audit_events)

    db.commit()
    return True
