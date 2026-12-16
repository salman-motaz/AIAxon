# ADR-0001: Technology stack

- **Status:** Accepted
- **Date:** 2026-12-11 · **Owner:** Salman · **Plan step:** F-0.9 (built in F-0.2, F-0.6)

## Context
- Two students with basic experience, 15–20 h/week each, **zero budget** (intent §12.11). Each must be able to explain every line (§12.12): plain, well-known tools.
- The core of the project mixes a web API, data pipelines and **ML in Python** (demand forecasting with scikit-learn, intent §9.1).
- Must not close the startup door (§2): more than one store and platform later, without a rewrite.
- Hebrew first, right-to-left, also Arabic and English (§3).

## Decision
| Area | Choice |
|---|---|
| Backend | **Python 3.12 + FastAPI**, one modular application (not microservices) |
| Database | **PostgreSQL 17**; schemas `raw` / `core` / `mart`; isolation per store with Row-Level Security ([ADR-0002](0002-store-isolation.md)) |
| Database access | **SQLAlchemy 2** (Core, async) over **psycopg 3**; schema changes only through **Alembic** migrations |
| Background jobs | **ARQ + Redis 7** (sync, forecasts, emails) — added when the first job is built |
| Frontend | **React + TypeScript + Vite**, Tailwind + shadcn/ui, i18n with Hebrew default and RTL |
| Local development | **Docker Compose** (PostgreSQL, Redis, API); a laptop needs only Docker and `make` |
| Dependencies | **uv** with `uv.lock`: everyone runs the exact same versions |
| Quality | **pytest** (against a real PostgreSQL, no mocks for the database), **ruff** (lint + format) |
| Shopify during development | Dev store + **ngrok** tunnel in Docker (fixed free domain → the app URL never changes) |
| LLM, hosting, email | Free tiers behind our own interfaces; chosen when reached (plan Weeks 10–13) |

## Alternatives considered
| Option | Why not |
|---|---|
| Node.js / NestJS backend | The ML is in Python; two languages in the backend doubles what we must learn and explain |
| Django | Heavier and ORM-centred; we need async calls to store APIs and want SQL we can read (RLS policies) |
| Supabase / Firebase (backend as a service) | Free-tier limits and lock-in; harder to defend our own isolation, migrations and jobs to the committee |
| MySQL | No Row-Level Security; store isolation would rely on every query remembering `WHERE store_id` |
| Celery | More moving parts and configuration than ARQ for our small async jobs |
| Microservices | Too much operations work for two people; a modular monolith can be split later if ever needed |
| pip + requirements.txt | No real lock file; "works on my laptop" problems between the two of us |

## Consequences
- One language for API, pipelines and ML; the forecast code can be imported by the API and jobs directly.
- Everything runs the same on both laptops and in CI (`make up / test / lint`).
- We must learn async Python and SQL (for migrations and RLS). Worth it: both are standard and explainable.
- Platform code (Shopify), the LLM and hosting stay behind interfaces (intent §14, rule 6), so each can be swapped without touching business code.
- A production Docker image and hosting setup are still to do (plan Week 12).
