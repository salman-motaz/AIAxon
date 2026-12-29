"""Which of the store's variants is an invoice line about? Pure: no database.

Only a proposal: it pre-fills the product picker and is never confirmed by itself.
1. A variant's exact SKU written in the line.
2. Else the variant whose title words appear most in the line, at least half of them
   (Claude's call). "Title" = product title + variant title.
When two variants fit equally well (two sizes, a shared SKU) nothing is proposed: a
wrong pre-filled product is easier to confirm by mistake than an empty one.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from uuid import UUID

MIN_OVERLAP = 0.5
NO_VARIANT_TITLE = "Default Title"  # Shopify's name for a product without options


@dataclass(frozen=True)
class VariantName:
    variant_id: UUID
    product_title: str
    variant_title: str | None
    sku: str | None


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


# A SKU counts only when it is not part of a longer code: CHG-20 is not inside CHG-200.
CODE_CHARACTER = re.compile(r"[\w-]")


class Matcher:
    """The store's variants indexed once, so a long invoice on a big catalogue stays
    quick: SKUs are looked up in a dict, and only titles sharing a word are scored."""

    def __init__(self, variants: list[VariantName]) -> None:
        self.variants = variants
        self.by_sku: dict[str, list[UUID]] = defaultdict(list)
        self.title_sizes: list[int] = []
        self.by_word: dict[str, list[int]] = defaultdict(list)
        for index, v in enumerate(variants):
            if v.sku and v.sku.strip():
                self.by_sku[v.sku.strip().casefold()].append(v.variant_id)
            title = v.product_title
            if v.variant_title and v.variant_title != NO_VARIANT_TITLE:
                title = f"{title} {v.variant_title}"
            title_words = words(title)
            self.title_sizes.append(len(title_words))
            for word in title_words:
                self.by_word[word].append(index)
        self.longest_sku = max(map(len, self.by_sku), default=0)

    def skus_in(self, line: str) -> set[UUID]:
        """Every piece of the line that starts and ends at a code boundary, looked up."""
        inside = [bool(CODE_CHARACTER.match(c)) for c in line]
        starts = [i for i in range(len(line)) if i == 0 or not inside[i - 1]]
        ends = [j for j in range(1, len(line) + 1) if j == len(line) or not inside[j]]
        found: set[UUID] = set()
        for i in starts:
            for j in ends:
                if 0 < j - i <= self.longest_sku:
                    found.update(self.by_sku.get(line[i:j], ()))
        return found

    def match(self, line: str) -> UUID | None:
        by_sku = self.skus_in(line.casefold())
        if len(by_sku) == 1:
            return by_sku.pop()

        shared = Counter()
        for word in words(line):
            shared.update(self.by_word.get(word, ()))
        best, winners = (0.0, 0), []
        for index, found in shared.items():
            share = found / self.title_sizes[index]
            if share < MIN_OVERLAP:
                continue
            score = (share, found)  # higher share first, then more words found
            if score > best:
                best, winners = score, [index]
            elif score == best:
                winners.append(index)
        return self.variants[winners[0]].variant_id if len(winners) == 1 else None


def match_variant(line: str, variants: list[VariantName]) -> UUID | None:
    """One line. For many lines build the Matcher once."""
    return Matcher(variants).match(line)
