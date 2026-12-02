# CLAUDE.md

Before any step, read `docs/intent.md`. If a step conflicts with it or is not covered by it,
stop and ask.

@docs/intent.md

Quick reference:
- Architecture decisions: `docs/adr/` (index in `docs/adr/README.md`)
- How to run things: `README.md` and `Makefile` (`make up`, `make test`, `make lint`, `make fmt`)
- ML work: `ml/README.md` and `ml/TRAINING_PLAN.md`
- Before finishing any change: `make lint` and `make test` pass, or say exactly what was not run.
