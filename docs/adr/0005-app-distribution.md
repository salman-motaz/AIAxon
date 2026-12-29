# ADR-0005: How the beta stores install the app

- **Status:** **Draft — the team decides.** (Written by Claude for the prototype; nothing is chosen here.)
- **Date:** 2026-12-29 · **Owner:** both · **Plan step:** Week 7 decision (Phase 1)

## Context
- The beta needs **5 real store owners who are not students** (intent §4.6), plus the friend's store (S-4.1). These are
  unrelated stores, not in our Shopify organization.
- The plan (Week 7) records what Shopify says: **custom distribution** installs on **one store only**, and from
  20 Nov 2026 a custom app on a store outside your organization needs an IP allowlist. Installing on several unrelated
  stores needs **public distribution** (it can stay **unlisted**) with **Shopify app review**.
- The choice of distribution method in the Dev Dashboard is **final** for the app, and `read_all_orders` (12 months of
  history, intent §7) can be requested only after it is made.
- Review takes weeks; the plan wants a submission by Week 18 if public.
- Not verified here: Shopify's current rules may have changed since the plan was written. Check the Shopify docs on the day.

## Options

| Option | What it means | For | Against |
|---|---|---|---|
| A. Public, unlisted | One app, reviewed by Shopify, installed by link on any store | Fits 5+ unrelated stores; same code path as a future product (intent §2: don't close the startup door); one `read_all_orders` request | App review work (privacy policy, GDPR webhooks, listing data, a reviewer test store); weeks of waiting; a rejection delays the beta |
| B. One custom app per store | A separate app in the Dev Dashboard for each beta store | No public review | 6+ apps to create, configure and keep in sync (keys, scopes, webhooks); IP allowlist for stores outside the org; `read_all_orders` per app; nothing reusable for a product |
| C. Owners create the app in their own admin and give us a token | No OAuth from us | Fast for one store | Owners must handle keys (risky, against intent §14 rule 8 spirit); no install flow; a support burden for busy owners |
| D. Beta on the dev store only, owners watch | No installs | No Shopify work | Breaks intent §4 (owners must use the system on their stores) — only as a fallback |

## What the prototype already supports
- The OAuth connect flow (S-1.1) works for any store the app is allowed on; nothing in the code assumes one store.
- GDPR / mandatory webhooks needed by public review are **not** built yet (listed as missing in `docs/prototype/REPORT.md`).

## Decision
**Not decided.** The team picks one option, then (per the plan) requests `read_all_orders` right after, and if A, lists
the review requirements and plans the submission by Week 18.

## Consequences (by option)
- A: build the mandatory webhooks (`customers/data_request`, `customers/redact`, `shop/redact`), a privacy policy page,
  and a test-store guide for the reviewer; keep `write_products` out of the first review if the executor is not ready.
- B: a per-store client id/secret mapping in settings (today there is one `SHOPIFY_CLIENT_ID`).
