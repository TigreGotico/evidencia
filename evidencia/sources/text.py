"""Text in Portuguese: folding, the names a question holds, and the forms of a passage."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import cache
from html import unescape
from importlib import resources


NAME = re.compile(r"[A-ZÀ-Ý][\w-]*(?:\s+(?:(?:d[aeo]s?)\s+)?[A-ZÀ-Ý][\w-]*)*")  # a run of capitalised words, joined by de, da, do and their plurals
# the text before the first word of a sentence: "", "Olá! ", "1. ", "Bom dia, " or "«"
SENTENCE_START = re.compile(r"(?:^|[.!?:;,\n-])[\s¿¡\"'«(]*$")


def fold(text: str) -> str:
    """The text in lower case and without accents: "Évora", "evora" and "ÉVORA" fold the same."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


@cache
def gazetteer() -> tuple[dict[str, str], re.Pattern]:
    """The places a question can name in lower case and without accents: each folded name with its spelling, and
    a pattern that finds them in a folded question, longest name first. A place that is also a common word, such
    as Tomar, is left out of the pattern: a question names it with a capital letter."""
    data = json.loads((resources.files("evidencia") / "locale" / "pt-places.json").read_text(encoding="utf-8"))
    spelling = {fold(name): name for name in data["names"]}
    common = {fold(word) for word in data["capitalised_only"]}
    keys = sorted((key for key in spelling if key not in common), key=len, reverse=True)
    return spelling, re.compile(rf"\b(?:{'|'.join(map(re.escape, keys))})\b")


def tails(name: str) -> list[str]:
    """The name, then each part of it after "de", "da" or "do": "Câmara Municipal de Vila Nova de Gaia" gives
    "Vila Nova de Gaia" and "Gaia" after it."""
    return [name] + [name[m.end():] for m in re.finditer(r"\s+d[aeo]s?\s+", name)]


class Asks:
    """The questions that a source is asked, as patterns on the folded question. A question is asked when it holds
    ``name``, an unambiguous name of the body or service, or a word of each of the two lists of a pair; a question
    that holds ``never`` is not."""

    def __init__(self, name: str = "", pairs: tuple[tuple[str, str], ...] = (), never: str = ""):
        def words(pattern):
            return re.compile(rf"\b(?:{pattern})(?!\w)")
        self.name = words(name) if name else None
        self.pairs = [(words(first), words(second)) for first, second in pairs]
        self.never = words(never) if never else None

    def __call__(self, asked: str) -> bool:
        if self.never and self.never.search(asked):
            return False
        return bool(self.name and self.name.search(asked)) or \
            any(first.search(asked) and second.search(asked) for first, second in self.pairs)


def plain(text: str) -> str:
    """Text without HTML tags or Markdown links, one paragraph per block."""
    text = unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)</p>|<br\s*/?>", "\n\n", text)))
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return "\n\n".join(" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip())


def number(value: float, decimals: int = 0) -> str:
    """A number in the pt-PT form: a space between thousands and a decimal comma."""
    return f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")
