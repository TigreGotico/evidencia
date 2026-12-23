import io
import json
import os
import re
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import date, datetime

import pytest
import requests

from evidencia.sources import CATALOG, SourceFault, SourceUnavailable, build_sources
from evidencia.sources.base import LISBON
from evidencia.sources.gtfs import CP_SERVICES, FEEDS, Gtfs, feed
from evidencia.sources.gtfs_question import when, words_of
from evidencia.sources.text import fold
from test_sources import STOPWORDS, FakeHttp, FakeResponse

Operator = feed("teste", "Comboios Teste", "https://example.test/gtfs.zip", "CC0 1.0", "https://example.test",
                aliases=("CT",), timetable="https://example.test/horarios")
QUERY = "Quando é o próximo comboio de Santa Apolónia para o Porto?"

# calendar_dates turns Friday 25 December 2026 into a weekend day
FILES = {
    "agency.txt": "agency_id,agency_name,agency_url,agency_timezone\nCT,CT,https://example.test,Europe/Lisbon\n",
    "routes.txt": "\ufeffroute_id,route_short_name,route_long_name,route_type\nR1,IC,,2\nR2,728,Oriente - Porto,3\n",
    "stops.txt": "stop_id,stop_name,location_type,parent_station\n"
                 "SA,Santa Apolónia,0,\nORI,Oriente,1,\nORI1,Oriente Cais 1,0,ORI\nVFX,Vila Franca de Xira,0,\n"
                 "STR,Estação de Santarém,0,\nPC,Porto Campanhã,0,\nPSB,Porto São Bento,0,\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "WD,1,1,1,1,1,0,0,20260101,20261231\nWE,0,0,0,0,0,1,1,20260101,20261231\n",
    "calendar_dates.txt": "service_id,date,exception_type\nWD,20261225,2\nWE,20261225,1\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign\nR1,WD,morning,Porto Campanhã\n"
                 "R1,WD,evening,Porto Campanhã\nR1,WD,night,Porto Campanhã\nR1,WE,weekend,Porto Campanhã\n"
                 "R2,WD,bus,\n",
    # rows out of order: the sequence, not the file, orders a trip
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                      "morning,11:00:00,11:00:00,PC,9\nmorning,8:00:00,8:00:00,SA,1\n"
                      "morning,08:10:00,08:10:00,ORI1,2\nmorning,,,STR,3\n"
                      "evening,18:00:00,18:00:00,SA,1\nevening,18:10:00,18:10:00,ORI1,2\n"
                      "evening,18:40:00,18:40:00,STR,3\nevening,21:00:00,21:00:00,PC,4\n"
                      "night,24:30:00,24:30:00,SA,1\nnight,24:40:00,24:40:00,ORI1,2\nnight,27:00:00,27:00:00,PC,3\n"
                      "weekend,10:00:00,10:00:00,SA,1\nweekend,10:10:00,10:10:00,ORI1,2\n"
                      "weekend,13:00:00,13:00:00,PC,3\n"
                      "bus,07:30:00,07:30:00,VFX,2\nbus,08:00:00,08:00:00,PSB,3\nbus,07:00:00,07:00:00,ORI,1\n",
}


def archive(**changes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in {**FILES, **{f"{k}.txt": v for k, v in changes.items()}}.items():
            if text is not None:
                z.writestr(name, text)
    return out.getvalue()


ZIP = archive()


class Reply(FakeResponse):
    def __init__(self, body=b"", status=200, headers=()):
        super().__init__(body, status)
        self.headers = dict(headers)


class FeedHttp(FakeHttp):
    """Serves ``self.body`` for every URL, and keeps the headers of each request."""

    def __init__(self, body=ZIP):
        self.body = body
        self.sent = []
        super().__init__(lambda url, params: self.body)

    def get(self, url, params=None, timeout=None, stream=False, headers=None):
        self.sent.append(headers)
        return super().get(url, params)


def at(text):
    moment = datetime.fromisoformat(text).replace(tzinfo=LISBON).timestamp()
    return lambda: moment


def build(source):
    """Start the build when one is due and wait for it."""
    with suppress(SourceUnavailable):
        source.index
    source._worker.join(5)
    return source


def operator(when="2026-12-23T07:00", http=None, cls=Operator):
    source = cls(http or FeedHttp(), STOPWORDS)
    source.now = at(when)
    return build(source)


def answer(question, when="2026-12-23T07:00", **kwargs):
    return "\n\n".join(d.text for d in operator(when, **kwargs).fetch(question))


def times(text):
    return re.findall(r"(\d\d:\d\d)(?: de amanhã)? (?:IC|728)", text)


def test_the_next_departures_to_a_city_reach_it_and_cite_the_operator():
    docs = operator().fetch(QUERY)
    text = docs[0].text
    assert times(text) == ["08:00", "18:00", "00:30", "08:00", "18:00"]
    assert "00:30 de amanhã IC para Porto Campanhã (chega a Porto Campanhã às 03:00)" in text
    assert "horário programado" in text.lower() and "com destino a Porto Campanhã ou Porto São Bento" in text
    assert (docs[0].url, docs[0].title) == ("https://example.test",
                                            "Próximas partidas em Santa Apolónia (Comboios Teste)")
    hit = operator().search(QUERY, 2)[0]
    assert (hit.url, hit.origin) == ("https://example.test", "teste")


def test_departures_that_left_are_not_named():
    # the night trip of tomorrow leaves the day after tomorrow, so it is left out
    assert times(answer(QUERY, "2026-12-23T09:00")) == ["18:00", "00:30", "08:00", "18:00"]
    assert "08:00 de amanhã" in answer(QUERY, "2026-12-23T09:00")


def test_after_midnight_the_service_of_the_day_before_still_runs():
    text = answer(QUERY, "2026-12-24T00:15")
    assert times(text)[0] == "00:30" and "00:30 de amanhã" not in text.split(";")[0]
    # on Saturday the night trip is Friday's, and Friday 25 runs as a weekend
    assert "00:30" not in times(answer(QUERY, "2026-12-26T00:15"))


def test_an_exception_day_runs_the_services_that_calendar_dates_names():
    assert times(answer(QUERY, "2026-12-25T07:00")) == ["10:00", "10:00"]
    assert "10:00 de amanhã" in answer(QUERY, "2026-12-25T07:00")


def test_a_final_arrival_is_not_a_departure():
    assert "não há partidas de Porto Campanhã a partir de" in answer("Próximas partidas em Porto Campanhã")


def test_a_direct_departure_must_call_at_the_destination_after_the_origin():
    assert "não há partidas diretas" in answer("Próximo comboio do Porto Campanhã para Santa Apolónia")
    assert "não há partidas diretas" in answer("comboio de Santa Apolónia para Vila Franca de Xira")
    # the trains call at Oriente before Santarém, not after it
    assert "não há partidas diretas" in answer("comboio de Santarém para o Oriente")
    assert "chega a Estação de Santarém às 18:40" in answer("comboio do Oriente para Santarém")


def test_a_stop_is_matched_without_accents_and_with_the_word_estacao():
    assert times(answer("próximas partidas na estacao de santa apolonia"))[0] == "08:00"
    assert "Estação de Santarém" in answer("Próximas partidas no apeadeiro de Santarém")


def test_the_word_estacao_is_not_part_of_a_stop_name():
    http = FeedHttp(archive(stops=FILES["stops.txt"] + "SN,Santarém Norte,0,\n"))
    assert "partidas de Estação de Santarém" in answer("Próximas partidas em Santarém", http=http)


def test_the_lines_of_a_stop_include_those_of_its_platforms():
    assert answer("Que linhas passam no Oriente?") == (
        "Segundo o horário programado (Comboios Teste), as linhas que servem Oriente são: "
        "728 (Oriente - Porto), IC.")


def test_the_stops_of_a_line_are_in_the_order_of_the_trip():
    assert answer("Quais são as paragens da linha 728?") == (
        "Segundo o horário programado (Comboios Teste), a linha 728 (Oriente - Porto) no sentido Porto São Bento "
        "tem as paragens: Oriente, Vila Franca de Xira, Porto São Bento.")


def test_the_last_service_of_a_working_day_passes_midnight():
    text = answer("Qual é o primeiro e o último comboio da linha IC num dia útil?")
    assert "para 2026-12-23 (quarta-feira, hoje)" in text
    assert "o primeiro serviço é às 08:00 em Santa Apolónia" in text
    assert "o último às 00:30 (do dia seguinte) em Santa Apolónia (3 partidas)" in text


def test_a_day_type_takes_a_date_with_no_exception_inside_the_feed():
    # the next Friday is 25 December, which is an exception
    assert "para 2026-12-18" not in answer("último comboio da linha IC à sexta-feira", "2026-12-23T07:00")
    text = answer("último comboio da linha IC à sexta-feira", "2026-12-18T07:00")
    assert "para 2026-12-18 (sexta-feira, hoje)" in text
    # after 25 December the only Friday left in the feed is past its end, so the holiday itself is given
    assert "para 2026-12-25 (sexta-feira)" in answer("último comboio da linha IC à sexta-feira")
    assert "para 2026-12-26 (sábado)" in answer("último comboio da linha IC ao sábado")
    # with a longer feed the next Friday with no exception is taken
    longer = FeedHttp(archive(calendar=FILES["calendar.txt"].replace("20261231", "20270131")))
    assert "em 2027-01-01 (sexta-feira)" not in answer(QUERY, http=longer)
    assert "2027-01-01 (sexta-feira)" in answer("último comboio da linha IC à sexta-feira", http=longer)


def test_a_line_that_does_not_run_today_says_so():
    assert "não há partidas da linha 728 em 2026-12-26" in answer("A linha 728 funciona hoje?", "2026-12-26T07:00")
    assert "07:00 em Oriente" in answer("A linha 728 funciona hoje?")


def test_an_operator_named_alone_gives_its_service_of_the_day():
    assert answer("A CT tem comboios hoje?") == (
        "Segundo o horário programado (Comboios Teste), em 2026-12-23 (quarta-feira, hoje) há serviço: 4 viagens em "
        "2 percursos, a primeira com partida às 07:00 e a última às 00:30 (do dia seguinte).")


def test_an_ambiguous_stop_gives_the_candidates_and_no_time():
    text = answer("Próximas partidas em Porto")
    assert "Porto Campanhã, Porto São Bento" in text and "horário programado" in text
    assert not re.search(r"\d\d:\d\d", text)


def test_an_unknown_stop_gives_no_passages():
    assert operator().fetch("Próximas partidas em Odivelas") == []
    assert operator().fetch("Próximo comboio de Odivelas para o Porto") == []
    assert operator().search("Próximas partidas em Odivelas", 3) == []


def test_a_question_without_a_transport_word_sends_no_request():
    source = Operator(FeedHttp(), STOPWORDS)
    assert source.fetch("Qual é a previsão do tempo no Oriente?") == []
    assert source.fetch("Em que estação do ano há cheias em Santarém?") == []
    assert source._worker is None and source.http.calls == []


def test_a_vehicle_that_the_operator_does_not_have_is_left_to_others():
    assert operator().fetch("Próximo barco de Santa Apolónia") == []
    assert operator().fetch("Próximo autocarro em Oriente")


def test_a_passage_split_over_many_stops_keeps_the_caveat():
    many = "".join(f"P{i},Paragem Número {i} da Rua Comprida do Teste,0,\n" for i in range(80))
    calls = "".join(f"bus,08:00:00,08:00:00,P{i},{10 + i}\n" for i in range(80))
    http = FeedHttp(archive(stops=FILES["stops.txt"] + many, stop_times=FILES["stop_times.txt"] + calls))
    hits = operator(http=http).search("paragens da linha 728", 10)
    assert len(hits) > 1
    assert all("horário programado" in h.text for h in hits)


def test_a_date_outside_the_feed_says_until_when_it_is_valid():
    docs = operator("2027-02-01T07:00").fetch(QUERY)
    assert [(d.text, d.url) for d in docs] == [
        ("O horário programado publicado (Comboios Teste) expirou em 2026-12-31: não há partidas para 2027-02-01.",
         "https://example.test/horarios")]
    assert "só é válido a partir de 2026-01-01" in answer(QUERY, "2025-12-01T07:00")


def test_feed_info_sets_the_validity():
    http = FeedHttp(archive(feed_info="feed_start_date,feed_end_date\n20260101,20261220\n"))
    assert "expirou em 2026-12-20" in answer(QUERY, http=http)


def test_a_feed_with_only_calendar_dates_is_read():
    http = FeedHttp(archive(calendar=None, calendar_dates="service_id,date,exception_type\nWD,20261223,1\n"))
    assert times(answer(QUERY, http=http)) == ["08:00", "18:00", "00:30"]    # no service tomorrow


@pytest.mark.parametrize("broken", [
    b"not a zip", ZIP[:200], archive(stop_times=None),
    archive(calendar=None, calendar_dates=None, feed_info="feed_start_date,feed_end_date\n20260101,20261231\n")])
def test_a_broken_feed_is_a_fault_and_the_index_before_it_is_kept(broken, monkeypatch):
    with pytest.raises(SourceFault):
        operator(http=FeedHttp(broken)).search(QUERY, 2)
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    source = operator()
    first = source.search(QUERY, 2)
    source.http.body = broken
    clock[0] += 90_000
    build(source)
    assert len(source.http.calls) == 2
    assert source.search(QUERY, 2) == first
    assert source.health()["faults"] == 1


def test_a_feed_over_its_cap_is_a_fault():
    Small = feed("small", "Small", "https://example.test/s.zip", "CC0 1.0", "https://example.test", max_mb=0)
    with pytest.raises(SourceUnavailable, match="larger than"):
        operator(cls=Small).search(QUERY, 2)


def test_the_index_is_read_again_after_a_day(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    source = operator("2026-12-01T07:00")
    clock[0] += 86_000
    build(source)
    assert len(source.http.calls) == 1
    clock[0] += 500
    build(source)
    assert len(source.http.calls) == 2


def test_the_index_of_a_feed_that_ends_is_read_again_sooner(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    source = operator("2026-12-31T20:00")      # four hours of validity are left
    clock[0] += 5 * 3600
    build(source)
    assert len(source.http.calls) == 2


def test_a_cached_departure_does_not_outlive_a_minute():
    assert Operator.cache_ttl == 60


def cached(tmp_path, reply, url=Operator.feed_url):
    source = Operator(FeedHttp(reply), STOPWORDS)
    source.now = at("2026-12-23T07:00")
    source.data_dir, source.feed_url = str(tmp_path), url
    return build(source)


def test_a_restart_asks_whether_the_zip_changed_and_reads_it_from_disk(tmp_path):
    headers = {"ETag": '"v1"', "Last-Modified": "Wed, 23 Dec 2026 01:00:00 GMT"}
    cached(tmp_path, Reply(ZIP, headers=headers)).fetch(QUERY)
    assert (tmp_path / "gtfs" / "teste.zip").read_bytes() == ZIP
    source = cached(tmp_path, Reply(status=304))
    assert times(source.fetch(QUERY)[0].text)[:3] == ["08:00", "18:00", "00:30"]
    assert source.http.sent == [{"If-None-Match": '"v1"', "If-Modified-Since": headers["Last-Modified"]}]


def test_a_corrupt_reply_does_not_replace_the_cached_zip(tmp_path):
    cached(tmp_path, Reply(ZIP, headers={"ETag": '"v1"'})).fetch(QUERY)
    with pytest.raises(SourceUnavailable):
        cached(tmp_path, Reply(b"<html>", headers={"ETag": '"v2"'})).fetch(QUERY)
    assert (tmp_path / "gtfs" / "teste.zip").read_bytes() == ZIP
    assert json.loads((tmp_path / "gtfs" / "teste.json").read_text())["etag"] == '"v1"'


def test_a_new_feed_url_does_not_reuse_the_etag_of_the_old_one(tmp_path):
    cached(tmp_path, Reply(ZIP, headers={"ETag": '"v1"'})).fetch(QUERY)
    source = cached(tmp_path, Reply(ZIP, headers={"ETag": '"v2"'}), "https://example.test/other.zip")
    assert source.http.sent == [{}]


def test_nothing_is_written_without_a_data_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert operator().fetch(QUERY)
    assert list(tmp_path.iterdir()) == []


def test_a_ckan_dataset_gives_its_last_zip():
    Ckan = feed("ckan", "Ckan", "https://x.test/api/3/action/package_show?id=a", "CC0 1.0", "https://x.test")
    resources = [{"url": "https://x.test/old.zip"}, {"url": "https://x.test/new.zip"}, {"url": "https://x.test/page"}]

    class Http(FeedHttp):
        def get(self, url, params=None, timeout=None, stream=False, headers=None):
            self.body = json.dumps({"result": {"resources": resources}}).encode() if "package_show" in url else ZIP
            return super().get(url, params, headers=headers)

    source = operator(cls=Ckan, http=Http())
    assert source.fetch(QUERY)
    assert [url for url, _ in source.http.calls] == [Ckan.feed_url, "https://x.test/new.zip"]


def test_every_operator_is_a_source_with_a_licence_and_only_open_licences_are_commercial():
    assert {cls.name for cls in FEEDS} <= set(CATALOG)
    assert {"cp", "metro-lisboa", "carris", "stcp", "metro-porto", "fertagus", "ttsl", "tub", "mts"} <= set(CATALOG)
    assert all(cls.licence and cls.homepage.startswith("https://") for cls in FEEDS)
    assert all(cls.commercial == cls.licence.startswith("CC") for cls in FEEDS)


def test_build_sources_gives_the_data_directory_and_a_timeout_for_the_download(tmp_path):
    built = build_sources(["cp", "wikidata"], "ua", STOPWORDS, "pt-PT", 5, data_dir=str(tmp_path))
    assert built["cp"].data_dir == str(tmp_path)
    assert built["cp"].timeout == 60.0 and built["wikidata"].timeout == 5


class Gated(FeedHttp):
    """Holds each download until ``gate`` is set."""

    def __init__(self, body=ZIP):
        super().__init__(body)
        self.gate = threading.Event()

    def get(self, url, params=None, timeout=None, stream=False, headers=None):
        assert self.gate.wait(5)
        return super().get(url, params, headers=headers)


def unbuilt(http):
    source = Operator(http, STOPWORDS)
    source.now = at("2026-12-23T07:00")
    return source


def test_the_first_question_does_not_wait_for_the_build_and_waiting_opens_no_breaker():
    http = Gated()
    source = unbuilt(http)
    for i in range(6):
        with pytest.raises(SourceUnavailable, match="a carregar horários") as error:
            source.search(f"{QUERY} {i}", 2)
        assert not isinstance(error.value, SourceFault)
    health = source.health()
    assert (health["failures"], health["consecutive_failures"], health["faults"], health["paused_for_s"]) == (0, 0, 0, 0)
    http.gate.set()
    source._worker.join(5)
    assert source.search(QUERY, 2)


def test_concurrent_first_questions_start_one_build():
    http = Gated()
    source = unbuilt(http)

    def ask(i):
        with pytest.raises(SourceUnavailable):
            source.search(f"{QUERY} {i}", 2)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(ask, range(8)))
    assert [t.name for t in threading.enumerate()].count("gtfs-teste") == 1
    http.gate.set()
    source._worker.join(5)
    assert len(http.calls) == 1


def test_the_old_index_answers_while_the_next_one_is_built(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    http = Gated()
    http.gate.set()
    source = operator(http=http)
    http.gate.clear()
    http.body = archive(stop_times=FILES["stop_times.txt"].replace("08:00:00,SA", "07:45:00,SA").replace(
        "8:00:00,8:00:00,SA", "7:30:00,7:30:00,SA"))
    clock[0] += 90_000
    assert times(source.fetch(QUERY)[0].text)[0] == "08:00"
    http.gate.set()
    source._worker.join(5)
    assert times(source.fetch(QUERY)[0].text)[0] == "07:30"


def test_a_failed_build_is_a_fault_and_is_retried_after_the_pause(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    source = operator(http=FeedHttp(b"not a zip"))
    for i in range(4):
        with pytest.raises(SourceFault, match="BadZipFile"):
            source.search(f"{QUERY} {i}", 2)
    assert len(source.http.calls) == 1
    assert (source.health()["faults"], source.health()["consecutive_failures"]) == (1, 0)
    source.http.body = ZIP
    clock[0] += 61
    with pytest.raises(SourceUnavailable, match="a carregar"):
        source.search(QUERY, 2)
    source._worker.join(5)
    assert source.search(QUERY, 2)


def test_a_download_that_fails_is_unavailable_and_opens_no_breaker():
    source = operator(http=FeedHttp(requests.ConnectionError("down")))
    for i in range(4):
        with pytest.raises(SourceUnavailable, match="a carregar") as error:
            source.search(f"{QUERY} {i}", 2)
        assert not isinstance(error.value, SourceFault)
    health = source.health()
    assert (health["failures"], health["paused_for_s"], len(source.http.calls)) == (1, 0, 1)
    assert health["last_error"] == "teste: ConnectionError"


def test_a_cached_zip_is_built_at_service_start(tmp_path):
    source = unbuilt(Gated(Reply(ZIP)))
    source.data_dir = str(tmp_path)
    source.preload()
    assert source._worker is None
    (tmp_path / "gtfs").mkdir()
    (tmp_path / "gtfs" / "teste.zip").write_bytes(ZIP)
    source.preload()
    assert source._worker.is_alive()
    source.http.gate.set()
    source._worker.join(5)
    assert source.fetch(QUERY)


def test_build_sources_preloads_each_timetable(monkeypatch, tmp_path):
    preloaded = []
    monkeypatch.setattr(Gtfs, "preload", lambda self: preloaded.append((self.name, self.data_dir)))
    build_sources(["cp", "wikidata", "stcp"], "ua", STOPWORDS, "pt-PT", 5, data_dir=str(tmp_path))
    assert preloaded == [("cp", str(tmp_path)), ("stcp", str(tmp_path))]


Trains = feed("trains", "CP Teste", "https://example.test/cp.zip", "CC0 1.0", "https://example.test",
              services=CP_SERVICES)
# one trip of each service from Santa Apolónia to Porto, a quarter of an hour apart
SERVICES = ("AP", "IC", "R", "IR", "U")
TRAINS = archive(
    routes="route_id,route_short_name,route_long_name,route_type\n" + "".join(f"{s},{s},,2\n" for s in SERVICES),
    trips="route_id,service_id,trip_id,trip_headsign\n" + "".join(f"{s},WD,{s},Porto Campanhã\n" for s in SERVICES),
    stop_times="trip_id,stop_id,stop_sequence,departure_time\n" + "".join(
        f"{s},SA,1,08:{15 * i // 2:02d}:00\n{s},PC,2,11:{15 * i // 2:02d}:00\n" for i, s in enumerate(SERVICES)))


@pytest.mark.parametrize("said, short", [("Alfa Pendular", "AP"), ("Intercidades", "IC"), ("comboio regional", "R"),
                                         ("comboio InterRegional", "IR"), ("comboio inter-regional", "IR"),
                                         ("comboio urbano", "U")])
def test_a_train_service_is_named_as_people_say_it(said, short):
    source = operator(cls=Trains, http=FeedHttp(TRAINS))
    for question in (f"próximo {said} para o Porto", f"próximo {said} de Santa Apolónia para o Porto",
                     f"próximo {said} em Santa Apolónia"):
        text = source.fetch(question)[0].text
        assert re.findall(r"\d\d:\d\d(?: de amanhã)? (\w+) para", text) == [short, short], question
    assert "de Santa Apolónia (chega a Porto Campanhã" in source.fetch(f"próximo {said} para o Porto")[0].text


def test_a_word_that_is_also_an_adjective_does_not_open_a_timetable():
    source = Trains(FeedHttp(TRAINS), STOPWORDS)
    assert source.fetch("Onde fica o parque urbano de Santa Apolónia?") == []
    assert source.fetch("Qual é o jornal regional do Porto?") == []
    assert source._worker is None
    assert [c.services for c in FEEDS if c.name != "cp" and c.services] == []
    assert next(c for c in FEEDS if c.name == "cp").services == CP_SERVICES


NAMES = ("Santa Apolónia", "Oriente", "Santarém", "Porto Campanhã", "Porto Brandão", "Rossio", "Marquês de Pombal",
         "Hospital de São João", "Hospital", "Coimbra-B", "Belém", "Alcântara", "Aveiro", "Braga", "Faro", "Tavira",
         "Alameda", "São Sebastião", "Cacilhas", "Cais do Sodré", "Torre de Belém", "Sete Rios", "Estação do Rossio")
# every mode calls at every stop, in both directions, so that only the parsing of a question can leave it empty
MODE_ROUTES = (("IC", 2), ("M1", 1), ("B1", 3), ("F1", 4), ("E1", 0))
EVERYWHERE = archive(
    stops="stop_id,stop_name\n" + "".join(f"{i},{name}\n" for i, name in enumerate(NAMES)),
    routes="route_id,route_short_name,route_long_name,route_type\n" + "".join(f"{r},{r},,{t}\n" for r, t in MODE_ROUTES),
    calendar=FILES["calendar.txt"].split("\n")[0] + "\nWD,1,1,1,1,1,1,1,20260101,20271231\n",
    calendar_dates=None,
    trips="route_id,service_id,trip_id,trip_headsign\n" + "".join(
        f"{r},WD,{r}-{d},\n" for r, _ in MODE_ROUTES for d in "ab"),
    stop_times="trip_id,stop_id,stop_sequence,departure_time\n" + "".join(
        f"{r}-{d},{i},{n},{8 + n // 60:02d}:{n % 60:02d}:00\n" for r, _ in MODE_ROUTES for d in "ab"
        for n, i in enumerate(range(len(NAMES)) if d == "a" else reversed(range(len(NAMES))))))

NOT_TIMETABLE = [
    "Quem foi o Marquês de Pombal?",
    "Qual é a população de Santa Apolónia?",
    "Qual é a história da estação de Santa Apolónia?",
    "Quando foi inaugurada a estação do Rossio?",
    "Qual é a história do metro do Marquês de Pombal?",
    "O que é uma paragem cardíaca no Hospital?",
    "Posso marcar consulta em linha no Hospital de Santa Maria?",
    "Qual é a linha do tempo da história de Coimbra?",
    "Quanto custa o passe de metro em Lisboa?",
    "Há greve de comboios no Porto?",
    "Há greve no próximo comboio de Santa Apolónia para Santarém?",
    "Qual a linha da frente na batalha de Alcântara?",
    "Onde fica a estação de serviço mais próxima de Santarém?",
    "Onde posso estacionar perto da estação do Oriente?",
    "Qual é o CP do Marquês de Pombal?",
    "O Marquês de Pombal media 1 metro e 70?",
    "Quantos habitantes tem a área metropolitana do Porto, servida por comboios urbanos?",
    "Que hotéis há junto à paragem da Torre de Belém?",
    "Quem escreveu o poema sobre o barco em Belém?",
    "Os Jogos Intercidades de Aveiro são este sábado?",
    "Qual é o campeonato regional de futebol de Braga?",
    "Qual é o horário do Hospital de Braga? Há autocarro?",
    "Como se chega de autocarro ao Hospital de São João?",
    "O código postal CP 1100 fica perto de Santa Apolónia?",
    "Qual é a distância de Santarém a Santa Apolónia?",
    "De Santarém a Santa Apolónia são quantos quilómetros?",
]
TIMETABLE_QUESTIONS = [
    "Próximo comboio de Santa Apolónia para Santarém",
    "Próximas partidas de Oriente",
    "Próximo metro no Rossio",
    "A que horas há comboio de Santarém a Santa Apolónia?",
    "de Tavira a Faro",
    "Comboios de Santarém a Santa Apolónia",
    "Que linhas passam no Rossio?",
    "Quais são as paragens da linha IC?",
    "Último comboio de Santa Apolónia para Santarém",
    "Primeiro comboio de Santa Apolónia para Santarém depois de amanhã",
    "Há comboios de Santa Apolónia para Santarém no Natal?",
    "A que horas chega a Santa Apolónia o comboio de Santarém?",
    "Qual é o horário do comboio em Santarém?",
    "Há comboio direto de Braga para Faro? A que horas parte?",
    "A que horas passa o autocarro em Belém?",
    "Próximo barco de Belém a Porto Brandão",
    "A CT tem comboios hoje?",
    "Quais as linhas que passam em Santa Apolónia?",
    "Próximo elétrico em Belém",
    "Quero apanhar o comboio em Santarém para ir para Santa Apolónia",
]


@pytest.fixture(scope="module")
def everywhere():
    return operator(http=FeedHttp(EVERYWHERE))


@pytest.mark.parametrize("question, expected", [(q, False) for q in NOT_TIMETABLE] +
                         [(q, True) for q in TIMETABLE_QUESTIONS])
def test_only_a_question_about_a_timetable_is_routed_here(everywhere, question, expected):
    assert bool(everywhere.fetch(question)) is expected


@pytest.mark.parametrize("question, origin, destination", [
    ("Comboios de Santarém a Santa Apolónia", "Santarém", "Santa Apolónia"),
    ("A que horas há comboio de Santarém a Santa Apolónia?", "Santarém", "Santa Apolónia"),
    ("Próximo comboio de Braga a Porto Campanhã", "Braga", "Porto Campanhã"),
    ("de Tavira a Faro", "Tavira", "Faro"),
    ("de Faro a Tavira", "Faro", "Tavira"),
    ("Próximo metro do Rossio ao Marquês de Pombal", "Rossio", "Marquês de Pombal"),
    ("de Alameda a São Sebastião", "Alameda", "São Sebastião"),
    ("Próximo barco de Belém a Porto Brandão", "Belém", "Porto Brandão"),
    ("de Cacilhas ao Cais do Sodré", "Cacilhas", "Cais do Sodré"),
    ("Santarém - Santa Apolónia, próximo comboio", "Santarém", "Santa Apolónia"),
    ("Próximos comboios entre Santarém e Santa Apolónia", "Santarém", "Santa Apolónia"),
    ("A Santa Apolónia chega a que horas o comboio de Santarém?", "Santarém", "Santa Apolónia"),
    ("A que horas chega a Santa Apolónia o comboio de Santarém?", "Santarém", "Santa Apolónia"),
    ("Próximo comboio para Santa Apolónia a partir de Santarém", "Santarém", "Santa Apolónia"),
    ("Sou de Braga. Próximo comboio de Santarém para Santa Apolónia", "Santarém", "Santa Apolónia"),
    ("Vou para Santa Apolónia; próximo comboio de Santarém", "Santarém", "Santa Apolónia"),
])
def test_the_origin_and_the_destination_are_not_swapped(everywhere, question, origin, destination):
    text = everywhere.fetch(question)[0].text
    assert f": partidas de {origin} com destino a {destination} " in text


def test_two_stops_with_no_word_that_tells_them_apart_give_nothing(everywhere):
    assert everywhere.fetch("Próximo comboio Santarém Faro") == []


WEDNESDAY = date(2026, 12, 23)


@pytest.mark.parametrize("said, days, after, before", [
    ("no fim de semana", ["2026-12-26", "2026-12-27"], None, None),
    ("no sábado e domingo", ["2026-12-26", "2026-12-27"], None, None),
    ("depois de amanhã", ["2026-12-25"], None, None),
    ("amanhã às 8 da manhã", ["2026-12-24"], 8, None),
    ("amanhã às 6 da tarde", ["2026-12-24"], 18, None),
    ("no sábado às 18h", ["2026-12-26"], 18, None),
    ("no dia 25 de dezembro", ["2026-12-25"], None, None),
    ("no dia 28", ["2026-12-28"], None, None),
    ("em 2/1", ["2027-01-02"], None, None),
    ("no Natal", ["2026-12-25"], None, None),
    ("no Ano Novo", ["2027-01-01"], None, None),
    ("segunda-feira", ["2026-12-28"], None, None),
    ("depois das 18h", [], 18, None),
    ("antes das 9h", [], None, 9),
    ("à meia-noite", [], 24, None),
    ("entre as 9h e as 11h", [], 9, 11),
    ("hoje à noite", ["2026-12-23"], 19, 28),
])
def test_the_days_and_hours_of_a_question(said, days, after, before):
    found = when(" ".join(words_of(fold(said))), WEDNESDAY)
    assert [str(d) for d in found.days] == days
    assert (found.after, found.before) == (after and after * 3600, before and before * 3600)


def test_a_habitual_day_is_a_day_type():
    for said, types in (("nos fins de semana", [(5,), (6,)]), ("aos sábados", [(5,)]), ("à sexta-feira", [(4,)]),
                        ("num dia útil", [(0, 1, 2, 3, 4)])):
        assert when(" ".join(words_of(fold(said))), WEDNESDAY).types == types, said


@pytest.mark.parametrize("said", ["ontem", "na Páscoa", "no feriado", "daqui a duas horas", "31 de abril",
                                  "na próxima semana", "mais tarde", "a meio do mês", "na Sexta-feira Santa"])
def test_a_day_or_a_time_that_cannot_be_honoured_gives_nothing(said):
    assert when(" ".join(words_of(fold(said))), WEDNESDAY) is None
    assert answer(f"Próximo comboio de Santa Apolónia para Santarém {said}") == ""


def test_next_departures_honour_the_day_and_the_hour():
    weekend = operator().fetch("Próximo comboio de Santa Apolónia para o Porto no fim de semana")
    assert [times(d.text) for d in weekend] == [["10:00"], ["10:00"]]
    assert "em 2026-12-26 (sábado)" in weekend[0].text and "em 2026-12-27 (domingo)" in weekend[1].text
    late = answer(QUERY[:-1] + " depois das 18h?")
    assert "18:00 IC" in late and "00:30 (do dia seguinte) IC" in late and "08:00" not in late
    assert times(answer(QUERY[:-1] + " antes das 9h?")) == ["08:00"]
    # at noon, "antes das 9h" is about tomorrow morning
    assert "em 2026-12-24 (quinta-feira) antes das 09:00" in answer(QUERY[:-1] + " antes das 9h?", "2026-12-23T12:00")
    assert "10:00 IC" in answer(QUERY[:-1] + " no Natal?")


@pytest.mark.parametrize("question, said", [
    ("Próximo 728 de Porto São Bento", "não há partidas da linha 728 de Porto São Bento"),
    ("Próximo autocarro 728 de Porto São Bento para Santarém", "A linha 728 não serve Estação de Santarém"),
    ("Próximo autocarro 728 de Vila Franca de Xira para o Oriente",
     "não há partidas diretas da linha 728 de Vila Franca de Xira"),
    ("Próximas partidas em Porto Campanhã", "não há partidas de Porto Campanhã"),
])
def test_an_empty_answer_names_what_was_asked_for(question, said):
    text = answer(question)
    assert said in text and ("diretas" in text) == ("diretas" in said) and not re.search(r"\d\d:\d\d IC", text)


@pytest.mark.parametrize("question", ["o próximo 728 no Oriente", "Próximas partidas do 728 no Oriente"])
def test_a_line_named_by_its_number_alone_filters(question):
    text = answer(question)
    assert "728" in text and " IC " not in text


def test_tram_28_is_the_route_28e_whatever_type_the_feed_gives_it():
    http = FeedHttp(archive(routes=FILES["routes.txt"].replace("R2,728,Oriente - Porto,3", "R2,28E,Oriente - Porto,3")))
    assert "07:00 de amanhã 28E" in answer("Próximo elétrico 28 no Oriente", "2026-12-23T08:00", http=http)


def test_a_listing_on_the_last_day_of_the_feed_says_so():
    assert "termina em 2026-12-31" in answer(QUERY, "2026-12-31T07:00")


def test_an_empty_answer_names_the_train_service():
    text = operator(cls=Trains, http=FeedHttp(TRAINS)).fetch("Próximo Alfa Pendular de Porto Campanhã")[0].text
    assert "não há AP com partida de Porto Campanhã" in text


def test_the_first_and_last_service_to_a_destination_go_there():
    text = answer("Qual é o último comboio de hoje de Santa Apolónia para Santarém?")
    assert "o último às 18:00" in text and "com destino a Estação de Santarém" in text and "00:30" not in text


@pytest.mark.parametrize("question", ["Próximo comboio de Santa Apolónia para Madrid",
                                      "Último comboio de Santa Apolónia para Madrid"])
def test_a_destination_that_the_operator_does_not_have_is_said(question):
    text = answer(question)
    assert text.startswith("Madrid não é uma paragem") and not re.search(r"\d\d:\d\d", text)


def test_two_calls_in_one_minute_keep_the_order_of_the_trip():
    http = FeedHttp(archive(trips=FILES["trips.txt"] + "R1,WD,hop,\n",
                            stop_times=FILES["stop_times.txt"] + "hop,09:00:00,09:00:00,PSB,1\nhop,09:00:00,09:00:00,ORI,2\n"))
    assert "09:00 IC para Oriente (chega a Oriente às 09:00)" in answer("comboio de Porto São Bento para o Oriente", http=http)


def test_an_arrival_is_the_arrival_time_not_the_departure():
    http = FeedHttp(archive(stop_times=FILES["stop_times.txt"].replace("18:40:00,18:40:00", "18:40:00,19:05:00")))
    assert "chega a Estação de Santarém às 18:40" in answer("A que horas chega a Santarém o comboio do Oriente?",
                                                           http=http)


def test_a_stop_named_by_a_common_word_needs_the_word_for_a_stop_or_the_operator():
    http = FeedHttp(archive(stops=FILES["stops.txt"] + "PQ,Parque,0,\n", trips=FILES["trips.txt"] + "R1,WD,park,\n",
                            stop_times=FILES["stop_times.txt"] + "park,09:00:00,09:00:00,PQ,1\npark,09:30:00,09:30:00,SA,2\n"))
    for question in ("Próximas partidas na estação do Parque", "Próximas partidas da CT no Parque"):
        assert "partidas de Parque" in answer(question, http=http), question
    assert answer("Próximas partidas no Parque", http=http) == ""


class Conditional(FeedHttp):
    """Answers 304 to a conditional request."""

    def get(self, url, params=None, timeout=None, stream=False, headers=None):
        self.body = Reply(status=304) if headers else Reply(ZIP, headers={"ETag": '"v1"'})
        return super().get(url, params, headers=headers)


@pytest.mark.parametrize("suffix", [".zip", ".json"])
@pytest.mark.parametrize("content", [b"", b"garbage"])
def test_a_corrupt_cached_file_is_downloaded_again(tmp_path, suffix, content):
    cached(tmp_path, Reply(ZIP, headers={"ETag": '"v1"'}))
    (tmp_path / "gtfs" / f"teste{suffix}").write_bytes(content)
    source = Operator(Conditional(), STOPWORDS)
    source.now, source.data_dir = at("2026-12-23T07:00"), str(tmp_path)
    assert build(source).fetch(QUERY)
    assert (tmp_path / "gtfs" / "teste.zip").read_bytes() == ZIP
    assert json.loads((tmp_path / "gtfs" / "teste.json").read_text())["etag"] == '"v1"'


def test_a_data_directory_that_cannot_be_written_keeps_the_index(tmp_path, caplog):
    (tmp_path / "file").write_text("")
    source = cached(tmp_path / "file", Reply(ZIP))
    assert source.fetch(QUERY)
    assert "cannot keep the zip" in caplog.text


def test_the_temporary_file_is_of_this_process(tmp_path, monkeypatch):
    moved = []
    replace = os.replace
    monkeypatch.setattr("os.replace", lambda a, b: (moved.append(a.name), replace(a, b)))
    cached(tmp_path, Reply(ZIP))
    assert moved == [f"teste.{os.getpid()}.tmp"] * 2


def test_a_feed_that_unpacks_to_more_than_its_cap_is_a_fault():
    Small = feed("small", "Small", "https://example.test/s.zip", "CC0 1.0", "https://example.test", max_unzipped_mb=0)
    with pytest.raises(SourceFault, match="unpacks to"):
        operator(cls=Small).search(QUERY, 2)


def test_a_download_over_the_cap_of_the_session_is_a_fault():
    http = FeedHttp(requests.ConnectionError("Failed to perform, curl: (63) Maximum file size exceeded"))
    with pytest.raises(SourceFault, match="larger than"):
        operator(http=http).search(QUERY, 2)


def zipped(member: str, data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in FILES.items():
            z.writestr(name, data if name == member else text)
    return out.getvalue()


@pytest.mark.parametrize("broken", [
    zipped("stop_times.txt", b"trip_id,stop_id,stop_sequence,departure_time\n\xff\xfe,SA,1,08:00:00\n"),
    zipped("stops.txt", b""),
    archive(frequencies="trip_id,start_time,end_time,headway_secs\nmorning,06:00:00,09:00:00,600\n"),
    archive(agency=FILES["agency.txt"].replace("Europe/Lisbon", "Europe/Madrid")),
    archive(agency=None)])
def test_a_feed_that_cannot_be_honoured_is_a_fault(broken):
    with pytest.raises(SourceFault):
        operator(http=FeedHttp(broken)).search(QUERY, 2)


def test_the_times_of_an_azores_feed_are_read_on_its_own_clock():
    http = FeedHttp(archive(agency=FILES["agency.txt"].replace("Europe/Lisbon", "Atlantic/Azores")))
    assert "a partir de 2026-12-23 às 06:00" in answer(QUERY, http=http)


@pytest.mark.parametrize("question", ["Que linhas passam no Oriente?", "Quais são as paragens da linha 728?"])
def test_lines_and_stops_of_an_expired_feed_say_that_it_expired(question):
    assert "expirou em 2026-12-31" in answer(question, "2027-02-01T07:00")


def test_a_trip_of_the_last_day_still_answers_after_midnight():
    assert "00:30 IC" in answer(QUERY, "2027-01-01T00:15")
    assert "expirou em 2026-12-31" in answer(QUERY, "2027-01-01T05:00")


def test_the_last_day_of_the_calendar_has_service():
    assert times(answer(QUERY, "2026-12-31T07:00"))[:2] == ["08:00", "18:00"]


def test_a_call_with_no_pickup_or_no_drop_off_is_not_offered():
    rows = "trip_id,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n" \
           "morning,08:00:00,SA,1,1,0\nmorning,11:00:00,PC,2,0,0\nevening,18:00:00,SA,1,0,0\n" \
           "evening,21:00:00,PC,2,0,1\nnight,19:00:00,SA,1,0,0\nnight,22:00:00,PC,2,0,0\n"
    text = answer(QUERY, http=FeedHttp(archive(stop_times=rows)))
    assert "19:00 IC" in text and "08:00 IC" not in text and "18:00 IC" not in text


def test_a_question_about_carris_metropolitana_is_not_one_for_carris():
    carris = next(c for c in FEEDS if c.name == "carris")
    source = carris(FeedHttp(), STOPWORDS)
    assert source.fetch("Próximo autocarro da Carris Metropolitana no Marquês de Pombal") == []
    assert source._worker is None


def test_the_licences_are_those_that_the_publishers_name():
    feeds = {c.name: c for c in FEEDS}
    assert not feeds["tcb"].commercial and "no reuse licence named" in feeds["tcb"].licence
    assert '"Mais se informa que a licença utilizada é a CC4.0."' in feeds["metro-lisboa"].licence


def test_a_feed_published_only_on_a_drive_is_read_from_the_mobility_database():
    feeds = {c.name: c for c in FEEDS}
    assert feeds["mobicascais"].feed_url == "https://files.mobilitydatabase.org/mdb-1272/latest.zip"
    assert feeds["vamus"].feed_url == "https://files.mobilitydatabase.org/tld-4315/latest.zip"


# "Ribeira" is the name of one stop and part of two more; the 728 calls at those two only
RIBEIRAS = archive(
    stops=FILES["stops.txt"] + "RB,Ribeira,0,\nRI,Ribeira (Infante),0,\nRS,Ribeira (Sé),0,\n",
    trips=FILES["trips.txt"] + "R1,WD,rb,\nR2,WD,ri,\nR2,WD,rs,\n",
    stop_times=FILES["stop_times.txt"] + "rb,09:00:00,09:00:00,RB,1\nrb,09:30:00,09:30:00,SA,2\n"
               "ri,09:05:00,09:05:00,RI,1\nri,09:35:00,09:35:00,VFX,2\n"
               "rs,09:10:00,09:10:00,RS,1\nrs,09:40:00,09:40:00,PSB,2\n")


def test_a_line_picks_the_stops_of_that_name_that_it_serves():
    docs = operator(http=FeedHttp(RIBEIRAS)).fetch("Próximas partidas do autocarro 728 na Ribeira")
    text = " | ".join(d.text for d in docs)
    assert "partidas de Ribeira (Infante) (728)" in text and "partidas de Ribeira (Sé) (728)" in text
    assert "09:05" in text and "09:10" in text and "09:00" not in text and "não há" not in text


def test_a_line_and_a_destination_pick_the_stop_that_goes_there():
    text = answer("autocarro 728 da Ribeira para Vila Franca de Xira", http=FeedHttp(RIBEIRAS))
    assert "partidas de Ribeira (Infante) (728) com destino a Vila Franca de Xira" in text and "09:05" in text


def test_a_line_that_serves_none_of_the_stops_of_a_name_lists_them():
    http = FeedHttp(RIBEIRAS)
    assert answer("Próximas partidas do autocarro 728 em Porto Campanhã", http=http).startswith(
        "A linha 728 não serve Porto Campanhã, segundo")
    two = FeedHttp(archive(stops=FILES["stops.txt"] + "RB,Ribeira (Cais),0,\nRI,Ribeira (Infante),0,\n"))
    assert answer("Próximas partidas do autocarro 728 na Ribeira", http=two).startswith(
        "A linha 728 não serve nenhuma das paragens com esse nome: Ribeira (Cais), Ribeira (Infante), segundo")


def test_without_a_line_the_best_match_of_a_name_stands():
    assert "partidas de Ribeira a partir" in answer("Próximas partidas na Ribeira", http=FeedHttp(RIBEIRAS))


def test_the_short_form_of_hospital_is_read():
    http = FeedHttp(archive(stops=FILES["stops.txt"] + "HM,HOSP. S. JOÃO (METRO),0,\nHU,HOSPITAL S. JOÃO (URGÊNCIA),0,\n"))
    text = answer("Próximas partidas no Hospital de São João", http=http)
    assert "HOSP. S. JOÃO (METRO), HOSPITAL S. JOÃO (URGÊNCIA)" in text


def releases(**feeds):
    """A zip for each release, from its first day."""
    return {name: archive(feed_info=f"feed_start_date,feed_end_date\n{start},20261231\n",
                          stop_times=FILES["stop_times.txt"].replace("18:00:00", f"{hour}:00:00"))
            for name, (start, hour) in feeds.items()}


RELEASES = releases(old=("20260101", 18), new=("20261228", 19), newer=("20261230", 20))


def serve(source, release, when_, monkeypatch):
    """Build again at ``when_``, with ``release`` published."""
    clock[0] += 90_000
    source.http.body = Reply(RELEASES[release])
    source.now = at(when_)
    build(source)
    return source.fetch(f"{QUERY[:-1]} depois das 17h?")[0].text


clock = [1000.0]


@pytest.mark.parametrize("on_disk", [False, True])
def test_a_release_that_has_not_started_waits_while_the_copy_held_covers_today(tmp_path, monkeypatch, on_disk):
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    source = unbuilt(FeedHttp(RELEASES["old"]))
    source.data_dir = str(tmp_path) if on_disk else None

    def restart():
        if not on_disk:
            return source
        fresh = unbuilt(FeedHttp())
        fresh.data_dir = str(tmp_path)
        return fresh

    assert "18:00 IC" in serve(source, "old", "2026-12-23T07:00", monkeypatch)
    source = restart()
    assert "18:00 IC" in serve(source, "new", "2026-12-23T07:00", monkeypatch)
    # a release after it does not push the first one back
    source = restart()
    assert "18:00 IC" in serve(source, "newer", "2026-12-24T07:00", monkeypatch)
    source = restart()
    assert "19:00 IC" in serve(source, "newer", "2026-12-28T07:00", monkeypatch)
    source = restart()
    assert "20:00 IC" in serve(source, "newer", "2026-12-30T07:00", monkeypatch)
    if on_disk:
        assert sorted(p.name for p in (tmp_path / "gtfs").iterdir()) == ["teste.json", "teste.zip"]


def test_a_release_that_has_not_started_is_read_when_no_copy_covers_today(tmp_path):
    source = cached(tmp_path, Reply(RELEASES["new"]))
    assert "só é válido a partir de 2026-12-28" in source.fetch(QUERY)[0].text
    assert (tmp_path / "gtfs" / "teste.zip").read_bytes() == RELEASES["new"]


def test_the_small_algarve_feeds_that_are_valid_are_read_from_the_mirror():
    feeds = {c.name: c for c in FEEDS}
    for name, number in (("a-onda", 4316), ("apanha-me", 4318), ("circuito-olhao", 4319), ("sobe-e-desce", 4322)):
        assert feeds[name].feed_url == f"https://files.mobilitydatabase.org/tld-{number}/latest.zip"


def test_the_last_service_is_given_when_its_direction_is_past_the_cap():
    # nine directions with two trips each, and a tenth with one late trip, which the cap leaves out
    trips = "".join(f"R1,WD,d{d}-{i},Sentido {d}\n" for d in range(9) for i in (0, 1)) + "R1,WD,late,Sentido 9\n"
    calls = "".join(f"d{d}-{i},1{i}:00:00,1{i}:00:00,SA,1\nd{d}-{i},1{i}:30:00,1{i}:30:00,PC,2\n"
                    for d in range(9) for i in (0, 1)) + "late,23:50:00,23:50:00,SA,1\nlate,24:20:00,24:20:00,PC,2\n"
    http = FeedHttp(archive(trips="route_id,service_id,trip_id,trip_headsign\n" + trips,
                            stop_times="trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + calls))
    text = answer("Qual é o último comboio de Santa Apolónia?", http=http)
    assert "há 10 sentidos, dos quais 8 são descritos" in text and "e o último às 23:50." in text
    assert "Sentido 9" not in text


NOT_STARTED = archive(feed_info="feed_start_date,feed_end_date\n20270101,20271231\n",
                      calendar=FILES["calendar.txt"].replace("20261231", "20271231"))


@pytest.mark.parametrize("name, number", [("vai-e-vem", 4317), ("giro", 4320), ("proximo-faro", 4321)])
def test_a_feed_that_starts_on_new_year_gives_no_departure_before(name, number):
    cls = next(c for c in FEEDS if c.name == name)
    assert cls.feed_url == f"https://files.mobilitydatabase.org/tld-{number}/latest.zip"
    for question in (QUERY, "Que linhas passam no Oriente?", "Quais são as paragens da linha 728?"):
        before = answer(question, "2026-12-31T23:59", cls=cls, http=FeedHttp(NOT_STARTED))
        assert "só é válido a partir de 2027-01-01" in before and not re.search(r"\d\d:\d\d", before), question
        assert "só é válido" not in answer(question, "2027-01-01T00:01", cls=cls, http=FeedHttp(NOT_STARTED))
    assert "08:00 IC" in answer(QUERY, "2027-01-01T00:01", cls=cls, http=FeedHttp(NOT_STARTED))
