"""DNS.pt: the WHOIS of .pt domains."""
from __future__ import annotations

import re
import socket
import time

import requests

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.errors import SourceUnavailable


DOMAIN = re.compile(r"(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+pt\b", re.I)
SECOND_LEVEL = {"com", "org", "edu", "int", "publ", "net", "nome"}   # .pt names registered one level down


class DnsPt(RemoteSource):
    """The .pt registry: holder, dates and name servers of each .pt domain in the question, from its WHOIS."""
    name = "dns.pt"
    title = "DNS.pt"
    homepage = "https://www.dns.pt"
    licence = "DNS.pt WHOIS terms; no reuse licence stated"
    commercial = False
    description = "The holder, registration and expiry dates and name servers of a .pt domain named in the question."
    server = ("whois.dns.pt", 43)
    pool = 2
    connect = staticmethod(socket.create_connection)

    def fetch(self, question: str) -> list[Document]:
        domains = list(dict.fromkeys(self.registered(d.lower()) for d in DOMAIN.findall(question)))[:self.pool]
        with ContextPool(max(len(domains), 1)) as pool:
            return list(pool.map(self.whois, domains))

    @staticmethod
    def registered(host: str) -> str:
        """The registered domain of a host: www.sapo.pt is sapo.pt, and a.empresa.com.pt is empresa.com.pt."""
        labels = host.split(".")
        return ".".join(labels[-3:] if len(labels) > 2 and labels[-2] in SECOND_LEVEL else labels[-2:])

    def whois(self, domain: str) -> Document:
        deadline = time.monotonic() + self.timeout
        reply = bytearray()
        with self.connect(self.server, timeout=self.timeout) as conn:
            conn.sendall(f"{domain}\r\n".encode("idna"))
            while block := conn.recv(4096):
                reply += block
                if len(reply) > self.max_bytes:
                    raise requests.RequestException(f"{self.server[0]}: reply of more than {self.max_bytes} bytes")
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{self.server[0]}: no complete reply in {self.timeout} s")
        text = reply.decode("utf-8", errors="replace")
        url = f"{self.homepage}/pt/"
        if "no match" in text.casefold():
            return Document(domain, domain, url, f"O domínio {domain} não está registado.")
        fields: dict[str, list[str]] = {}
        for line in text.splitlines():
            key, sep, value = line.partition(":")
            if sep and value.strip():
                fields.setdefault(key.strip(), []).append(value.strip())
        if "Domain" not in fields:
            if not text.strip() or "limit exceeded" in text.casefold():
                raise SourceUnavailable(f"{self.name}: no domain record: empty reply or query limit exceeded")
            raise ValueError(f"{self.server[0]}: no domain record in the reply for {domain}")
        first = lambda key: (fields.get(key) or [""])[0]
        day = lambda key: first(key).split(" ")[0]
        lines = []
        if first("Creation Date"):
            expiry = f" e expira em {day('Expiration Date')}" if first("Expiration Date") else ""
            lines.append(f"O domínio {domain} foi registado em {day('Creation Date')}{expiry}.")
        if first("Domain Status"):
            lines.append(f"O estado do domínio {domain} é {first('Domain Status')}.")
        if first("Owner Name"):
            locality = f", de {first('Owner Locality')}" if first("Owner Locality") else ""
            lines.append(f"O titular do domínio {domain} é {first('Owner Name')}{locality}.")
        if servers := [v.split("|")[0].strip() for v in fields.get("Name Server", [])]:
            lines.append(f"Os servidores de nomes do domínio {domain} são {', '.join(servers)}.")
        return Document(domain, domain, url, "\n\n".join(lines) or f"O domínio {domain} está registado.")
