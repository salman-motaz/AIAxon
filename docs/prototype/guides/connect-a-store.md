# Connecting a real Shopify store (the friend's store, S-4.1) — guide

> Prototype guide. **Nothing here was done.** No real store was connected while building the prototype
> (intent §14: touching a real store needs the team's explicit decision).

## Before you start (decisions only the team can make)
1. **Distribution method** — see `docs/adr/0005-app-distribution.md` (draft). A custom app installs on one store only;
   several unrelated stores need public (unlisted) distribution with Shopify review.
2. **`read_all_orders`** — request it in the Dev Dashboard right after the distribution choice; until then only the last
   60 days of orders are read.
3. **The owner's consent**, in writing, that the system reads the store's data (no customer personal data is stored).

## Keep the store safe
- The executor stays **off** for real stores: leave `EXECUTOR_STORES` empty and `SHOPIFY_WRITE_SCOPES` empty. The app then
  asks only for read scopes, and approving a decision records the approval without changing the store (intent §5:
  changes on real stores only after Gate 3).
- Never paste the store's token anywhere; it is encrypted in `core.store_credentials` and never logged.

## Steps
1. Hosting or tunnel up (`make tunnel`, or the online version — `docs/prototype/HOSTING.md`), `PUBLIC_BASE_URL` set.
2. In the Shopify Dev Dashboard, add the redirect URL `<PUBLIC_BASE_URL>/stores/callback/shopify` and the webhook address
   `<PUBLIC_BASE_URL>/webhooks/shopify` (the app subscribes by itself after connecting).
3. The owner signs up on the website, opens **Statistics**, and connects with the store's `*.myshopify.com` name.
4. Wait for the first sync (`make logs-worker`): products, orders, daily sales, forecast, season suggestions, decisions.
5. Owner checks: **Costs** (fill missing costs — no cost, no profit), **Seasons** (confirm every product's season —
   until then reorder suggestions are smaller and marked unsure), **Settings** (supplier lead time, minimum margin).
6. Compare **Statistics** with Shopify's own reports for the same dates (`make sales-report STORE=<name>`).

## What real data may break (checked only with fake fixtures, see REPORT)
Products with many variants, orders in another currency, refunds without lines, deleted products, stores closed on
Saturdays, a product sold out for weeks (its zero days are not low demand).
