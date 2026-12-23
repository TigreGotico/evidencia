"""Scheduled departures and lines from the static GTFS feeds of Portuguese transport operators."""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import threading
import time
import zipfile
from array import array
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.breaker import BREAKER_PAUSE
from evidencia.sources.errors import SourceFault, SourceLoading, classify
from evidencia.sources.gtfs_question import (DAY, ENDS, FIRST, LINES, NEXT, OTHER_SUBJECT, RUNS, STATION_WORD, STOPS,
                                             TIMETABLE, VEHICLE, When, roles, when, words_of)
from evidencia.sources.http import read
from evidencia.sources.text import fold


LOG = logging.getLogger("evidencia")


SHOWN = 5                       # next departures named
CANDIDATES = 8                  # stops named for an ambiguous name
LISTED_CHARS = 1_200            # a long list is split, so that each passage keeps the words "horário programado"
OVERNIGHT = 4 * 3600            # how long past midnight the service of a named day is still listed
ZONES = ("Europe/Lisbon", "Atlantic/Madeira", "Atlantic/Azores")
NO_TIME = (1 << 20) - 1         # a call with no time of its own
MASK = NO_TIME
DROPPED = frozenset("de do da dos das estacao apeadeiro paragem".split())
SHORT = {"hosp": "hospital", "av": "avenida", "r": "rua", "pc": "praca", "estr": "estrada", "sta": "santa", "sto": "santo", "s": "sao"}
# words that many stop names share, and words of the question: none of them alone is part of a stop name
GENERIC = frozenset("""rua avenida praca largo estrada escola centro terminal cais santa santo sao bairro quinta parque
    hospital mercado igreja linha linhas metro comboio comboios autocarro autocarros barco barcos partida partidas
    proximo proxima proximos proximas hoje amanha sabado domingo dia util primeiro primeira ultimo ultima horario
    horarios horas hora tarde noite manha natal meio meia fim semana feira""".split())
# words that follow "de", "em" or "para" and name no place
NOT_PLACES = GENERIC | frozenset("""ir apanhar chegar ver direto direta ligacao chegada destino servico regional urbano
    carreira carreiras eletrico cacilheiro estacao paragem apeadeiro pe ja""".split())
# GTFS route_type of the vehicle a question names, with the extended types folded to the basic ones
MODES = {r"\b(?:comboios?|alfas? pendular(?:es)?|intercidades)\b": {2}, r"\bmetro\b": {0, 1},
         r"\bautocarros?\b": {3}, r"\b(?:barcos?|cacilheiros?)\b": {4}, r"\beletricos?\b": {0, 3}}
EXTENDED = {1: 2, 2: 3, 4: 1, 7: 3, 8: 3, 9: 0, 10: 4, 12: 4}
# a line is named after the word for one, or as a bare number: "o próximo 728", "as partidas do 205"
LINE = re.compile(r"\b(linhas?|carreiras?|autocarros?|eletricos?|barcos?|comboios?|"
                  r"(?:proxim[oa]s?|primeir[oa]s?|ultim[oa]s?|d[oa]|o)(?=\s+\d{2,}[a-np-z]?\b(?!\s*(?:h\b|:|/|"
                  r"comboios|autocarros|minutos|horas|de (?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|"
                  r"setembro|outubro|novembro|dezembro)))))\s+"
                  r"(?:(?:numero|n\.?\s*[oº]?)\s+)?(\w+)")
PLACE_AFTER = re.compile(r"\b(?:de|do|da|desde|em|no|na|para|ate)\s+(?:(?:o|a|os|as|ao)\s+)?([a-z]\w*)")
TOWARDS = re.compile(r"\b(?:para|pra|ate|destino a|direcao a|direcao ao)\s+(?:(?:o|a|os|as|ao)\s+)?([a-z]\w*)")
# what is left of a question that is only two stops
BARE = re.compile(r"(?:(?:de|do|da|dos|das|a|ao|as|aos|para|ate|entre|e|o|os)\b|[|.;?!,]|\s)+")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def tokens(text: str) -> list[str]:
    """The words of a stop name or of a question, as both are compared."""
    words = (SHORT.get(w, w) for w in re.findall(r"\w+|\|", fold(text)))
    return [w for w in words if w not in DROPPED]


def clock(seconds: int) -> str:
    """A GTFS time, which passes 24:00:00 after midnight, as the clock shows it."""
    return f"{seconds // 3600 % 24:02d}:{seconds // 60 % 60:02d}" + (" (do dia seguinte)" if seconds >= DAY else "")


@dataclass
class Index:
    """One feed. ``calls`` holds the stops of each trip in the order of ``stop_sequence``, each as
    ``station << 42 | arrival << 22 | departure << 2 | no_pickup << 1 | no_drop_off``. A departure of a station is
    ``departure << 40 | trip << 16 | position``, sorted."""
    start: str = ""             # first and last day of the feed, as YYYYMMDD
    end: str = ""
    zone: str = ""
    names: list[str] = field(default_factory=list)          # by station
    keys: list[tuple[str, ...]] = field(default_factory=list)
    words: dict[str, set[int]] = field(default_factory=dict)  # word -> stations
    departures: list[array] = field(default_factory=list)   # by station
    serving: list[set[int]] = field(default_factory=list)   # by station, the routes that call there
    routes: list[tuple[str, str, int]] = field(default_factory=list)    # short name, long name, type
    # by trip
    route: array = field(default_factory=lambda: array("I"))
    service: list[str] = field(default_factory=list)
    headsign: list[str] = field(default_factory=list)
    calls: list[array] = field(default_factory=list)
    patterns: dict[int, dict[str, list[int]]] = field(default_factory=dict)     # route -> headsign -> stations
    calendar: list[tuple[str, int, str, str]] = field(default_factory=list)     # service, weekday bits, from, to
    exceptions: dict[str, dict[str, str]] = field(default_factory=dict)         # date -> service -> 1 adds, 2 removes

    def covers(self, day: date) -> bool:
        return self.start <= f"{day:%Y%m%d}" <= self.end

    def services(self, day: date) -> set[str]:
        if not self.covers(day):
            return set()
        key = f"{day:%Y%m%d}"
        active = {s for s, days, start, end in self.calendar if start <= key <= end and days >> day.weekday() & 1}
        for service, kind in self.exceptions.get(key, {}).items():
            if kind == "1":
                active.add(service)
            else:
                active.discard(service)
        return active

    def label(self, route: int) -> str:
        short, long, _ = self.routes[route]
        long = long.strip(" -")
        return f"{short} ({long})" if short and long else short or long

    def reach(self, trip: int, position: int, targets: set[int]) -> tuple[int, int] | None:
        """The first call at one of ``targets`` after ``position`` where a rider can leave, as (arrival, station)."""
        for value in self.calls[trip][position + 1:]:
            if value >> 42 in targets and not value & 1:
                return value >> 22 & MASK, value >> 42
        return None


def parse(data: bytes, max_unzipped: int) -> Index:
    """The index of a GTFS zip. ``stop_times.txt`` is read row by row, because it can be hundreds of megabytes."""
    index = Index()
    with zipfile.ZipFile(io.BytesIO(data)) as feed:
        members = set(feed.namelist())
        if (size := sum(info.file_size for info in feed.infolist())) > max_unzipped:
            raise ValueError(f"the feed unpacks to {size} bytes, more than {max_unzipped}")

        def rows(member: str, required: bool = True):
            if member not in members and not required:
                return
            with feed.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, "utf-8-sig", newline=""))
                header = [h.strip() for h in next(reader)]
                for row in reader:
                    if row:
                        yield dict(zip(header, row))

        if next(rows("frequencies.txt", required=False), None):
            raise ValueError("the feed gives headways in frequencies.txt, which is not supported")
        zones = {row["agency_timezone"].strip() for row in rows("agency.txt")}
        if len(zones) != 1 or not zones <= set(ZONES):
            raise ValueError(f"agency_timezone must be one of {ZONES}, got {sorted(zones)}")
        index.zone = zones.pop()

        routes = {}
        for row in rows("routes.txt"):
            kind = int(row["route_type"])
            routes[row["route_id"]] = len(index.routes)
            index.routes.append((row.get("route_short_name", "").strip(), row.get("route_long_name", "").strip(),
                                 EXTENDED.get(kind // 100, kind) if kind >= 100 else kind))

        stops = {row["stop_id"]: (row.get("stop_name", "").strip(), row.get("parent_station", "")) for row in
                 rows("stops.txt")}
        stations: dict[tuple[str, ...], int] = {}
        station_of = {}
        for stop, (name, parent) in stops.items():
            name = stops.get(parent, (name, ""))[0]
            key = tuple(tokens(name))
            if not key:
                continue
            if key not in stations:
                stations[key] = len(index.names)
                index.names.append(name)
                index.keys.append(key)
                index.departures.append(array("Q"))
                index.serving.append(set())
                for word in key:
                    index.words.setdefault(word, set()).add(stations[key])
            station_of[stop] = stations[key]

        trips = {}
        for row in rows("trips.txt"):
            trips[row["trip_id"]] = len(index.service)
            index.route.append(routes[row["route_id"]])
            index.service.append(row["service_id"])
            index.headsign.append(row.get("trip_headsign", "").strip())
        # pairs of (sequence, station) and the times and flags, in the order of the file
        visited: list[array] = [array("Q") for _ in trips]

        with feed.open("stop_times.txt") as raw:
            reader = csv.reader(io.TextIOWrapper(raw, "utf-8-sig", newline=""))
            header = [h.strip() for h in next(reader)]
            at = {name: header.index(name) for name in ("trip_id", "stop_id", "stop_sequence", "departure_time")}
            arrival, pickup, drop_off = (header.index(name) if name in header else None
                                         for name in ("arrival_time", "pickup_type", "drop_off_type"))
            times: dict[str, int] = {"": NO_TIME}

            def read_time(text: str) -> int:
                if (value := times.get(text)) is None:
                    h, m, s = text.split(":")
                    value = times[text] = int(h) * 3600 + int(m) * 60 + int(s)
                return value

            for row in reader:
                if not row:
                    continue
                trip, station = trips.get(row[at["trip_id"]]), station_of.get(row[at["stop_id"]])
                if trip is None or station is None:
                    continue
                leaves = read_time(row[at["departure_time"]])
                arrives = read_time(row[arrival]) if arrival is not None else leaves
                flags = 0
                if pickup is not None and row[pickup] == "1":
                    flags = 2
                if drop_off is not None and row[drop_off] == "1":
                    flags |= 1
                visited[trip].append(int(row[at["stop_sequence"]]) << 32 | station)
                visited[trip].append((arrives if arrives != NO_TIME else leaves) << 22 |
                                     (leaves if leaves != NO_TIME else arrives) << 2 | flags)

        for trip, stopped in enumerate(visited):
            ordered = sorted(zip(stopped[::2], stopped[1::2]))
            calls = array("Q", ((first & 0xffffffff) << 42 | second for first, second in ordered))
            index.calls.append(calls)
            visited[trip] = array("Q")
            if not calls:
                continue
            route = index.route[trip]
            headsign = index.headsign[trip] or index.names[calls[-1] >> 42]
            index.headsign[trip] = headsign
            known = index.patterns.setdefault(route, {})
            if len(calls) > len(known.get(headsign, ())):
                known[headsign] = [value >> 42 for value in calls]
            for position, value in enumerate(calls):
                station, leaves = value >> 42, value >> 2 & MASK
                index.serving[station].add(route)
                # the last call of a trip is an arrival only
                if position < len(calls) - 1 and leaves != NO_TIME and not value & 2:
                    index.departures[station].append(leaves << 40 | trip << 16 | position)
        for station, departures in enumerate(index.departures):
            index.departures[station] = array("Q", sorted(departures))

        days = []
        for row in rows("calendar.txt", required="calendar_dates.txt" not in members):
            bits = sum(1 << i for i, day in enumerate(WEEKDAYS) if row[day] == "1")
            index.calendar.append((row["service_id"], bits, row["start_date"], row["end_date"]))
            days += [row["start_date"], row["end_date"]]
        for row in rows("calendar_dates.txt", required=False):
            index.exceptions.setdefault(row["date"], {})[row["service_id"]] = row["exception_type"]
        days += list(index.exceptions)
        info = next(rows("feed_info.txt", required=False), {})
        index.start = info.get("feed_start_date") or min(days)
        index.end = info.get("feed_end_date") or max(days)
    return index


class Gtfs(RemoteSource):
    """The scheduled times of one operator, from its static GTFS feed. ``feed`` makes the class of an operator."""
    commercial = False
    feed_url = ""
    operator = ""
    attribution = ""
    timetable = ""                      # the operator's own page of times, cited when the feed has expired
    aliases: tuple[str, ...] = ()       # folded names by which a question names the operator
    # (pattern, route_short_name, opens) of a service people call by name; one that opens needs no transport word
    services: tuple[tuple[str, str, bool], ...] = ()
    download_timeout = 60.0             # seconds for the whole feed
    max_unzipped = 100_000_000          # the members of the zip together, unpacked
    excludes: tuple[str, ...] = ()      # folded names of another operator that hold one of the aliases
    cache_ttl = 60.0                    # the next departure of a question changes every minute
    data_dir: str | None = None         # keeps the zip, so that a restart asks only whether it changed
    now = staticmethod(time.time)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout = max(self.timeout, self.download_timeout)
        self._built: tuple[float, Index] | None = None     # (fresh until, index)
        self._failed: Exception | None = None              # why the last build failed
        self._retry_at = 0.0
        self._next: tuple[Index, bytes, dict | None] | None = None   # a release that has not started
        self._worker: threading.Thread | None = None
        self._build_lock = threading.Lock()

    @property
    def index(self) -> Index:
        """The index of the feed. It is built in the background, and an old one answers while its successor is
        built. SourceLoading until there is one; a SourceFault when the feed could not be used."""
        with self._build_lock:
            self._start()
            if self._built:
                return self._built[1]
            if isinstance(self._failed, SourceFault) and not self._worker.is_alive():
                raise self._failed.with_traceback(None)
            raise SourceLoading(f"{self.name}: a carregar horários")

    def preload(self):
        """Start the build at service start when the data directory already holds the zip."""
        if self.data_dir and (Path(self.data_dir) / "gtfs" / f"{self.name}.zip").exists():
            with self._build_lock:
                self._start()

    def _start(self):
        """Start one build when there is no fresh index and none is running. Called with the lock held."""
        now = time.monotonic()
        if (not self._built or now >= self._built[0]) and now >= self._retry_at \
                and not (self._worker and self._worker.is_alive()):
            self._worker = threading.Thread(target=self._background, name=f"gtfs-{self.name}", daemon=True)
            self._worker.start()

    def _background(self):
        try:
            index = self.build()
        except Exception as e:
            error = classify(self.name, e)
            if isinstance(error, SourceFault):
                self._breaker.faulted(error)
            else:
                self._breaker.noted(e)
            LOG.warning("%s: cannot build the index (%s)", self.name, e)
            with self._build_lock:
                self._failed, self._retry_at = error, time.monotonic() + BREAKER_PAUSE
            return
        # read again when the feed ends, though not more than once an hour
        left = datetime.strptime(index.end, "%Y%m%d").replace(tzinfo=ZoneInfo(index.zone)).timestamp() + DAY - self.now()
        with self._build_lock:
            self._built = (time.monotonic() + min(self.lists_ttl, max(3600.0, left)), index)
            self._failed = None

    def build(self) -> Index:
        url = self.feed_url
        if "/api/3/action/package_show" in url:     # a CKAN dataset: its last zip is the latest release
            url = [r["url"] for r in self.get_json(url)["result"]["resources"] if r["url"].lower().endswith(".zip")][-1]
        data, meta, cached = self.download(url)
        try:
            index = self.parse(data)
        except ValueError:
            if not cached:
                raise
            LOG.warning("%s: the zip on disk cannot be used; downloading it again", self.name)
            self.forget()
            data, meta, cached = self.download(url)
            index = self.parse(data)
        # written after the parse, so a corrupt reply does not replace a good zip
        today = f"{datetime.fromtimestamp(self.now(), ZoneInfo(index.zone)):%Y%m%d}"
        if index.start <= today:
            self.keep("", data, meta)
            self.drop_next()
            return index
        # a release that has not started does not replace a copy that covers today
        pending = self._next or self.read_next()
        if pending and pending[0].start <= today:
            current, *kept = pending
            self.keep("", *kept)
            self.drop_next()
            pending = None
        else:
            current = self.current()
        if not current or not current.start <= today <= current.end:
            self.keep("", data, meta)
            return index
        if not pending:
            pending = index, data, meta
            self.keep(".next", data, meta)
        self._next = pending
        return current

    def current(self) -> Index | None:
        """The index in use: the one that answers, or the one of the zip on disk."""
        if self._built:
            return self._built[1]
        try:
            return self.parse((Path(self.data_dir) / "gtfs" / f"{self.name}.zip").read_bytes()) if self.data_dir else None
        except (OSError, ValueError):
            return None

    def read_next(self) -> tuple[Index, bytes, dict] | None:
        """The release that waits on disk for its first day."""
        if not self.data_dir:
            return None
        path = Path(self.data_dir) / "gtfs" / f"{self.name}.next"
        try:
            data = path.with_name(path.name + ".zip").read_bytes()
            return self.parse(data), data, json.loads(path.with_name(path.name + ".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def keep(self, stage: str, data: bytes, meta: dict | None):
        """Write a zip and what was said of it to the data directory, when it is new and there is one."""
        if meta is None or not self.data_dir:
            return
        try:
            folder = Path(self.data_dir) / "gtfs"
            folder.mkdir(parents=True, exist_ok=True)
            temporary = folder / f"{self.name}.{os.getpid()}.tmp"
            for suffix, content in ((".zip", data), (".json", json.dumps(meta).encode())):
                temporary.write_bytes(content)
                os.replace(temporary, folder / f"{self.name}{stage}{suffix}")
        except OSError as e:
            LOG.warning("%s: cannot keep the zip (%s)", self.name, e)

    def drop_next(self):
        self._next = None
        if self.data_dir:
            for suffix in (".zip", ".json"):
                try:
                    (Path(self.data_dir) / "gtfs" / f"{self.name}.next{suffix}").unlink(missing_ok=True)
                except OSError as e:
                    LOG.warning("%s: cannot remove the waiting zip (%s)", self.name, e)

    def parse(self, data: bytes) -> Index:
        try:
            return parse(data, self.max_unzipped)
        except Exception as e:      # whatever is wrong with the file is a fault, never an outage
            raise ValueError(f"{type(e).__name__}: {e}") from e

    def forget(self):
        for suffix in (".zip", ".json"):
            (Path(self.data_dir) / "gtfs" / f"{self.name}{suffix}").unlink(missing_ok=True)

    def download(self, url: str) -> tuple[bytes, dict | None, bool]:
        """The zip, what to keep with it when it is new and the service has a data directory, and whether it came
        from that directory."""
        cached = Path(self.data_dir) / "gtfs" / f"{self.name}.zip" if self.data_dir else None
        headers = {}
        if cached and cached.exists():
            try:
                meta = json.loads(cached.with_suffix(".json").read_text(encoding="utf-8"))
                if meta["url"] == url:
                    headers = {k: v for k, v in (("If-None-Match", meta["etag"]),
                                                 ("If-Modified-Since", meta["modified"])) if v}
            except (OSError, ValueError, KeyError, TypeError):
                self.forget()
        replies = []

        def send(address, **kwargs):
            replies.append(self.http.get(address, headers=headers, **kwargs))
            return replies[-1]

        try:
            data = read(self, send, url)
        except requests.RequestException as e:
            if "curl: (63)" in str(e):      # the cap of the session, which curl applies before evidencia reads
                raise ValueError(f"the feed is larger than the cap of the session: {e}") from e
            raise
        if replies[-1].status_code == 304:
            return cached.read_bytes(), None, True
        if len(data) >= self.max_bytes:
            raise ValueError(f"the feed is larger than {self.max_bytes} bytes")
        if not cached:
            return data, None, False
        got = replies[-1].headers
        return data, {"url": url, "etag": got.get("ETag"), "modified": got.get("Last-Modified")}, False

    def fetch(self, question: str) -> list[Document]:
        asked = fold(question)
        if OTHER_SUBJECT.search(asked) or any(other in asked for other in self.excludes):
            return []
        named = [a for a in self.aliases if re.search(rf"\b{re.escape(a)}\b", asked)]
        called = [(pattern, short) for pattern, short, _ in self.services if re.search(pattern, asked)]
        intent = any(p.search(asked) for p in TIMETABLE)
        # "comboio de A a B", or "de A a B" alone, asks by naming two stops, which only the index can tell
        between = re.search(rf"\b{VEHICLE}\b", asked) or named
        if not intent and not (between and re.search(r"\b(?:de|do|da|entre|para|ate)\b|\s[-–—]\s|->|→", asked)
                               or re.match(r"\s*(?:de|do|da|entre)\b|.+\s(?:[-–—]|->|→)\s", asked)):
            return []
        index = self.index
        modes = {m for pattern, found in MODES.items() if re.search(pattern, asked) for m in found}
        if modes and not named and not modes & {kind for *_, kind in index.routes}:
            return []

        for alias in named:
            asked = re.sub(rf"\b{re.escape(alias)}\b", "|", asked)
        lines: set[int] = set()
        for pattern, short in called:
            if re.search(pattern, asked):       # "interregional" has been taken out before "regional" is read
                lines |= {r for r, route in enumerate(index.routes) if route[0] == short}
                asked = re.sub(pattern, " | ", asked)
        for match in reversed(list(LINE.finditer(asked))):
            word, name = match[1], match[2]
            strict = not word.startswith(("barco", "comboio"))
            if not strict and (len(name) < 2 or name in self.stopwords):
                continue
            names = {name, f"{name}e"} if word.startswith("eletrico") else {name}       # tram 28 is "28E"
            found = {r for r, (short, long, _) in enumerate(index.routes)
                     if names & {fold(short), fold(long), fold(short).split(" ")[-1]}}
            if found:
                lines |= found
                asked = asked[:match.start(2)] + "|" + asked[match.end(2):]
            elif re.fullmatch(r"\d+[a-gi-z]?", name) and (strict or word.startswith("comboio")):
                return [self.no_line(name)] if intent else []
            elif word == "linha" and name not in NOT_PLACES and name not in self.stopwords:
                return [self.no_line(name)] if intent else []
        if re.search(r"\blinha d[eoa]s? (?!comboio|metro|autocarro)\w+", asked):
            return []       # "a linha de Sintra": no feed names its lines so

        words = words_of(asked)
        spans = [(start, end, self.best(index, matches, lines))
                 for start, end, matches in self.stations(index, words, bool(named))]
        placed = roles(words, spans)
        if placed is None:
            return []
        origin, destination = placed
        rest = list(words)
        for start, end, _ in spans:
            rest[start:end] = ["|"] * (end - start)
        rest = " ".join(rest)
        journey = origin and destination and (between or BARE.fullmatch(rest))
        if not intent and not journey:
            return []

        now = datetime.fromtimestamp(self.now(), ZoneInfo(index.zone))
        asks = when(rest, now.date())
        if asks is None:
            return []
        unknown = [w for w in PLACE_AFTER.findall(rest) if w not in NOT_PLACES and w not in self.stopwords
                   and not re.search(rf"^{VEHICLE}$", w) and w not in ("que", "onde")]
        nowhere = [w for w in TOWARDS.findall(rest) if w in unknown]
        lists_lines = LINES.search(asked)
        if lists_lines:
            origin, destination = origin or destination, destination if origin else []
        if nowhere and not destination and (origin or lines):
            return [self.not_served(nowhere[0], question)]
        if lines and not lists_lines:
            for asked_for in (origin, destination):
                if asked_for and not any(index.serving[s] & lines for s in asked_for):
                    return [self.not_on_line(index, asked_for, lines)]
        if len(origin) > 1:
            if not lines or lists_lines:
                return [self.candidates(index, origin)]
            # the lines call at several stops of that name: each one is answered, by its own name
            docs = []
            for station in origin[:CANDIDATES]:
                if ENDS.search(asked):
                    docs += self.ends(index, asks, now, lines, station, destination)
                else:
                    docs += self.departures(index, asks, now, station, destination, lines)
            return docs + ([self.candidates(index, origin)] if len(origin) > CANDIDATES else [])
        station = origin[0] if origin else None

        if station is None and unknown:
            return []       # a place this operator does not have, so the answer would be to another question
        if station is not None:
            if lists_lines:
                return self.at_today(asks, now, self.lines_of(index, station, set(destination), now))
            if ENDS.search(asked):
                return self.ends(index, asks, now, lines, station, destination)
            return self.departures(index, asks, now, station, destination, lines)
        if called and lines and (destination or NEXT.search(asked)) and not ENDS.search(asked):
            return self.departures(index, asks, now, None, destination, lines)
        if lines:
            docs = []
            if not ENDS.search(asked) and (STOPS.search(asked) or not RUNS.search(asked) and not asks.said):
                docs += self.at_today(asks, now, self.stops_of(index, lines, now))
            if not STOPS.search(asked):
                docs += self.ends(index, asks, now, lines, None, destination)
            return docs
        if named and not destination and RUNS.search(asked):
            if asks.after is not None or asks.before is not None:
                return []
            return [self.service(index, day, now) for day in self.days(index, asks, now)]
        return []

    def stations(self, index: Index, words: list[str], named: bool) -> list[tuple[int, int, dict[int, tuple]]]:
        """The stops that the question names, as (first word, past the last word, how well each station matches), in
        order. A whole name beats a part of one, and the longer part beats the shorter."""
        kept = [(SHORT.get(w, w), i) for i, w in enumerate(words) if w not in DROPPED and w not in ".;?!,"]
        said = [w for w, _ in kept]
        spans: dict[tuple[int, int], dict[int, tuple]] = {}
        for station in set().union(*(index.words.get(w, ()) for w in said)):
            key = index.keys[station]
            for i in range(len(said)):
                for j in range(len(key)):
                    n = 0
                    while i + n < len(said) and j + n < len(key) and said[i + n] == key[j + n]:
                        n += 1
                    run = said[i:i + n]
                    whole = n == len(key)
                    if not n or not whole and not any(w not in GENERIC and w not in self.stopwords and len(w) > 3 - (n > 1)
                                                      for w in run):
                        continue
                    if whole and n == 1 and (run[0] in self.stopwords or run[0] in GENERIC):
                        # a stop named by a common word: the question says it is one, or names the operator
                        before = " ".join(words[:kept[i][1]])
                        if not (STATION_WORD.search(before) or named and re.search(r"\b(?:no|na|em|de|do|da|para)$", before)):
                            continue
                    score = (n, whole, j == 0)
                    at = spans.setdefault((i, i + n), {})
                    at[station] = max(score, at.get(station, score))
        best = {span: max(found.values()) for span, found in spans.items()}
        taken: set[int] = set()
        chosen = []
        for start, end in sorted(spans, key=lambda s: (best[s], -s[0]), reverse=True):
            if taken & set(range(start, end)):
                continue
            taken |= set(range(start, end))
            chosen.append((kept[start][1], kept[end - 1][1] + 1, spans[start, end]))
        return sorted(chosen, key=lambda c: c[0])

    def best(self, index: Index, matches: dict[int, tuple], lines: set[int]) -> list[int]:
        """The stations a name stands for: of those that ``lines`` call at, the ones that match it best. All the
        matches when the lines call at none."""
        if lines:
            served = {s: score for s, score in matches.items()
                      if any(index.route[(v >> 16) & 0xffffff] in lines for v in index.departures[s])}
            served = served or {s: score for s, score in matches.items() if index.serving[s] & lines}
            if not served:
                return sorted(matches, key=lambda s: index.names[s])
            matches = served
        top = max(matches.values())
        return sorted((s for s, score in matches.items() if score == top), key=lambda s: index.names[s])

    def not_on_line(self, index: Index, stations: list[int], lines: set[int]) -> Document:
        """A passage for lines that call at none of the stations that a name matches."""
        shorts = sorted({index.routes[r][0] or index.label(r) for r in lines})
        what = f"O serviço {' e '.join(shorts)}" if {s for _, s, _ in self.services} & set(shorts) else \
               f"A linha {' e '.join(shorts)}"
        names = ", ".join(index.names[s] for s in stations[:CANDIDATES])
        where = names if len(stations) == 1 else f"nenhuma das paragens com esse nome: {names}"
        if len(stations) > CANDIDATES:
            where += ", entre outras"
        return self.document(f"unserved-{stations[0]}-{min(lines)}", f"Sem paragem nessa linha ({self.operator})", [
            f"{what} não serve {where}, segundo o horário programado ({self.operator})."])

    def days(self, index: Index, asks: When, now: datetime) -> list[date]:
        """The dates of a question: those it names, and for a day type its next date with no calendar exception."""
        today = now.date()
        days = list(asks.days)
        for weekdays in asks.types:
            dates = [d for i in range(28) if (d := today + timedelta(i)).weekday() in weekdays]
            usual = [d for d in dates if index.covers(d) and f"{d:%Y%m%d}" not in index.exceptions]
            days.append(usual[0] if usual else dates[0])
        return days or [today]

    def at_today(self, asks: When, now: datetime, document: Document) -> list[Document]:
        """``document``, which tells of the whole feed, unless the question asks about another day or an hour."""
        other = asks.types or asks.after is not None or asks.before is not None or set(asks.days) - {now.date()}
        return [] if other else [document]

    def document(self, key: str, title: str, paragraphs: list[str]) -> Document:
        return Document(f"{self.name}-{key}", f"{title} ({self.attribution})", self.homepage, "\n\n".join(paragraphs))

    def listed(self, head: str, items: list[str]) -> list[str]:
        """The items after ``head``, in as many passages as they need."""
        parts = [[]]
        for item in items:
            if parts[-1] and len(", ".join(parts[-1])) + len(item) > LISTED_CHARS:
                parts.append([])
            parts[-1].append(item)
        return [f"{head}: {', '.join(part)}." for part in parts]

    def outside(self, index: Index, day: date) -> Document:
        """A passage with no time in it for a day that the feed does not cover."""
        start, end = (f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in (index.start, index.end))
        if f"{day:%Y%m%d}" > index.end:
            text = f"O horário programado publicado ({self.operator}) expirou em {end}: não há partidas para {day}."
        else:
            text = f"O horário programado publicado ({self.operator}) só é válido a partir de {start}: não há " \
                   f"partidas para {day}."
        return Document(f"{self.name}-validity-{day}", f"Validade do horário ({self.attribution})", self.timetable,
                        text)

    def no_line(self, name: str) -> Document:
        return self.document(f"line-{name}", f"Linha {name}", [
            f"O horário programado ({self.operator}) não tem a linha {name}."])

    def not_served(self, word: str, question: str) -> Document:
        place = next((w for w in re.findall(r"\w+", question) if fold(w) == word), word)
        return self.document(f"unknown-{word}", f"Destino sem paragem ({self.operator})", [
            f"{place} não é uma paragem do horário programado ({self.operator}): não há partidas para esse destino."])

    def candidates(self, index: Index, stations: list[int]) -> Document:
        names = [index.names[s] for s in stations]
        more = " entre outras" if len(names) > CANDIDATES else ""
        return self.document("candidates", f"Paragens com esse nome ({self.operator})", [
            f"Há várias paragens com esse nome no horário programado ({self.operator}){more}: "
            f"{', '.join(names[:CANDIDATES])}. É preciso dizer qual."])

    def filtered(self, index: Index, station: int | None, destination: list[int], lines: set[int]) -> str:
        """What was asked for, such as "partidas da linha 728 de Rossio", so that an empty answer says of what."""
        shorts = sorted({index.routes[r][0] or index.label(r) for r in lines})
        services = {short for _, short, _ in self.services}
        if lines and services & set(shorts):
            what = " e ".join(shorts) + (f" com partida de {index.names[station]}" if station is not None else "")
        else:
            what = "partidas diretas" if destination else "partidas"
            if lines:
                what += f" da linha {' e '.join(shorts)}"
            if station is not None:
                what += f" de {index.names[station]}"
        if destination:
            what += f" para {' ou '.join(index.names[s] for s in destination[:3])}"
        return what

    def departures(self, index: Index, asks: When, now: datetime, station: int | None, destination: list[int],
                   lines: set[int]) -> list[Document]:
        """The next departures from a station, or of the given lines from wherever their trips start: from the
        present time, or on each day and from the hour that the question names."""
        targets = set(destination)
        if station is None:
            departures = array("Q", sorted((calls[0] >> 2 & MASK) << 40 | trip << 16
                                           for trip, calls in enumerate(index.calls)
                                           if calls and calls[0] >> 2 & MASK != NO_TIME and not calls[0] & 2
                                           and calls[0] >> 42 not in targets))
        else:
            departures = index.departures[station]
        what = self.filtered(index, station, destination, lines)
        if destination and station is not None and index.covers(now.date()) and not any(
                index.reach((v >> 16) & 0xffffff, v & 0xffff, targets) for v in departures
                if not lines or index.route[(v >> 16) & 0xffffff] in lines):
            return [self.document(f"direct-{station}", "Sem ligação direta", [
                f"O horário programado ({self.operator}) não tem ligação direta: não há {what}, em nenhum dia."])]
        second = now.hour * 3600 + now.minute * 60 + now.second
        docs = []
        for day in self.days(index, asks, now):
            today = day == now.date()
            lo, hi = asks.after or 0, asks.before
            if not (asks.days or asks.types):
                # "às 8" at noon, and "antes das 9h" at noon, are about tomorrow morning
                if asks.before is not None and asks.before <= second or asks.at and asks.after < second:
                    day, today = day + timedelta(1), False
            if today:
                lo = max(lo, second)
            explicit = asks.said
            if hi is None:
                hi = DAY + max(OVERNIGHT, lo - DAY + OVERNIGHT) if explicit else 2 * DAY
            offsets = (-1, 0) if explicit else (-1, 0, 1)
            found = []
            for offset in offsets:
                active = index.services(day + timedelta(offset))
                count = 0
                for i in range(bisect_left(departures, max(0, lo - offset * DAY) << 40), len(departures)):
                    value = departures[i]
                    leaves, trip, position = value >> 40, (value >> 16) & 0xffffff, value & 0xffff
                    if offset * DAY + leaves >= hi:
                        break
                    if index.service[trip] not in active or lines and index.route[trip] not in lines:
                        continue
                    reached = index.reach(trip, position, targets) if targets else None
                    if targets and not reached:
                        continue
                    found.append((offset * DAY + leaves, trip, leaves, reached))
                    count += 1
                    if count == SHOWN:
                        break
            # before its first day a feed gives no departure, not even those of its first day as tomorrow's
            if not index.covers(day) and (not found or f"{day:%Y%m%d}" < index.start):
                docs.append(self.outside(index, day))
                continue
            docs.append(self.listing(index, day, now, asks, station, destination, lines, found, what))
        return docs

    def listing(self, index: Index, day: date, now: datetime, asks: When, station: int | None, destination: list[int],
                lines: set[int], found: list, what: str) -> Document:
        texts = []
        for at, trip, leaves, reached in sorted(found, key=lambda f: f[0])[:SHOWN]:
            text = clock(leaves)[:5]
            if not asks.said and at >= DAY:
                text += " de amanhã"
            elif asks.said and at >= DAY:
                text += " (do dia seguinte)"
            text += f" {index.label(index.route[trip])} para {index.headsign[trip]}"
            if station is None:
                text += f", de {index.names[index.calls[trip][0] >> 42]}"
            if reached and reached[0] != NO_TIME:
                text += f" (chega a {index.names[reached[1]]} às {clock(reached[0])[:5]})"
            texts.append(text)
        if station is None:
            name = " e ".join(sorted({index.routes[r][0] for r in lines}))
            subject = f"partidas {name}"
        else:
            name = index.names[station]
            subject = f"partidas de {name}"
        if lines and station is not None:
            subject += f" ({', '.join(sorted({index.routes[r][0] or index.label(r) for r in lines}))})"
        if destination:
            subject += f" com destino a {' ou '.join(index.names[s] for s in destination[:3])}"
        if asks.said:
            moment = f"em {day} ({DIAS[day.weekday()]})"
            if asks.after is not None:
                moment += f" a partir das {clock(asks.after)}"
            if asks.before is not None:
                moment += f" antes das {clock(asks.before)[:5]}"
        else:
            moment = f"a partir de {now:%Y-%m-%d} às {now:%H:%M}"
        head = f"Horário programado ({self.operator}): {subject} {moment}"
        if not asks.said and not index.covers(day + timedelta(1)):
            head += f" (o horário publicado termina em {index.end[:4]}-{index.end[4:6]}-{index.end[6:]})"
        if texts:
            body = f"{head}: {'; '.join(texts)}."
        else:
            body = f"Horário programado ({self.operator}): não há {what} {moment}" \
                   f"{'' if asks.said else ' até ao fim de amanhã'}."
        return self.document(f"departures-{station}-{day}", f"Próximas partidas em {name}", [body])

    def lines_of(self, index: Index, station: int, targets: set[int], now: datetime) -> Document:
        """The lines that call at a station, or with ``targets`` those that go from it to one of them."""
        if not index.covers(now.date()):
            return self.outside(index, now.date())
        routes = index.serving[station]
        name = index.names[station]
        head = f"Segundo o horário programado ({self.operator}), as linhas que servem {name} são"
        if targets:
            routes = {index.route[(v >> 16) & 0xffffff] for v in index.departures[station]
                      if index.reach((v >> 16) & 0xffffff, v & 0xffff, targets)}
            to = " ou ".join(index.names[s] for s in sorted(targets)[:3])
            head = f"Segundo o horário programado ({self.operator}), as linhas diretas de {name} para {to} são"
            if not routes:
                return self.document(f"lines-{station}", f"Linhas em {name}", [
                    f"O horário programado ({self.operator}) não tem linhas diretas de {name} para {to}."])
        return self.document(f"lines-{station}", f"Linhas em {name}",
                             self.listed(head, sorted({index.label(r) for r in routes})))

    def stops_of(self, index: Index, lines: set[int], now: datetime) -> Document:
        if not index.covers(now.date()):
            return self.outside(index, now.date())
        patterns: dict[tuple[str, str], list[int]] = {}
        for route in sorted(lines):
            for headsign, stops in index.patterns.get(route, {}).items():
                key = (index.label(route), headsign)
                if len(stops) > len(patterns.get(key, ())):
                    patterns[key] = stops
        paragraphs = []
        for (label, headsign), stops in sorted(patterns.items(), key=lambda p: -len(p[1]))[:CANDIDATES]:
            paragraphs += self.listed(f"Segundo o horário programado ({self.operator}), a linha {label} no sentido "
                                      f"{headsign} tem as paragens", [index.names[s] for s in stops])
        return self.document(f"stops-{min(lines)}", f"Paragens da linha {index.routes[min(lines)][0] or index.label(min(lines))}",
                             paragraphs)

    def ends(self, index: Index, asks: When, now: datetime, lines: set[int], station: int | None,
             destination: list[int]) -> list[Document]:
        """The first and the last service of each direction on each date asked, of a line or at a stop, and only of
        those that go to the destination when there is one."""
        targets = set(destination)
        if station is None:
            calls = [(calls[0] >> 2 & MASK, calls[0] >> 42, trip, 0) for trip, calls in enumerate(index.calls)
                     if calls and calls[0] >> 2 & MASK != NO_TIME]
        else:
            calls = [(v >> 40, station, (v >> 16) & 0xffffff, v & 0xffff) for v in index.departures[station]]
        lo = asks.after or 0
        calls = [c for c in calls if (not lines or index.route[c[2]] in lines) and lo <= c[0]
                 and (asks.before is None or c[0] < asks.before)
                 and (not targets or index.reach(c[2], c[3], targets))]
        docs = []
        for day in self.days(index, asks, now):
            if not index.covers(day):
                docs.append(self.outside(index, day))
                continue
            active = index.services(day)
            directions: dict[tuple[str, str], list[tuple[int, int]]] = {}
            for leaves, first, trip, _ in calls:
                if index.service[trip] in active:
                    directions.setdefault((index.label(index.route[trip]), index.headsign[trip]), []).append((leaves, first))
            moment = f"{day} ({DIAS[day.weekday()]}{', hoje' if day == now.date() else ''})"
            to = f" com destino a {' ou '.join(index.names[s] for s in destination[:3])}" if destination else ""
            paragraphs = []
            for (label, headsign), found in sorted(directions.items(), key=lambda d: -len(d[1]))[:CANDIDATES]:
                first, last = min(found), max(found)
                paragraphs.append(
                    f"Horário programado ({self.operator}) para {moment}, linha {label} no sentido {headsign}{to}: "
                    f"o primeiro serviço é às {clock(first[0])} em {index.names[first[1]]} e o último às "
                    f"{clock(last[0])} em {index.names[last[1]]} ({len(found)} partidas).")
            if len(directions) > CANDIDATES:       # the first and the last of all may be in a direction left out
                every = [service for found in directions.values() for service in found]
                paragraphs.insert(0, f"Horário programado ({self.operator}) para {moment}: há {len(directions)} "
                                     f"sentidos, dos quais {CANDIDATES} são descritos. No conjunto de todos, o primeiro "
                                     f"serviço é às {clock(min(every)[0])} e o último às {clock(max(every)[0])}.")
            if not paragraphs:
                what = self.filtered(index, station, destination, lines)
                paragraphs = [f"Segundo o horário programado ({self.operator}), não há {what} em {moment}."]
            docs.append(self.document(f"ends-{day}-{station}-{min(lines, default='')}",
                                      f"Primeiro e último serviço, {day}", paragraphs))
        return docs

    def service(self, index: Index, day: date, now: datetime) -> Document:
        if not index.covers(day):
            return self.outside(index, day)
        active = index.services(day)
        running = [(index.calls[t][0] >> 2 & MASK, index.route[t]) for t, s in enumerate(index.service)
                   if s in active and index.calls[t] and index.calls[t][0] >> 2 & MASK != NO_TIME]
        moment = f"{day} ({DIAS[day.weekday()]}{', hoje' if day == now.date() else ''})"
        if running:
            lines = Counter(route for _, route in running)
            text = f"Segundo o horário programado ({self.operator}), em {moment} há serviço: {len(running)} viagens " \
                   f"em {len(lines)} percursos, a primeira com partida às {clock(min(running)[0])} e a última às " \
                   f"{clock(max(running)[0])}."
        else:
            text = f"Segundo o horário programado ({self.operator}), não há serviço em {moment}."
        return self.document(f"service-{day}", f"Serviço em {day}", [text])


def feed(name: str, operator: str, url: str, licence: str, homepage: str, *, attribution: str = "",
         commercial: bool = False, max_mb: int = 8, timeout: float = 60.0, aliases: tuple[str, ...] = (),
         timetable: str = "", services: tuple[tuple[str, str, bool], ...] = (), max_unzipped_mb: int = 100,
         excludes: tuple[str, ...] = ()) -> type[Gtfs]:
    """The source of one operator. ``max_mb`` caps its zip, and ``max_unzipped_mb`` what the zip unpacks to."""
    return type(f"Gtfs_{name}", (Gtfs,), {
        "name": name, "title": f"{operator}: horários", "operator": operator, "homepage": homepage,
        "licence": licence, "attribution": attribution or operator, "feed_url": url, "commercial": commercial,
        "max_bytes": max_mb * 1_000_000, "download_timeout": timeout,
        "aliases": tuple(fold(a) for a in (operator, *aliases)), "timetable": timetable or homepage,
        "services": services, "max_unzipped": max_unzipped_mb * 1_000_000, "excludes": excludes,
        "description": f"Scheduled departures, lines and stops of {operator}, from its static GTFS feed."})


NO_LICENCE = "Open GTFS feed; no reuse licence named (Lei n.º 68/2021)"
# the train services of CP by the name people say, the longer of two names first
# "regional" and "urbano" are also adjectives, so they name a train only next to the word for one
CP_SERVICES = ((r"\balfas? pendular(?:es)?\b", "AP", True), (r"\bintercidades\b", "IC", True),
               (r"\binter-?\s?regiona(?:l|is)\b", "IR", True),
               (r"\b(?:comboios?|proxim[oa]s?|primeir[oa]|ultim[oa]) regiona(?:l|is)\b", "R", False),
               (r"\b(?:comboios?|proxim[oa]s?|primeir[oa]|ultim[oa]) urbanos?\b", "U", False))
MIRROR = "https://files.mobilitydatabase.org/{}/latest.zip"       # the Mobility Database's copy of a feed
PORTO = "https://dadosabertos.cm-porto.pt/api/3/action/package_show?id="
FEEDS: tuple[type[Gtfs], ...] = (
    feed("cp", "CP", "https://publico.cp.pt/gtfs/gtfs.zip", NO_LICENCE, "https://www.cp.pt",
         attribution="Comboios de Portugal", aliases=("Comboios de Portugal",), services=CP_SERVICES),
    feed("metro-lisboa", "Metro de Lisboa", "https://www.metrolisboa.pt/google_transit/googleTransit.zip",
         'CC BY (dados.gov.pt); metrolisboa.pt: "Mais se informa que a licença utilizada é a CC4.0."',
         "https://www.metrolisboa.pt", attribution="Metropolitano de Lisboa, CC BY", commercial=True,
         aliases=("Metropolitano de Lisboa",),
         timetable="https://www.metrolisboa.pt/viajar/horarios-e-frequencias/"),
    feed("carris", "Carris", "https://gateway.carris.pt/gateway/gtfs/api/v2.11/GTFS", NO_LICENCE,
         "https://www.carris.pt", max_mb=100, timeout=180, timetable="https://www.carris.pt/viaje/carreiras/",
         max_unzipped_mb=500, excludes=("carris metropolitana",)),
    feed("stcp", "STCP", PORTO + "horarios-paragens-e-rotas-stcp", "CC0 1.0", "https://www.stcp.pt",
         commercial=True, max_mb=20, timetable="https://stcp.pt/pt/linhas", max_unzipped_mb=200),
    feed("metro-porto", "Metro do Porto", PORTO + "horarios-paragens-e-rotas-metro-porto", NO_LICENCE,
         "https://www.metrodoporto.pt", timetable="https://www.metrodoporto.pt/pages/337"),
    feed("fertagus", "Fertagus", "https://www.fertagus.pt/GTFSTMLzip/Fertagus_GTFS.zip", NO_LICENCE,
         "https://www.fertagus.pt", timetable="https://www.fertagus.pt/pt/horarios/fertagus"),
    feed("mts", "Metro Transportes do Sul", "https://mts.pt/imt/MTS-20240129.zip", NO_LICENCE, "https://www.mts.pt",
         aliases=("Metro Sul do Tejo", "MTS"), timetable="https://www.mts.pt/horarios/"),
    feed("ttsl", "Transtejo Soflusa", "https://api.ttsl.pt/files/GTFS.zip", NO_LICENCE, "https://ttsl.pt",
         aliases=("Transtejo", "Soflusa", "TTSL"),
         timetable="https://ttsl.pt/passageiros/horarios-de-ligacoes-fluviais/"),
    feed("tub", "TUB", "https://www.tub.pt/developer/gtfs/feed/tub.zip", NO_LICENCE, "https://www.tub.pt",
         attribution="Transportes Urbanos de Braga", aliases=("Transportes Urbanos de Braga",)),
    feed("smtuc", "SMTUC", "https://dados.gov.pt/api/1/datasets/r/59e5882c-c19d-4b3b-bcf1-40aef56cc114", NO_LICENCE,
         "https://www.smtuc.pt", attribution="Município de Coimbra", max_mb=20,
         timetable="https://www.smtuc.pt/rede-e-horarios/"),
    feed("tcb", "Transportes Colectivos do Barreiro", "https://backend.tcbarreiro.pt/download-gtfs", NO_LICENCE,
         "https://tcbarreiro.pt", aliases=("TCB",),
         timetable="https://tcbarreiro.pt/horarios/"),
    feed("horarios-do-funchal", "Horários do Funchal", "https://www.horariosdofunchal.pt/googletransit.zip",
         NO_LICENCE, "https://www.horariosdofunchal.pt", max_mb=20,
         timetable="https://www.horariosdofunchal.pt/index.php/viajar/horarios"),
    feed("siga", "Rede SIGA", "https://gtfs.tiim.pt/rede-siga/rede-siga-gtfs.zip", NO_LICENCE,
         "https://siga.madeira.gov.pt", max_mb=60, timeout=180, timetable="https://siga.madeira.gov.pt/horarios",
         max_unzipped_mb=400),
    feed("mobicascais", "MobiCascais", MIRROR.format("mdb-1272"), NO_LICENCE, "https://mobi.cascais.pt",
         timetable="https://mobi.cascais.pt/geral/autocarros-municipais-horarios-percursos"),
    feed("vamus", "Vamus Algarve", MIRROR.format("tld-4315"), NO_LICENCE, "https://vamus.pt", aliases=("Vamus",)),
    feed("a-onda", "A Onda (Lagos)", MIRROR.format("tld-4316"), NO_LICENCE, "https://aonda.pt/"),
    feed("vai-e-vem", "Vai e Vem (Portimão)", MIRROR.format("tld-4317"), NO_LICENCE, "https://vamusalgarve.pt/#/pt/portimao/notices",
         aliases=("Vai e Vem",)),
    feed("giro", "GIRO (Albufeira)", MIRROR.format("tld-4320"), NO_LICENCE, "https://vamusalgarve.pt/#/pt/albufeira/schedules",
         aliases=("GIRO Albufeira",)),
    feed("proximo-faro", "Próximo (Faro)", MIRROR.format("tld-4321"), NO_LICENCE, "https://www.proximo.pt/pt/",
         aliases=("Transportes Urbanos de Faro",)),
    feed("apanha-me", "Apanha-me! (Loulé)", MIRROR.format("tld-4318"), NO_LICENCE,
         "https://www.lcglobal.pt/mobilidade/transportes-urbanos/rede-de-transportes-urbanos-municipal",
         aliases=("Apanha-me",)),
    feed("circuito-olhao", "Circuito Olhão", MIRROR.format("tld-4319"), NO_LICENCE,
         "https://www.vamusalgarve.pt/#/pt/olhao/notices", aliases=("Circuito Olhão",)),
    feed("sobe-e-desce", "Sobe e Desce (Tavira)", MIRROR.format("tld-4322"), NO_LICENCE,
         "https://www.jftavira.pt/", aliases=("Sobe e Desce",)),
)
