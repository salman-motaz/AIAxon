"""The beta numbers of every store (S-4.3, M-5.4). Run: make usage-report

Counts only: store name and id, decisions per type, and the weekly table. Never an
email address or anything else about a person. Reads with the owner connection
(ADMIN_DATABASE_URL), because the report covers all stores; every query is filtered
by store_id here. Development / team tool.

These are counts of the owners' clicks, not proof that the decisions were right.
"""

import os
from zoneinfo import ZoneInfo

import psycopg

from app.usage.summary import Counts, decision_summary, weekly_summary


def counts_line(name: str, counts: Counts) -> str:
    percent = counts.accepted_percent
    return (
        f"  {name:<12} approved {counts.approved:>4}  rejected {counts.rejected:>4}"
        f"  pending {counts.pending:>4}  accepted {'-' if percent is None else f'{percent}%'}"
    )


def report(admin_url: str) -> list[str]:
    """The report's lines; one block per store, blocks separated by an empty line."""
    lines = ["Counts of the owners' clicks, not proof that the decisions were right.", ""]
    with psycopg.connect(admin_url) as conn:
        stores = conn.execute(
            "SELECT id, name, platform, timezone FROM core.stores ORDER BY name, id"
        ).fetchall()
        for store_id, name, platform, timezone in stores:
            demo = " - demo store, may include sample clicks" if platform == "demo" else ""
            lines.append(f"{name} ({store_id}){demo}")
            rows = conn.execute(
                "SELECT type, status FROM core.decisions WHERE store_id = %s", (store_id,)
            ).fetchall()
            summary = decision_summary(rows)
            lines += [counts_line(kind, counts) for kind, counts in summary.types.items()]
            lines.append(counts_line("total", summary.total))
            events = conn.execute(
                "SELECT kind, account_id, at FROM core.usage_events WHERE store_id = %s",
                (store_id,),
            ).fetchall()
            for week in weekly_summary(events, ZoneInfo(timezone)):
                lines.append(
                    f"  {week.week}: owners who approved {week.owners_approved},"
                    f" approved {week.approved}, rejected {week.rejected}"
                )
            kinds = [kind for kind, _, _ in events]
            lines.append(
                "  events: "
                + (", ".join(f"{k} {kinds.count(k)}" for k in sorted(set(kinds))) or "none")
            )
            lines.append("")
    return lines


if __name__ == "__main__":
    print("\n".join(report(os.environ["ADMIN_DATABASE_URL"])))
