"""One rule for every money figure: only orders in the store's currency (S-4.1).

We never convert, so an order in another currency must never be added to the
others. Shopify reports amounts (`shopMoney`) and `Order.currencyCode` in the
shop's own currency, so this happens when the shop changed its currency: the
older orders keep the old one. Such an order is saved (nothing is lost) but left
out of sales statistics, profit, daily sales (and so forecasts and decisions)
and the sales report. It is filtered when reading, not refused when saving, so
orders saved before a currency change are left out too.
"""

# SQL condition on core.orders AS o, inside a store session (RLS: one store row).
IN_STORE_CURRENCY = "o.currency = (SELECT currency FROM core.stores)"
