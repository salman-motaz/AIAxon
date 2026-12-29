# Demo script (B-6.4) — prototype

> The plan's demo is "real store → decisions → approve → change → undo". No real store was connected while building the
> prototype, so this script runs on the **demo store (fake data)**. Say so in the demo; never present it as a real store
> (intent §9.1). When the friend's store is connected (S-4.1), swap step 2 for it — with the executor still off there,
> show the change and undo on the dev store or the demo store.

## Before (once)
```bash
make up && make migrate
make web                      # http://localhost:5173
# sign up dev@aiaxon.local in the website, then:
make seed-demo                # prints the link with ?store=<id>
```
Rehearsal checklist (run it twice, as the plan asks): every step below works; the language switch works; the phone
view (browser dev tools, 390 px wide) shows the cards; keep a screen recording of a good run as the backup.

## The 7-minute flow
1. **The problem (30 s):** scattered data, dashboards show the past; we give decisions.
2. **Statistics (30 s):** the demo store's last 30 days — fake data, said out loud.
3. **Decisions (2 min):** one card of each type. Point at: the numbers come from code; the explanation passed the number
   check; the confidence level; "season not confirmed" on the charger.
4. **The anti-goal (1 min):** `make seed-demo ARGS="--as-of 2027-03-25"` → no umbrella order at the end of winter.
   Then `make scenarios` → `docs/prototype/evidence/scenarios.md` (every case pass / linked).
5. **Approve → change (1 min):** approve the night-light discount 117₪ → 84₪; Actions shows before / after.
6. **Undo (30 s):** undo → back to exactly 117₪. Mention: if the price had changed in the store since, undo would refuse.
7. **Promote (1 min):** break-even for a 100₪ budget → 3 sales, profit from the 4th, "we can't promise these sales".
8. **Evidence (30 s):** backtest numbers from `ml/results/backtest_decisions.md` — honestly, including where the guard
   did not help.
