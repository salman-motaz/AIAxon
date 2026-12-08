# Project Intent — AIAxon

> Created 2026-11-17, updated 2026-12-08, by the team with Claude, through brainstorming interviews.
> **"The team" in this file means Motaz Sharabati & Salman Nairoukh.** Graduation project, Software Engineering, Azrieli College of Engineering, Jerusalem. Supervisor: **Dr. Nissim Harel**. Project type 4 (own initiative).
> Repo: `github.com/salman-motaz/AIAxon` · Project journal: "יומן פרויקט – AIAxon".

---

## 0. How to use this file

This file records **why** we are building this project, **what success and failure mean**, and **what is in and out**. Everything here comes from the team's answers. Where Claude made a call that the team did not state, it is marked **(Claude's call)**.

- **Before any step** (code, design, a feature, a plan, a document), read this file first.
- If the step **agrees** with this file, go ahead.
- If the step **conflicts** with this file, is **not covered** by it, or you are unsure about a small detail, **stop and ask the team** before doing it. Do not quietly widen the scope.
- When the team asks something already answered here, say so and point to the section instead of deciding it again.
- **Priority when sources disagree:** the team's latest message > this file > the technical file(s). A change the team makes in a message must then be added to the Change log, or the next session will follow the old version.
- **Changing this file:** never delete or rewrite the intent. Add every change to the **Change log** at the bottom, with the date, what changed, and why.

**Where it lives:** `docs/intent.md` in the repo. `CLAUDE.md` (Claude Code) and `AGENTS.md` (other AI tools, e.g. Antigravity) at the repo root say: "Before any step, read `docs/intent.md`. If a step conflicts with it or is not covered by it, stop and ask."

**Language:** talk to the team in **Arabic** (Levantine), short replies, result first; technical terms stay in English. Code, comments, commits and repo docs are in English. The academic report is in Hebrew.

**Technical choices** (languages, frameworks, database, hosting, tools) are **not** in this file. They are decided by the team and kept in a separate technical file. If the technical file conflicts with this file, this file wins.

---

## 1. The project in one sentence

**AIAxon** is a web system that connects to an online store through its API, reads its real data (sales, stock, prices, purchase cost), calculates the situation with real numbers, and gives the store owner clear **decisions** to approve, with an explanation in plain language. An **AI agent** that advises the owner like an experienced growth manager.

**The problem:** store data is scattered (store, suppliers, ads), and existing tools are dashboards that show the past and leave the decisions to the owner.
**Our difference:** from seeing data → to precise decisions → to carrying them out safely, with approval and undo.

---

## 2. Why this project exists

- **Main goal:** a strong, well-built project to graduate with. Something that really works, not only on sample data.
- **Academic highlight:** a balance of three — **safe AI** (the LLM cannot invent numbers, nothing happens without approval, undo), **applied ML** (forecasting with measured accuracy) and **architecture** (isolation between stores, security, clean data flow). The team must be able to explain and defend every line.
- **Not a profit project right now.** Payments, offers and subscriptions are not part of success for graduation. They come last, if at all. No marketing or landing pages until graduation, except what the beta users (§4) need.
- **Possible future:** if the result is very good, the team may turn it into a startup after graduation. Decisions made now **must not close that door** (support more than one store and, later, more than one platform; don't hard-code one store). Build the foundation so it can become the product **without a rewrite**.
- When an academic requirement and the right product decision conflict, the academic requirement wins until graduation, built the way that does the least damage — and say so explicitly.

---

## 3. Who it is for

- **Users:** owners of **online stores in Israel**.
- **Size:** small and medium stores (tens to hundreds of products), owners without the time, tools or staff to analyse their data. **(Claude's call)**
- **Language:** the system speaks the **store's language**. About 90% of stores will be **Hebrew**, so Hebrew comes first in building and testing. Arabic and English must also be supported. Hebrew and Arabic are right-to-left, so **RTL is supported from the first screen**.
- **Money and tax follow Israel:** ₪, VAT 18% at the time of writing. The VAT rate is a **dated setting**, never a fixed number in code.

---

## 4. What success looks like (at submission)

All of these must be true:

1. **The website works 100%**, end to end, without manual fixes during use.
2. **It is connected through the API to more than one real store** and has been tried on them, not only on generated sample data. A store the team builds for a friend on Shopify **counts as a real store** for this.
3. **The AI agent is fully built** and gives the owner decisions (§5).
4. **We can prove with evidence that the agent's decisions are right**, not just claim it (§9).
5. **The final demo** shows the agent clearly, because it is the heart of the project.
6. **Academic requirement (college):** at least **5 users** use the system after the beta report and give feedback. The college allows students or regular users. **Our goal:** have real store owners among them as far as possible, because their feedback is much stronger in front of the committee — but the project does not depend on it. Start recruiting about 8 weeks before the beta.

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
- **The LLM never calculates and never invents a number.** Every number comes from code. An **automated test** checks that no number appears in an explanation unless it is in the code's output.
- **The LLM never executes.** It writes; the owner approves; a separate part of the system acts.
- **Nothing happens without the owner's approval.**
- **No free chat with the agent.** The owner works through decisions and statistics, not a chat window.
- **One store can never see another store's data.**
- Each decision shows **how sure the system is** (§10).

### After the owner approves
- If the system **can** carry out the decision in the store (change a price, apply a discount, create a bundle on Shopify), it **does it itself**, with a **snapshot of the state before**, a **log of every change** and an **undo** button.
- If it **cannot** (for example "order 66 chargers from the supplier", which happens outside the store), it **asks the owner to do it** and records that he approved.
- **(Claude's call)** Carrying out changes in the store comes **after** recommendation types 1–3 (§6) are solid. Start with one action type (price change / discount, the easiest), then bundles. A wrong change on a real store is more dangerous than a wrong recommendation.

---

## 6. Recommendation types, in priority order

Decided by the team. Build and prove them in this order. **1, 2 and 3 must be 100% solid in the final demo, whatever happens.** If time runs short, cut from the bottom.

1. **Stock and reorder + basic seasons.**
   Warn before a product runs out and say how much to order, using the demand forecast (§9.1).
   Includes basic season awareness: the LLM suggests each product's season (winter, summer, Ramadan, holidays, back-to-school), the owner confirms or corrects, and the code **never recommends a large order when the product's season is about to end or its sales are clearly falling**. This prevents the "120 umbrellas at the end of winter" failure from day one, with no history needed.

2. **Profit per product.**
   The real profit per product: selling price without VAT − purchase cost. Flag products sold at a loss or with a very thin margin.
   Example: sold at 117₪ incl. 18% VAT → 117 ÷ 1.18 = 99₪; bought at 85₪ → profit **14₪** per unit, not the 32₪ the owner might think.
   When shipping, payment fees, returns and ad spend are known, also show the full **contribution margin** (profit after all these costs), each number with its source.
   This is the foundation for 3 and 4: if profit is wrong, they are wrong too.

3. **Dead stock: discount or bundle.**
   A product with no demand that has sat in stock for a while gets one of two suggestions:
   - a. **A discount**, with the lowest price that still makes sense, computed from cost and margin.
   - b. **A bundle** with a product that does sell, at an offer price. The bundle price is always above the combined cost plus a minimum margin the owner sets (e.g. case 20₪ + charger 40₪ = 60₪ → offer above 60₪ + minimum margin). A bundle never sells at a loss.

4. **Which product is worth promoting, and why + ad break-even.**
   From numbers we know: margin, stock, trend, season. Don't promote a product that is about to run out or has a tiny margin; do promote one with good margin and plenty of stock.
   Plus a **break-even calculation** for an ad budget **the owner enters**: "spend 100₪, profit per unit 40₪ → 100 ÷ 40 = 2.5 → you need 3 extra sales to cover the ad; profit starts from the 4th." The system says clearly that it **cannot promise** the ad will bring those sales.
   Before vs during an ad: the owner enters when the ad ran and how much he spent; the system compares the store's own sales before and during it, so it slowly gains real data about ads. No connection to any ad platform (§11).

5. **Advanced seasons.**
   The system learns **each store's own** seasonal pattern from a year or more of its history: **how much** sales rise in a season (×2? ×3?) and **exactly when** it starts and ends in that store. The LLM knows *when* a season is in general; only the store's own data says *how much*.

**Across all types:** watch **trends inside the store** (a product whose sales are clearly rising or falling over recent weeks), and never recommend something that goes against a season or a trend.

**Principle:** a few recommendation types that are strong and proven are better than many that half work. When time is short, cut breadth, not quality.

### 6.1 If we finish early — only after types 1–3 are solid

Built only once types 1–3 are solid, after types 1–5, in this order. They are the **first to be cut** if time is short. None of them needs new data sources or a new trained model.

| # | Idea | Example | Built from |
|---|---|---|---|
| 1 | Products to stop selling | "After shipping and fees, you lose 3₪ on every case" | Profit (type 2) |
| 2 | Alert when a supplier raises a price | "The charger's cost went up 8₪ on the last invoice; your profit dropped" | Invoices + profit |
| 3 | Real impact of a past discount | "Last month's discount brought 12 sales more than forecast" | Demand forecast |
| 4 | Cash tied up in stock + cash-flow forecast | "8,000₪ of stock is sitting; next month's orders will need 3,000₪" | Forecast + reorder |
| 5 | Prepare stock for an upcoming season | "School starts in 3 weeks; prepare 40 bags" | Type 5 |
| 6 | Weekly summary: what changed and what to do | — | LLM over code numbers |
| 7 | Best free-shipping threshold | "Free shipping above 200₪ instead of 300₪ raises profit" | Orders + code |
| 8 | Why a product is returned often | "Customers return the headphones because the size isn't listed" | Refund reasons + LLM |
| 9 | LLM writes the ad text for a product chosen in type 4 | — | LLM, only numbers from code and the store's own photos |
| 10 | Urgent email alerts for things that lose money now (one email per event) | — | Types 1–3 **(Claude's call: moved here from the core)** |

---

## 7. Data the system needs

### Purchase cost (needed for type 2 and everything after it)
Taken from three sources, in this order:
1. **From the store itself**, if the cost field is filled in.
2. **Supplier invoices** the owner uploads (PDF or image, including Hebrew); the system reads them.
3. **Manual entry** by the owner, including a **CSV file** (costs for 50 products in under 10 minutes).

**(Claude's call)**
- Every invoice read by the system is **reviewed and confirmed by the owner before it is saved**. Reading Hebrew invoices is not 100% accurate, and one wrong cost breaks the profit and every recommendation after it.
- If a product has **no purchase cost**, the system **does not guess**. It says the cost is missing, asks for it, and gives no profit, discount, bundle or promotion recommendation for that product until the cost arrives.
- Costs keep their **history** (from-date / to-date), so past profit stays correct when a cost changes.

### Store data
- Sales, stock, prices and products come from the store's API.
- **Shopify first**, because the friend's test store will be on Shopify. Other platforms later, behind one common store interface, so the code is not shaped around Shopify. **(Claude's call)**
- On first connection, sync **12 months** of history; after that, numbers are at most **1 hour** old.
- Salman is working on the data source. When new data arrives, recommendation types based on it may be added, through the Change log.

---

## 8. What the owner sees

- **Decisions** (§6), each with its explanation, the numbers behind it, how sure the system is, and approve / reject.
- **Statistics:** what sold, profit, products, stock. So the owner understands his store, not only the decisions.
- A **standalone website** (not inside the Shopify admin) that also works in a **phone browser**; a decision can be approved from a phone.
- **Login** with email + password, or Google.
- We record our own **usage events** (e.g. how many owners approved a decision this week) to measure the beta (§4.6).

---

## 9. Proving the decisions are right

**Principle:** we must be able to show the committee **evidence** that the agent's decisions are right.

Methods considered (the exact mix is not decided yet):
1. **Scenario tests** — prepared cases with a known right answer: umbrellas at the end of winter, summer shirts at the end of summer, out of stock, dead stock, a product sold at a loss, a product with no purchase cost.
2. **Backtest** — hide the last months of real history, let the system predict them, compare with what happened and with a simple method (§9.1).
3. **Shop-owner review** — show recommendations to real owners (including the beta users in §4) and measure how many they would accept.
4. **Live demo** on a real store — a bonus, never the only proof.

**Do now, whatever is chosen:** when talking to store owners, ask whether they have **a year or more of sales history**. A backtest needs it.

### 9.1 The forecasting model

- The only trained model in scope is **demand forecasting**. It feeds types 1, 4 and 5. Everything else is code rules or the LLM. (Other models — price elasticity, ad anomaly detection, churn — are deferred, §11.)
- **One model per store**, trained on that store's own data.
- It must be **compared against simple methods** (e.g. same period last season, average of the last 28 days). If it does not beat them, it is not worth using.
- Measured with **WAPE** (how far off the forecast is, in percent: forecast 100, sold 90 → 10% off; lower is better), split by time, forecasting **28 days** ahead. This is the "compare with a simple method" in the backtest.
- **Public datasets** are for development and measurement only, **never presented as a real store**.
- Still to solve: a store with little history; days a product was out of stock (zero sales because there was nothing to sell, not because there was no demand); days the store is closed.
- The specific algorithm is a technical choice (technical file).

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
- **One store sees another store's data**, or a store's access key appears in a log.

Two kinds of "wrong":
- **Wrong calculation** — must never happen; caught by tests with numbers calculated by hand.
- **Right calculation, but the future changed** (sales suddenly dropped) — can never be zero. We measure how often the system is right, and show the owner honestly how sure a decision is.

---

## 11. Out of scope

**Not doing**
- Building online stores as part of the project. The friend's Shopify store is a test bed only: not part of the project, and must not take project time.
- A free chat with the agent.
- Marketing or landing pages before graduation (except what beta users need).

**Deferred — first in line**
- **Reading ad data from Meta Ads (read-only)**: spend and results per campaign, so "before vs during the ad" uses real ad data. Only if types 1–3 are solid **and** a beta store already runs Meta ads and agrees to give access. Testing never spends real money.

**Deferred** (only if time is left at the end, or after graduation)
- Pausing or publishing ads on Meta (with approval and undo); Google / TikTok ads.
- The system suggesting an ad budget or platform, or predicting ad profit.
- Ideas that need a new trained model or new data: what-if price simulator (price elasticity), ads that are "getting tired" (needs Meta data), winning back customers about to stop buying (churn; needs customer personal data and a privacy decision).
- Payments, offers and subscriptions — last, and only if the project becomes a startup (an account can hold a plan field, nothing more).
- Market trends from outside the store (viral products, Google Trends, social media, competitors).
- Other store platforms (WooCommerce, Amazon…), Slack / WhatsApp alerts, inviting team members to a store and user roles, a mobile app, automatic pricing without approval. **(Inviting team members: Claude's call, moved here.)**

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
10. Say clearly what was **verified** (run, tested) and what was not. Never put a result in the report that was not actually measured.
11. **Zero budget:** nothing paid or needing a credit card without asking the team.
12. The team must **understand every line**: plain, well-known tools; explain a new idea briefly the first time.
13. **Each store's data is isolated**; one store can never reach another's.
14. **Money is calculated exactly**, with no rounding errors.
15. **Calculation code can be tested on its own** with numbers calculated by hand.
16. **Store access keys are protected** and never appear in logs.
17. **Tests first** for anything that computes money, changes the store, or is an anti-goal in §10.

### Ask the team first
In addition to §0, an AI assistant must ask before: deleting files or data, force-push, pushing to `main`, anything that costs money, acting outside on the team's behalf (publishing, app reviews, messages), or touching a real store, an ad account, real data or secrets.

---

## 13. Approaches considered for this file

| Option | What | Outcome |
|---|---|---|
| A. Short intent only | 1–2 pages, details elsewhere | Not chosen |
| B. One big file with everything | Intent + architecture + schema + plan | Not chosen: the intent gets lost in technical detail |
| **C. Full intent, standalone** | Every intention in one file of its own, with a change log | **Chosen by the team** |

---

## 14. Left to the builder

Technical choices are the builder's call **as long as they respect sections 5, 6, 10 and 12**, and are recorded in the technical file once the team decides them: tech stack, libraries, forecasting algorithm, database design, UI layout, how season tags and trends are computed, test structure, git workflow. The build plan is written from this file.

---

## 15. Open — waiting on something

| Item | Waiting on |
|---|---|
| Real store data source | Salman (working on it), and store owners the team contacts |
| How to prove the decisions are right (§9) | Not decided yet |
| Technical choices (tech stack, tools, hosting, free LLM, email) | The team, in the technical file |
| Tell Dr. Harel what changed from the submitted proposal (Israel + Hebrew instead of global + English) | The team |
| Academic deadlines and report template | Supervisor |
| How the beta stores install the Shopify app | Before the beta |

---

## 16. Change log

| Date | Change | Why |
|---|---|---|
| 2026-11-17 | First draft | Brainstorming interview with the team |
| 2026-12-01 | Completed: friend's store counts as real; what happens after approval; users; language; purchase-cost sources; no chat, statistics instead | Remaining interview questions answered |
| 2026-12-01 | Removed: deciding the proof method after the scope meeting with Dr. Harel | The team's request |
| 2026-12-08 | **Merged with Salman's intent file**, this file as the base. Taken: header, problem & difference, academic highlight, academic-wins rule, RTL from day one, VAT as a dated setting, 5 beta users (college requirement, students allowed), number test, LLM never executes, snapshot before change, confidence per decision, contribution margin, CSV + cost history, 12-month sync / 1-hour freshness, phone browser, login, usage events, forecasting model (demand only), store-isolation anti-goal, new principles, "ask first" list, AI-tool rules in §0, extra profit ideas (§6.1). Not taken: technical choices (moved to a separate technical file), who-writes-what with Claude, weekly hours. Changed: Meta Ads read-only is deferred (first in line), not a stage in scope; models other than demand forecasting deferred; ad text and email alerts moved to §6.1; inviting team members deferred. | Motaz reviewed Salman's file difference by difference |
