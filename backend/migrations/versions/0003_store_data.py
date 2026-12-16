"""Store data synced from the platform: raw copies, products, variants, stock,
orders, returns, price history, sync runs; VAT rates by date.

Every table with store data has a store_id and Row-Level Security, like
core.store_credentials (ADR-0002). Money is NUMERIC (never float). Times are
timestamptz (stored in UTC).

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Money: up to 14 digits before the point and 4 after. Exact; wide enough for any
# currency (some have 3 decimals), so nothing Shopify sends is ever rounded.
MONEY = "numeric(18, 4)"

STORE_TABLES = [
    "core.sync_runs",
    "raw.platform_records",
    "core.products",
    "core.variants",
    "core.variant_prices",
    "core.stock_levels",
    "core.orders",
    "core.order_lines",
    "core.refund_lines",
]


def upgrade() -> None:
    op.execute(f"""
        -- One row per sync: when it ran, how it ended, how many records it read.
        CREATE TABLE core.sync_runs (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            kind        text NOT NULL CHECK (kind IN ('history')),
            status      text NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'done', 'failed')),
            orders_since timestamptz,  -- orders sold from this time on were read
            started_at  timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            counts      jsonb NOT NULL DEFAULT '{{}}',  -- e.g. {{"products": 35, "orders": 250}}
            error       text  -- short reason when failed; never contains a token
        );
        -- At most one running sync per store: two at once would fight over the same rows.
        CREATE UNIQUE INDEX sync_runs_one_running ON core.sync_runs (store_id)
            WHERE status = 'running';

        -- Everything exactly as the platform sent it (intent §14 rule 5: raw first).
        -- The latest copy of each object; the cleaned tables below are built from it.
        CREATE TABLE raw.platform_records (
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            kind        text NOT NULL,  -- product / variant / order
            platform_id text NOT NULL,  -- e.g. gid://shopify/Order/123
            payload     jsonb NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (store_id, kind, platform_id)
        );

        CREATE TABLE core.products (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id     uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            platform_id  text NOT NULL,
            title        text NOT NULL,
            product_type text NOT NULL DEFAULT '',
            vendor       text NOT NULL DEFAULT '',
            status       text NOT NULL,  -- ACTIVE / DRAFT / ARCHIVED
            tags         text[] NOT NULL DEFAULT '{{}}',
            platform_created_at timestamptz,
            platform_updated_at timestamptz,
            synced_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (store_id, platform_id)
        );

        -- A variant is what is actually sold and stocked (a size, a colour ...).
        CREATE TABLE core.variants (
            id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id         uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            product_id       uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            platform_id      text NOT NULL,
            title            text NOT NULL,
            sku              text,
            price            {MONEY} NOT NULL,  -- as shown in the store
            compare_at_price {MONEY},           -- the "was" price, if any
            tracked          boolean NOT NULL,  -- does the platform count its stock?
            synced_at        timestamptz NOT NULL DEFAULT now(),
            UNIQUE (store_id, platform_id)
        );
        CREATE INDEX variants_product_id_idx ON core.variants (product_id);

        -- Price history from the day we started watching (platforms keep none).
        -- The open row (valid_to IS NULL) is the current price.
        CREATE TABLE core.variant_prices (
            store_id         uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id       uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            price            {MONEY} NOT NULL,
            compare_at_price {MONEY},
            valid_from       timestamptz NOT NULL,
            valid_to         timestamptz,
            PRIMARY KEY (variant_id, valid_from)
        );
        CREATE UNIQUE INDEX variant_prices_one_open ON core.variant_prices (variant_id)
            WHERE valid_to IS NULL;

        -- Stock now, per variant and location. (Daily history: S-1.4.)
        CREATE TABLE core.stock_levels (
            store_id             uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id           uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            location_platform_id text NOT NULL,
            location_name        text NOT NULL,
            available            integer NOT NULL,
            on_hand              integer,
            synced_at            timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (variant_id, location_platform_id)
        );

        CREATE TABLE core.orders (
            id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id         uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            platform_id      text NOT NULL,
            name             text NOT NULL,         -- e.g. #1002
            processed_at     timestamptz NOT NULL,  -- when the sale happened: the sale date
            platform_created_at timestamptz NOT NULL,
            platform_updated_at timestamptz NOT NULL,
            cancelled_at     timestamptz,
            currency         char(3) NOT NULL,
            taxes_included   boolean NOT NULL,
            is_test          boolean NOT NULL,      -- test orders are left out of every figure
            financial_status text,
            subtotal         {MONEY} NOT NULL,
            total_discounts  {MONEY} NOT NULL,
            shipping         {MONEY} NOT NULL,
            shipping_tax     {MONEY} NOT NULL,
            total_tax        {MONEY} NOT NULL,
            total_price      {MONEY} NOT NULL,
            total_refunded   {MONEY} NOT NULL,
            synced_at        timestamptz NOT NULL DEFAULT now(),
            UNIQUE (store_id, platform_id)
        );
        CREATE INDEX orders_store_processed_idx ON core.orders (store_id, processed_at);

        CREATE TABLE core.order_lines (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            order_id    uuid NOT NULL REFERENCES core.orders (id) ON DELETE CASCADE,
            platform_id text NOT NULL,
            -- NULL when the product / variant was deleted from the store since the sale.
            variant_id  uuid REFERENCES core.variants (id) ON DELETE SET NULL,
            variant_platform_id text,
            product_platform_id text,
            title       text NOT NULL,
            sku         text,
            quantity    integer NOT NULL,
            unit_price  {MONEY} NOT NULL,  -- before discounts
            discount    {MONEY} NOT NULL,
            tax         {MONEY} NOT NULL,
            UNIQUE (store_id, platform_id)
        );
        CREATE INDEX order_lines_order_id_idx ON core.order_lines (order_id);
        CREATE INDEX order_lines_variant_id_idx ON core.order_lines (variant_id);

        -- Returned units. Counted on the day of the return, not of the sale.
        CREATE TABLE core.refund_lines (
            id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id           uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            order_id           uuid NOT NULL REFERENCES core.orders (id) ON DELETE CASCADE,
            order_line_id      uuid REFERENCES core.order_lines (id) ON DELETE CASCADE,
            platform_id        text NOT NULL,
            refund_platform_id text NOT NULL,
            refunded_at        timestamptz NOT NULL,
            quantity           integer NOT NULL,
            subtotal           {MONEY} NOT NULL,
            tax                {MONEY} NOT NULL,
            UNIQUE (store_id, platform_id)
        );
        CREATE INDEX refund_lines_order_id_idx ON core.refund_lines (order_id);

        -- VAT by country and start date (intent §3: a dated setting, never a constant).
        -- Not store data: the same for every store in a country, so no store policy.
        CREATE TABLE core.vat_rates (
            country    char(2) NOT NULL,  -- ISO 3166, e.g. IL
            valid_from date NOT NULL,
            rate       numeric(5, 4) NOT NULL CHECK (rate >= 0 AND rate < 1),
            PRIMARY KEY (country, valid_from)
        );
        INSERT INTO core.vat_rates (country, valid_from, rate) VALUES
            ('IL', '2015-10-01', 0.17),
            ('IL', '2025-01-01', 0.18);
    """)

    for table in STORE_TABLES:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY store_isolation ON {table}
                USING (store_id = core.current_store_id())
                WITH CHECK (store_id = core.current_store_id());
        """)

    # VAT rates are read by the app, changed only by a migration.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON core.vat_rates FROM aiaxon_app;")


def downgrade() -> None:
    op.execute("DROP TABLE core.vat_rates;")
    for table in reversed(STORE_TABLES):
        op.execute(f"DROP TABLE {table};")
