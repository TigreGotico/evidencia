"""What a question asks of a timetable: whether it asks for one, from where to where, and when.

Every function reads a question folded by ``fold``: lower case, without accents."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

DAY = 86_400
VEHICLE = (r"(?:comboios?|metro|autocarros?|carreiras?|barcos?|cacilheiros?|eletricos?|ferr(?:y|ies)|"
           r"alfas? pendular(?:es)?|intercidades|inter-?\s?regiona(?:l|is))")
LINE_OR_VEHICLE = rf"(?:{VEHICLE}|linhas?|regiona(?:l|is)|urbanos?|\d+e?)"
# a question about these is not answered by a timetable, whatever else it says
OTHER_SUBJECT = re.compile(r"\b(?:greves?|paralisacao|historia|inaugurad[oa]|construid[oa]|quanto custa|precos?|"
                           r"bilhetes?|passes?)\b")
TIMETABLE = tuple(re.compile(p) for p in (
    rf"\bproxim[oa]s? (?:(?:comboio )?(?:regiona(?:l|is)|urbanos?)|{VEHICLE}|partidas?|\d+e?)\b",
    r"\bpartidas?\b",
    rf"\ba que horas?\b.*\b(?:{VEHICLE}|linha|passam?|partem?|sai|saem|chegam?)\b",
    rf"\b(?:{VEHICLE})\b.*\ba que horas?\b",
    rf"\bhorarios? (?:d[eoa]s? )?(?:{VEHICLE}|linha|partida)\b",
    rf"\b(?:primeir|ultim)[oa]s? (?:hora d[eoa]s? )?(?:{VEHICLE}|servico|partida|\d+e?|regional|urbano)\b",
    r"\b(?:que|quais)(?: sao)?(?: as| os)? (?:linhas?|carreiras?|autocarros?|comboios?|barcos?)\b",
    r"\b(?:paragens|estacoes|apeadeiros) (?:d[oa] )?(?:linha|carreira|autocarro|eletrico)\b",
    rf"\b{LINE_OR_VEHICLE}(?: \w+){{0,2}} (?:passam?|param?) (?:em|na|no|por|pel[oa])\b",
    rf"\b(?:ha|tem|existem?) (?:(?:um|uma|algum|mais) )?(?:{VEHICLE})\b(?=.*\b(?:para|de|do|da|dos|em|no|na|hoje|"
    rf"amanha)\b)",
    rf"\b(?:{VEHICLE}|linha)\b.*\b(?:funcionam?|circulam?)\b",
))
NEXT = re.compile(r"\b(?:proxim[oa]s?|partidas?)\b")
LINES = re.compile(r"\b(?:que|quais)(?: sao)?(?: as| os)? (?:linhas?|carreiras?|autocarros?|comboios? (?:servem|param))\b|"
                   r"\blinhas (?:em|na|no|que)\b")
STOPS = re.compile(r"\b(?:paragens|estacoes|apeadeiros)\b")
ENDS = re.compile(r"\b(?:primeir|ultim)[oa]s?\b")
FIRST = re.compile(r"\bprimeir[oa]s?\b")
RUNS = re.compile(r"\b(?:funcionam?|circulam?|servico|ha|tem|existem?)\b")

# what stands before a stop that the question goes to, and before one that it leaves from
_PLACE = r"(?: (?:centro|cidade|vila)(?: (?:urbano|historico))?(?: d[eoa]s?)?)?(?: (?:estacao|paragem|apeadeiro)(?: d[eoa]s?)?)?$"
DESTINATION = re.compile(r"(?:^| )(?:para|pra|ate|ao|aos|a|destino|direcao|sentido|rumo)(?: (?:a|ao|o|os|as))?" + _PLACE)
ORIGIN = re.compile(r"(?:^| )(?:de|do|da|dos|das|desde|a partir d[eoa]|em|no|na|nos|nas|entre)" + _PLACE)
STATION_WORD = re.compile(r"(?:^| )(?:estacao|paragem|apeadeiro)(?: d[eoa]s?)?$")
# where the asker lives is not where the journey starts
HOME = re.compile(r"\b(?:sou|moro|vivo|trabalho|nasci|resido) (?:de|em|no|na)\b[^.;,?!]*")
ARROW = re.compile(r"\s[-–—]\s|\s*(?:->|→)\s*")
WORD = re.compile(r"\d+[:/]\d+(?:[:/]\d+)?|\w+|\||[.;?!,]")


def words_of(asked: str) -> list[str]:
    """The words and clause marks of a question, with "A - B" read as "A até B"."""
    return WORD.findall(ARROW.sub(" ate ", HOME.sub(" ", asked)))


def roles(words: list[str], spans: list[tuple[int, int, list[int]]]) -> tuple[list[int], list[int]] | None:
    """The stations the journey starts at and goes to, from the word before each stop the question names. None when
    two stops have no word that says which is which."""
    origin: list[int] = []
    destination: list[int] = []
    bare: list[list[int]] = []
    previous = None         # (end of the last stop, the list it went to)
    for start, end, stations in spans:
        before = " ".join(words[max(0, start - 7):start])
        if previous and words[previous[0]:start] in (["e"], ["ou"], [","]):
            target = destination if previous[1] is origin and "entre" in words[:start] else previous[1]
        elif DESTINATION.search(before):
            target = destination
        elif ORIGIN.search(before):
            target = origin
        else:
            target = None
            bare.append(stations)
        if target is not None:
            target += [s for s in stations if s not in target]
        previous = (end, target)
    if len(bare) == 1 and not origin:
        origin = bare[0]
    elif bare:
        return None
    return origin, destination


@dataclass
class When:
    """The days and the hours a question asks about, in seconds after midnight."""
    days: list[date] = field(default_factory=list)      # empty when the question names no day
    types: list[tuple[int, ...]] = field(default_factory=list)   # weekdays that stand for any such day
    after: int | None = None
    before: int | None = None
    at: bool = False        # "às 8": a time of day that has passed means the next one

    @property
    def said(self) -> bool:
        return bool(self.days or self.types or self.after is not None or self.before is not None)


MONTHS = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")
HOLIDAYS = ((r"(?:vespera|noite) de natal", 12, 24), (r"natal", 12, 25), (r"(?:vespera de ano novo|passagem de ano)", 12, 31),
            (r"(?:dia de )?ano novo", 1, 1), (r"dia da liberdade", 4, 25), (r"dia do trabalhador", 5, 1),
            (r"dia de portugal", 6, 10))
NAMES = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
WEEKDAY = re.compile(r"\b(?:(aos|as|a|todos os|todas as|nos|nas) )?(segunda|terca|quarta|quinta|sexta|sabado|domingo)(s?)"
                     r"(?:[- ]feira(s?))?\b")
# the past, and days that no rule here can place in the calendar
UNSUPPORTED = re.compile(r"\b(?:ontem|anteontem|passad[oa]s?|partiu|saiu|passou|chegou|feriados?|ferias|pascoa|carnaval|"
                         r"sexta[- ]feira santa|daqui a|semana que vem|proxima semana|proximo mes)\b")
CLOCK = (r"(?:(\d{1,2})(?: ?h ?(\d\d)?\b|:(\d\d)| horas?(?: e (meia|\d\d))?)|(meio[- ]dia|meia[- ]noite))"
         r"(?: (?:da|de) (manha|tarde|noite|madrugada))?")
BARE_HOUR = r"(\d{1,2})(?: (?:da|de) (manha|tarde|noite|madrugada))?\b"
AFTER = r"(?:depois d(?:as|a|o)|apos(?: as| o)?|a partir d(?:as|a|o)|desde (?:as|o))"
BEFORE = r"(?:antes d(?:as|a|o)|ate (?:as|a|ao))"
AT = r"(?:as|a|ao|pelas|(?:por|a) volta d(?:as|a|o))"
PERIODS = ((r"(?:de |pela |na )?madrugada", 0, 6), (r"(?:de|pela|na|esta) manha", 6, 12),
           (r"(?:a|de|pela|na|esta) tarde", 12, 20), (r"(?:a|de|pela|na|esta) noite", 19, 28))
# a word of a day or a time that is left after all that is understood was taken out
LEFT = re.compile(rf"\b(?:\d{{1,2}} ?h(?:\d\d)?|\d{{1,2}}[:/]\d\d|horas?|minutos?|dias?|semanas?|mes|meses|ano|depois|"
                  rf"antes|apos|cedo|tarde|noite|manha|madrugada|meia|meio|{'|'.join(MONTHS)})\b")


def seconds(match: tuple[str | None, ...]) -> int:
    hour, after_h, after_colon, after_words, word, part = match
    if word:
        return DAY if "noite" in word else 12 * 3600
    minutes = 30 if after_words == "meia" else int(after_h or after_colon or after_words or 0)
    hour = int(hour)
    if part in ("tarde", "noite") and hour <= 12:
        hour += 12
    return hour * 3600 + minutes * 60


def when(text: str, today: date) -> When | None:
    """The days and hours of ``text``, or None when it names a day or a time that cannot be honoured."""
    text = re.sub(r"\b(?:bom dia|boa tarde|boa noite)\b|\ba que horas?\b|\bque horas\b|\b(?:primeira|ultima) hora\b",
                  " ", text)
    if UNSUPPORTED.search(text):
        return None
    found = When()

    def take(pattern: str, read) -> None:
        nonlocal text
        for match in re.finditer(pattern, text):
            read(match)
        text = re.sub(pattern, " ", text)

    def on(month: int, day: int, year: str | None = None):
        picked = date(int(year) if year else today.year, month, day)
        found.days.append(picked if year or picked >= today else picked.replace(year=today.year + 1))

    def day_of_month(number: int):
        picked = next(d for i in range(62) if (d := today + timedelta(i)).day == number)
        found.days.append(picked)

    try:
        take(r"\bdepois de amanha\b", lambda m: found.days.append(today + timedelta(2)))
        take(r"\bamanha\b", lambda m: found.days.append(today + timedelta(1)))
        take(r"\bhoje\b", lambda m: found.days.append(today))
        take(r"\b(?:agora|neste momento)\b", lambda m: None)
        take(rf"\b(?:dia )?(\d{{1,2}})(?:o)? de ({'|'.join(MONTHS)})(?: de (\d{{4}}))?\b",
             lambda m: on(MONTHS.index(m[2]) + 1, int(m[1]), m[3]))
        take(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", lambda m: on(int(m[2]), int(m[1]), m[3]))
        take(r"\bdia (\d{1,2})\b", lambda m: day_of_month(int(m[1])))
        for pattern, month, day in HOLIDAYS:
            take(rf"\b(?:(?:no|na|ao|em) )?(?:dia (?:de )?)?{pattern}\b", lambda m, mo=month, d=day: on(mo, d))
        take(r"\bfins de semana\b", lambda m: found.types.extend([(5,), (6,)]))
        take(r"\bfim de semana\b", lambda m: found.days.extend(
            next(d for i in range(7) if (d := today + timedelta(i)).weekday() == w) for w in (5, 6)))
        take(r"\bdias? (?:uteis|util|de semana)\b", lambda m: found.types.append((0, 1, 2, 3, 4)))

        def weekday(m):
            number = NAMES.index(m[2])
            if m[1] or m[3] or m[4]:
                found.types.append((number,))
            else:
                found.days.append(next(d for i in range(7) if (d := today + timedelta(i)).weekday() == number))

        take(WEEKDAY.pattern, weekday)

        def between(m):
            found.after, found.before = seconds(m.groups()[:6]), seconds(m.groups()[6:])

        take(rf"\bentre (?:as |o )?{CLOCK} e (?:as |o )?{CLOCK}", between)

        def bound(name):
            def read(m):
                groups = m.groups()
                value = seconds(groups) if len(groups) == 6 else seconds((groups[0], None, None, None, None, groups[1]))
                if name == "at":
                    found.after, found.at = value, True
                else:
                    setattr(found, name, value)
            return read

        for name, lead in (("after", AFTER), ("before", BEFORE), ("at", AT)):
            take(rf"\b{lead} {CLOCK}", bound(name))
        for name, lead in (("after", AFTER), ("before", BEFORE), ("at", r"(?:as|pelas)")):
            take(rf"\b{lead} {BARE_HOUR}", bound(name))
        take(rf"\b{CLOCK}", bound("at"))
        for pattern, start, end in PERIODS:
            def period(m, start=start, end=end):
                if found.after is None and found.before is None:
                    found.after, found.before = start * 3600, end * 3600

            take(rf"\b{pattern}\b", period)
    except (ValueError, StopIteration):
        return None         # "31 de abril"
    if LEFT.search(text):
        return None
    found.days = list(dict.fromkeys(found.days))
    return found
