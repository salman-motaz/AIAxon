# Walkthrough — the system as a store owner sees it

A plain tour you can follow step by step, to check each part yourself. Two ways to follow it:

- **A. Demo store (no Shopify needed)** — fake data, works on a clean laptop. Start here.
- **B. The Shopify dev store** — only if the dev-store keys and the tunnel are already set up in `.env` (they were
  **not** available while the prototype was built, so path B was **not tested** here).

Setup for both: see `docs/prototype/REPORT.md` §1 ("How to run the prototype").

The tabs, left to right (right to left in Hebrew): **Statistics · Decisions · Profit · Costs · Seasons · Promote ·
Invoices · Actions · Evidence · Settings · Team**. The language switch (עברית / العربية / English) is at the top; Hebrew
and Arabic flip the page to right-to-left.

---

## 1. Sign up
Open <http://localhost:5173>. Sign up with **dev@aiaxon.local** and any password of 8+ characters (this address is the
one `make seed-demo` gives the demo store to). Log out and log in again to check the session.
*Check:* wrong password → a clear error, no hint whether the email exists.

## 2. Connect a store
- **A. Demo:** in a terminal, `make seed-demo`. It prints a link with `?store=<id>`: open it. The store is called
  "חנות הדגמה (נתונים מזויפים)" — fake data, platform `demo`.
- **B. Dev store:** on Statistics, type `aiaxon-dev` and connect; approve on Shopify; the first sync runs in the
  background (`make logs-worker`).

## 3. Statistics
What sold, how much, which products, stock now, for the last 7 / 30 / 90 / 365 days.
*Check:* the date range is written under the period; on the dev store compare with Shopify's reports
(`make sales-report STORE=aiaxon-dev`).

## 4. Costs
Each product's purchase cost and where it came from (store field, manual, CSV, invoice). Two demo products have **no
cost on purpose**: they are marked, and they get **no** profit, discount, bundle or promotion decision.
Try: type a cost; upload a CSV; check the history keeps the old cost with its dates.
**Invoices tab:** upload an invoice image or PDF (or a `.txt` file if Tesseract is off). Every line is shown as a
proposal; nothing is saved until you press **Confirm** on that line. Prices on the invoice are taken as without VAT.

## 5. Profit
Profit per product = price without VAT − purchase cost, flagged "loss" or "thin margin"; "cost missing" sends you to Costs.
The contribution margin appears where shipping, payment fees and returns are known; each number shows its source.
*Check by hand:* a product sold at 117₪ with 18% VAT and cost 85₪ → 117 ÷ 1.18 = 99.15 → profit 14.15₪.

## 6. Seasons
Each product's season, suggested by the LLM (the FAKE draft model unless a real key is set) and **confirmed or corrected
by you**. Unconfirmed products are counted in a banner on Decisions: their reorder suggestions are smaller and marked
"season not confirmed". When the store has a year of history, the screen also shows the store's **own** season
(e.g. "sales rise ×1.80 in Nov–Feb"), learned from its sales (type 5).

## 7. Settings
Supplier lead time (and per product), cover target, minimum margin, when stock counts as dead, the largest discount,
email alerts on/off, and the list of alerts sent. With `make mailbox` you can read the fake outbox (nothing is really sent).

## 8. Decisions — every type
Each card: what to do, the numbers behind it (all from code), a short explanation (LLM, checked so it contains no
number the code did not give), how sure the system is, and **Approve / Reject**.
- **Stock and reorder (type 1):** "Stock covers N days, the supplier needs 7 → order X". Umbrellas are **never** ordered in
  bulk at the end of winter: run `make seed-demo ARGS="--as-of 2027-03-25"` and check there is no umbrella order.
- **Profit (type 2):** sold at a loss / thin margin; products to stop selling (contribution negative after all known
  costs); supplier price rise.
- **Dead stock (type 3):** a discount down to the lowest sensible price (never below cost + your minimum margin), or a
  bundle with a product that sells, priced above both costs + your minimum margin.
- **What to promote (type 4):** good margin, plenty of stock, not falling, in season. On the **Promote** tab: enter an ad
  budget → "you need 3 extra sales to cover it; profit starts from the 4th — we can't promise these sales". "Write ad
  text" gives a short text that went through the number check. Mark when an ad ran → sales before vs during.

## 9. Approve → change
- Approve a **discount** or **bundle** on the demo store: the price changes in the store right away (on the demo platform:
  our own copy). The card shows the action as done.
- Approve a **reorder**: nothing changes in the store; the card says "order from your supplier" and waits for **I did it**.
- On a real Shopify store the change is **off** (it needs `EXECUTOR_STORES` and `SHOPIFY_WRITE_SCOPES`; intent §5: only
  the dev store until Gate 3). Approving there records the approval only.

## 10. Undo
**Actions** tab: every change with before / after, who and when. Press **Undo**: the price returns exactly to what it was
(an empty "compare at" stays empty). If the price was changed in the store after us, Undo refuses (`changed_since`) and
writes nothing.

## 11. Evidence
How many decisions were approved / rejected / still pending, per type, and owners who approved at least one decision per
week. These are counts of clicks, not proof that the decisions were right (the proof is the backtest and the scenario
report: `ml/results/backtest_decisions.md`, `docs/prototype/evidence/scenarios.md`).

## 12. Team
Invite a member by link; the invited account sees the same store, with the same permissions.
*Check:* log in as another account that is not a member → it cannot see the demo store at all.
