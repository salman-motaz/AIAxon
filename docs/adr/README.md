# Architecture Decision Records

One page per important technical decision: what we decided, why, what we rejected, and what it means for future work. When the committee asks "why did you build it this way?", the answer is here.

- A decision changes only through a **new** ADR that replaces the old one (mark the old one "Superseded by ADR-00XX"). Never rewrite history.
- Changing a decision needs the whole team (`AGENTS.md`).
- Priority when sources disagree: the team's latest message > `docs/intent.md` > these ADRs > the Technical Foundation doc.

| # | Decision | Status | Owner |
|---|---|---|---|
| [0001](0001-stack.md) | Technology stack | Accepted | Salman |
| [0002](0002-store-isolation.md) | Store isolation with PostgreSQL Row-Level Security | Accepted | Salman |
| [0003](0003-llm-never-calculates.md) | The LLM never calculates | Accepted | Motaz |
| [0004](0004-decisions-model.md) | Decisions model | Accepted | Motaz |
| [0005](0005-app-distribution.md) | How the beta stores install the app | **Draft — the team decides** | both |

## Template

```markdown
# ADR-00XX: <decision in a few words>

- **Status:** Proposed | Accepted | Superseded by ADR-00YY
- **Date:** YYYY-MM-DD · **Owner:** <name> · **Plan step:** <F-0.x>

## Context
What problem, which constraints (link intent sections).

## Decision
What we do, concretely.

## Alternatives considered
| Option | Why not |
|---|---|

## Consequences
What becomes easier, what becomes harder, rules everyone must follow from now on.
```
