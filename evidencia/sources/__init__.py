"""Remote knowledge sources: public Portuguese services searched at question time."""
from __future__ import annotations

from unblock_requests import CloudflareSession

from evidencia.index import Embed
from evidencia.sources.arquivo_pt import ArquivoPt
from evidencia.sources.base import Document, RemoteSource, Source
from evidencia.sources.bpstat import Bpstat
from evidencia.sources.carris import CarrisMetropolitana
from evidencia.sources.catalogues import (AguedaDados, CascaisDados, Ckan, DadosGov, Opendatasoft, PortoDados,
                                          SnsTransparencia)
from evidencia.sources.dgeg import Dgeg
from evidencia.sources.dicionario_aberto import DicionarioAberto
from evidencia.sources.dns_pt import DnsPt
from evidencia.sources.ecb import Ecb
from evidencia.sources.errors import SourceFault, SourceUnavailable
from evidencia.sources.eurostat import Eurostat
from evidencia.sources.eredes import ERedes
from evidencia.sources.geoapi_pt import GeoApiPt
from evidencia.sources.gleif import Gleif
from evidencia.sources.gov_pt import GovPt
from evidencia.sources.iefp import Iefp
from evidencia.sources.igcp import Igcp
from evidencia.sources.ine import Ine
from evidencia.sources.ipma import Ipma
from evidencia.sources.mediawiki import MediaWiki, Wikipedia, Wikisource, Wiktionary
from evidencia.sources.nif import valid_nif
from evidencia.sources.ren import Ren
from evidencia.sources.rss import Rss, RtpNoticias
from evidencia.sources.text import tails
from evidencia.sources.vies import Vies
from evidencia.sources.wikidata import Wikidata


CATALOG: dict[str, type[RemoteSource]] = {cls.name: cls for cls in
                                          (Wikipedia, Wikisource, Wiktionary, Wikidata, DicionarioAberto, ArquivoPt,
                                           GovPt, GeoApiPt, Ipma, DadosGov, Vies, Gleif, DnsPt, Dgeg, CarrisMetropolitana, RtpNoticias,
                                           CascaisDados, AguedaDados, PortoDados, SnsTransparencia, Iefp,
                                           Ine, Bpstat, Ecb, Ren, Eurostat,
                                           ERedes, Igcp)}


def build_sources(names: list[str], user_agent: str, stopwords: frozenset[str], lang: str, timeout: float,
                  embed: Embed | None = None, *, transport: str | None = None, flaresolverr_url: str | None = None,
                  browserless_url: str | None = None) -> dict[str, RemoteSource]:
    """The named sources, sharing one session. It sends each request with the TLS handshake of a browser, and
    with ``flaresolverr_url`` it sends a GET that a site refuses again through FlareSolverr. It never answers from
    an archived copy, because a passage must say what the source says now."""
    unknown = set(names) - set(CATALOG)
    if unknown:
        raise ValueError(f"unknown sources {sorted(unknown)}; known: {sorted(CATALOG)}")
    from curl_cffi.const import CurlOpt
    http = CloudflareSession(mode=transport or "curl_cffi", flaresolverr_url=flaresolverr_url, flaresolverr_fallback=True,
                             browserless_url=browserless_url, wayback_fallback=False, env_prefix="EVIDENCIA_SESSION",   # Config reads the documented variables
                             flaresolverr_timeout_ms=int(timeout * 1000), browserless_timeout_ms=int(timeout * 1000),
                             # curl reads a whole reply before the source sees it, so curl stops at the largest cap
                             curl_options={CurlOpt.MAXFILESIZE_LARGE: max(CATALOG[n].max_bytes for n in names or CATALOG)})
    http.headers["User-Agent"] = user_agent
    return {name: CATALOG[name](http, stopwords, lang, timeout, embed) for name in names}
