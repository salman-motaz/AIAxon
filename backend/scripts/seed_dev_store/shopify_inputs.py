"""Turn our products and planned orders into Shopify Admin GraphQL inputs.

Pure code, so the exact data sent to Shopify is tested without a network.
No customer, email or address is ever sent: no customer personal data (intent §14).
"""

from scripts.seed_dev_store.catalog import Product
from scripts.seed_dev_store.orders import PlannedOrder, vat_included_in

SEED_TAG = "aiaxon-seed"
CURRENCY = "ILS"


def amount(value) -> dict:
    return {"shopMoney": {"amount": str(value), "currencyCode": CURRENCY}}


def product_input(product: Product, location_id: str) -> dict:
    inventory_item: dict = {"tracked": True}
    if product.cost is not None:
        inventory_item["cost"] = str(product.cost)
    return {
        "title": product.title,
        "handle": product.handle,
        "productType": product.product_type,
        "vendor": "AIAxon Test Supplier",
        "status": "ACTIVE",
        "tags": [SEED_TAG, f"season:{product.season}"],
        "productOptions": [{"name": "Title", "values": [{"name": "Default Title"}]}],
        "variants": [
            {
                "optionValues": [{"optionName": "Title", "name": "Default Title"}],
                "price": str(product.price),
                "inventoryItem": inventory_item,
                "inventoryQuantities": [
                    {"locationId": location_id, "name": "available", "quantity": product.stock}
                ],
            }
        ],
    }


def order_input(order: PlannedOrder, variant_ids: dict[str, str]) -> dict:
    rate = order.vat_rate
    vat_title = "מע״מ"
    return {
        "currency": CURRENCY,
        "processedAt": order.processed_at.isoformat().replace("+00:00", "Z"),
        "taxesIncluded": True,
        "financialStatus": "PAID",
        "tags": [SEED_TAG, order.tag],
        "lineItems": [
            {
                "variantId": variant_ids[line.product.handle],
                "quantity": line.quantity,
                "priceSet": amount(line.product.price),
                "taxLines": [
                    {
                        "title": vat_title,
                        "rate": float(rate),
                        "priceSet": amount(vat_included_in(line.total, rate)),
                    }
                ],
            }
            for line in order.lines
        ],
        "shippingLines": [
            {
                "title": "משלוח",
                "priceSet": amount(order.shipping),
                "taxLines": [
                    {
                        "title": vat_title,
                        "rate": float(rate),
                        "priceSet": amount(vat_included_in(order.shipping, rate)),
                    }
                ],
            }
        ],
        "transactions": [
            {
                "kind": "SALE",
                "status": "SUCCESS",
                "gateway": "manual",
                "amountSet": amount(order.total),
            }
        ],
    }
