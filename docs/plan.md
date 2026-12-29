# Build Plan — AIAxon

> **Agent: read `docs/intent.md` first, then this file.** The intent says *what and why*; this plan says *who, when and in which order*.
> - Work only on the step the team member names (e.g. "do S-4.1"). Don't start a later step or phase on your own.
> - A step is done only when its **Done when** is true. Then tick it (`[x]`) in the same commit.
> - If a step conflicts with the intent, or needs something this plan doesn't cover, stop and ask.
> - Changes to this plan (order, owner, dates, scope) go in the Change log at the bottom.

Created 2026-12-09 from a planning interview with the team. Starting point: intent is final, **no code yet** (old ML work is not reused).

---

## 1. Team decisions behind this plan

| Topic | Decision |
|---|---|
| Backend | Python + FastAPI |
| Frontend | React + TypeScript + Vite (Tailwind + shadcn/ui, i18n, Hebrew RTL first) |
| Local development | Docker (PostgreSQL + Redis) on each laptop |
| Shopify during development | A Shopify **development store** + a tunnel (Cloudflare Tunnel or ngrok) for HTTPS |
| Going online | When there is a first real version: backend + frontend working well and the forecast partly working (planned Week 12) |
| LLM | Decided when we reach it (Week 13), behind one interface |
| Test data | Public sales data loaded into the dev store, with Hebrew product names, ₪ prices and seasonal products (umbrellas, summer shirts…), so the website and ML use the same data |
| Who writes code | The agent in Antigravity writes; the team member reviews and must understand every line |
| Split | Each person owns **whole features**, from database to screen (split below). Foundations built together in Weeks 1–2 |
| Merging | Each person merges his own work to `dev` (no PR approval needed). CI must be green |
| Meetings | One meeting a week. Includes **10 minutes each explaining what he merged** (both must be able to defend the whole project) |
| Hours | 15–20 h/week each. Plan sized for **~15 h**; buffer week at the end of each phase |
| Tests | Required for: anything that computes money, anything that changes the store, every anti-goal (intent §10). Everything else as needed |
| Plan detail | Phases → weekly steps, each with owner and "Done when" |

### Feature ownership

| Salman (S) | Motaz (M) |
|---|---|
| Shopify connection, sync, webhooks | Login, accounts, inviting members |
| Test data loader for the dev store | Statistics screen |
| Demand forecast (ML) | Purchase-cost entry (manual + CSV) |
| **Type 1** — stock, reorder, basic seasons | **Type 2** — profit per product |
| Email alerts | **Type 3** — dead stock: discount / bundle |
| Invoice reading (OCR) | Carrying out actions in the store, with undo |
| **Type 5** — store's own seasons, backtest | **Type 4** — what to promote + ad break-even |
| Usage events | "Ask the owner" actions |

Shared: foundations, anti-goal tests, hosting, beta, report, demo.

### How to start a step with the agent

> "Read `docs/intent.md` and `docs/plan.md`. Do step **S-4.1** only. Before writing code, tell me your plan in a few lines. When done, explain each file briefly so I can present it in the weekly meeting."

---

## 2. Timeline

Weeks run Sunday → Saturday. **Week 1 = 13 Dec 2026** (6–12 Dec was planning). College dates are still unknown — when they arrive, check them against the gates below and update this table.

**Exam weeks:** when the exam dates are known, mark them here. An exam week counts as **half a week** — move that week's steps forward and use the phase's buffer. Semester exams will probably fall in Phase 2.

| Phase | Weeks | Dates | Result |
|---|---|---|---|
| 0. Foundations (together) | 1–2 | 13 Dec – 26 Dec | Project runs on both laptops; database, decisions skeleton, LLM interface |
| 1. Store data | 3–7 | 27 Dec – 30 Jan | Dev store connected and synced; login; statistics; purchase costs |
| 2. Profit + forecast | 8–12 | 31 Jan – 6 Mar | Type 2 done; forecast measured; **first version online** |
| 3. Types 1 and 3 + actions | 13–19 | 7 Mar – 24 Apr | **Types 1–3 solid**; price / discount / bundle with undo (dev store) |
| 4. Type 4 + beta prep | 20–23 | 25 Apr – 22 May | Promotion + break-even; invoices; ready for owners |
| 5. Beta + proof | 24–29 | 23 May – 3 Jul | 5 owners using it; type 5; backtest; beta report |
| 6. Extras + final | 30–34 | 4 Jul – 7 Aug | §6.1 ideas if time allows; final report; demo |

**Beta recruiting starts Week 15 (21 Mar)** — 8 weeks before the beta.
If a phase slips: cut from Phase 6, then type 5, then type 4. **Never from types 1–3.**

---

## Phase 0 — Foundations, together (Weeks 1–2)

**Week 1**
- [x] **F-0.1** (S) Repo `salman-motaz/AIAxon`: `main` + `dev` protected, `docs/intent.md`, `docs/plan.md`, `AGENTS.md`, `README.md`, `.gitignore`. *Done when:* both clone and push a branch.
- [x] **F-0.2** (S) Docker Compose (PostgreSQL + Redis) + FastAPI app with `/health` + `make up / test / fmt`. *Done when:* Motaz runs it from the README alone.
- [x] **F-0.3** (M) React + Vite + Tailwind + shadcn/ui, i18n with Hebrew default and RTL, switch to Arabic / English. *Done when:* one page flips he ⇄ ar ⇄ en with correct direction.
- [x] **F-0.4** (M) CI on GitHub Actions: lint + tests for backend and frontend. *Done when:* a push shows green checks.
- [x] **F-0.5** (both) Shopify Partner account + development store; tunnel working; tell the friend we'll need his store around Week 20; write the exam dates into §2.

**Week 2**
- [x] **F-0.6** (S) Database base: schemas `raw` / `core` / `mart`; tables for accounts, stores, members; **Row-Level Security** per store. *Done when:* a test proves store A can't read store B's data.
- [x] **F-0.7** (M) Decisions skeleton: one `decisions` table (type, numbers, confidence, status), API to list / approve / reject, a basic decisions screen. Every type later plugs into this. *Done when:* a fake decision can be approved from the screen and its status saved.
- [x] **F-0.8** (M) LLM interface with a fake provider + **number check** (no number in the text that isn't in the input). *Done when:* the check fails a text with an invented number, in CI.
- [x] **F-0.9** (both) ADRs in `docs/adr/` for: stack, store isolation, "LLM never calculates", decisions model. One page each.

**Gate 0:** project runs for both, CI green, dev store + tunnel ready, isolation test green.

---

## Phase 1 — Store data (Weeks 3–7)

| Week | Salman | Motaz |
|---|---|---|
| 3 | ✅ **S-1.1** Shopify OAuth connect from the website; access key encrypted, never logged; store-platform interface (Shopify not hard-coded). ~~Request `read_all_orders` this week~~ — **moved to Week 7**: Shopify accepts the request only after the app's distribution method is chosen, and that choice is final. Until then Shopify gives only the last 60 days of orders (all dev-store orders are newer than that). *Done when:* dev store connects. | ✅ **M-1.1** Login: email + password and Google. *Done when:* sign up, log out, log in. |
| 4 | ✅ **S-1.2** Test data loader, **small**: a dev store accepts only ~5 new orders per minute, so load a few dozen products (Hebrew names, ₪ prices, seasonal products) and a few hundred orders — enough for screens and demos. **The ML trains on the public dataset directly, not through Shopify.** *Done when:* dev store has realistic products, stock and orders. | ✅ **M-1.2** Invite members (same permissions). *Done when:* an invited member sees the same store. |
| 5 | ✅ **S-1.3** History sync: 12 months of products, orders, prices (60 days until `read_all_orders` is approved); raw first, then cleaned; Decimal money; VAT as dated setting. *Done when:* totals match Shopify's own reports. | ✅ **M-1.3** Statistics screen: what sold, products, stock (Hebrew RTL). *Done when:* numbers match Shopify for the dev store. |
| 6 | ✅ **S-1.4** Webhooks (verified) + hourly catch-up. **Stock history:** Shopify keeps no past stock levels, so subscribe to `inventory_levels/update` from day one and save a daily stock snapshot per product. *Done when:* a new order appears within minutes; nothing lost if a webhook fails; stock changes are saved. | ✅ **M-1.4** Purchase costs: from the store's cost field, else manual + CSV; cost history; products without cost clearly marked. *Done when:* 50 costs entered in under 10 minutes. |
| 7 | Buffer | Buffer |

**Both, Week 7 — decide how the 5 beta stores install the app** (ADR). Custom distribution installs on **one store only** (and, from 20 Nov 2026, a custom app on a store outside your organization needs an IP allowlist). Installing on several unrelated stores needs **public distribution (it can stay unlisted) with Shopify app review**. **Right after choosing, request `read_all_orders`** in the Dev Dashboard (moved here from S-1.1; Shopify asks for the distribution method first). If public: list what the review requires and plan to submit by Week 18, because review takes weeks.

**Gate 1:** dev store connected end to end; statistics correct; costs entered; isolation tests green.

---

## Phase 2 — Profit + forecast (Weeks 8–12)

| Week | Salman | Motaz |
|---|---|---|
| 8 | ✅ **S-2.1** Daily sales per product; out-of-stock days and closed days marked (past out-of-stock periods inferred from long runs of zero sales; from now on, from the saved stock snapshots). *Done when:* the daily table matches `make sales-report` every month (units and net sales) for the dev store, and the cases out of stock / end of season / dead stock / closed store pass in tests. | ✅ **M-2.1** Profit engine (pure code): price without VAT − cost; **tests first** with hand-calculated numbers (117₪ → 99₪ − 85₪ = 14₪). *Done when:* 50 random orders match a hand calculation. |
| 9 | ✅ **S-2.2** Simple methods (28-day average, last season) + WAPE + time split. *Done when:* a results table for the simple methods. | ✅ **M-2.2** Profit on screen per product; loss and thin-margin flags; **no cost → no profit, ask for it**; each number shows its source. |
| 10 | ✅ **S-2.3** Forecast model (HistGradientBoosting, Poisson), 28 days ahead, compared with the simple methods. *Done when:* honest results table. **Both:** check the current free limits of 2–3 hosting options (app, PostgreSQL, Redis; EU region) and pick one for Week 12. | ✅ **M-2.3** Type 2 decisions in the decisions screen ("sold at a loss", "thin margin") with LLM explanation (fake provider for now). |
| 11 | ✅ **S-2.4** Forecast as a background job per store; little history → simple method + says so. | ✅ **M-2.4** Full contribution margin where shipping / fees / refunds are known, beside the simple profit. |
| 12 | **Both — first version online:** free hosting (EU if possible), deploy backend + frontend + database; dev store connected to the online version. *Done when:* the system works from a public HTTPS address. | |

**Gate 2:** type 2 solid with tests; forecast measured and running; first version online.

---

## Phase 3 — Types 1 and 3 + actions in the store (Weeks 13–19)

| Week | Salman — Type 1 | Motaz — Type 3 + actions |
|---|---|---|
| 13 | **S-3.1** Choose the LLM (check current free limits) and connect it. Season tags: LLM suggests each product's season, owner confirms or corrects on a screen. | **M-3.1** Dead-stock detection (no demand + in stock for a set period). |
| 14 | **S-3.2** Days of cover from stock + forecast; "order N units" from supplier lead time. | **M-3.2** Discount suggestion: lowest price that still makes sense from cost + minimum margin. **Tests first.** |
| 15 | **S-3.3** Guard: no large order when the season is ending or sales clearly falling; trend detection. **Anti-goal tests:** umbrellas end of winter, shirts end of summer. *Done when:* they pass in CI. | **M-3.3** Bundle suggestion: pair with a product that sells; price always above combined cost + owner's minimum margin. **Tests prove a bundle never sells at a loss.** |
| 16 | **S-3.4** Type 1 decisions in the decisions screen, with confidence and real LLM explanation (number check on). | **M-3.4** Type 3 decisions in the screen with explanation. |
| 17 | **S-3.5** Email alerts for urgent cases ("about to run out"), one email per event. | **M-3.5** Action executor: after approval → snapshot → change price / discount on Shopify → log → **undo**. **Tests first.** **Dev store only** — on real stores it is switched on only after Gate 3 (intent §5). *Done when:* change + undo on the dev store restores the exact original. |
| 18 | **S-3.6** Fixes from testing types 1–3 together on the dev store. **Both:** submit the app for Shopify review if Week 7 chose public distribution. | **M-3.6** Bundles through the executor; "ask the owner" actions (owner marks done, recorded). |
| 19 | Buffer | Buffer |

**Both, from Week 15:** beta recruiting (~2 h/week) — 5 store owners, not students; ask each if they have a year of sales history.

**Gate 3 — the big one:** **types 1, 2 and 3 are 100% solid** on the dev store, with all anti-goal tests green. Tag a release on `main`. Nothing after this may weaken them.

---

## Phase 4 — Type 4 + beta preparation (Weeks 20–23)

| Week | Salman | Motaz |
|---|---|---|
| 20 | **S-4.1** Connect the friend's store (if ready) and fix what real data breaks. | **M-4.1** Type 4: which product to promote (margin, stock, trend, season); never one about to run out or with tiny margin. |
| 21 | **S-4.2** Invoice reading (Tesseract, Hebrew); owner confirms every line before saving. | **M-4.2** Ad break-even for a budget the owner enters; clear "we can't promise this"; optional LLM ad text (numbers from code only). |
| 22 | **S-4.3** Usage events (weekly owners who approved a decision). | **M-4.3** Before / during comparison: owner marks when an ad ran; compare sales. |
| 23 | **Both:** beta setup — install path from the Week 7 decision working, short Hebrew guide, check everything on the online version. | |

**Gate 4:** online version ready for owners; friend's store connected.

---

## Phase 5 — Beta + proof (Weeks 24–29)

- [ ] **B-5.1** (both) Install for the 5 owners; weekly check with each; log every issue; **bugs before new features**.
- [ ] **S-5.2** (W25–27) Type 5: each store's own seasons (how much, exactly when) from ≥1 year of history.
- [ ] **S-5.3** (W27–28) Backtest: hide the last months of real history, predict, compare with what happened and with the simple method.
- [ ] **M-5.4** (W25–27) Owner-review numbers: % of decisions accepted / rejected, from usage events.
- [ ] **M-5.5** (W27–28) Scenario-test report: every anti-goal and known-answer case, with results.
- [ ] **B-5.6** (both, W28) Decide the proof mix with Dr. Harel (intent §9).
- [ ] **B-5.7** (both, W29) Beta report (Hebrew).

**Gate 5:** 5 owners used it; evidence tables ready; beta report submitted.

---

## Phase 6 — Extras + final (Weeks 30–34)

Only if Gates 3–5 passed. In intent §6.1 order, stop when time runs out:
- [ ] **M-6.1** Products to stop selling · real impact of a past discount
- [ ] **S-6.2** Supplier price-rise alert · ads stage 1: Meta read-only (only with a no-spend test setup)
- [ ] **B-6.3** (both) Final report (Hebrew), built from the weekly notes.
- [ ] **B-6.4** (both) Demo: real store → decisions → approve → change → undo. Rehearse twice; keep a recorded backup.

---

## 3. Every week

- **Weekly meeting:** done / blocked / next week. Each explains what he merged (10 min). 3 lines in the project journal.
- **Report notes:** half a page per finished feature (what, why, what we measured), in Hebrew — saves weeks at the end.
- **Branches:** `feature/<step-id>-<name>` → merge to `dev` when CI is green. `main` only at gates.

## 4. Risks

| Risk | Sign | What we do |
|---|---|---|
| Falling behind | Buffer week used up | Cut Phase 6, then type 5, then type 4 — never 1–3 |
| Friend's store not ready | Nothing by Week 20 | Keep the dev store; push recruiting harder |
| Owners have < 1 year history | Recruiting answers | Simple forecast fallback + honest confidence; backtest on stores that have it |
| Forecast not better than simple method | S-2.3 | Report it honestly; use the better method |
| Agent-written code nobody understands | Can't explain it in the meeting | Don't merge it until you can |
| No review before merge → bugs | Things break on `dev` | Tests for money / store / anti-goals are mandatory; fix before new work |
| Free tiers change | Limits hit | LLM and hosting behind interfaces → swap |
| Shopify approvals (`read_all_orders`, app review) | Slow | Decide distribution and request `read_all_orders` in Week 7 (the request needs the distribution method first); submit review by Week 18 |

## 5. Change log

| Date | Change | Why |
|---|---|---|
| 2026-12-09 | First plan | Planning interview with the team |
| 2026-12-09 | Week 1 moved to 13 Dec; exam-week rule; `read_all_orders` request (S-1.1); small test-data loader, ML on the dataset directly (S-1.2); stock snapshots from day one (S-1.4); app distribution decided in Week 7, review by Week 18; executor on dev store only until Gate 3; hosting check in Week 10 | Review of the plan by Motaz's Claude + checked against Shopify docs |
| 2026-12-13 | `read_all_orders` request moved from S-1.1 (Week 3) to the Week 7 distribution decision | The Dev Dashboard accepts the request only after the distribution method is chosen, which cannot be undone; the dev store's orders are all within 60 days, so nothing is lost now |
| 2026-12-13 | S-2.1 got a Done-when (it had none) | Agreed with Salman before building it |
| 2026-12-13 | The forecast is developed on **Online Retail II** (of the three datasets in intent §9.1) | One online store with two years of history, so "last season" can be measured; free download without an account (CC BY 4.0). M5 is physical supermarkets, REES46 covers only 7 months. Agreed with Salman |
