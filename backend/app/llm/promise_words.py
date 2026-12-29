"""Promise words (intent §10, "promising outcomes we cannot know"): a pure check that
every LLM text goes through, after the number check (app/llm/explain.py), and the
urgent-alert email too (app/alerts/urgent.py).

Built for the ad text (M-4.2, fix round 1); moved here from app/promote/ad_text.py
(final review I-3) so the decision explanations of every type use the same list.

A word list (Hebrew, English, Arabic) of stems, whole words and phrases, matched on
normalised text with Hebrew / Arabic prefix letters allowed (see PROMISE_STEMS). It
catches the common ways of promising an outcome ("promise", "guaranteed", "will earn",
"להבטיח", "מובטח", "يضمن", "نعدك"), not every possible wording.
"""

import re

# Promise words (fix round 1: forms and prefixes, not only fixed strings).
# The text is normalised first: lower case, Hebrew points and Arabic diacritics and
# tatweel removed, the Arabic hamza forms (أ إ آ ٱ) read as ا. Then each word is
# tried as it is and without up to 4 leading prefix letters (Hebrew ו ה ש ב ל כ מ;
# Arabic و ف ب ل ك س and the ا of ال), so "ומבטיח", "שמובטחת", "להבטיח" and
# "وبالمضمون" are all found.
# STEMS: a word (or the word without its prefixes) that STARTS with one of them.
PROMISE_STEMS: tuple[str, ...] = (
    # Hebrew: מובטח*, מבטיח*, הבטח* / הבטיח* (להבטיח), יבטיח, נבטיח, תבטיח, אבטיח, תרוויח*
    "מובטח",
    "מבטיח",
    "הבטח",
    "הבטיח",
    "יבטיח",
    "נבטיח",
    "תבטיח",
    "אבטיח",
    "תרוויח",
    "תרויח",
    # English: promise / promised / promises, guarantee / guaranteed / guarantees
    "promis",
    "guarante",
    # Arabic: يضمن / نضمن / تضمن / أضمن (guarantee), مضمون (guaranteed), ستربح (you will profit)
    "يضمن",
    "نضمن",
    "تضمن",
    "اضمن",
    "مضمون",
    "ستربح",
    "سيربح",
    "ستكسب",
)
# WORDS: matched only as whole words (short words that would also start other words).
PROMISE_WORDS: tuple[str, ...] = ("نعد", "نعدك", "نعدكم", "اعدك", "اعدكم")
# PHRASES: searched in the normalised text.
PROMISE_PHRASES: tuple[str, ...] = (
    r"\bwill (?:earn|make|increase|double|triple|sell|bring|boost)\b",
    r"\byou'?ll (?:earn|make|profit)\b",
    r"\brisk[- ]free\b",
    r"רווח(?:ים)? בטוח",
    r"מכירות בטוחות",
)
# "ضمان" (warranty) is NOT listed: "one-year warranty" is a fact, not an outcome.

_MARKS = re.compile("[\u0591-\u05c7\u064b-\u065f\u0670\u0640]")
_HAMZA = str.maketrans("أإآٱ", "اااا")
_PREFIX_LETTERS = set("והשבלכמ") | set("وفبلكسا")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def normalised(text: str) -> str:
    return _MARKS.sub("", text.lower()).translate(_HAMZA)


def _forms(word: str) -> list[str]:
    """The word, and the word without 1..4 leading prefix letters."""
    forms = [word]
    for cut in range(1, 5):
        if len(word) - cut < 3 or word[cut - 1] not in _PREFIX_LETTERS:
            break
        forms.append(word[cut:])
    return forms


def promise_words_in(text: str) -> list[str]:
    """Every promise stem, word or phrase found in `text` (each once, table order)."""
    clean = normalised(text)
    forms = {form for word in _WORD.findall(clean) for form in _forms(word)}
    found = [stem for stem in PROMISE_STEMS if any(f.startswith(stem) for f in forms)]
    found += [word for word in PROMISE_WORDS if word in forms]
    found += [phrase for phrase in PROMISE_PHRASES if re.search(phrase, clean)]
    return found


class PromiseWordsError(Exception):
    """A text promises an outcome. The message has the matched words (stems or
    patterns from the tables above), never the text, so logs stay short and clean."""

    def __init__(self, words: list[str]) -> None:
        self.words = words
        super().__init__(f"text has promise words: {words}")
