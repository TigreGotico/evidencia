"""INE: official statistics of Portugal, by municipality and region where INE gives them."""
from __future__ import annotations

from evidencia.sources.base import Document
from evidencia.sources.geo import Places
from evidencia.sources.refresh import Refreshed
from evidencia.sources.statistics import Asked, Indicator, Row, Statistics, periods, read_period


TOTAL = (("Dim3", "T"),)            # both sexes, all types, all categories
INTERVAL = 2.0      # seconds between requests: the service answers 429 at about one a second
CODES = {"A": "S7A{}", "Q": "S5A{}{}", "M": "S3A{}{:02}"}
YEARLY = r"(?:dos |nos )?(?:ultimos )?(?:12|doze) meses"
SQUARE_METRE = r"medianos?|medianas?|por metro quadrado|m2|total"
INDICATORS = (
    Indicator("0012918", "População residente, total (habitantes)",
              r"habitantes|populacao residente|populacao(?= d[eoa]\b)|quantas pessoas (?:vivem|moram|residem)",
              "pessoas", "A", (("Dim3", "T"), ("Dim4", "T")), r"residentes?|total"),
    Indicator("0012094", "Nados-vivos por local de residência da mãe, total",
              r"nascimentos|nados.vivos|quantos bebes|nasceram", "nascimentos", "M", TOTAL, r"total"),
    Indicator("0012101", "Óbitos (mortes) por local de residência, total", r"obitos|numero de mortes|quantas mortes",
              "óbitos", "A", (("Dim3", "T"), ("Dim4", "T"), ("Dim5", "T")), r"total"),
    Indicator("0012136", "Taxa de desemprego trimestral, total", r"taxa de desemprego|desempregados", "%", "Q", TOTAL,
              r"total|trimestral"),
    Indicator("0012192", "Taxa de emprego anual, total", r"taxa de emprego", "%", "A", (("Dim3", "T"), ("Dim4", "T")),
              r"total|anual"),
    Indicator("0014648", "Inflação (IPC, variação homóloga), total", r"inflacao|ipc|precos no consumidor", "%", "M",
              (("Dim3", "T"),), r"homologa|homologo|variacao|total"),
    Indicator("0014657", "Inflação (IHPC, variação média dos últimos 12 meses), total", r"inflacao media|ihpc", "%",
              "M", (("Dim3", "T"),), rf"{YEARLY}|variacao|total|anual"),
    Indicator("0013428", "Produto interno bruto (PIB) a preços correntes", r"pib|produto interno bruto",
              "milhões de euros", "Q", (), r"a precos correntes|precos correntes|nominal|(?:em )?milhoes(?: de euros)?|"
              r"em euros|trimestral|total"),
    Indicator("0013431", "Crescimento do PIB em volume (variação homóloga)",
              r"crescimento (?:do pib|do produto interno bruto|da economia)|(?:quanto )?(?:a )?economia cresceu|"
              r"pib|produto interno bruto", "%", "Q", (),
              r"em volume|volume|homologo|homologa|variacao|real|trimestral"),
    Indicator("0012653", "Ganho médio mensal, total", r"(?:ganho|salario|ordenado) medio|remuneracao media", "euros",
              "A", TOTAL, r"mensal|total"),
    Indicator("0012234", "Preço mediano de venda das casas por metro quadrado nos últimos 12 meses, total",
              r"precos? (?:das casas|da habitacao|das habitacoes)|(?:preco|custa) (?:o|do|por) metro quadrado", "€/m²",
              "Q", (("Dim3", "H1"),), rf"de venda|d[ae]s casas|da habitacao|{SQUARE_METRE}|{YEARLY}"),
    Indicator("0012248", "Avaliação bancária mediana por metro quadrado, total", r"avaliacao bancaria", "€/m²", "M",
              TOTAL, SQUARE_METRE),
    Indicator("0014696", "Renda mediana de novos contratos por metro quadrado nos últimos 12 meses",
              r"rendas? (?:medianas?|medias?|das casas|de casa)|(?:preco|valor) das rendas", "€/m²", "Q", (),
              rf"{SQUARE_METRE}|(?:de |dos )?novos contratos|{YEARLY}"),
    Indicator("0012088", "Dormidas no alojamento turístico, total", r"dormidas|noites de turistas", "dormidas", "M",
              TOTAL, r"(?:no |nos )?(?:estabelecimentos de )?alojamento turistico|total"),
    Indicator("0012089", "Hóspedes no alojamento turístico, total", r"hospedes|turistas", "hóspedes", "M", TOTAL,
              r"(?:no |nos )?(?:estabelecimentos de )?alojamento turistico|total"),
    Indicator("0012909", "Índice de envelhecimento", r"envelhecimento", "idosos por 100 jovens"),
    Indicator("0013189", "Densidade populacional", r"densidade populacional", "habitantes por km²"),
    Indicator("0013044", "Taxa bruta de natalidade", r"natalidade", "‰", also=r"bruta"),
    Indicator("0012260", "Taxa de criminalidade, total", r"criminalidade", "‰", "A", TOTAL, r"total"),
    Indicator("0012244", "Constituição de empresas e outras pessoas coletivas, total",
              r"empresas (?:foram )?(?:constituidas|criadas)|constituicoes? de empresas|novas empresas",
              "constituições", "M", (("Dim3", "TOT"),), r"foram|total"),
)
# the annual indicator of a quarterly one, for a question that names a year
ANNUAL = {"0012136": Indicator("0012173", "Taxa de desemprego anual, total", "desemprego", "%", "A", TOTAL)}


class Ine(Statistics):
    """Figures of Statistics Portugal for the municipality or region in the question, or for Portugal."""
    name = "ine"
    title = "INE - Instituto Nacional de Estatística"
    homepage = "https://www.ine.pt"
    licence = "CC BY 4.0, with INE named as the source"
    description = ("Official statistics: population, births, deaths, unemployment, inflation, GDP, earnings, house "
                   "prices, rents, tourism and crime, by municipality or region where INE gives them.")
    api = "https://www.ine.pt/ine/json_indicador"
    cache_ttl = 86_400.0
    interval = INTERVAL
    indicators = INDICATORS

    def catalogue(self, code: str) -> tuple[set[str], Places]:
        """The period codes that an indicator has, and its places."""
        def read(source):
            meta = source.get_json(f"{self.api}/pindicaMeta.jsp", varcd=code, lang="PT")[0]
            members = [m for block in meta["Dimensoes"]["Categoria_Dim"] for found in block.values() for m in found]
            return ({m["categ_cod"] for m in members if m["dim_num"] == "1"},
                    Places([(m["categ_cod"], int(m["categ_nivel"]), m["categ_dsg"])
                            for m in members if m["dim_num"] == "2"]))
        return self._lists.setdefault(code, Refreshed()).get(self, code, read)

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        # the places first: "Marco de Canaveses" is no month of March
        places, rest = self.catalogue(indicator.key)[1].find(asked.rest, asked.question)
        if not places:
            return None
        period, rest = read_period(rest, self.today())
        return asked._replace(rest=rest, period=period, places=places)

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        period = asked.period
        if period and period.kind == "A":
            indicator = ANNUAL.get(indicator.key, indicator)
        available = self.catalogue(indicator.key)[0]
        url = f"{self.homepage}/xurl/indx/{indicator.key}"
        params = dict(indicator.params, op=2, varcd=indicator.key, lang="PT", Dim2=",".join(asked.places))
        notes = []
        if period:
            wanted = [CODES[indicator.frequency].format(*p) for p in periods(indicator.frequency, period)]
            found = [code for code in wanted if code in available]
            if not found:
                return [self.document(indicator, [], url, "-".join(period.names()),
                                      f"O INE não tem dados de {indicator.name} para {' e '.join(period.names())}.")]
            if period.listed:
                notes = [f"O INE não tem dados de {indicator.name} para {name}."
                         for name, item in zip(period.names(), period.items)
                         if not any(CODES[indicator.frequency].format(*p) in found
                                    for p in periods(indicator.frequency, period._replace(items=(item,))))]
            if period.kind == "A" and indicator.frequency == "Q":
                notes.append("Valores de cada trimestre; esta fonte não tem um valor do ano.")
            params["Dim1"] = ",".join(found)
        # the values of one request are kept a day, so a popular figure costs one request however it is asked
        rows, flags = self._lists.setdefault(f"{sorted(params.items())}", Refreshed()).get(
            self, indicator.name, lambda source: source.values(indicator, params))
        return self.passages(indicator, asked, rows, url, notes + flags)

    def values(self, indicator: Indicator, params: dict) -> tuple[list[Row], list[str]]:
        rows, notes = [], []
        for period, records in self.get_json(f"{self.api}/pindica.jsp", **params)[0]["Dados"].items():
            for r in records:
                flag = r.get("sinal_conv", "")
                if "valor" in r:
                    rows.append(Row(r["ind_string"].removesuffix(flag).strip(), indicator.unit, period, r["geodsg"]))
                if flag:
                    notes.append(f"{r['geodsg']}, {period}: {r['sinal_conv_desc']}.")
        return rows, notes
