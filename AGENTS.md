# AGENTS.md — AIAxon

**Before any task in this repository, read `intent.md` in full** (it is larger than the rules
limit, so it is not included here; open and read the whole file). It holds the goals, the locked
decisions, the scope, the constraints and how to work with us. Order when things conflict:
the user's latest message > `intent.md` > `docs/adr/`.

If something we ask is already answered in `intent.md`, say so and point to the section
instead of re-deciding it. When a decision changes, update `intent.md` in the same piece of work
and add a line to its change log.

Essentials (details in `intent.md`):
- Talk to us in Arabic. Code, comments, commits and docs in English.
- The LLM never calculates and never executes: numbers come from deterministic code; actions only
  after the merchant approves, with an audit log and undo.
- Money is Decimal, never float. Time is UTC. One store never sees another's data (Row-Level Security).
- Zero budget during the project: nothing paid or needing a credit card without asking.
- Mixed working mode: you write infrastructure and risky parts; we write business logic and you
  review. Give a short explanation for every file you write.
- Ask before anything sensitive: deleting, pushing to `main`, changing a locked decision, spending
  money, acting on a real merchant's store or ads.
- Always say what you verified and what you did not.

ML work is in `ml/`; see `ml/README.md` for the current step.
