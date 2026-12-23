"""BPstat: interest rates, public debt and balance of payments of Banco de Portugal."""
from __future__ import annotations

from calendar import monthrange

from evidencia.sources.base import Document
from evidencia.sources.statistics import (Asked, Indicator, Row, Statistics, flag_note, label, number_text,
                                          observations, periods)


def series(key: str, name: str, words: str, unit: str, frequency: str, domain: int, dataset: str,
           also: str = "") -> Indicator:
    return Indicator(key, name, words, unit, frequency, (("domain", domain), ("dataset", dataset)), also)


def euribor(key: str, term: str, words: str) -> Indicator:
    return series(key, f"Euribor a {term} (média mensal)", words, "%", "M", 22, "2829cb9155cb4f6ba6906db6b204c4bc",
                  r"media mensal|media|mensal")


# "euribor" with no term asks for every term
NO_TERM = r"euribor(?!(?: a)? (?:\d+|um|uma|tres|seis|doze) (?:mes|meses|ano)\b)"
RATE = r"(?:juros?|taxas?)(?: de juro)?(?: d[eoa]s?| nos?| para(?: a)?)?"
DEBT = "e2bc3b33d169f2d0885cffb9183fb48e"
PAYMENTS = "36a06e0b7d0f57014851b37e204234cc"
# every published observation carries F (SDMX: free for publication), which says nothing about the value
FLAGS = {"p": "valor provisório", "e": "valor estimado", "f": ""}
DEBT_ALSO = r"(?:de )?maastricht|trimestral|total|(?:das )?administracoes publicas"
INDICATORS = (
    euribor("13168439", "1 mês", rf"{NO_TERM}|euribor(?: a)? (?:1|um) mes"),
    euribor("13168436", "3 meses", rf"{NO_TERM}|euribor(?: a)? (?:3|tres) meses"),
    euribor("13168438", "6 meses", rf"{NO_TERM}|euribor(?: a)? (?:6|seis) meses"),
    euribor("13168437", "12 meses", rf"{NO_TERM}|euribor(?: a)? (?:12 meses|doze meses|1 ano|um ano)"),
    series("12533735", "Taxa de juro (TAA) média das novas operações de empréstimos à habitação "
           "(inclui renegociações)",
           rf"{RATE} (?:novos )?(?:creditos? |emprestimos? )?(?:a |para )?(?:a compra de )?"
           r"(?:habitacao|credito da casa)", "%", "M", 21, "6eaa8db94523f54733dddc22479c11a4",
           r"medias?|nov[oa]s(?: operacoes| contratos)?"),
    series("12519807", "Taxa de juro (TAA) média dos novos depósitos a prazo de particulares",
           rf"{RATE} (?:novos )?depositos?(?: a prazo)?", "%", "M", 21, "ec7b2a0f066656833f1013b3a2f9f189",
           r"medias?|nov[oa]s|de particulares|dos particulares"),
    series("12561506", "Dívida das administrações públicas (ótica de Maastricht), trimestral", r"divida publica",
           "milhões de euros", "Q", 28, DEBT, rf"{DEBT_ALSO}|(?:em )?milhoes(?: de euros)?|em euros"),
    series("12561507", "Dívida das administrações públicas em percentagem do PIB, trimestral", r"divida publica",
           "% do PIB", "Q", 28, DEBT, rf"{DEBT_ALSO}|(?:em )?(?:percentagem )?do pib|em percentagem"),
    series("12512877", "Saldo da balança corrente (corrigido de sazonalidade e calendário)",
           r"(?:saldo da )?balanca (?:corrente|de pagamentos)", "milhões de euros", "M", 3,
           "4c4e01bce4a325307e95143e099a1a50"),
    series("12509268", "Saldo das balanças corrente e de capital",
           r"(?:saldo d[ae]s? )?(?:balanca de capital|balancas corrente e de capital|balanca de pagamentos)",
           "milhões de euros", "M", 3, PAYMENTS),
    series("12509543", "Saldo da balança de bens", r"(?:saldo da )?balanca (?:de bens|comercial)", "milhões de euros",
           "M", 3, PAYMENTS),
)


class Bpstat(Statistics):
    """Series of Banco de Portugal for Portugal, and the Euribor of the euro area."""
    name = "bpstat"
    title = "BPstat - Banco de Portugal"
    homepage = "https://bpstat.bportugal.pt"
    licence = "Banco de Portugal; no reuse terms read"
    commercial = False
    description = ("Euribor monthly averages, mortgage and deposit interest rates, public debt and balance of "
                   "payments.")
    api = "https://bpstat.bportugal.pt/data/v1"
    cache_ttl = 3600.0
    indicators = INDICATORS
    filler = frozenset("saldo juro juros banco bpstat".split())

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        source = dict(indicator.params)
        url = f"{self.homepage}/serie/{indicator.key}"
        area = "área do euro" if source["domain"] == 22 else "Portugal"
        period, params = asked.period, {"obs_last_n": 1}
        wanted = periods(indicator.frequency, period) if period else []
        if wanted:
            step = 3 if indicator.frequency == "Q" else 1       # a quarter is dated at its last month
            (first_year, first), (last_year, last) = min(wanted), max(wanted)
            first, last = first * step - step + 1, last * step
            params = {"obs_since": f"{first_year}-{first:02}-01",
                      "obs_to": f"{last_year}-{last:02}-{monthrange(last_year, last)[1]}"}
        rows, notes = [], []
        if not period or wanted:
            data = self.exact(f"{self.api}/domains/{source['domain']}/datasets/{source['dataset']}/", lang="PT",
                              series_ids=indicator.key, **params)
            if any(size > 1 for dimension, size in zip(data["id"], data["size"]) if dimension != "reference_date"):
                raise ValueError(f"the reply for series {indicator.key} holds more than one series")
            for at, value, flag in observations(data):
                year, month = map(int, at["reference_date"].split("-")[:2])
                number = month if indicator.frequency == "M" else (month + 2) // 3
                if wanted and (year, number) not in wanted:
                    continue
                when = label(indicator.frequency, year, number)
                rows.append(Row(number_text(value), indicator.unit, when, area))
                if said := flag and flag_note(flag, FLAGS):
                    notes.append(f"{when}: {said}.")
        if not rows and period:
            notes = [f"O Banco de Portugal não tem dados de {indicator.name} para {' e '.join(period.names())}."]
        return self.passages(indicator, asked, rows, url, notes)
