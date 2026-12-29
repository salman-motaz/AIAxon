"""Remember when the LLM was last asked for a product's season (phase-3 review I-2).

A free LLM quota is small. A product the model could not place (it answered
"unknown", or nothing valid) used to be asked again on every run, every night. Now
the run records the attempt, and such a product is asked again at most once every
7 days (app/seasons/job.py).

core.product_seasons gets:
  suggest_attempted_at  when the LLM was last asked (NULL: never, or a row the owner
                        made). Set on every answer, valid or not.
  season may now be NULL: "asked, no answer yet" (source 'llm', status 'suggested').
                        Every reader treats such a row as no tag at all
                        (app/seasons/load.py, the Seasons screen).
The owner's own rows always have a season.

Row-Level Security already covers core.product_seasons (0013): nothing to add.

Revision ID: 0018
Revises: 0017
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE core.product_seasons
            ADD COLUMN suggest_attempted_at timestamptz,
            ALTER COLUMN season DROP NOT NULL,
            ADD CONSTRAINT product_seasons_no_answer_is_llm
                CHECK (season IS NOT NULL OR (source = 'llm' AND status = 'suggested'));
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM core.product_seasons WHERE season IS NULL;
        ALTER TABLE core.product_seasons
            DROP CONSTRAINT product_seasons_no_answer_is_llm,
            ALTER COLUMN season SET NOT NULL,
            DROP COLUMN suggest_attempted_at;
    """)
