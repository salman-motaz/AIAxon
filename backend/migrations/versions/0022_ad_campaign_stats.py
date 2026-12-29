"""core.ad_campaign_stats: ad results per campaign and day (S-6.2, intent §11 stage 1).

Read-only copy of what an ad platform reports: money spent, times shown, clicks and
results. Today the only source is FAKE (app/ads/fake_meta.py, ADS_PROVIDER=fake_meta),
and is_fake says so on every row. No access key or ad account is stored.

Store data, so: store_id + ENABLE / FORCE Row-Level Security + the store_isolation
policy (as 0021).

Revision ID: 0022
Revises: 0021
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.ad_campaign_stats (
            store_id      uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            campaign_id   text NOT NULL,
            campaign_name text NOT NULL,
            day           date NOT NULL,  -- the store-local day
            spend         numeric(18, 4) NOT NULL CHECK (spend >= 0),
            impressions   integer NOT NULL CHECK (impressions >= 0),
            clicks        integer NOT NULL CHECK (clicks >= 0),
            results       integer NOT NULL CHECK (results >= 0),
            is_fake       boolean NOT NULL,
            copied_at     timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (store_id, campaign_id, day)
        );

        ALTER TABLE core.ad_campaign_stats ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.ad_campaign_stats FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.ad_campaign_stats
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        -- Default privileges from 0001 already cover new tables; written here so it is visible.
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.ad_campaign_stats TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.ad_campaign_stats;")
