# intent.md — AIAxon (formerly Growth Copilot)

> **Claude: read this file before any work in this project.** It records what we are building,
> why, what is already decided, and how you work with us. When it conflicts with something else,
> the order is: the user's latest message > this file > `docs/adr/` > the Technical Foundation doc.
>
> **When we ask something that is already answered here, say so and point to the section**
> ("we decided this on <date>, see §N") instead of re-deciding it. If we want to change it, update
> this file in the same piece of work and add a line to the change log at the bottom.

Last updated: 2026-12-01

---

## 1. Who we are and what this project must achieve

Two 4th-year Software Engineering students at Azrieli College of Engineering, Jerusalem: **Moataz Sharbati** and **Salman Nairoukh**. Supervisor: **Dr. Nissim Harel** (approves the idea). Repo (official): `github.com/salman-motaz/AIAxon`. The local folder `~/growth-copilot` now pushes to `salman-motaz/AIAxon` (repointed 2026-12-01; the folder itself is not renamed yet). ML work lives in `ml/` inside the repo (not in iCloud-synced folders). Project journal: "יומן פרויקט – AIAxon" (Google Docs). Project type: own initiative (type 4), new project. The project has
two goals, and both must hold:

1. **Graduation project** with real engineering depth. The academic highlight is a **balance of
   three**: safe AI (an LLM that cannot invent numbers, an agent that acts only with approval and
   undo), applied ML (forecasting and anomaly detection with measured accuracy), and system
   architecture (multi-tenancy, security, data pipelines). We must be able to explain and defend
   every part.
2. **Startup MVP**: at least **5 real e-commerce merchants** (not students) use it in a beta, and
   their feedback drives changes. This is an academic requirement as well as a business one.

### Strategy: two phases

- **Until graduation — graduation project, engineering first.** Build a foundation solid enough to
  become the company's product **without a rewrite** and without large unexpected problems.
  No customer discovery, marketing or landing pages unless we ask.
- **The one exception:** the 5 beta merchants. Recruiting them is a time-boxed task starting about
  **8 weeks before the beta**.
- **After graduation — startup mode:** the "project of our lives". Discovery, growth, pricing,
  paid infrastructure, more platforms.
- **When the academic requirement and the right product decision conflict, the academic
  requirement wins until graduation** — built in the way that does the least damage to the
  architecture. Say explicitly when you think a requirement harms the product.

What this means for how Claude works:
- Optimise for long-term correctness and maintainability over speed of demo.
- Still build in **thin end-to-end slices** (store connected → correct number on screen → deepen):
  integration problems found late are the most expensive surprises.
- Make data realistic early so the first real store does not break us: a dev-store seed generator
  covering partial refunds, discounts, multiple currencies, many variants, multi-location inventory,
  deleted products, cancelled and edited orders; adapter tests built from recorded real API responses.
- Design for what a public app listing will require later (GDPR webhooks, minimal scopes, privacy
  policy hooks), so going public after graduation is a release, not a rebuild.

## 2. The product

**Name:** AIAxon (final, 2026-12-01; previously "Growth Copilot" and "Smart Business Advisor"). Keep the name in one config value and the UI copy; the code may still use `growth-copilot` paths until renamed.

**One sentence:** an AI-powered prescriptive analytics and growth copilot for e-commerce merchants
that tells them how much they really earn, where they are losing money on ads right now, and fixes it
with one click, with their approval and an undo.

**Problem:** merchants' data is scattered across the store platform, ad platforms, payments and
inventory ("data silos"), causing silent profit leakage. Existing tools are descriptive dashboards
that show the past and leave analysis and decisions to the merchant.

**Our difference:** from *seeing data* → *precise recommendations* → *executing them safely*.

**Target merchant:** mid-size stores, **300–5,000 orders per month**, spending seriously on ads,
with enough data for forecasting. Global, English-speaking.

**Users:** the store owner, plus people the owner invites. **In the MVP every invited user has the
same permissions as the owner** (no roles yet). Keep the data model ready for roles later
(memberships already have a `role` column).

**Principles that never bend:**
- Every number a merchant sees is computed by deterministic, tested code. **The LLM never
  calculates** (ADR 0009).
- **The LLM never executes.** It proposes; a merchant approves; a separate executor acts with a
  snapshot, an audit log and an undo (ADR 0010).
- **One merchant can never see another's data** (Row-Level Security, ADR 0003).
- Honest numbers: show where each number comes from; never claim precision we do not have.

## 3. Scope (locked)

**The target is the full product** (decided by the team; see the proposal report). It is built in thin end-to-end slices. The table below is the order of the first slices, not a ceiling — Shopify + Meta Ads first.

| Feature | Done when |
|---|---|
| Account: sign-up/login with email + password and Google; owner invites team members | An invited member logs in and sees the same store |
| Shopify connection: OAuth, **12-month** historical sync, webhooks | A 10,000-order store syncs with no manual step; a new order appears within 2 minutes |
| Meta Ads connection: performance per campaign, ad set, ad, **pulled hourly** | Yesterday's spend matches Ads Manager |
| COGS and shipping cost entry at onboarding (with CSV import) | A merchant enters costs for 50 products in under 10 minutes |
| True net profit per order, product and day | Matches a hand calculation of 50 random orders exactly |
| Contribution margin per campaign (blended and platform-attributed) | Every number shows its source and formula |
| Days of inventory cover + "active ad on a product about to sell out" alert | Alert fires at least 7 days before stock-out on test data |
| Detect losing ad sets + pause with one click, approval and undo | Pause then undo restores the original state on Meta; both are in the audit log |
| LLM-written recommendations from the math engine's output | No number appears in a recommendation that is not in its input (automated check) |
| Urgent alerts outside the dashboard (email) for things that cost money now | A losing ad set triggers one email, not one per hour |
| Ad creation (stage 1): pick which products to advertise using the demand forecast and margin — best-seller with enough stock → scale; best-seller about to sell out → don't advertise, reorder first; slow mover with excess stock → clearance ad with discount or bundle — and write the ad copy with the LLM, using the store's own product photos | Every suggested ad shows why this product, the forecast and stock behind it, and copy whose numbers (price, discount) come from the engine |
| Ad creation (stage 2): publish the campaign on Meta (Facebook/Instagram) after approval, with a budget the system suggests and the merchant edits; then TikTok and Google on the same adapter | Campaign is created only after approval, within the merchant's budget cap, starts PAUSED until confirmed, and can be stopped/undone; all in the audit log |
| Supplier invoice OCR (PDF/image, including Hebrew; Tesseract) to fill in COGS | Costs from a sample Hebrew invoice are extracted and shown for confirmation before saving |
| Responsive React dashboard (desktop + mobile browser) | A merchant can review and approve a proposal from a phone |
| Product usage analytics (our own events) | We can count weekly merchants who approved at least one proposal |

### Profit levers (all accepted 2026-12-01)

The system's core idea: **anything that helps the merchant earn more or lose less.** Every feature below was accepted by the team. Build order: reuse what exists first (A), then the heavier ones (B), then the one that needs customer personal data (C).

| # | Feature | What the merchant sees | Built from | Needs training? |
|---|---|---|---|---|
| A1 | Real impact of discounts (promo uplift) | "The discount brought 40 extra orders and cost $900 of margin" | Demand forecast: actual − forecast without the promo | No (reuses forecasting) |
| A2 | Supplier price-rise alerts | "Supplier X raised Y by 12%; margin fell to 8%; raise price to Z" | Invoice OCR + math engine | No |
| A3 | Products to stop selling | "Loses money after ads, returns and shipping" | Math engine | No |
| A4 | What-if simulator | "Price +5% and ad budget −20% → expected profit next month" | Demand forecast + price elasticity | Yes (elasticity) |
| A5 | Cash tied in stock + cash-flow forecast | "$14k in non-moving stock; $6k needed for supplier orders in 6 weeks" | Demand forecast + suggested POs | No (reuses forecasting) |
| A6 | Optimal free-shipping threshold | "AOV is $42; free shipping above $55" | Orders data + math engine | No |
| B1 | Ad fatigue detection | "CTR of this ad keeps falling; here is new copy" | Anomaly/trend detection on ad insights + ad creation | Yes (anomaly) |
| B2 | Returns analysis per product | "Returned often because of sizing; fix the size table" | Refunds + reviews via LLM | No (LLM) |
| B3 | Seasonal preparation | "For Black Friday: stock X units, budget $Y" | Demand forecast with last year's seasonality | No (reuses forecasting) |
| B4 | Weekly digest | "What changed this week and what to do" | LLM over engine numbers | No |
| C1 | Win-back of customers at risk of churning | "120 customers are about to stop buying; send them offer Z" | Churn model + messaging | Yes (churn) |

C1 needs customer personal data (email, name), which the MVP avoids storing (§8 rule 8) and which needs Shopify's Protected Customer Data approval. It is accepted, but it starts only after that approval and a privacy decision.

**What gets trained:** only four models — demand forecasting (feeds A1, A4, A5, B3, ad product selection, reorder, stock-out), price elasticity (A4, pricing), anomaly detection (B1, conversion/returns alerts), churn (C1). Everything else is math-engine rules or the LLM.

**Freshness target:** numbers are at most **1 hour** old (orders via webhooks in near real time,
ads pulled hourly).

**Phase 2** (only after the MVP): Google Ads, cart-abandonment analysis, RFM customer segments,
conversion anomaly detection, pricing *recommendations* (no automatic changes), Slack/WhatsApp alerts,
user roles and permissions.

**After graduation:** TikTok Ads, WooCommerce, Amazon, and any other e-commerce platform (own site or
marketplace); billing; native mobile app if needed.

**Future work** (described in the report as vision, not built now): trend radar, auto-healing product
pages, supplier purchase orders, automatic bundles, autonomous pricing.

If we ask for something outside the MVP, say so in one line and ask whether to do it now or log it.

## 4. Where we are now

- **Technical Foundation doc** (scope, architecture diagram, 13 ADRs, ERD, action pattern, security,
  repo rules, sprint plan, open decisions): https://claude.ai/artifact/43513ZsxWeHKAdX8hCy6UJ
- **Sprint 0 repo** built and delivered as a zip (this folder): structure, core infrastructure,
  migration 0001 (schemas, shops, integrations, raw events, RLS), tenant isolation tests, CI, ADRs.
  - Verified: the migration and every isolation case on a real PostgreSQL 16; 26 unit tests pass.
  - **Not yet verified:** FastAPI/SQLAlchemy/Alembic code and the pytest isolation suite have never
    run. The first `make test` on our machines is their first real run. Run `make fmt` before the
    first commit (ruff was not run either).
- **No GitHub repository yet.** The repo has not been run on our machines yet.
- **No beta merchants yet** (by design, see §1).
- **Academic deadlines: unknown.** We work ahead of the college schedule on purpose.
- Shopify Partner account, dev store, Meta developer app: assume not started.

### Required changes before Sprint 1 (decided 2026-11-17, not yet done)

1. **Platform-agnostic store model.** We will add WooCommerce, Amazon and others after graduation,
   so `core.shops` must not be Shopify-shaped. Replace `shopify_domain` with `platform`
   (`shopify` first), `platform_store_id` and `domain`; keep platform specifics in adapters behind a
   `StorePlatform` port (like `AdPlatform`, ADR 0013). Record as **ADR 0014**. Migration 0001 has not
   been deployed anywhere, so edit it rather than adding a new migration.
2. **Accounts separate from stores.** Dashboard login is email/password + Google, independent of
   Shopify OAuth: `users`, `memberships(user_id, shop_id, role)`, invitations. Record as **ADR 0015**.
3. **Plan tier on the account** (by monthly order volume) as a plain field, so billing can be added
   after graduation without reshaping data. No billing code now.
4. Add a `notifications` module (email first) and an `events` table for product analytics to the
   module list.

## 5. Decisions already made

Everything in `docs/adr/` (0001–0013), plus:

| Area | Decision |
|---|---|
| Where the merchant uses the product | **Standalone web dashboard** (our own React app). Not embedded in Shopify Admin. |
| Devices | Responsive web, works on mobile browsers. No native app. |
| Login | Email + password, and Google sign-in |
| Frontend stack | React + TypeScript + Vite, **Tailwind + shadcn/ui**, dark mode |
| Background jobs | ARQ on Redis (ADR 0012) |
| LLM | **A cloud model's free tier** during the project, behind the `LLMClient` port; pick the provider by its current free limits when we reach the LLM layer |
| Data freshness | ≤ 1 hour |
| Historical sync | 12 months on first connection |
| Alerts | Dashboard first; email for urgent money-losing events; Slack/WhatsApp in Phase 2 |
| Product analytics | Yes, from day one (our own events table; no paid tool) |
| Product language | **English UI**, left-to-right. No RTL work for now. |
| Currency | Multi-currency data model (ADR 0006); USD default for display and examples |
| Market | Global, English-speaking; mid-size merchants (300–5,000 orders/month) |
| Data region | No preference. Default to an **EU** region when the free tier allows it (easiest for GDPR) |
| Future pricing | Monthly subscription in tiers by order volume (design for it, don't build it) |
| Repo, code, comments, commits, docs | English |
| Conversation with us | Arabic (we write in Levantine Arabic); technical terms stay in English |
| Academic report language | **Hebrew** (the report is written by us; Claude helps with content and structure) |

## 6. Constraints

**Budget: zero during the project.** Free tiers, student offers (e.g. GitHub Student Developer Pack)
and local tools only. Never add anything paid or that needs a credit card without asking. After
graduation we will pay for infrastructure.
- **LLM:** cloud free tier behind `LLMClient`; keep prompts small and cache results.
- **Hosting:** free tiers for the app, PostgreSQL and Redis; check each provider's *current* limits.
- **Meta Ads testing: no real ad spend.** Options to verify: a Meta sandbox ad account,
  development mode with testers, or read-only access to a beta merchant's account. Never act on a
  real merchant's ads without that merchant's explicit consent.

**Time:** each of us gives **10–20 hours a week** (20–40 together). Plan sprints for the low end;
scope discipline is what makes the MVP possible.

**Team:** both of us work across the whole stack and split per task. Experience: basic and academic
in Python/FastAPI, SQL/PostgreSQL, React/TypeScript and ML. So:
- Prefer boring, well-documented tools and plain code over clever abstractions.
- When introducing a concept for the first time (RLS, async sessions, idempotency, GraphQL bulk
  operations…), explain it briefly in plain words.

**Academic integrity:** we must understand and be able to defend every line.

## 7. How to work with us

**Where:** we code with **Claude Code** (terminal or IDE). `CLAUDE.md` at the repo root imports this
file, so it loads in every session. Planning conversations may also happen in the Claude app.

**Working mode: mixed.**
- **Claude writes** the infrastructure and the risky or complex parts: security, RLS and migrations,
  auth, platform API clients and rate limiting, the action executor, CI.
- **We write** the business logic — metric functions, insight rules, dashboard screens — and Claude
  reviews it: correctness first, then clarity, with concrete fixes.
- Every file Claude writes comes with a **short explanation**: what it does, why it is built this
  way, what to watch when changing it.

**Autonomy:** do the work without asking. Ask first only for sensitive things:
- anything that cannot be undone: deleting files or data, force-pushing, rewriting git history;
- pushing or merging to `main`;
- changing a locked decision (an ADR, or §3, §5, §6 of this file);
- anything that costs money or needs a payment method;
- anything that acts in the outside world for us: app reviews, platform scopes, messaging anyone,
  publishing;
- anything touching a real merchant's store, ad account, data, or real secrets;
- a feature outside the MVP;
- statements for the academic report about results we have not actually measured.

**Honesty rules:**
- Always say clearly what was **verified** (run, tested) and what was **not**.
- Platform requirements and free-tier limits change: check current official docs before relying on
  them, and say when you could not.
- When something about our situation is unknown, ask; when you must assume to keep going, state it.

**Communication:** short replies in Arabic. Lead with the result, then what we need to do.

## 8. Engineering rules (summary — details in README.md and docs/adr/)

1. Merchant data only through `tenant_session(shop_id)`; `system_session()` only for install,
   webhook routing and GDPR redaction.
2. Every new tenant table: `shop_id`, RLS enabled, `tenant_isolation` policy, grants to `app_user`,
   a case in `test_tenant_isolation.py`.
3. `app/modules/metrics` is pure: no database, network or clock.
4. Money is `Decimal`/`NUMERIC`, never float. Time is UTC `timestamptz`; business days use the
   shop's time zone.
5. Raw payloads stored before normalisation; webhooks verify HMAC on the raw body.
6. Platform specifics live in adapters (`StorePlatform`, `AdPlatform`, `LLMClient`); business code
   never imports a vendor SDK.
7. Schema changes only through migrations; CI runs up, down, up.
8. Tokens encrypted with `TokenCipher`, never logged. No customer personal data stored in the MVP.
9. Git: `main` protected, `dev` for integration, `feature/<task>-<name>` branches, PR + review +
   green CI, squash merge, Conventional Commits.
10. Tests first for anything that computes money or changes external state.

## 9. Open questions

- [ ] Academic deadlines and the report template (ask the supervisor).
- [ ] Create the GitHub repo, push Sprint 0, get CI green.
- [ ] Which cloud LLM free tier (decide when we reach the LLM layer).
- [ ] Free hosting choice (app, PostgreSQL, Redis), EU region if possible.
- [ ] Transactional email on a free tier (for urgent alerts and invitations).
- [ ] How the Shopify app reaches the 5 beta merchants (custom distribution vs unlisted public app).
- [ ] Meta testing without spend: sandbox ad account / development mode / read-only access.
- [ ] Beta recruitment (starts ~8 weeks before the beta): do local merchants with English-language
      stores count for a global product?

## 10. Next steps

1. Create the GitHub repo; run Sprint 0 (`make up`, `make install`, `make fmt`, `make test`); fix
   what breaks; get CI green; protect `main` and `dev`.
2. Apply the "required changes before Sprint 1" in §4 (ADR 0014, ADR 0015, store and account model).
3. In parallel: Shopify Partner account + dev store; Meta developer app (permissions take weeks).
4. Build the roadmap (relative weeks, thin slices, sized for 20–40 hours/week).
5. Sprint 1: accounts + Shopify OAuth install, 12-month sync, webhooks, COGS entry, the first metric
   function `order_profit` with golden fixtures.

## 11. Shared vocabulary

- **COGS** — cost of goods sold, per variant, with history (`valid_from`/`valid_to`).
- **Contribution margin** — net revenue − COGS − shipping − payment fees − refunds − ad spend.
- **MER** (blended ROAS) — total revenue ÷ total ad spend, from our data.
- **Platform ROAS** — what Meta attributes to itself; shown beside MER, never instead of it.
- **CAC** — ad spend ÷ new customers.
- **Days of cover** — units available ÷ average daily units sold.
- **Proposal** — an action suggested by the system, waiting for merchant approval (ADR 0010).
- **Thin slice** — one feature working end to end (data in → correct number → on screen) before
  any layer is deepened.

## 12. Answers we already gave (interview, 2026-11-17)

Use this when a question comes back: answer from here and cite the section.

| Question | Answer | See |
|---|---|---|
| Who is this file for? | Claude, read before every session | top |
| Graduation project or startup? | Graduation project until graduation, startup after | §1 |
| Look for merchants now? | No. Time-boxed recruitment ~8 weeks before the beta | §1 |
| Academic vs product conflict? | Academic wins until graduation, least damage to the product | §1 |
| Academic highlight? | Safe AI, ML and architecture, balanced | §1 |
| Supervisor? | Yes, approves the idea | §1 |
| Report language? | Hebrew | §5 |
| Deadlines? | Unknown; we work ahead of them | §4 |
| Target merchant? | Mid-size, 300–5,000 orders/month, global, English | §2 |
| Who uses the dashboard? | Owner + invited members with the same permissions | §2 |
| Embedded in Shopify or standalone? | Standalone dashboard | §5 |
| Mobile? | Responsive web, no native app | §5 |
| Login? | Email/password + Google | §5 |
| UI stack? | React + TS + Vite, Tailwind + shadcn/ui | §5 |
| UI language / RTL? | English, no RTL | §5 |
| How do alerts reach merchants? | Dashboard; email for urgent; Slack/WhatsApp later | §5 |
| How fresh? | ≤ 1 hour | §3, §5 |
| History on first sync? | 12 months | §5 |
| Platforms after Shopify/Meta? | Google, TikTok, WooCommerce, Amazon, any e-commerce platform | §3, §4 |
| LLM? | Cloud free tier behind a port | §5 |
| Budget? | Zero during the project; will pay after graduation | §6 |
| Hours per week? | 10–20 each | §6 |
| Experience? | Basic/academic across the stack | §6 |
| How do we split work? | Both full-stack, per task | §6 |
| Who writes the code? | Mixed: Claude infra/risky parts, we business logic, Claude reviews | §7 |
| How much explanation? | Short explanation per file | §7 |
| What needs our permission? | Only sensitive things (list in §7) | §7 |
| Where do we work with Claude? | Claude Code (terminal/IDE) | §7 |
| Pricing later? | Monthly tiers by order volume | §5 |
| Product analytics? | Yes, from day one | §5 |
| Data region? | No preference; EU if the free tier allows | §5 |
| Product name? | AIAxon (final) | §2 |
| MVP or full product? | Full product, built in thin slices | §3 |
| Invoice OCR? | Yes, including Hebrew (Tesseract) | §3 |
| More profit features? | All 11 accepted (A1–A6, B1–B4, C1), build order A→B→C | §3 |
| Create ads? | Yes: suggest product + LLM copy with store photos first, then publish on Meta after approval; system suggests budget, merchant edits; Meta first, then TikTok/Google | §3 |
| First ML model? | Demand forecasting, per store, HGB vs Seasonal Naive, WAPE | §3 |

## Change log

- 2026-12-01 — Local repo `origin` repointed to `salman-motaz/AIAxon` (the old remote did not exist); ML steps 2–4 pushed on `feature/ml-03-04-daily-features`.
- 2026-11-17 — First version, from a structured interview with the team.
- 2026-11-17 — Two-phase strategy (engineering-first until graduation, startup after).
- 2026-12-01 — Official name and repo confirmed: AIAxon (`github.com/salman-motaz/AIAxon`). ML data and notebooks moved to `~/growth-copilot/ml` (out of iCloud).
- 2026-12-01 — Profit levers added (all accepted): promo uplift, supplier price alerts, products to stop selling, what-if simulator, cash tied in stock/cash-flow, free-shipping threshold, ad fatigue, returns analysis, seasonal prep, weekly digest, customer win-back (after PII approval). Only 4 trained models: demand, elasticity, anomaly, churn.
- 2026-12-01 — Ad creation added: forecast-driven product selection for ads (best-sellers and slow movers), LLM ad copy with store photos, then publishing on Meta after approval with a suggested, merchant-edited budget. Publishing spends the merchant's real money: strictest approval, budget cap, created paused. Needs Meta ads_management; testing must not spend money (sandbox/test ad account).
- 2026-12-01 — Synced with the submitted proposal report (AIAxon_proposal.docx): name AIAxon, team, supervisor, repo, full-product target built in slices, supplier-invoice OCR (Hebrew) added, 5 beta users after the beta report (academic requirement). ML: demand forecasting first, one model per store on its own data, HistGradientBoostingRegressor vs Seasonal Naive, WAPE; Kaggle data (Online Retail II, REES46 jewelry, M5 for comparison, REES46 cosmetics for anomalies) for development and measurement only. Open: cold start for stores with little history; excluding stock-out days from training.
- 2026-11-17 — Second interview: target merchant, users and invites, alerts, freshness, login, UI
  stack, LLM free tier, multi-platform future (store model change required before Sprint 1),
  academic context (Hebrew report, balanced highlight, supervisor approves), 10–20 h/week each,
  Claude Code as the workspace, pricing direction, product analytics, data region.
