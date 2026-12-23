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
# countries, their adjectives and large cities abroad, folded. Cuba is also a Portuguese municipality
FOREIGN = (r"brasil\w*|angola\w*|mocambi\w*|cabo.?verd\w*|guine\w*|timor\w*|sao tom\w*|santomense|macau|macaense|"
           r"espanha|espanhol\w*|(?<!vila )franca|frances\w*|alemanha|alema\w*|italia\w*|inglaterra|ingles\w*|reino unido|britanic\w*|"
           r"estados unidos|eua|american[oa]s?|suic\w*|belgica|belga\w*|holanda|holandes\w*|russia|russ[oa]s?|ucrania\w*|"
           r"china|chines\w*|japao|japones\w*|india|indian[oa]s?|argentin\w*|mexic\w*|venezuel\w*|polonia|polac\w*|"
           r"canada|canadian[oa]s?|australia\w*|austria\w*|suecia|suec[oa]s?|noruega|norueg\w+|dinamar\w+|finland\w+|irland\w+|"
           r"grecia|greg[oa]s?|turquia|turc[oa]s?|marroc\w+|marroqu\w+|argeli\w+|egito|egipc\w+|africa do sul|sul.african\w+|"
           r"chile\w*|colombi\w+|peru|peruan\w+|urugua\w+|paragua\w+|boliv\w+|equador\w*|coreia|corean\w+|israel\w*|"
           r"romenia|romen[oa]s?|bulgar\w+|hungr\w+|hungar\w+|chequia|chec[oa]s?|eslov\w+|croac\w+|servia|luxemburg\w+|"
           r"luanda|maputo|bissau|madrid|paris|londres|berlim|roma|washington|brasilia|sao paulo|rio de janeiro|onu")


def fold(text: str) -> str:
    """The text in lower case and without accents: "Évora", "evora" and "ÉVORA" fold the same."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


@cache
def common_places() -> frozenset[str]:
    """The folded names of places that are also common words or person names."""
    data = json.loads((resources.files("evidencia") / "locale" / "pt-places.json").read_text(encoding="utf-8"))
    return frozenset(map(fold, data["capitalised_only"]))


@cache
def gazetteer() -> tuple[dict[str, str], re.Pattern]:
    """The places a question can name in lower case and without accents: each folded name with its spelling, and
    a pattern that finds them in a folded question, longest name first. A place that is also a common word, such
    as Tomar, is left out of the pattern: a question names it with a capital letter."""
    data = json.loads((resources.files("evidencia") / "locale" / "pt-places.json").read_text(encoding="utf-8"))
    spelling = {fold(name): name for name in data["names"]}
    keys = sorted((key for key in spelling if key not in common_places()), key=len, reverse=True)
    return spelling, re.compile(rf"\b(?:{'|'.join(map(re.escape, keys))})\b")


def tails(name: str) -> list[str]:
    """The name, then each part of it after "de", "da" or "do": "Câmara Municipal de Vila Nova de Gaia" gives
    "Vila Nova de Gaia" and "Gaia" after it."""
    return [name] + [name[m.end():] for m in re.finditer(r"\s+d[aeo]s?\s+", name)]


def plain(text: str) -> str:
    """Text without HTML tags or Markdown links, one paragraph per block."""
    text = unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)</p>|<br\s*/?>", "\n\n", text)))
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return "\n\n".join(" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip())


def number(value: float, decimals: int = 0) -> str:
    """A number in the pt-PT form: a space between thousands and a decimal comma."""
    return f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")
