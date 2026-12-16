# ADR-0002: Store isolation with PostgreSQL Row-Level Security

- **Status:** Accepted
- **Date:** 2026-12-11 · **Owner:** Salman · **Plan step:** F-0.9 (built in F-0.6)

## Context
- **One store can never see another store's data** (intent §5, §10 anti-goal). A leak is a project failure even if everything else works.
- Many stores share one system (5 beta stores, maybe a startup later, intent §2).
- With an AI agent writing much of the code, we cannot rely on every query remembering `WHERE store_id = …`.

## Decision
All stores share the same tables; **PostgreSQL itself** filters rows by store, with **Row-Level Security (RLS)**.

1. Every table with store data has a `store_id` column (`core.stores` uses `id`), with RLS **enabled and forced**, and a policy: `store_id = core.current_store_id()`.
2. `core.current_store_id()` reads `app.current_store_id`, set at the start of each transaction with `set_config(..., true)` — **transaction-local**: it disappears at commit/rollback, so a pooled connection never carries one store into the next request. Not set → NULL → **no rows** (fails closed).
3. The API connects as **`aiaxon_app`**: not the owner of any table, `NOSUPERUSER NOBYPASSRLS`, so it cannot skip or switch off RLS. The owner role is used only by migrations and tests.
4. In code, store data is reached only through `store_session(store_id)` in `backend/app/db.py`. `account_session(account_id)` lets an account list only the stores it belongs to (needed by login before a store is chosen).
5. `core.accounts` has no store policy: login must find an account by email before any store is set. It holds no store data.
6. RLS isolates stores; it does not decide **who** may open a store. Checking that the logged-in account is a member of the store is the login layer's job (M-1.1), before calling `store_session`.

## Alternatives considered
| Option | Why not |
|---|---|
| `WHERE store_id` in application code only | One forgotten filter = a leak; nothing catches it |
| A database per store | Heavy to run on free hosting; every migration runs N times; cross-store tooling is hard |
| A schema per store | Same migration problem; many schemas for little gain at our size |
| Separate deployments per store | Far beyond two students and a zero budget |

## Consequences
- **Rule:** every new table with store data gets `store_id` + RLS enabled + forced + a policy (copy `0001_database_base.py`). `tests/test_store_isolation.py::test_every_table_with_store_data_has_rls` **fails** if one is missing.
- Background jobs (sync, forecast) open a `store_session` per store, like the API.
- Isolation is proven by tests that connect as the API's own role: store A cannot read, insert, update, delete or move rows into store B; no store set → no rows; the setting does not survive the transaction.
- Index `store_id` on large tables: every query is filtered by it.
- Hosted PostgreSQL (Week 12) must allow a separate login role; if the provider's owner cannot run `CREATE ROLE`, the role is created by hand once.
- `make psql` connects as the owner and sees every store: for development only, never from the API.
