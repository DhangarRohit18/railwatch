# Railwatch

**Progressive Canary Deployment, SLO Burn-Rate Gate & DORA Observability Control Plane**

Railwatch coordinates progressive canary rollouts (`PENDING -> CANARY_10 -> CANARY_25 -> CANARY_50 -> PROMOTED` / `ROLLED_BACK` / `PAUSED`), evaluates multi-window SLO error-budget burn rates (`1h` fast-burn, `6h` slow-burn, and `P99` latency budgets) to automatically promote or roll back active canaries, enforces environment freeze windows and synthetic pre-flight gates, computes live DORA metrics from persisted rollout/incident history, exports Prometheus `/metrics`, and streams real-time events over SSE (`/api/v1/stream`).

---

## Architecture

| Component | Stack | Path |
| --- | --- | --- |
| Control Plane API | Python 3.14, FastAPI, SQLAlchemy 2, Prometheus Client, PyYAML | `backend/` |
| Mission Control UI | React 18, TypeScript, Vite, Lucide Icons, Custom SVG Sparklines | `frontend/` |
| Kubernetes & Helm | Deployment, Service, HPA v2, NGINX Ingress, Helm Chart | `infra/k8s/`, `infra/helm/railwatch/` |
| Cloud Infrastructure | Terraform AWS VPC, EKS Managed Node Group, Encrypted RDS PostgreSQL | `infra/terraform/` |
| Local Stack & CI | Docker Compose (Backend + Frontend + Prometheus) & GitHub Actions | `docker-compose.yml`, `.github/workflows/ci-cd.yml` |

---

## Quick Start (Local Development)

### 1. Backend Control Plane
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
- API Docs: `http://localhost:8000/docs`
- Prometheus Scrape Endpoint: `http://localhost:8000/metrics`
- SSE Event Stream: `http://localhost:8000/api/v1/stream`
- Default DB uses local SQLite (`sqlite:///./railwatch.db`) with pre-seeded services (`checkout-api`, `auth-gateway`, `ledger-worker`, `search-indexer`), historical DORA rollouts/incidents, telemetry time-series, and an active `CANARY_25` rollout. Set `RAILWATCH_DATABASE_URL` for PostgreSQL.

### 2. Frontend Mission Control
```bash
cd frontend
npm install
npm run dev
```
- Open `http://localhost:5173` (proxies `/api`, `/metrics`, and `/health` to `:8000`).

### 3. Docker Compose (Full Stack + Prometheus)
```bash
docker compose up --build
```
- UI: `http://localhost:8080`
- Backend API & `/metrics`: `http://localhost:8000`
- Prometheus: `http://localhost:9090`

---

## Verification

### Backend Tests
```bash
cd backend
python -m pytest -v
```
Tests cover:
- Progressive canary stage transitions (`10% -> 25% -> 50% -> 100%`) and SLO auto-promotion
- Automated SLO fast-burn rollback on error-rate breach + incident creation
- Deployment freeze window (`409 DEPLOYMENT_FREEZE_ACTIVE`) and pre-flight gate blocking
- Exact DORA 4-key metric calculations (Deployment Frequency, Lead Time, Change Failure Rate, MTTR)
- Prometheus `/metrics` exposition, GitOps YAML diff generation, and SSE streaming

### Frontend Typecheck & Production Build
```bash
cd frontend
npm install
npm run build
```
