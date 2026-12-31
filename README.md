# Aravali Grove Voice Concierge

A multilingual, real-time AI voice receptionist for a **fictional** boutique resort. This portfolio project demonstrates voice-agent orchestration, tool-grounded workflows, confirmation gates, web/API design, database transactions, staff access controls, and deployment operations.

> **Demo boundary:** Aravali Grove, its inventory, rates, and reservations are fictional. The application has no live hotel, PMS, telephone/SIP route, payment provider, or human-transfer integration. Do not enter real guest information. A hosted portfolio deployment is not a production hotel service.

The [static portfolio case study](./portfolio/index.html) is separate from the interactive app. GitHub Pages can publish it for free after the repository is public and Pages is enabled with **GitHub Actions**; it does not run the API, database, or voice worker.

## What it does

- Streams a browser voice conversation with a LiveKit Agent and Google's Gemini Live 1 model.
- Offers automatic language detection plus English, Hindi, and Hinglish preferences.
- Uses tools for resort FAQs, sample availability, rates, booking lookup, and cancellation.
- Requires the guest to confirm the exact booking or cancellation details before the agent performs the demo operation.
- Provides a responsive guest site with explicit microphone/provider-processing consent, live transcript, tool activity, and per-session latency indicators.
- Provides a staff dashboard with optional single-operator sign-in, masked phone numbers, and booking operations.
- Serves a validated FastAPI API with short-lived LiveKit tokens, health/readiness endpoints, security headers, request IDs, and request-duration logs.
- Persists local development data in SQLite or uses a configured PostgreSQL database. Database mutations are serialized to protect inventory.
- Runs the web API and voice worker as separate processes. Docker Compose includes PostgreSQL; `render.yaml` describes a small hosted portfolio deployment.

## Architecture

```text
Browser (HTTPS, microphone, LiveKit client)
  ├── FastAPI: pages, validated API, staff session, LiveKit room token
  └── LiveKit room: streaming audio, transcript, agent activity, latency event
                         │
                         └── LiveKit Agent worker
                               ├── Gemini Live 1
                               └── hotel.py domain tools
                                     └── SQLite (local) or PostgreSQL
```

The browser receives a short-lived, room-scoped token from FastAPI. Provider credentials remain on the server/worker. The agent uses the hotel domain layer rather than inventing prices or reservation outcomes. Booking writes and cancellations run in a transaction; the PostgreSQL adapter acquires a transaction-scoped advisory lock before inventory mutations.

## Technology

| Area | Technology |
| --- | --- |
| Realtime voice | LiveKit Agents, LiveKit WebRTC, Google Gemini Live 1 |
| API | Python 3.12+, FastAPI, Pydantic, Uvicorn |
| Persistence | SQLAlchemy driver connections, SQLite, PostgreSQL, psycopg |
| Front end | HTML, CSS, vanilla JavaScript, LiveKit browser client |
| Operations | Docker, Docker Compose, Render Blueprint |
| Quality | pytest, Ruff, focused PostgreSQL integration tests |

## Run locally

Requires Python 3.12+, Node.js for the JavaScript syntax check, and optionally Docker Desktop. Live voice requires your own Google Gemini and LiveKit credentials; the rest of the demo site can be explored without making a voice call.

### Python

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Set a unique, URL-safe local-only `POSTGRES_PASSWORD` in `.env` before starting Compose. Compose refuses to start if it is blank. Add your own `GOOGLE_API_KEY`, `LIVEKIT_URL`, `LIVEKIT_API_KEY`, and `LIVEKIT_API_SECRET` only if you want to test live voice. Never reuse production credentials, commit `.env`, or put credentials in browser code.

Start the API and agent in separate terminals:

```powershell
# Terminal 1
.\.venv\Scripts\Activate.ps1
python server.py
```

```powershell
# Terminal 2
.\.venv\Scripts\Activate.ps1
python agent.py dev
```

Open [http://localhost:8000](http://localhost:8000). The browser requires localhost or HTTPS for microphone access. Accept the on-page audio/provider notice before starting a call. Interactive API docs are at [http://localhost:8000/docs](http://localhost:8000/docs).

### Docker Compose

With Docker Desktop running and `.env` configured:

```powershell
docker compose up --build
```

The web app is published only on `127.0.0.1:8000`. Compose starts PostgreSQL, the web API, and a separate LiveKit worker; the PostgreSQL data uses a named volume. Set a unique local-only `POSTGRES_PASSWORD` in `.env`; it is required and is not passed as a separate variable to the web or worker containers. If you customize it, keep it URL-safe or URL-encode it when constructing `DATABASE_URL`.

To stop the local stack:

```powershell
docker compose down
```

The named database volume remains so local demo data survives a restart. Do not use `docker compose down -v` unless you explicitly intend to delete that local database.

## Deploy a portfolio instance

**Recommended starting point: Render.** This repository includes [`render.yaml`](./render.yaml), which describes a web service, always-on background worker, and managed PostgreSQL database in Singapore. Deploy it as a Render Blueprint after the code is pushed to a Git repository. Configure the provider-secret environment group during setup; the Blueprint generates the staff password and session-signing secret. Save the generated staff password securely.

1. Connect the GitHub repository to Render, granting access to this private repository if it is still private.
2. In Render, choose **New > Blueprint**, connect the repository, select the `main` branch, and keep the Blueprint path as `render.yaml`.
3. If you already have a Render Project, select its intended environment if the Blueprint flow offers that choice. A Project is an organizer, not a deployment; do not create a duplicate just for this Blueprint. If the new resources are not attached automatically, move them into the existing Project using each resource's **Move** menu.
4. Review the web, worker, and database resources and their Singapore region before deploying. Enter your own Google and LiveKit credentials in the `aravali-provider-secrets` group. Do not paste them into commits, issues, screenshots, or the README.
5. Deploy the Blueprint, save the generated staff password securely, and inspect deployment logs for all three resources.
6. Verify `/api/health/live`, `/api/health/ready`, `/api/health`, `/docs`, staff sign-in, and a real browser voice session. Confirm that the worker joins and inspect Render logs before sharing the URL.
7. Before retaining any real data, set backup/retention policies and perform a restore drill. Review every provider's data terms and configure call notice, deletion, and human fallback policies.

The Blueprint's minimum paid Render plans are currently listed at about **US$20/month total** for the 512 MB web service, 512 MB worker, and 256 MB PostgreSQL instance (US$7 + US$7 + US$6), before Gemini/LiveKit usage, bandwidth, taxes, and any upgrade ([Render pricing](https://render.com/pricing)). Check current pricing before creating resources; the 512 MB worker/database are a low-cost starting point, not a capacity guarantee. Monitor memory and provider usage and resize if needed.

There is no reliable always-on, persistent, fully free deployment for this topology on Render: free web services spin down after idle time and have ephemeral filesystems, free Postgres expires after 30 days and has no backups, and background workers are not among Render's free instance types ([free-tier limitations](https://render.com/docs/free)). Use free tiers only for a temporary preview with no expectation of uptime or durable records.

This deployment is for a **portfolio sandbox**, not real hotel operations. The Blueprint enables `PUBLIC_DEMO_MODE`: the hosted app and voice agent accept only the synthetic guest `Demo Guest` and test number `0000000000`; local development remains unrestricted. Before reusing an existing database, verify it contains no real guest records. The app currently uses one environment-configured staff operator, has no tenant/role model or distributed login throttling, and creates the schema with `CREATE TABLE IF NOT EXISTS` rather than a versioned migration system. The readiness route checks database connectivity; it does not prove that Gemini, LiveKit, or the worker is healthy. The API's request logs exclude query strings and response bodies, but provider-side processing and retention are governed by those providers.

## Configuration

| Variable | Purpose |
| --- | --- |
| `GOOGLE_API_KEY` | Server-side Gemini API credential |
| `LIVEKIT_URL` | LiveKit project WebSocket URL (`wss://...` in hosted deployments) |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | Server/worker LiveKit credentials |
| `GOOGLE_REALTIME_MODEL`, `GOOGLE_VOICE` | Optional realtime model and voice selection |
| `APP_ENV` | `demo`, `development`, `staging`, or `production` |
| `PUBLIC_DEMO_MODE` | Restricts hosted public bookings to a fixed synthetic guest identity; defaults off |
| `DATABASE_URL` | Optional SQLAlchemy URL; accepts PostgreSQL URLs. If unset, SQLite is used. |
| `DATABASE_PATH` | SQLite file path when `DATABASE_URL` is unset |
| `ALLOWED_HOSTS` | Comma-separated host allowlist; Render's external hostname is added automatically |
| `STAFF_USERNAME`, `STAFF_PASSWORD` | Optional single-operator dashboard login; required in staging/production |
| `SESSION_SECRET` | Session signing secret; required in staging/production and must be at least 32 bytes |
| `POSTGRES_PASSWORD` | Required only by local Docker Compose; use a unique URL-safe value and never reuse a production credential |
| `PORT`, `HOST` | HTTP bind configuration |

Production/staging startup fails closed if staff credentials or a sufficiently strong session secret are missing. Staff sessions use signed, HTTP-only, same-site cookies and secure cookies in staging/production. Rotating the session secret invalidates sessions. Use platform-managed secret storage and HTTPS; do not use production credentials in local examples.

## Latency and evaluation

The call panel reports only measurements observed during that call:

- **Model TTFT:** provider-reported realtime model time to first token/audio, when supplied by the SDK.
- **Room setup:** browser elapsed time from pressing Start through room connection, microphone setup, and audio start.
- **Agent join:** browser elapsed time from pressing Start until the agent participant joins.
- **First audio (browser):** browser elapsed time until remote audio activity is observed.

These are different parts of the path and must not be presented as interchangeable. They are not persisted or aggregated by this app. No p50/p95, quality score, SLA, or latency guarantee is claimed. To publish an aggregate, define a repeatable test method, collect enough calls across representative devices/networks/languages, report the sample count and region/model, and compute percentiles from the raw observations.

## Tests

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest
ruff check .
ruff format --check .
node --check web\app.js
docker compose config --quiet
```

The normal suite uses isolated SQLite databases. It covers booking validation, inventory concurrency, explicit confirmation, language settings, staff sessions, API contracts, readiness, and database SQL translation. PostgreSQL round-trip and concurrent inventory tests are included but skipped unless `POSTGRES_TEST_URL` points to a **disposable PostgreSQL database**:

```powershell
$env:POSTGRES_TEST_URL = "postgresql+psycopg://user:password@localhost:5432/disposable_test_db"
python -m pytest -q test_postgres_integration.py
Remove-Item Env:POSTGRES_TEST_URL
```

Never point integration tests at a hotel or production database. The tests write and cancel sample reservations.

## Resume-ready description

> Built a multilingual realtime voice-agent portfolio system using LiveKit Agents, Gemini Live 1, FastAPI, and PostgreSQL/SQLite; designed tool-grounded reservation workflows with explicit confirmation gates, transaction-safe inventory, staff authentication, a live transcript/latency UI, and containerized web/worker deployment.

Only claim an end-to-end live call, deployed service, measured percentile, real PMS integration, or customer outcome after you have personally deployed and verified it. For a resume bullet with metrics, include the exact test method, call count, model, and region.

## License

This project is licensed under the MIT License; see [LICENSE](./LICENSE). MIT permits commercial use and redistribution subject to its notice requirements, so it does not prevent others from using or selling a derivative. The license applies to project materials authored here; third-party dependencies and services retain their own terms.

## Security reports

Do not include credentials or real guest data in public issues. Use GitHub's private vulnerability reporting feature for this repository; enable it in repository settings before public release. See [SECURITY.md](./SECURITY.md).

## What is still required for a hotel deployment

This code is not ready to handle real guest operations. A real deployment needs a hotel partner and additional tested work:

1. A property-specific, contract-tested PMS adapter, least-privilege credentials, idempotency, and a safe sandbox-to-production rollout.
2. A real telephone/SIP integration with tested inbound routing, caller ID policy, transfer/hold/fallback behavior, and staffed escalation.
3. Per-property tenant isolation, staff identity/roles, distributed rate limits, audit access, incident response, and security review.
4. Managed PostgreSQL sized for demand, versioned migrations, automated backups, and successful restore testing.
5. Written provider/subprocessor review, guest notice and consent, recording/transcript retention and deletion rules, and local legal/privacy review.
6. Monitoring for worker presence, provider/API failures, latency, task completion, costs, and abuse; alarms and a tested kill switch.
7. Supervised end-to-end calls with hotel staff, representative accents/noise/networks, human handoff tests, and agreed acceptance thresholds.

