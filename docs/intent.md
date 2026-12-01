# Project Intent

> Created 2026-11-17, completed 2026-12-01, by the team with Claude, through a brainstorming interview.
> **"The team" in this file means Motaz & Salman.** Graduation project.

---

## 0. How to use this file

This file records **why** we are building this project, **what success and failure mean**, and **what is in and out**. Everything here comes from the team's answers in the interview. Where Claude made a call that the team did not state, it is marked **(Claude's call)**.

- **Before any step** (code, design, a feature, a plan, a document), read this file first.
- If the step **agrees** with this file, go ahead.
- If the step **conflicts** with this file, or is not covered by it, or you are unsure about a small detail, **stop and ask the team** before doing it. Do not quietly widen the scope.
- **Changing this file:** never delete or rewrite the original intent. Add every change to the **Change log** at the bottom, with the date, what changed, and why. Anyone must be able to see what the intent was at the start and how it moved.

**For Claude Code:** keep this file in the repo as `docs/intent.md`, and add a `CLAUDE.md` at the repo root that says: "Before any step, read `docs/intent.md`. If a step conflicts with it or is not covered by it, stop and ask."

---

## 1. The project in one sentence

A web system that connects to an online store through its API, reads its real data (sales, stock, prices, purchase cost), calculates the situation with real numbers, and gives the store owner clear **decisions** to approve, with an explanation in plain language. An **AI agent** that advises the owner like an experienced growth manager.

---

## 2. Why this project exists

- **Main goal:** a strong, well-built project to graduate with. Something that really works, not only on sample data.
- **Not a profit project right now.** Payments, offers and subscriptions are not part of success for graduation. They come last, if at all.
- **Possible future:** if the result is very good, the team may turn it into a startup after graduation, with offers, payment plans and subscriptions. Decisions made now **must not close that door** (for example: support more than one store, don't hard-code one store).

---

## 3. Who it is for

- **Users:** owners of **online stores in Israel**.
- **Size:** small and medium stores (tens to hundreds of products), owners without the time, tools or staff to analyse their data. **(Claude's call)**
- **Language:** the system speaks the **store's language**. About 90% of stores will be **Hebrew**, so Hebrew comes first in building and testing. Arabic and English must also be supported. Hebrew and Arabic are right-to-left.
- Money and tax follow Israel (VAT 18% at the time of writing).

---

## 4. What success looks like (at submission)

All of these must be true:

1. **The website works 100%**, end to end, without manual fixes during use.
2. **It is connected through the API to more than one real store** and has been tried on them, not only on generated sample data. A store the team builds for a friend on Shopify **counts as a real store** for this.
3. **The AI agent is fully built** and gives the owner decisions (section 5).
4. **We can prove with evidence that the agent's decisions are right**, not just claim it (section 9).
5. **The final demo** shows the agent clearly, because it is the heart of the project.

---

## 5. What "the AI agent" means here

The owner opens the system → the system analyses the store's data → it shows **decisions** → the owner approves the ones he likes, or rejects them.

| Part | Who does it | Example |
|---|---|---|
| **The decision and every number in it** | Code: calculations, rules, models | "Stock covers 4 days, supplier needs 7 → order 66 units" |
| **General knowledge, no numbers** | LLM, then the owner confirms | "Umbrella = winter product (Nov–Mar)" |
| **The explanation** | LLM, using only numbers the code already computed | "The charger will run out in 4 days. Order 66 today." |
| **The final yes / no** | The store owner, always | Approve / reject |

Rules:
- **The LLM never calculates and never invents a number.** Every number comes from code. The LLM sometimes invents numbers, and in buy/sell decisions that is dangerous.
- **Nothing happens without the owner's approval.**
- **No free chat with the agent.** The owner works through decisions and statistics, not a chat window.

### After the owner approves
- If the system **can** carry out the decision in the store (change a price, apply a discount, create a bundle on Shopify), it **does it itself**, with a **log of every change** and an **undo** button.
- If it **cannot** (for example "order 66 chargers from the supplier", which happens outside the store), it **asks the owner to do it** and records that he approved.
- **(Claude's call)** Carrying out changes in the store comes **after** recommendation types 1–3 (section 6) are solid. Start with one action type (price change / discount, the easiest), then bundles. A wrong change on a real store is more dangerous than a wrong recommendation.

---

## 6. Recommendation types, in priority order

Decided by the team. Build and prove them in this order. **1, 2 and 3 must be 100% solid in the final demo, whatever happens.** If time runs short, cut from the bottom.

1. **Stock and reorder + basic seasons.**
   Warn before a product runs out and say how much to order.
   Includes basic season awareness: the LLM suggests each product's season (winter, summer, Ramadan, holidays, back-to-school), the owner confirms or corrects, and the code **never recommends a large order when the product's season is about to end or its sales are clearly falling**. This prevents the "120 umbrellas at the end of winter" failure from day one, with no history needed.

2. **Profit per product.**
   The real profit per product: selling price without VAT − purchase cost. Flag products sold at a loss or with a very thin margin.
   Example: sold at 117₪ incl. 18% VAT → 117 ÷ 1.18 = 99₪; bought at 85₪ → profit 14₪ per unit, not the 32₪ the owner might think.
   This is the foundation for 3 and 4: if profit is wrong, they are wrong too.

3. **Dead stock: discount or bundle.**
   A product with no demand that has sat in stock for a while gets one of two suggestions:
   - a. **A discount**, with the lowest price that still makes sense, computed from cost and margin.
   - b. **A bundle** with a product that does sell, at an offer price. The bundle price is always above the combined cost plus a minimum margin the owner sets (e.g. case 20₪ + charger 40₪ = 60₪ → offer above 60₪ + minimum margin). A bundle never sells at a loss.

4. **Which product is worth promoting, and why + ad break-even.**
   From numbers we know: margin, stock, trend, season. Don't promote a product that is about to run out or has a tiny margin; do promote one with good margin and plenty of stock.
   Plus a **break-even calculation** for an ad budget **the owner enters**: "spend 100₪, profit per unit 40₪ → 100 ÷ 40 = 2.5 → you need 3 extra sales to cover the ad; profit starts from the 4th." The system says clearly that it **cannot promise** the ad will bring those sales.
   Later, after an ad runs, compare sales before and during the ad, so the system slowly gains real data about ads.

5. **Advanced seasons.**
   The system learns **each store's own** seasonal pattern from a year or more of its history: **how much** sales rise in a season (×2? ×3?) and **exactly when** it starts and ends in that store. The LLM knows *when* a season is in general; only the store's own data says *how much*.

**Across all types:** watch **trends inside the store** (a product whose sales are clearly rising or falling over recent weeks), and never recommend something that goes against a season or a trend.

**Principle:** a few recommendation types that are strong and proven are better than many that half work. When time is short, cut breadth, not quality.

---

## 7. Data the system needs

### Purchase cost (needed for type 2 and everything after it)
Taken from three sources, in this order:
1. **From the store itself**, if the cost field is filled in.
2. **Supplier invoices** the owner uploads; the system reads them (Document AI or similar).
3. **Manual entry** by the owner.

**(Claude's call)**
- Every invoice read by the system is **reviewed and confirmed by the owner before it is saved**. Reading Hebrew invoices is not 100% accurate, and one wrong cost breaks the profit and every recommendation after it.
- If a product has **no purchase cost**, the system **does not guess**. It says the cost is missing, asks for it, and gives no profit, discount, bundle or promotion recommendation for that product until the cost arrives.

### Store data
- Sales, stock, prices and products come from the store's API.
- **Shopify first**, because the friend's test store will be on Shopify. Other platforms later. **(Claude's call)**
- Salman is working on the data source. When new data arrives, recommendation types based on it may be added, through the Change log.

---

## 8. What the owner sees

- **Decisions** (section 6), each with its explanation and approve / reject.
- **Statistics:** what sold, profit, products, stock. So the owner understands his store, not only the decisions.

---

## 9. Proving the decisions are right

**Principle:** we must be able to show the committee **evidence** that the agent's decisions are right.

Methods considered (the exact method is not decided yet):
1. **Scenario tests** — prepared cases with a known right answer (umbrellas at the end of winter, summer shirts at the end of summer, out of stock, dead stock, a product sold at a loss).
2. **Backtest** — hide the last months of real history, let the system predict them, compare with what happened and with a simple method.
3. **Shop-owner review** — show recommendations to real owners and measure how many they would accept.
4. **Live demo** on a real store — a bonus, never the only proof.

**Do now, whatever is chosen:** when talking to store owners, ask whether they have **a year or more of sales history**. A backtest needs it.

---

## 10. Anti-goals (failure, even if the code runs)

- **The agent makes wrong decisions, or is badly built and doesn't work well.** It is the core of the project and the demo; if it is weak, the project has failed.
- **A decision an experienced shop owner would immediately see as stupid.** These must never happen, and must exist as tests:
  - "Order 120 winter umbrellas" when winter is about to end.
  - "Order 200 more summer shirts" when summer is about to end.
- **Calculation errors** (a bug, wrong data, wrong profit).
- **The LLM shows the owner an invented number.**
- **The system changes something in the store without approval.**
- **Promising outcomes we cannot know**, such as "this ad will earn you 600₪".
- **Many features that half work** instead of a few that really work.

Two kinds of "wrong":
- **Wrong calculation** — must never happen; caught by tests with numbers calculated by hand.
- **Right calculation, but the future changed** (sales suddenly dropped) — can never be zero. We measure how often the system is right, and show the owner honestly how sure a decision is.

---

## 11. Out of scope

**Not doing**
- Building online stores as part of the project. The friend's Shopify store is a test bed only: not part of the project, and must not take project time.
- A free chat with the agent.

**Deferred** (only if time is left at the end, or after graduation)
- Payments, offers and subscriptions — last, and only if the project becomes a startup.
- Market trends from outside the store (viral products, Google Trends, social media, competitors).
- The system suggesting an ad budget or ad platform, or predicting ad profit; connecting to Meta / Google ads.

---

## 12. Principles for all work

1. The LLM explains and classifies; it never produces numbers.
2. The owner approves every decision. The system carries out only what it can, logs it, and allows undo.
3. Every recommendation can be traced back to the data and the calculation behind it.
4. No guessing: missing data is asked for, not invented.
5. Be honest about uncertainty; never present a guess as a fact.
6. Think like an experienced shop owner: seasons, holidays, trends, common sense.
7. Hebrew first, but Arabic and English supported; follow the store's language.
8. Quality before breadth.
9. Don't close the door on a future startup: more than one store, more than one platform later.

---

## 13. Approaches considered for this file

| Option | What | Outcome |
|---|---|---|
| A. Short intent only | 1–2 pages, details elsewhere | Not chosen |
| B. One big file with everything | Intent + architecture + schema + plan | Not chosen: the intent gets lost in technical detail |
| **C. Full intent, standalone** | Every intention in one file of its own, with a change log | **Chosen by the team** |

---

## 14. Left to the builder

Technical choices are the builder's call **as long as they respect sections 5, 6, 10 and 12**: tech stack, libraries, forecasting models, database design, UI layout, how season tags and trends are computed, test structure. The build plan is written from this file, after it is approved.

---

## 15. Open — waiting on something

| Item | Waiting on |
|---|---|
| Real store data source | Salman (working on it), and store owners the team contacts |
| How to prove the decisions are right (section 9) | Not decided yet |

---

## 16. Change log

| Date | Change | Why |
|---|---|---|
| 2026-11-17 | First draft | Brainstorming interview with the team |
| 2026-12-01 | Completed: friend's store counts as real; what happens after approval; users; language; purchase-cost sources; no chat, statistics instead | Remaining interview questions answered |
| 2026-12-01 | Removed: deciding the proof method after the scope meeting with Dr. Harel | The team's request |
