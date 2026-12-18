# BeRAM DispatchOS

BeRAM DispatchOS is an intelligent delivery operations console for administrators and riders. It combines order lifecycle controls, nearest-rider allocation, capacity-aware fleet visibility, operational alerts, analytics, and a responsive SaaS interface.

## Run locally

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run.py
```

The API runs at http://localhost:8000 and exposes OpenAPI docs at http://localhost:8000/docs. The default development database is SQLite; set `DATABASE_URL` to PostgreSQL for production.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Demo admin credentials are `admin@beram.demo` / `DispatchOS@123`. Demo rider credentials are `rider@beram.demo` / `Rider@123`.

## Architecture

```mermaid
flowchart LR
  UI[React + Vite] --> API[FastAPI REST API]
  API --> DB[(PostgreSQL / SQLite)]
  API --> Rules[State machine + allocation engine]
  Rules --> Alerts[Operational alerts]
```

## Core API

`POST /api/auth/login`, `GET /api/auth/me`, `GET /api/orders`, `POST /api/orders/{id}/accept`, `POST /api/orders/{id}/cancel`, `GET /api/riders`, `GET /api/dispatch/overview`, `GET /api/analytics/overview`, and `GET /api/alerts` are available. All operational endpoints require a JWT except `/health` and login.

## Deployment

Set `DATABASE_URL`, `SECRET_KEY`, `CORS_ORIGINS`, and `VITE_API_URL` in the target environment. `render.yaml` provisions the Render API and PostgreSQL database. For Vercel, import the repository, set the project root to `frontend`, and set `VITE_API_URL` to the deployed Render API URL.

## Known limitations

This first production slice includes the backend lifecycle and allocation foundation plus the responsive operations UI. A production rollout should add Alembic migrations, a dedicated worker for persistent rider simulation/cancellation, full Leaflet route rendering, and a separate test database in CI.
