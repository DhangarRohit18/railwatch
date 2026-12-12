"""GitOps Kubernetes & Helm YAML manifest renderer with unified diff generation."""

from __future__ import annotations

import difflib
from typing import Any

import yaml

from app.models import Rollout, Service
from app.schemas import GitOpsManifestResponse


def _render_kubernetes_bundle(
    service: Service,
    stable_version: str,
    canary_version: str,
    canary_weight: int,
    status: str,
) -> str:
    """Render stable Deployment, canary Deployment, Service, and Ingress canary weight YAML."""
    total_replicas = 4 if service.environment == "production" else 2
    if status == "PROMOTED":
        stable_version = canary_version
        canary_replicas = 0
        stable_replicas = total_replicas
    elif status in ("ROLLED_BACK", "PENDING") or canary_weight == 0:
        canary_replicas = 0
        stable_replicas = total_replicas
    else:
        canary_replicas = max(1, round(total_replicas * (canary_weight / 100.0)))
        stable_replicas = max(1, total_replicas - canary_replicas)

    docs: list[dict[str, Any]] = [
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": f"{service.name}-stable",
                "namespace": service.environment,
                "labels": {
                    "app": service.name,
                    "track": "stable",
                    "version": stable_version,
                    "managed-by": "railwatch-gitops",
                },
            },
            "spec": {
                "replicas": stable_replicas,
                "selector": {"matchLabels": {"app": service.name, "track": "stable"}},
                "template": {
                    "metadata": {
                        "labels": {"app": service.name, "track": "stable", "version": stable_version},
                        "annotations": {"prometheus.io/scrape": "true", "prometheus.io/port": "8080"},
                    },
                    "spec": {
                        "containers": [
                            {
                                "name": service.name,
                                "image": f"ghcr.io/railwatch/{service.name}:{stable_version}",
                                "ports": [{"containerPort": 8080}],
                                "env": [
                                    {"name": "ENVIRONMENT", "value": service.environment},
                                    {"name": "SLO_AVAILABILITY_PCT", "value": str(service.availability_target_pct)},
                                ],
                            }
                        ]
                    },
                },
            },
        },
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": f"{service.name}-canary",
                "namespace": service.environment,
                "labels": {
                    "app": service.name,
                    "track": "canary",
                    "version": canary_version,
                    "managed-by": "railwatch-gitops",
                },
            },
            "spec": {
                "replicas": canary_replicas,
                "selector": {"matchLabels": {"app": service.name, "track": "canary"}},
                "template": {
                    "metadata": {
                        "labels": {"app": service.name, "track": "canary", "version": canary_version},
                        "annotations": {"prometheus.io/scrape": "true", "prometheus.io/port": "8080"},
                    },
                    "spec": {
                        "containers": [
                            {
                                "name": service.name,
                                "image": f"ghcr.io/railwatch/{service.name}:{canary_version}",
                                "ports": [{"containerPort": 8080}],
                                "env": [
                                    {"name": "CANARY_TRACK", "value": "true"},
                                    {"name": "CANARY_WEIGHT", "value": str(canary_weight)},
                                ],
                            }
                        ]
                    },
                },
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {
                "name": f"{service.name}-canary",
                "namespace": service.environment,
                "labels": {"app": service.name, "track": "canary"},
            },
            "spec": {
                "selector": {"app": service.name, "track": "canary"},
                "ports": [{"name": "http", "port": 80, "targetPort": 8080}],
            },
        },
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": {
                "name": f"{service.name}-canary-split",
                "namespace": service.environment,
                "annotations": {
                    "nginx.ingress.kubernetes.io/canary": "true" if canary_weight > 0 and status != "PROMOTED" else "false",
                    "nginx.ingress.kubernetes.io/canary-weight": str(0 if status == "PROMOTED" else canary_weight),
                },
            },
            "spec": {
                "rules": [
                    {
                        "host": f"{service.name}.{service.environment}.svc.cluster.local",
                        "http": {
                            "paths": [
                                {
                                    "path": "/",
                                    "pathType": "Prefix",
                                    "backend": {
                                        "service": {
                                            "name": f"{service.name}-canary",
                                            "port": {"number": 80},
                                        }
                                    },
                                }
                            ]
                        },
                    }
                ]
            },
        },
    ]

    return "---\n".join(yaml.safe_dump(doc, sort_keys=False) for doc in docs)


def generate_gitops_manifest(rollout: Rollout, service: Service) -> GitOpsManifestResponse:
    """Render Helm values, Kubernetes canary manifests, and unified YAML diff."""
    helm_values = {
        "service": {
            "name": service.name,
            "environment": service.environment,
            "ownerTeam": service.owner_team,
        },
        "image": {
            "repository": f"ghcr.io/railwatch/{service.name}",
            "stableTag": rollout.target_version if rollout.status == "PROMOTED" else rollout.previous_version,
            "canaryTag": rollout.target_version,
        },
        "canary": {
            "enabled": rollout.status not in ("PROMOTED", "ROLLED_BACK", "PENDING"),
            "stage": rollout.status,
            "weightPercent": rollout.canary_weight,
            "commitSha": rollout.commit_sha,
            "autoPromote": rollout.auto_promote,
        },
        "sloGate": {
            "availabilityTargetPct": service.availability_target_pct,
            "p99LatencyBudgetMs": service.p99_latency_budget_ms,
            "fastBurnThreshold": service.fast_burn_threshold,
            "slowBurnThreshold": service.slow_burn_threshold,
        },
    }

    helm_values_yaml = yaml.safe_dump(helm_values, sort_keys=False)
    previous_k8s = _render_kubernetes_bundle(
        service=service,
        stable_version=rollout.previous_version,
        canary_version=rollout.previous_version,
        canary_weight=0,
        status="PENDING",
    )
    current_k8s = _render_kubernetes_bundle(
        service=service,
        stable_version=rollout.previous_version,
        canary_version=rollout.target_version,
        canary_weight=rollout.canary_weight,
        status=rollout.status,
    )

    diff_lines = list(
        difflib.unified_diff(
            previous_k8s.splitlines(),
            current_k8s.splitlines(),
            fromfile=f"gitops/{service.environment}/{service.name}/{rollout.previous_version}.yaml",
            tofile=f"gitops/{service.environment}/{service.name}/{rollout.target_version}.yaml",
            lineterm="",
        )
    )
    unified_diff = "\n".join(diff_lines) if diff_lines else "# No manifest diff between previous and current state"

    return GitOpsManifestResponse(
        rollout_id=rollout.id,
        service_name=service.name,
        environment=service.environment,
        previous_version=rollout.previous_version,
        target_version=rollout.target_version,
        canary_weight=rollout.canary_weight,
        helm_values_yaml=helm_values_yaml,
        kubernetes_yaml=current_k8s,
        previous_kubernetes_yaml=previous_k8s,
        unified_diff=unified_diff,
    )
