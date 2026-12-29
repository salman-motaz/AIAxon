"""The beta numbers, computed from rows already loaded (S-4.3, M-5.4). Pure.

Two tables:
- per decision type and in total: approved, rejected, pending, and accepted % of the
  decided ones (approved / (approved + rejected), one decimal, ROUND_HALF_UP). Nothing
  decided -> None, not 0: "nobody answered" is not "everybody said no".
- per ISO week in the store's time zone: how many accounts approved at least one
  decision, and how many decisions were approved / rejected.

These count the owner's clicks. They do not show that a decision was right.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

TYPES = ("reorder", "profit", "dead_stock", "promote")


@dataclass(frozen=True)
class Counts:
    approved: int
    rejected: int
    pending: int

    @property
    def accepted_percent(self) -> Decimal | None:
        decided = self.approved + self.rejected
        if decided == 0:
            return None
        return (Decimal(self.approved) * 100 / decided).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )


@dataclass(frozen=True)
class DecisionSummary:
    types: dict[str, Counts]  # every type, in the order of intent §6
    total: Counts


@dataclass(frozen=True)
class Week:
    week: str  # ISO year and week, "2026-W53"
    starts_on: date  # its Monday
    owners_approved: int  # accounts that approved at least one decision
    approved: int
    rejected: int


def decision_summary(rows: Iterable[tuple[str, str]]) -> DecisionSummary:
    """rows: (type, status) of every decision."""
    rows = list(rows)

    def counts(kind: str | None) -> Counts:
        statuses = [status for type_, status in rows if kind in (None, type_)]
        return Counts(*(statuses.count(s) for s in ("approved", "rejected", "pending")))

    return DecisionSummary({kind: counts(kind) for kind in TYPES}, counts(None))


def weekly_summary(
    events: Iterable[tuple[str, UUID | None, datetime]], zone: ZoneInfo
) -> list[Week]:
    """events: (kind, account id, moment). Only approvals and rejections count.

    Weeks with neither are left out. Newest first. A deleted account (None) keeps its
    clicks but is not counted as an owner.
    """
    weeks: dict[date, list[tuple[str, UUID | None]]] = {}
    for kind, account_id, moment in events:
        if kind not in ("decision_approved", "decision_rejected"):
            continue
        day = moment.astimezone(zone).date()
        monday = date.fromisocalendar(day.isocalendar().year, day.isocalendar().week, 1)
        weeks.setdefault(monday, []).append((kind, account_id))
    result = []
    for monday, clicks in sorted(weeks.items(), reverse=True):
        approved = [account for kind, account in clicks if kind == "decision_approved"]
        year, number, _ = monday.isocalendar()
        result.append(
            Week(
                week=f"{year}-W{number:02d}",
                starts_on=monday,
                owners_approved=len(set(approved) - {None}),
                approved=len(approved),
                rejected=len(clicks) - len(approved),
            )
        )
    return result
