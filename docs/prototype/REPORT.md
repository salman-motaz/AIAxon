# AIAxon prototype — report

> Branch `prototype/full-plan-v1`, built from `dev` at `ecb9cbb` on 2026-12-29: a first full prototype of every step of
> `docs/plan.md` that was not ticked yet, from Week 7 to the end of Phase 6. **Not meant to be merged as it is.**
> Nothing was committed or pushed by Claude: the commands are in `docs/prototype/COMMITS.md`.
> `docs/intent.md` and `docs/plan.md` were not edited, and no step was ticked.
>
> **Verified** means run here and tested. Everything else is said to be not verified.

---

## 1. How to run the prototype

From a clean laptop with Docker Desktop running (no Python or Node needed on the laptop):

```bash
git clone https://github.com/salman-motaz/AIAxon.git && cd AIAxon
git switch prototype/full-plan-v1          # after Motaz pushes it (COMMITS.md)
make up                                    # PostgreSQL, Redis, API, worker; applies migrations 0001–0022
make web                                   # the website: http://localhost:5173 (first start ~1 min)
```
1. Open <http://localhost:5173> and **sign up as `dev@aiaxon.local`** (any password of 8+ characters). The demo store is
   given to this account.
2. Back in the terminal: `make seed-demo`. It builds **"חנות הדגמה (נתונים מזויפים)" — a demo store with FAKE data**
   (26 products, 400 days of generated orders, costs with two missing on purpose, seasons), runs the real pipeline and
   prints the link to open (`http://localhost:5173/?store=<id>`).
3. Follow `docs/prototype/WALKTHROUGH.md` screen by screen.

Other commands added by the prototype:

| Command | What it shows |
|---|---|
| `make seed-demo ARGS="--as-of 2027-03-25"` | The same demo, as if today were 25 March 2027: **no umbrella order at the end of winter** |
| `make mailbox` | The FAKE email outbox (urgent "about to run out" alerts); nothing is sent |
| `make scenarios` | Every anti-goal and known-answer case → `docs/prototype/evidence/scenarios.md` |
| `make backtest-decisions` | Reorder rule backtest on the public dataset → `ml/results/backtest_decisions.md` (needs `make dataset` once; ~4 min) |
| `make seasons-dataset` | Store-season learning on the public dataset → `ml/results/store_seasons.md` |
| `make usage-report` | Approvals / rejections per store (counts only) |
| `make prod-up` / `make prod-down` | Production-like images locally (see `docs/prototype/HOSTING.md`) |

Optional (all off by default, in `.env`, see `.env.example`): `LLM_PROVIDER=openai_compatible` + `LLM_BASE_URL` +
`LLM_MODEL` + `LLM_API_KEY` for a real free-tier LLM; `ADS_PROVIDER=fake_meta` for fake ad stats on the demo store;
`EXECUTOR_STORES` + `SHOPIFY_WRITE_SCOPES=write_products` to let the executor change the Shopify **dev** store.

**Verified here (2026-12-29):** `make up` migrated the local dev database to 0022; `make seed-demo` created the demo
store with 8 pending decisions of every type (reorder, reorder capped, loss, stop selling, cost rise, discount, bundle,
promote) and 2 fake emails; `--as-of 2027-03-25` gave no umbrella order; `make mailbox` listed the 2 emails.
**Not verified:** the screens were not opened in a real browser by Claude (only component tests); the Shopify dev-store
path (no dev-store keys in `.env`).

---

## 2. Steps

Status: `built` · `built with fake service` · `partial` · `skipped`. "Done when" is the plan's own condition.

| Step | Owner | Status | What was built | Tests added (backend `tests/…`, web `*.test.tsx`) | Done-when met? |
|---|---|---|---|---|---|
| Week 7 distribution | both | partial | Draft `docs/adr/0005-app-distribution.md` (4 options, trade-offs), "Draft — the team decides" | — | can't check here: the team decides; `read_all_orders` not requested |
| Week 12 online | both | partial | `Dockerfile.prod` ×2, nginx, `docker-compose.prod.yml`, `make prod-up`, `HOSTING.md` | — (images built, prod smoke run) | no: nothing deployed (not allowed), no public HTTPS address |
| S-3.1 | S | built with fake service | Settings, season tags (suggest → owner confirms), calendar, OpenAI-compatible adapter (off without key) | season_calendar, season_suggest, settings_api, seasons_api, llm_openai_compatible; Seasons/Settings screens | can't check here: no LLM chosen (no free limits checked, no key); flow works with the FAKE draft LLM |
| M-3.1 | M | built | Dead-stock detection (no sale for N days + in stock; out of season ≠ dead) | dead_stock_detect, dead_stock_decisions(_job) | yes (tests) |
| S-3.2 | S | built | Days of cover, "order N" from lead time + cover target | reorder_cover, reorder_decisions(_job) | yes (tests) |
| M-3.2 | M | built | Discount down to the lowest sensible price (cost + min margin, VAT) | discount (tests first, hand numbers) | yes (tests) |
| S-3.3 | S | built | Season / falling-trend guard, trend detection, anti-goal tests | reorder_guard, reorder_trend, anti_goals_reorder | yes locally (`make test`); GitHub CI not run (nothing pushed) |
| M-3.3 | M | built | Bundle with a selling product, always above cost + min margin | bundle (1000-case seeded property test) | yes (tests) |
| S-3.4 | S | built with fake service | Type 1 decisions with confidence and explanation through the number check | reorder_decisions(_job), DecisionsList | partly: explanation by the FAKE draft LLM, not a real one |
| M-3.4 | M | built with fake service | Type 3 decisions in the screen with explanation | dead_stock_decisions(_job), DecisionsList | yes, with the FAKE draft LLM |
| S-3.5 | S | built with fake service | Urgent alerts, one per event, FAKE outbox | alerts | yes for "one email per event" (tests); no real email sent |
| M-3.5 | M | built with fake service | Executor: approve → snapshot → change → log → undo; demo platform; Shopify writer (mocked) | actions_plan, actions_executor, actions_api, actions_safety, shopify_writer; ActionsScreen | can't check here: no dev-store keys. Exact restore verified on the demo platform and on mocked Shopify |
| S-3.6 | S | partial | Types 1–3 together on a generated demo store + fixes | types_1_to_3_together | partial: on the demo store, not the dev store |
| M-3.6 | M | built | Bundles through the executor; "ask the owner" actions | actions_*; DecisionCard | yes on the demo platform |
| Week 18 app review | both | skipped | — (not allowed: no submission) | — | no |
| Week 15 recruiting | both | skipped | — (the team's) | — | no |
| S-4.1 | S | partial | Guide `guides/connect-a-store.md` + robustness pass (refund cap, foreign currency kept out of totals) | sync_real_shapes | no: no friend's store connected (not allowed here) |
| M-4.1 | M | built | Which product to promote and why | promote_rules, promote_decisions_job | yes (tests) |
| M-4.2 | M | built with fake service | Break-even for a budget, "we can't promise", ad text with number + promise checks | promote_rules, promote_api; PromoteScreen | yes; ad text by the FAKE draft LLM |
| S-4.2 | S | built | Tesseract (Hebrew) in Docker + FAKE text reader; owner confirms every line | invoice_parse, invoices_api; InvoicesScreen | partly: works on rendered test lines; not measured on real Hebrew invoices |
| S-4.3 | S | built | Usage events (weekly owners who approved) | usage_summary, usage_api | yes (tests) |
| M-4.3 | M | built | Ad periods + sales before / during | promote_api, promote_rules | yes (tests) |
| Week 23 beta setup | both | partial | `guides/beta-guide-he.md` | — | no: install path depends on ADR-0005; online version not deployed |
| B-5.1 | both | partial | `guides/beta-weekly-check.md` template only | — | no: no owners (not allowed here) |
| S-5.2 | S | built | Store's own seasons (type 5), used by the guard only to shorten a season | season_learn, seasons_learn_job, learn_seasons_dataset | partly: on generated demo data and the public dataset; no real store with ≥ 1 year |
| S-5.3 | S | built | Backtest of the reorder rule on Online Retail II | backtest_decisions | partly: public data, no real store history; results honest (§4) |
| M-5.4 | M | built | Accepted / rejected % per type from decisions + events; Evidence screen | usage_summary, usage_api; EvidenceScreen | partly: only demo clicks exist |
| M-5.5 | M | built | Scenario report, every anti-goal + known-answer case | scenario_report | yes: all pass / linked |
| B-5.6 | both | skipped | — (the team decides with Dr. Harel) | — | no |
| B-5.7 | both | skipped | — (the team writes the beta report) | — | no |
| M-6.1 | M | built | Stop selling (contribution < 0, all parts known) · discount impact estimate | stop_selling, discount_impact | yes (tests) |
| S-6.2 | S | built with fake service | Supplier price-rise decision · Meta Ads read-only FAKE (demo stores only) | cost_rise, ads | partly: no real Meta (not allowed) |
| B-6.3 | both | skipped | — (the team writes the final report) | — | no |
| B-6.4 | both | partial | `DEMO.md` (demo-store flow, rehearsal checklist) | — | no: not rehearsed, no recording, no real store |

Counts: **built 15 · built with fake service 7 · partial 7 · skipped 5** (34 rows).

---

## 3. Fakes and stubs

| Outside service | Fake | Where | To make it real |
|---|---|---|---|
| LLM (explanations, season suggestions, ad text) | `DraftLLM` — fixed Hebrew sentences that copy the code's values; keyword season classifier that answers "unknown" when unsure | `backend/app/llm/fake.py`; chosen in `app/llm/provider.py` | Pick a free-tier model (check limits), set `LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`. The adapter (`app/llm/openai_compatible.py`) is tested only with MockTransport; the default model name is not verified |
| Email | `OutboxEmail` — rows in `core.email_outbox` + a masked log line | `backend/app/email/outbox.py`; `make mailbox` | An adapter for a free email API behind `EmailSender` (`app/email/base.py`), `EMAIL_PROVIDER=<name>`; retry on failure (none today) |
| Store writes (executor) on the demo | `DemoPlatform` — changes only our own `core.variants` copy | `backend/app/platforms/demo.py` | Already real for Shopify (`app/platforms/shopify_write.py`), mocked in tests only: needs `SHOPIFY_WRITE_SCOPES=write_products`, reconnecting the dev store, `EXECUTOR_STORES=aiaxon-dev.myshopify.com`, and a check of the GraphQL shapes on the dev store |
| Store data for the demo | Generated orders (fixed seed), platform `demo` | `backend/scripts/seed_demo_store.py` | Connect the dev store (S-1.x already built) |
| Invoice OCR | `FakeInvoiceReader` (reads `.txt`) — used only if Tesseract is missing; Tesseract itself is real and installed | `backend/app/invoices/fake.py`, `tesseract.py` | Measure on real Hebrew invoices |
| Meta Ads | `FakeMetaAds` — deterministic numbers, `is_fake: true`, demo stores only | `backend/app/ads/fake_meta.py` | A read-only Meta Marketing API adapter behind `AdsPlatform` with a no-spend test setup (intent §15 open item) |
| Hosting | Deployment files only | `Dockerfile.prod` ×2, `docker-compose.prod.yml`, `docs/prototype/HOSTING.md` | Choose a host (check free limits), DB owner role with BYPASSRLS + CREATEROLE |
| Demo clicks on Evidence | 3 approve / reject events made by the seed script, labelled as such | `seed_demo_store.py` | Real owners' clicks (beta) |

---

## 4. Weak points and risks

**Anti-goal risks (intent §10), most serious first**
1. **The order quantity itself is weak on real-shaped data.** In the backtest on Online Retail II (public data, a UK
   wholesale gift shop, simulated stock; `ml/results/backtest_decisions.md`), every policy runs out of stock on about
   40% of decisions and overstocks on about 30%. The 28-day average is a blunt forecast, and the demand model did not beat
   it (§6). The guard stops the "stupid" big orders at a season's end; it does not make ordinary orders accurate.
   Measured (all 12,226 decisions): naive order 37.2% ran out / 36.5% overstock; the app's plan without seasons 40.2% /
   34.9%; with a calendar season 48.7% / 28.2%; with the learned season shortening it 48.8% / 28.1%. **The guards trade
   stock-outs for fewer leftovers; they do not make orders more accurate (MAE 74–77 units for every policy).** Where the
   learned season shortens the calendar's (649 rows) the effect is small. This is a simulation on public wholesale data,
   with a calendar season matched to each product — not evidence about Israeli stores.
2. **Season knowledge depends on the owner.** Only seasons the owner confirmed are trusted. Until then, reorder
   suggestions are smaller and marked unsure, which is safe but may under-order. A wrong *confirmed* tag (e.g. "summer"
   on an all-year product) blocks orders. The calendar's Ramadan and holiday dates are approximate (±1 day) and end in
   2030; after that those seasons cannot cap.
3. **LLM checks are thin for a real model.** The number check catches digits only. It misses numbers written as words
   and a right number in the wrong place ("order 14" where 14 is the profit). The promise-word check is a word list.
   Everything was tested with the FAKE draft writer; a real model's behaviour was never seen.
4. **The executor has never touched a real Shopify store.** The GraphQL shapes are from the API documentation and
   checked only against our own mock. Two orphan cases remain: a `productCreate` that times out after Shopify made the
   product leaves a hidden DRAFT product; a bundle is not published to sales channels. An action can end in
   `needs_check`, which the owner must settle with "check the store" (reconcile).
5. **Evidence is mostly synthetic.** Scenario rows run on pure functions; API-level rows are links to pytest tests (run
   in `make test`, not by the report); the demo store and the backtest use generated or public data. The backtest also
   inherits a small look-ahead from the shared loader (cancellations up to 30 days after an origin are removed from the
   history before it; effect not measured).

**Fragile code and guesses**
- Many defaults are Claude's calls (§6): reorder point = lead time + 7 days, cover 14 days, min margin 15%, dead after 60
  days, max discount 30%, minimum useful discount 5%, bundle discount 15%, promote margin ≥ 20% and cover ≥ 30 days,
  trend ±30%, season index ≥ 1.5 for ≥ 2 months, cost rise ≥ 5%.
- Prices are taken as VAT-included everywhere (store `taxes_included` is not stored per store); invoices are taken as
  without VAT. A store or supplier that differs gets wrong numbers.
- `cost_rise` reads a corrected typo (4 → 40) as a 900% rise.
- The discount impact counts everything that changed sales in the window, not only the discount, and the window has no
  end while the discount stays.
- The first sync chains jobs (forecast → decisions); if the forecast job fails, the first decisions wait for the night.
- An alert whose send fails after it was claimed is not retried.
- The demo store's decisions refresh only when `make seed-demo` runs again (the nightly jobs need store credentials).
- The statistics and profit screens use the real date, also with `--as-of`.

**Thin test coverage**
- No browser test: screens are tested with component tests only; nothing was looked at in a real browser by Claude.
- No test runs the real ARQ worker chain end to end (jobs are called in-process).
- Shopify write paths: mock only. OCR: rendered lines only. LLM adapter: mock only.

---

## 5. Missing pieces (asked for by the plan or the intent, not done here)

- A **real store** connected (dev store or friend's store), the **5 beta owners**, the **Shopify app review**, and the
  online version on real hosting (intent §4.2, §4.6; plan Weeks 12, 18, 20, 23, B-5.1).
- The **LLM choice** (intent §15) and any run with a real model; the **email service** choice.
- The distribution decision and `read_all_orders` (ADR-0005 is a draft). For public distribution: the mandatory GDPR
  webhooks (`customers/data_request`, `customers/redact`, `shop/redact`) and a privacy policy page are **not built**.
- The store's **language setting**: explanations and emails are Hebrew only (intent §3: follow the store's language).
- **Store photos** for ad text (intent §6 type 4): no image sync.
- Ads stage 1 for real (Meta read-only with a no-spend setup); the "before / during" comparison has only fake ad spend.
- Intent §6.1 ideas 4–11 (cash tied in stock, upcoming season prep, weekly summary, free-shipping threshold, what-if,
  returns, tired ads, churn) — not in the plan's Phase 6, not built.
- B-5.6 (proof mix with Dr. Harel), B-5.7 (beta report), B-6.3 (final report): the team's.
- The demo-store screens are not labelled as fake on every screen in every language beyond what §6 lists; the demo
  rehearsal and backup recording (B-6.4) were not done.

---

## 6. Conflicts and doubts

1. **Which method the reorder decisions use.** `ml/results/model.md` shows the demand model is not better overall than
   the 28-day average (4-week WAPE 59.7% vs 59.0%), so `USE_MODEL = False` (S-2.4) and **every reorder decision uses the
   28-day average** of usable days (stock-out and closed days left out), with the season / trend guard on top. The
   model is better for young products (< 91 days: 51.2% vs 59.3%), but switching per product was not validated on a
   separate period, so it stays off. **Claude's call:** keep the plan's risk rule "use the better method" literally.
2. **Unconfirmed seasons.** Intent §6 type 1 says the LLM suggests and the owner confirms, but not what happens before
   the owner confirms. The phase review found that trusting a suggestion let a wrong "all year" guess order 116 rain boots
   in late March. **Claude's call:** only confirmed seasons count; before that, smaller orders (lead time + 7 days, 78 in
   that case), low confidence, a note, and a banner asking the owner to confirm. A suggested seasonal tag still applies
   the guard, because it can only make an order smaller.
3. **Type 5 vs the general calendar.** The intent says the store's own data says *how much* and *exactly when*. On the
   public data, one noisy year produced many fake one-month "seasons", and the guard then blocked orders for months.
   **Claude's call:** the learned season is shown, and in the guard it may only **shorten** a confirmed seasonal window
   (end it earlier), never extend it or block months on its own; runs shorter than 2 months are labelled "probably noise".
4. **Bundle price rounding.** The plan's example rounds 148 × 0.85 = 125.8 down to 125, which is 15.5% off and goes past
   the allowed bundle discount. **Claude's call:** round the offer up (126) and the floor up, so an offer is never below
   cost + minimum margin and never more off than allowed. Same for discounts (117 at cost 40, max 30% → 82, not 81).
5. **Dead stock vs seasons.** A summer shirt in December is not "dead": it is out of season. **Claude's call:** a product
   out of its confirmed season is not dead stock (intent §6: never against a season).
6. **The executor on the demo store.** Intent §5 limits store changes to the dev store until Gate 3. The demo platform
   changes only our own database copy. **Claude's call:** the demo platform is always allowed; Shopify only by the
   `EXECUTOR_STORES` list plus a separate write-scope setting, both empty by default.
7. **Invoice OCR text.** Storing a text excerpt could keep names, phone numbers or tax ids (intent §14 rule 8).
   **Claude's call:** no OCR text is stored at all; only the lines the owner confirms.
8. **Plan wording.** S-3.4 asks for a "real LLM explanation" in Week 16, but intent §15 leaves the LLM choice open and
   this task forbade sign-ups. The plan's Week 12 "first version online" comes before Phase 3 in the plan but depends on
   a hosting choice nobody has made. Week 15 recruiting and Week 18 review are listed as steps but are not code.
9. **`docs/plan.md` says "Week 1 = 13 Dec 2026"** and today is 29 Dec 2026 (Week 3). The plan's dates assume Phase 3 in
   March; this prototype is far ahead of the plan's calendar. Nothing here changes the plan.
10. **Migrations edited in place.** Migrations 0014, 0016 and 0019 were edited after review while they existed only on
    this branch. Any database that ran an older version of them (only Claude's test runs) must be rebuilt.

---

## 7. Test and CI results
Run by Claude at the end, on 2026-12-29, after every fix (output summaries):

| Check | Result |
|---|---|
| `make lint` | `All checks passed!` · `257 files already formatted` |
| `make test` | `1403 passed, 1 warning in 54.32s` (the warning: Pillow's decompression-bomb warning in an OCR limit test) |
| `make web-lint` | `eslint .` and `tsc -b`: no errors |
| `make web-test` | `Test Files 13 passed (13)` · `Tests 190 passed (190)` |
| `make web-build` | `✓ built in 750ms` (a chunk-size warning, as before) |
| `make scenarios` | `17 pass, 0 fail, 5 linked` |

Baseline on `dev` before the prototype: 623 backend and 121 frontend tests. Per phase: after Phase 3, 1047 / 151; after
Phase 4, 1279 / 176 (that run's first `web-build` failed inside `npm ci` with a network error, ECONNRESET; the retry
built). Also run: `make backtest-decisions` and `make seasons-dataset` (outputs in `ml/results/`), and on the local dev
database `make up` → migration 0022, `make seed-demo`, `make seed-demo ARGS="--as-of 2027-03-25"`, `make mailbox`.

GitHub Actions CI was **not run**: nothing was pushed. It runs the same five `make` commands.

---

## 8. Skills and subagents used

Installed and used:
- `superpowers:writing-plans` — the shared architecture and one plan per phase in `docs/prototype/plans/`.
- `superpowers:subagent-driven-development` — every step built by an implementer subagent with a written contract,
  then reviewed by a separate reviewer subagent; findings fixed in fix rounds by the same implementer.
  Two rule changes, by the user's rules: subagents never committed (reviews used tree snapshots and file lists, not
  commit ranges), and **no git worktrees / no truly parallel builds** that touch the database: all agents share one
  `aiaxon_test` database and one Docker project, so only pure-code tasks ran in parallel (S-3.2 ‖ M-3.x, S-5.3 ‖ M-6.1).
- `superpowers:test-driven-development` — required in every implementer contract for money, store changes and
  anti-goals (hand numbers in the plans). Some implementers reported writing code a little before the tests in one step.
- `superpowers:requesting-code-review` — per-task reviews for money / store-changing steps (3.2–3.3, 3.4, 3.6, 4.1), a
  review at the end of Phases 3 and 4, and a final whole-branch review; every Critical / Important finding was fixed or
  is listed in §4.
- `superpowers:verification-before-completion` — the five checks run by Claude at the end of each phase (output in §7).
- `frontend-design:frontend-design` — installed by Motaz during the task; implementers were told to load it for new
  screens. Whether each one did is in their reports (the M-6.1 implementer did not, for a small box on an existing screen).
- Built-in subagents: `general-purpose` (implementers and reviewers, on Sonnet or Opus).

Not used: `superpowers:using-git-worktrees` and `superpowers:dispatching-parallel-agents` (see above),
`superpowers:systematic-debugging` (no failing test needed a debugging session at the controller level; implementers
fixed their own failures), `superpowers:brainstorming` (skipped as asked). **Missing** at the start: a UI/UX /
frontend-design skill — installed by Motaz before the build started.

---

## Appendix — progress notes, phase by phase

### Before starting
- Baseline on `dev`: all five checks green (623 backend tests, 121 frontend tests).
- Shared design for every phase: `docs/prototype/plans/00-architecture.md` (migration order, tables, decision
  reasons, settings defaults). Phase plans: `docs/prototype/plans/phase-*.md`.

### Phase 1–2 leftovers (Week 7 distribution decision, Week 12 first version online)
About to build: a **draft** ADR for how the beta stores install the app (options and trade-offs, "Draft — the team
decides"), and deployment files + a short guide for free hosting, with no real deploy.

### Phase 3 — types 1 and 3 + actions
About to build: store settings, season tags with an LLM suggestion the owner confirms, an OpenAI-compatible LLM adapter
(off without a key), the reorder engine with the season/trend guard and the anti-goal tests, dead-stock detection,
discount and bundle suggestions, type 1 and type 3 decisions, email alerts to a local outbox, the action executor with
snapshot, log and undo (demo platform + Shopify writer tested with fakes), "ask the owner" actions, and a demo store.

Phase 3 checks (run by Claude at the end of the phase): `make lint` all passed · `make test` 1047 passed ·
`make web-lint` clean · `make web-test` 151 passed · `make web-build` built.

### Phase 4 — type 4 + beta preparation
About to build: which product to promote (margin, stock, trend, season), ad break-even for a budget the owner enters with
"we can't promise this", optional ad text through the number check, before/during comparison of an ad the owner marks;
invoice reading (Tesseract with Hebrew if it installs, else a fake reader) with the owner confirming every line; usage
events and the owner-review numbers; guides for connecting the friend's store and for the beta.

Phase 4 checks (run by Claude at the end of the phase): `make lint` all passed · `make test` 1279 passed (1 Pillow
warning) · `make web-lint` clean · `make web-test` 176 passed · `make web-build` built (the first try failed inside
`npm ci` with a network error, ECONNRESET; the second try built).

### Phase 5 + 6 — proof + extras
About to build: type 5 (each store's own seasons from ≥ 1 year of history) and its use in the reorder guard; a backtest
of the reorder decisions and a scenario-test report, both on the public dataset and the generated demo data (no real
store data is reachable here); products to stop selling; the real impact of a past discount; the supplier price-rise
alert; Meta Ads read-only with fake data only; the demo script and the walkthrough. B-5.6, B-5.7 and B-6.3 are skipped
(the team's).

### Step entries (written as each step finished)
- **Week 7 (both) — distribution:** draft `docs/adr/0005-app-distribution.md` (4 options, trade-offs), marked
  "Draft — the team decides". Nothing decided, `read_all_orders` not requested.
- **Week 12 (both) — online:** `backend/Dockerfile.prod`, `frontend/Dockerfile.prod` + `nginx.conf`,
  `docker-compose.prod.yml`, `make prod-up / prod-down`, `docs/prototype/HOSTING.md`. Verified: both images build; a
  throwaway prod-compose run answered `/api/health` 200 and the SPA fallback. Not deployed. Found: on a host the DB owner
  role needs superuser or BYPASSRLS (SECURITY DEFINER functions of migration 0004 under FORCE RLS) and CREATEROLE.
- **S-3.1:** migration 0013 (`core.store_settings`, `core.product_seasons`, `core.product_lead_times`, RLS + isolation
  tests); settings API + Settings screen; season calendar (Israel, dated Ramadan / holiday tables 2026–2030, approximate);
  LLM season suggestion with strict one-code parsing; owner confirms / corrects on the Seasons screen; OpenAI-compatible
  adapter (`LLM_PROVIDER=openai_compatible` + `LLM_API_KEY`), off without a key (falls back to the FAKE DraftLLM);
  tested only with MockTransport.
- **S-3.2 + S-3.3:** pure reorder engine (`app/reorder/`): days of cover, order quantity from lead time + cover target,
  trend detection, season-end and falling-trend guard. Anti-goal tests (hand numbers): umbrellas at the end of winter →
  no order (121 without the guard); 12 days of winter left → 20 (74 without); summer shirts at the end of summer → 39
  (200 without). The guard inputs are required fields, so a caller cannot switch the guard off by forgetting one (review
  finding I-1).
- **M-3.1 + M-3.2 + M-3.3:** pure dead stock, discount and bundle (`app/deadstock/`). Floor = cost / (1 − min margin) ×
  (1 + VAT), rounded up to a shekel; 117₪ at cost 60 → 84₪; cost 85 → no discount. Bundle (intent example: case 20 +
  charger 40) → 126₪ (rounded up, see §6); a seeded 1000-case test proves a bundle never sells below cost + minimum margin.
- **S-3.4 + M-3.4:** migration 0014 (decision `variant_id`, `related_product_id`, `season_unknown`, reasons per type,
  one pending decision per subject); reorder and dead-stock decision jobs (nightly + after the first forecast); DraftLLM
  sentences; cards show variant and bundle partner. Anti-goals re-tested end to end through the job on the database.
- **S-3.5:** migration 0015 (`core.alert_events`, `core.email_outbox`); urgent = cover shorter than the supplier lead
  time; one email per event (unique key); FAKE outbox only (`make mailbox`); alert list on Settings.
- **M-3.5 + M-3.6:** migration 0016 (`core.actions`, `core.action_log`, platform `demo`); executor: approve → fresh
  snapshot from the platform → write → read back → log; undo refuses with `changed_since` if the store changed after us;
  partial failure restores what was already changed. Discount at 117.00 → 84.00 (compare-at 117.00); undo → 117.00 /
  empty compare-at exactly. Bundles: create product / delete on undo. Reorder, profit and promote approvals create
  "ask the owner" actions the owner marks done. Gate: demo platform always; Shopify only if listed in `EXECUTOR_STORES`
  (empty by default) and only with `SHOPIFY_WRITE_SCOPES=write_products` (off by default). Shopify writes tested with
  MockTransport only, never against a real store. Incident: an implementer ran `alembic downgrade` once on the local dev
  database by mistake; it failed (dev was at 0012) and changed nothing.
- **S-3.6:** `make seed-demo` (`backend/scripts/seed_demo_store.py`): a demo store (platform `demo`, fake data) for
  the dev account with 400 days of generated orders, then the real pipeline in-process (daily sales → forecast → season
  suggestions → profit / reorder / dead-stock decisions → alerts). `--as-of 2027-03-25` shows the end-of-winter case.
  `tests/test_types_1_to_3_together.py` runs it all on the test database (approve discount → change → undo → exact
  original; no umbrella order at the end of winter). Fixes found: a demo store (no sync run) had empty daily sales; our own
  bundles could be picked as partners; a summer shirt in December was called dead stock (now: out of season ≠ dead).
- **Phase 3 review fixes:** the phase review found that a season the owner never confirmed counted as known, so a
  product the LLM wrongly called "all year" (rain boots in late March) got a full order of 116. Now only confirmed seasons
  count: unconfirmed products get low confidence, a "season not confirmed" note, and a smaller order (lead time + 7 days:
  78 in that example); the Decisions screen shows how many products still need a season; the fake LLM answers "unknown"
  instead of "all year"; season suggestions run once and retry a product at most weekly (migration 0018).
- **M-4.1 + M-4.2 + M-4.3:** type 4 (`app/promote/`, migration 0017 `core.ad_periods`): candidates need cost, margin ≥
  max(min margin, 20%), ≥ 30 days of cover, no falling trend, a confirmed season in season; break-even 100₪ / 40₪ → 2.5 →
  3 sales, profit from the 4th, always with "we can't promise these sales"; ad text through the number check and a
  promise-word check; before / during comparison on usable days. Approving a promote decision only records an "ask the
  owner" action: the system never runs an ad.
- **S-4.2:** migration 0019 (`core.invoices`, `core.invoice_lines`, cost source `invoice`); Tesseract with Hebrew
  installs in both Docker images (`tesseract-ocr-heb`, `poppler-utils`); a FAKE text reader as fallback; the parser
  checks qty × unit price = line total ("מטען USB-C 10 40.00 400.00" ✓; "כיסוי 5 20.00 90.00" → needs check); the owner
  confirms or skips every line, and only a confirmed line saves a cost (tested). OCR language order `eng+heb` (measured on
  rendered test lines: English 108/108 vs 30/108 with `heb+eng`; Hebrew 53/54 vs 52/54). **Not measured on real Hebrew
  invoices.** Invoice prices are assumed to be without VAT.
- **S-4.3 + M-5.4:** migration 0020 (`core.usage_events`: ids and kinds only, no free text); events written in the same
  transaction as approve / reject / undo / owner-done; Decisions-screen opens at most once an hour per account; weekly
  owners who approved ≥ 1 decision, and accepted / rejected / pending per type (accepted % of decided, none decided →
  empty, not 0); `make usage-report`; Evidence screen. These are counts of clicks, not proof that a decision was right.
- **Phase 4 review fixes:** OCR limited to 2 at a time (503 when busy), one 60 s deadline, a pixel cap; parsing and
  matching moved off the event loop and outside the database transaction; **no OCR text is stored at all** (it could
  hold names or phone numbers).
- **S-4.1 + Week 23 (guides):** `docs/prototype/guides/connect-a-store.md` and `docs/prototype/guides/beta-guide-he.md`.
  No real store connected, no install path chosen (it depends on ADR-0005).
- **S-4.1 (code part):** robustness pass on the fake Shopify fixtures: refunded units are now capped at the line's
  quantity; an order in a currency other than the store's is saved but left out of every sales, profit and forecast
  figure (logged without amounts). Untracked products, deleted products, shipping-only refunds, a store closed on
  Saturdays and long RTL / emoji titles already behaved (regression tests added). Not checked on real store data.
- **S-5.2 (type 5):** migration 0021 (`mart.store_seasons`); pure `app/seasons/learn.py`: monthly units on usable days,
  ≥ 12 months, a run of months with index ≥ 1.5 (wrapping the year end), uplift = mean index (hand test: Nov–Feb at 30,
  other months 10 → Nov–Feb ×1.80). The store's own season replaces the general calendar in the reorder guard only when
  the owner confirmed a seasonal code (not "all year") and the run is ≥ 2 months: on Online Retail II, 167 of the 200
  top products "learn" a season but 96 of those are a single month (lumpy wholesale orders), and only 71 pass the rule
  (`ml/results/store_seasons.md`, public data, not a store). The Seasons screen shows "sales rise ×1.80 in Nov–Feb".
- **M-6.1:** "stop selling" (type profit): contribution margin negative over 90 days with ≥ 5 units sold and every part
  of the contribution known (anything missing → no decision); it replaces the product's loss / thin-margin card so the
  owner sees one card. Real impact of a past discount (`app/actions/impact.py`): actual units during − the 28-day usable
  average before × usable days during, shown on the Actions screen as "estimate, not a promise" (plan test: 2/day × 14 =
  28, actual 40 → +12); fewer than 14 usable days or stock-out → unknown, never a number. The estimate counts everything
  that changed sales in those days, not only the discount.
- **S-5.3 + M-5.5:** `make backtest-decisions` and `make scenarios` (results in §4 and §7).
- **S-6.2:** "supplier price rise" (type profit, ≥ 5% within 30 days: 40 → 44 = 10% → decision; 40 → 41 → none; no
  earlier cost → none); Meta Ads read-only protocol (no write method, tested) with FAKE data, demo stores only, badged
  "fake data" on the Promote screen; migration 0022.
- **B-6.4 + B-5.1:** `docs/prototype/DEMO.md`, `docs/prototype/WALKTHROUGH.md`, `docs/prototype/guides/beta-weekly-check.md`.
- **Final review fixes:** the learned season may only shorten a confirmed calendar season (it extended it before: 121
  umbrellas on 03-25 with a learned Jan–May season); the promise-word check now runs on every LLM text (inside
  `explain()`) and on the alert template (not on the owner's product title, so an urgent alert is never lost because a
  title says "Guaranteed"); a "Demo store — fake data" banner on every screen; a "written by the draft writer (no AI
  model)" note on cards while the FAKE LLM is used; fake ad rows only for demo stores; the backtest header states its
  small look-ahead.
