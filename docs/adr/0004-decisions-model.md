# ADR-0004: Decisions model

- **Status:** Accepted
- **Date:** 2026-12-16 · **Owner:** Moataz · **Plan step:** F-0.9 (built in F-0.7)

## Context
- The heart of AIAxon: the system analyses the store and shows the owner **decisions**; the owner approves or rejects each one. **Nothing happens without approval** (intent §5).
- Every decision shows its explanation, **the numbers behind it** and **how sure the system is** (intent §5, §8).
- There will be several recommendation types (intent §6: reorder, profit, dead stock, promote, and later more). Each new type should plug in without a new screen, table or API.
- The numbers are money, units and days: never a float (intent §14 rule 4), and the LLM may use only them (ADR-0003).

## Decision
**One table, `core.decisions`, for every type** (`backend/migrations/versions/0006_decisions.py`).

| Column | Meaning |
|---|---|
| `type` | `reorder`, `profit`, `dead_stock`, `promote` (intent §6 types 1–4); a new type = add it to the CHECK |
| `numbers` | Ordered JSON list of `{"name", "value", "unit"}`: `value` is a **decimal string** (`"14.15"`), never a JSON number; `unit` is `ILS`, `units`, `days` or `percent`; names are unique per decision |
| `explanation` | Plain-language text from the LLM, from `numbers` only (ADR-0003); empty until a type writes it |
| `confidence` | `low` / `medium` / `high`: levels, not a fake-precise percentage |
| `status` | `pending` → `approved` or `rejected`, once |
| `decided_at`, `decided_by` | When and who; set exactly when the status leaves `pending` |

1. **The database refuses bad data**, not only the code: CHECK constraints on `type`, `confidence`, `status`, the shape of `numbers` (`core.decision_numbers_are_valid`), and `decided_at` set ⇔ not pending.
2. **Store isolation** with RLS, enabled and forced, like every store table (ADR-0002).
3. **API** (`backend/app/decisions/routes.py`): `GET /stores/{id}/decisions` (optional `status`), `POST …/{decision_id}/approve`, `POST …/{decision_id}/reject`. The account must be a member of the store. Deciding is **one UPDATE that matches only a pending row**, so two clicks at the same time cannot both decide; the second gets `409 decision_already_decided`. Another store's decision id gives `404`, never a hint that it exists.
4. **One screen** (`frontend/src/components/DecisionsList.tsx`, `DecisionCard.tsx`) shows any type: the type name, confidence, numbers formatted by unit (the exact digits of the string, nothing rounded) and approve / reject. All text goes through i18n.

## Alternatives considered
| Option | Why not |
|---|---|
| A table per type | Each new type needs a new table, API and screen; listing "all my decisions" becomes a join of many tables |
| Numbers as separate typed columns | Every type has different numbers; columns would be mostly empty, and each type would need a migration |
| `numbers` as a JSON object (`{"profit": …}`) | A JSON object in PostgreSQL does not keep key order; the owner should read numbers in a chosen order |
| Values as JSON numbers | Most programs read a JSON number as a float; money is never a float |
| Confidence as a percentage (e.g. 83%) | Looks precise without being measured; three levels are honest and easy to read |

## Consequences
- **Adding a type** = code that computes its numbers + inserts a row, a new value in the `type` CHECK (migration), and its translations. No new table, API or screen.
- **Rule:** decisions are written only by code that computed the numbers. The LLM fills `explanation` only, through `explain()` (ADR-0003); the decision's `numbers` are its `allowed` list.
- **Rule:** numbers are stored as they will be shown (`"18"` for 18%), so the explanation check and the screen agree.
- Approving only records the owner's yes. Carrying it out in the store, the snapshot before, the change log and undo come later (M-3.5) and will add their own tables; this table should not need to change for that.
- Proven by `backend/tests/test_decisions.py`: isolation between stores (read, change, insert; no store set → no rows), double approve refused, invalid numbers and statuses refused by the database. The screen by `DecisionsList.test.tsx`.
