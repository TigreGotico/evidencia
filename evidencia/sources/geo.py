"""The places of a statistics source, found in a question."""
from __future__ import annotations

import re
import unicodedata

from evidencia.sources.text import fold


ISLANDS = r"\(R\.A\.[AM]\.\)"
# what tells two municipalities of one name apart, by the first digits of their code
APART = {"15": r"algarve|faro", "2": r"r\.a\.a\.|acores|sao miguel|sao jorge", "3": r"r\.a\.m\.|madeira"}
ALIASES = {"acores": "regiao autonoma dos acores", "madeira": "regiao autonoma da madeira",
           "portugal continental": "continente"}
NO_PLACE = {"total", "estrangeiro", "ignorado"}
WITH_PORTUGAL = r"\b(?:e|ou|com)\s+(?:(?:em|no|na)\s+)?(?:o |a )?(?:pais|portugal)\b|\bportugal (?:e|ou)\b"
# the words before a name that say what it is
LEVEL = re.compile(r"\b(freguesia|concelho|municipio|cidade|vila|regiao autonoma|regiao)"
                   r"(?: (?:de|do|da|dos))? $")


class Places:
    """The places of one indicator, from (code, level, name) rows. Counted from the country at level 1, levels 2 to
    4 are the regions, 5 the municipalities and 6 the parishes; some indicators put a total above the country."""

    def __init__(self, rows: list[tuple[str, int, str]]):
        self.names = {code: name for code, _, name in rows}
        self.levels: tuple[dict[str, list[tuple[str, str]]], ...] = ({}, {}, {})   # municipality, region, parish
        above = next((level for code, level, _ in rows if code == "PT"), 1) - 1
        for code, level, name in sorted(rows, key=lambda row: row[1]):
            level -= above
            if code == "PT" or fold(name) in NO_PLACE:
                continue
            found = self.levels[0 if level == 5 else 2 if level == 6 else 1]
            short = re.sub(ISLANDS, "", name).strip()
            entries = found.setdefault(fold(short), [])
            if level <= 4:      # a region at two levels is one region, taken at the lower one
                entries.clear()
            entries.append((code, short))

    def find(self, rest: str, question: str) -> tuple[tuple[str, ...] | None, str]:
        """The codes of the places that ``rest`` names, ("PT",) for none, and ``rest`` without them. None for a
        place that is one of two, or a place inside another. A name it does not have stays in ``rest``."""
        municipalities, regions, parishes = self.levels
        known = set(municipalities) | set(regions) | set(parishes) | {a for a, n in ALIASES.items() if n in regions}
        pattern = rf"(?<![\w-])(?:{'|'.join(map(re.escape, sorted(known, key=len, reverse=True)))})(?![\w-])"
        codes, spans, apart = [], [], []
        for m in re.finditer(pattern, rest) if known else ():
            if any(start <= m.start() < end for start, end in apart):
                continue
            name, level = m[0], LEVEL.search(rest, 0, m.start())
            word = level[1] if level else ""
            if word == "freguesia":
                entries = parishes.get(name, [])
            elif word.startswith("regiao"):
                entries = regions.get(ALIASES.get(name, name), [])
            elif word:
                entries = municipalities.get(name, [])
            else:
                entries = municipalities.get(name) or regions.get(ALIASES.get(name, name), [])
            written = question[m.start():m.end()]
            # a name written with accents is that name: "Lousã" is not "Lousa"
            if any(map(unicodedata.combining, unicodedata.normalize("NFD", written))) and name not in ALIASES:
                entries = [(code, spelt) for code, spelt in entries if spelt.casefold() == written.casefold()]
            if len(entries) > 1:
                told = []
                for code, spelt in entries:
                    words = next((w for prefix, w in APART.items() if code.startswith(prefix)), None)
                    if words and (hit := re.compile(
                            rf"\(?\b(?:(?:n[oa]s?|d[aeo]s?|em) )?(?:(?:distrito|ilha) de )?(?:{words})\)?"
                    ).search(rest, m.end())):
                        told.append((code, spelt, hit.span()))
                if len(told) != 1:
                    return None, rest
                apart.append(told[0][2])
                entries = [told[0][:2]]
            if entries:
                codes.append(entries[0][0])
                spans.append((level.start() if level else m.start(), m.end()))
        for (_, end), (start, _) in zip(spans, spans[1:]):
            if re.fullmatch(r"\s+(?:de|do|da)\s+", rest[end:start]):
                return None, rest       # a place inside another, such as the centre of a city
        for start, end in spans + apart:
            rest = rest[:start] + " " * (end - start) + rest[end:]
        if codes and re.search(WITH_PORTUGAL, rest):
            codes.append("PT")
        return tuple(dict.fromkeys(codes)) or ("PT",), rest
