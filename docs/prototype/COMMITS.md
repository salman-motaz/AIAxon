# Commit commands, one block per phase

Claude never ran `git commit` or `git push` (intent §14). These are the commands for Motaz to run himself, on the branch
`prototype/full-plan-v1`. The messages have no AI attribution.

## How it works

Nothing was committed while the phases were built. So that each phase still gets **its own commit with exactly that
phase's files**, Claude saved a snapshot of the whole working tree at the end of each phase as a git *tree* object
(`git add -A && git write-tree && git reset`: this writes no commit and moves no branch). Each block below loads one
snapshot into the index (`git read-tree <tree>`) and commits it. Run the blocks **in order**. The last block takes the working tree as it is (its own snapshot could not
list itself here).

```bash
git switch prototype/full-plan-v1   # you should already be on it
git status                          # check: only the prototype's changes, no .env, no data files
```

> Tree objects that no commit points to are removed by `git gc` after about two weeks. If a `git read-tree` below fails
> with "not a valid object", use the fallback at the end instead.

## Phase 1–2 leftovers + Phase 3 (types 1 and 3 + actions)

```bash
git read-tree e9d17a3589c84e89cd6b0f5970cc019306782edf
git commit -m "feat: prototype phase 3 - seasons, reorder guard, dead stock, discount and bundle, alerts, action executor with undo, demo store

Also the Week 7 distribution ADR as a draft for the team and the Week 12 deployment files (not deployed).
Prototype only, not for merging as it is: see docs/prototype/REPORT.md."
```

## Phase 4 (type 4 + beta preparation)

```bash
git read-tree c205df61067f3e93f2494d594fc6df571af7933d
git commit -m "feat: prototype phase 4 - promote and ad break-even, invoice reading with owner confirmation, usage events, beta guides

Also the Phase 3 review fixes (only owner-confirmed seasons count) and a sync robustness pass.
Prototype only, not for merging as it is: see docs/prototype/REPORT.md."
```

## Phases 5 + 6 (proof + extras) and the reports

```bash
git reset -q                        # back to the working tree: it is the final state
git add -A
git status                          # check: no .env, no ml/data
git commit -m "feat: prototype phases 5-6 - store's own seasons, reorder backtest, scenario report, stop selling, discount impact, supplier price rise, fake Meta ads read-only

Also the final review fixes and the prototype report, walkthrough and demo script.
Prototype only, not for merging as it is: see docs/prototype/REPORT.md."
git status                          # should be clean
git log --oneline -4                # three new commits on top of dev's ecb9cbb
git push -u origin prototype/full-plan-v1
```

## Fallback (if a `git read-tree` fails)

The snapshots are then gone, but the working tree holds the final state. Make one commit instead:

```bash
git reset -q
git add -A
git status                          # check: no .env, no ml/data
git commit -m "feat: full prototype of the remaining plan steps (phases 3-6)

Prototype only, not for merging as it is: see docs/prototype/REPORT.md."
git push -u origin prototype/full-plan-v1
```
