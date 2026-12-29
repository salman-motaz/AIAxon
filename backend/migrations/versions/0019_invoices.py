"""core.invoices + core.invoice_lines: supplier invoices read for purchase costs (S-4.2).

Reading an invoice (Tesseract, app/invoices/) is never exact, above all in Hebrew, so
what was read is only a PROPOSAL (intent §7). Every line waits as 'proposed' until the
owner confirms or skips it; only a confirmation writes a cost to core.variant_costs,
whose sources now include 'invoice'.

core.invoices        one upload. Neither the file nor the text read from it is kept:
                     invoices carry names, phones and tax ids (intent: no personal data).
                     status: 'read' (lines waiting), 'confirmed' (none waiting),
                     'failed' (nothing could be read).
core.invoice_lines   what was read from one line, plus the owner's answer.
                     needs_check: quantity x unit price did not give the line total.
                     variant_id: the proposed product, then the confirmed one.

The foreign key (store_id, invoice_id) keeps a line in its invoice's store (a plain
foreign key ignores Row-Level Security).

Store data, so: store_id + ENABLE / FORCE Row-Level Security + the store_isolation
policy (as 0012).

Downgrade: costs that came from an invoice were confirmed by the owner, so they are
kept, relabelled 'manual'.

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def cost_sources(sources: str) -> str:
    return f"""
        ALTER TABLE core.variant_costs
            DROP CONSTRAINT variant_costs_source_check,
            ADD CONSTRAINT variant_costs_source_check CHECK (source IN ({sources}));
    """


def upgrade() -> None:
    op.execute(cost_sources("'store', 'manual', 'csv', 'invoice'"))
    op.execute("""
        CREATE TABLE core.invoices (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id     uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            file_name    text NOT NULL,
            uploaded_at  timestamptz NOT NULL DEFAULT now(),
            uploaded_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            status       text NOT NULL CHECK (status IN ('read', 'confirmed', 'failed')),
            reader       text NOT NULL CHECK (reader IN ('tesseract', 'fake')),
            UNIQUE (store_id, id)
        );
        CREATE INDEX invoices_store_uploaded_idx ON core.invoices (store_id, uploaded_at DESC);

        CREATE TABLE core.invoice_lines (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id     uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            invoice_id   uuid NOT NULL,
            line_no      integer NOT NULL,
            description  text NOT NULL,
            quantity     numeric NOT NULL CHECK (quantity > 0),
            unit_cost    numeric(18, 4) NOT NULL CHECK (unit_cost >= 0),
            line_total   numeric(18, 4) NOT NULL CHECK (line_total >= 0),
            needs_check  boolean NOT NULL DEFAULT false,
            variant_id   uuid REFERENCES core.variants (id) ON DELETE SET NULL,
            status       text NOT NULL DEFAULT 'proposed'
                             CHECK (status IN ('proposed', 'confirmed', 'skipped')),
            confirmed_by uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            confirmed_at timestamptz,  -- when the owner answered (confirm or skip)
            UNIQUE (invoice_id, line_no),
            FOREIGN KEY (store_id, invoice_id)
                REFERENCES core.invoices (store_id, id) ON DELETE CASCADE
        );

        ALTER TABLE core.invoices ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.invoices FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.invoices
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        ALTER TABLE core.invoice_lines ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.invoice_lines FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.invoice_lines
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        GRANT SELECT, INSERT, UPDATE, DELETE ON core.invoices TO aiaxon_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.invoice_lines TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE core.invoice_lines;
        DROP TABLE core.invoices;
        UPDATE core.variant_costs SET source = 'manual' WHERE source = 'invoice';
    """)
    op.execute(cost_sources("'store', 'manual', 'csv'"))
