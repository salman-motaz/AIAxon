"""The executor when things go wrong half way (Task 3.6, fix round 1).

Real database (aiaxon_test, the API's role) + FakeShopify behind a MockTransport, with
faults: "timeout" = Shopify applied the change but the answer never came;
"timeout_before" = nothing was applied; broken_reads = the store cannot be read.

Hand numbers: a discount 117.00 -> 84.00 with compare_at 117.00 (phase-3.md, Task 3.6).
Rules tested here:
1. A Shopify bundle is created as a DRAFT, its id saved before any other call, priced,
   then published. A failure after creation deletes it; if the delete fails too, the
   action is 'failed' / cleanup_failed with the id kept.
2. After a failed write the variant is read back: new value = written, old value = not
   written, unreadable = 'needs_check'. Same in undo. reconcile() settles needs_check.
3. 'planned' / 'running' untouched for 10 minutes shows as needs_check ('stuck').
4. Bundle undo compares title, status, variant count and prices with `after`.
5. executor_allowed needs platform 'shopify' for EXECUTOR_STORES; the store currency
   is recorded and a variant in another currency is never changed.
"""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.actions.executor import (
    ActionRefused,
    StoreRow,
    create_action,
    execute,
    executor_allowed,
    list_actions,
    reconcile,
    undo,
)
from tests import shopify_fixtures as fx
from tests.test_actions_executor import (
    ALLOWED,
    LATER,
    NOW,
    action_row,
    add_decision,
    add_product,
    demo_writer,
    events,
    fake_shopify,
    owner_query,
    prices,
    settings,
    shopify_discount,
)
from tests.test_actions_executor import engine as engine  # noqa: F401  (fixture)
from tests.test_actions_executor import stores as stores  # noqa: F401  (fixture)

pytestmark = pytest.mark.anyio

V = "gid://shopify/ProductVariant/"


class BreaksReadsOnFailure:
    """Wraps a writer: when a price write fails, the store also stops answering reads."""

    def __init__(self, inner, shopify):
        self.inner, self.shopify = inner, shopify

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def set_variant_price(self, *args):
        try:
            return await self.inner.set_variant_price(*args)
        except Exception:
            self.shopify.broken_reads = True
            raise


def shop_prices(shopify):
    return [(v["price"], v["compareAtPrice"]) for v in shopify.variants]


# --- 1. bundles on Shopify ---


async def shopify_bundle(test_db, stores, engine):
    shopify, writer = fake_shopify([(10, "117.00")])
    a, _ = add_product(
        test_db, stores.store_a, "מטריה", [(f"{V}10", "117.00", None)],
        platform_id="gid://shopify/Product/1",
    )  # fmt: skip
    b, _ = add_product(
        test_db, stores.store_a, "חולצת קיץ", [(f"{V}20", "39.90", None)],
        platform_id="gid://shopify/Product/2",
    )  # fmt: skip
    numbers = [{"name": "bundle_price", "value": "126.00", "unit": "ILS"}]
    decision = add_decision(test_db, stores.store_a, "dead_stock", "bundle", a, numbers, related=b)
    action = await create_action(stores.store_a, decision, stores.alice, engine, NOW)
    return shopify, writer, action


async def test_bundle_is_a_draft_until_priced_then_published(test_db, stores, engine):
    shopify, writer, action = await shopify_bundle(test_db, stores, engine)
    seen = {}

    class Watch:
        def __getattr__(self, name):
            return getattr(writer, name)

        async def set_bundle_price(self, ref, price):
            # The id is already saved (own transaction) when the next call starts,
            # and the product is not on sale yet.
            seen["ref"] = action_row(test_db, action).ref
            seen["status"] = shopify.created[0]["status"]
            return await writer.set_bundle_price(ref, price)

    result = await execute(stores.store_a, action, engine, Watch(), NOW, ALLOWED)

    assert result["status"] == "done"
    assert seen == {"ref": shopify.created[0]["id"], "status": "DRAFT"}
    assert shopify.created[0]["status"] == "ACTIVE"
    ops = [fx.operation(r["query"]) for r in shopify.requests]
    assert ops == ["BundleCreate", "VariantsUpdate", "BundlePublish", "BundleRead"]
    assert action_row(test_db, action).after == {
        "product_ref": shopify.created[0]["id"],
        "variant_ref": shopify.created[0]["variants"]["nodes"][0]["id"],
        "currency": "ILS",
        "title": "מטריה + חולצת קיץ",
        "status": "ACTIVE",
        "prices": ["126.00"],
    }


@pytest.mark.parametrize("step", ["VariantsUpdate", "BundlePublish"])
async def test_a_failure_after_creation_deletes_the_bundle(test_db, stores, engine, step):
    shopify, writer, action = await shopify_bundle(test_db, stores, engine)
    shopify.faults = {(step, 1): "502"}

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "write_failed")
    assert shopify.created == []
    assert events(test_db, action)[-2:] == ["restored", "failed"]


async def test_a_failed_cleanup_keeps_the_id_and_says_so(test_db, stores, engine):
    shopify, writer, action = await shopify_bundle(test_db, stores, engine)
    shopify.faults = {("VariantsUpdate", 1): "502", ("BundleDelete", 1): "502"}

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "cleanup_failed")
    [left] = shopify.created
    assert left["status"] == "DRAFT"  # never for sale at 0.00
    assert action_row(test_db, action).ref == left["id"]
    assert "cleanup_failed" in events(test_db, action)
    assert shopify.calls["BundleCreate"] == 1  # never sent twice


async def test_a_delete_that_timed_out_but_happened_counts_as_cleaned_up(test_db, stores, engine):
    shopify, writer, action = await shopify_bundle(test_db, stores, engine)
    shopify.faults = {("BundlePublish", 1): "502", ("BundleDelete", 1): "timeout"}

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "write_failed")
    assert shopify.created == []


async def test_a_create_that_failed_is_not_retried(test_db, stores, engine):
    shopify, writer, action = await shopify_bundle(test_db, stores, engine)
    shopify.faults = {("BundleCreate", 1): "502"}

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "write_failed")
    assert shopify.calls["BundleCreate"] == 1


# --- 2. a write that failed may have happened ---


async def test_a_timed_out_write_that_was_applied_counts_as_written(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    s.shopify.faults = {("VariantsUpdate", 2): "timeout"}  # applied, answer lost

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)

    assert result["status"] == "done"
    assert shop_prices(s.shopify) == [("84.00", "117.00")] * 2
    assert s.shopify.calls["VariantsUpdate"] == 2  # no second try of the lost one


async def test_a_timed_out_write_that_was_not_applied_puts_the_first_back(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    s.shopify.faults = {("VariantsUpdate", 2): "timeout_before"}

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "write_failed")
    assert shop_prices(s.shopify) == [("117.00", None)] * 2


async def unclear_execute(test_db, stores, engine, fault, n_variants=2):
    """The second write fails and the store can no longer be read -> needs_check."""
    variants = [(10 + i, "117.00") for i in range(n_variants)]
    s = await shopify_discount(test_db, stores, engine, variants)
    s.shopify.faults = {("VariantsUpdate", n_variants): fault}
    writer = BreaksReadsOnFailure(s.writer, s.shopify)
    result = await execute(stores.store_a, s.action, engine, writer, NOW, ALLOWED)
    s.shopify.broken_reads = False
    return s, result


async def test_unclear_write_is_needs_check_never_a_guess(test_db, stores, engine):
    s, result = await unclear_execute(test_db, stores, engine, "timeout")

    assert (result["status"], result["error"]) == ("needs_check", "unclear_write")
    assert events(test_db, s.action)[-1] == "needs_check"
    # Nothing was rolled back blindly: the store is as the failed run left it.
    assert shop_prices(s.shopify) == [("84.00", "117.00")] * 2


# --- reconcile, every branch ---


async def test_reconcile_all_written_is_done(test_db, stores, engine):
    s, _ = await unclear_execute(test_db, stores, engine, "timeout")  # both applied

    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip

    assert (result["status"], result["error"]) == ("done", None)
    assert prices(test_db, s.variants) == [(Decimal("84.00"), Decimal("117.00"))] * 2
    # And it can be undone normally afterwards.
    await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)
    assert shop_prices(s.shopify) == [("117.00", None)] * 2


async def test_reconcile_half_written_rolls_back_and_fails(test_db, stores, engine):
    s, _ = await unclear_execute(test_db, stores, engine, "timeout_before")  # 1st at 84, 2nd 117

    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip

    assert (result["status"], result["error"]) == ("failed", "interrupted")
    assert shop_prices(s.shopify) == [("117.00", None)] * 2


async def test_reconcile_nothing_written_fails(test_db, stores, engine):
    s, _ = await unclear_execute(test_db, stores, engine, "timeout_before", n_variants=1)

    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip

    assert (result["status"], result["error"]) == ("failed", "interrupted")
    assert s.shopify.calls["VariantsUpdate"] == 1  # nothing to put back


async def test_reconcile_refuses_a_value_someone_else_set(test_db, stores, engine):
    s, _ = await unclear_execute(test_db, stores, engine, "timeout")
    s.shopify.variants[1]["price"] = "99.00"  # the owner changed it meanwhile
    writes = s.shopify.calls["VariantsUpdate"]

    with pytest.raises(ActionRefused) as refused:
        await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert (refused.value.code, refused.value.status) == ("changed_since", 409)
    assert action_row(test_db, s.action).status == "needs_check"
    assert s.shopify.calls["VariantsUpdate"] == writes


async def test_reconcile_when_the_store_still_cannot_be_read(test_db, stores, engine):
    s, _ = await unclear_execute(test_db, stores, engine, "timeout")
    s.shopify.broken_reads = True

    with pytest.raises(ActionRefused) as refused:
        await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert (refused.value.code, refused.value.status) == ("read_failed", 502)
    assert action_row(test_db, s.action).status == "needs_check"


async def test_reconcile_only_for_needs_check(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)  # done
    with pytest.raises(ActionRefused, match="action_not_needs_check"):
        await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)


async def unclear_undo(test_db, stores, engine, fault):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    s.shopify.faults = {("VariantsUpdate", 4): fault}  # 1-2 the change, 3-4 the undo
    writer = BreaksReadsOnFailure(s.writer, s.shopify)
    with pytest.raises(ActionRefused) as refused:
        await undo(stores.store_a, s.action, stores.alice, engine, writer, LATER, ALLOWED)
    s.shopify.broken_reads = False
    return s, refused.value


async def test_unclear_undo_is_needs_check(test_db, stores, engine):
    s, refused = await unclear_undo(test_db, stores, engine, "timeout")
    assert (refused.code, refused.status) == ("needs_check", 502)
    row = action_row(test_db, s.action)
    assert (row.status, row.error) == ("needs_check", "unclear_undo")


async def test_reconcile_after_an_undo_that_happened_is_undone(test_db, stores, engine):
    s, _ = await unclear_undo(test_db, stores, engine, "timeout")  # both back at 117

    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip

    assert result["status"] == "undone"
    assert prices(test_db, s.variants) == [(Decimal("117.00"), None)] * 2


async def test_reconcile_after_a_half_undo_finishes_the_undo(test_db, stores, engine):
    s, _ = await unclear_undo(test_db, stores, engine, "timeout_before")  # 1st 117, 2nd 84

    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip

    assert result["status"] == "undone"
    assert shop_prices(s.shopify) == [("117.00", None)] * 2


async def test_a_timed_out_undo_write_that_happened_counts(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    s.shopify.faults = {("VariantsUpdate", 4): "timeout"}

    result = await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert result["status"] == "undone"
    assert shop_prices(s.shopify) == [("117.00", None)] * 2


# --- 3. stuck runs ---


@pytest.mark.parametrize("status", ["planned", "running"])
async def test_a_run_stuck_for_10_minutes_shows_as_needs_check(test_db, stores, engine, status):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    owner_query(
        test_db,
        "UPDATE core.actions SET status = %s, updated_at = now() - interval '11 minutes'"
        " WHERE id = %s",
        (status, s.action),
    )

    [shown] = await list_actions(engine, stores.store_a)

    assert (shown["status"], shown["error"]) == ("needs_check", "stuck")
    # Reconcile settles it: no snapshot was saved, so nothing was written.
    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip
    assert (result["status"], result["error"]) == ("failed", "interrupted")
    assert s.shopify.calls.get("VariantsUpdate", 0) == 0


async def test_a_fresh_run_is_not_stuck(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    owner_query(test_db, "UPDATE core.actions SET status = 'running' WHERE id = %s", (s.action,))
    [shown] = await list_actions(engine, stores.store_a)
    assert shown["status"] == "running"
    with pytest.raises(ActionRefused, match="action_not_needs_check"):
        await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)


async def test_a_stuck_run_after_its_snapshot_is_settled_from_the_store(test_db, stores, engine):
    """It died after writing: the store shows our value -> done."""
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    owner_query(
        test_db,
        "UPDATE core.actions SET status = 'running', after = NULL, done_at = NULL,"
        " updated_at = now() - interval '11 minutes' WHERE id = %s",
        (s.action,),
    )
    result = await reconcile(stores.store_a, s.action, stores.alice, engine, s.writer, LATER,
                             ALLOWED)  # fmt: skip
    assert result["status"] == "done"
    assert action_row(test_db, s.action).after["variants"][0]["price"] == "84.00"


# --- 4. bundle undo checks everything we made ---


async def demo_bundle_done(test_db, stores, engine):
    a, _ = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    b, _ = add_product(test_db, stores.demo, "חולצת קיץ", [("dv-2", "39.90", None)])
    numbers = [{"name": "bundle_price", "value": "126.00", "unit": "ILS"}]
    decision = add_decision(test_db, stores.demo, "dead_stock", "bundle", a, numbers, related=b)
    action = await create_action(stores.demo, decision, stores.alice, engine, NOW)
    await execute(stores.demo, action, engine, demo_writer(stores, engine), NOW)
    return action, action_row(test_db, action).ref


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE core.products SET title = 'מארז קיץ' WHERE platform_id = %s",
        "UPDATE core.products SET status = 'DRAFT' WHERE platform_id = %s",
        "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
        " SELECT store_id, id, 'extra', 'L', 126, false FROM core.products WHERE platform_id = %s",
    ],
    ids=["title", "status", "variant_added"],
)
async def test_bundle_undo_refuses_any_change_and_deletes_nothing(test_db, stores, engine, change):
    action, ref = await demo_bundle_done(test_db, stores, engine)
    owner_query(test_db, change, (ref,))

    with pytest.raises(ActionRefused, match="changed_since"):
        await undo(stores.demo, action, stores.alice, engine, demo_writer(stores, engine), LATER)

    assert owner_query(test_db, "SELECT 1 FROM core.products WHERE platform_id = %s", (ref,))
    assert action_row(test_db, action).status == "done"


async def test_demo_bundle_goes_draft_then_active(test_db, stores, engine):
    action, ref = await demo_bundle_done(test_db, stores, engine)
    assert owner_query(
        test_db, "SELECT status FROM core.products WHERE platform_id = %s", (ref,)
    ) == [("ACTIVE",)]
    assert events(test_db, action)[2:6] == ["bundle_created", "write", "published", "done"]


# --- 5. the gate and the currency ---


def test_executor_stores_only_for_shopify():
    listed = settings("shop.example")
    assert executor_allowed(StoreRow(uuid4(), "shopify", "shop.example"), listed)
    assert not executor_allowed(StoreRow(uuid4(), "woocommerce", "shop.example"), listed)


async def test_a_variant_in_another_currency_is_never_changed(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    s.shopify.currency = "USD"  # the store says ILS

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "currency_mismatch")
    assert s.shopify.calls.get("VariantsUpdate", 0) == 0


async def test_currency_is_recorded_and_undo_refuses_after_it_changed(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    row = action_row(test_db, s.action)
    assert (row.before["currency"], row.after["currency"]) == ("ILS", "ILS")
    s.shopify.currency = "USD"

    with pytest.raises(ActionRefused, match="currency_changed"):
        await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert shop_prices(s.shopify) == [("84.00", "117.00")]
