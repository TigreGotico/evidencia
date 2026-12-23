"""Compare each code of `legislacao`, in the version in force on a day, with the text of the Diário da República:

    python scripts/check_codes.py 2027-06-10

It prints the entries that the withheld list of a code needs: the articles whose new text is in force on that day and
is not in the file of the repository. It reads the Diário da República as its web page does, a request every 2 s.
"""
import re
import sys
import time

import requests

from evidencia.sources.legislacao import CODES, COMMIT, DR, articles, order

SITE = "https://diariodarepublica.pt/dr"
FILES = "https://github.com/legalize-dev/legalize-pt/commits/main/pt/{}.md.atom"
RAW = "https://raw.githubusercontent.com/legalize-dev/legalize-pt/{}/pt/{}.md"
VIEW = "LegislacaoConsolidada.LegCons_Detalhe"
NAME = re.compile(r"Artigo (\d+)(?:\.º)?(-[A-Z]+)?")
# dates that the Diário da República gives wrong: the Decreto-Lei 222/2026 of 09/12/2026 is in force six months after
# it was published (article 6), and the site dates one of its changes 2026-06-09
CORRECTED = {("Decreto-Lei n.º 222/2026", "2026-06-09"): "2027-06-09"}

http = requests.Session()
http.headers["User-Agent"] = "evidencia/1.0 (https://github.com/TigreGotico/evidencia)"


def request(method: str, url: str, **kwargs) -> requests.Response:
    time.sleep(2)
    reply = http.request(method, url, timeout=120, **kwargs)
    reply.raise_for_status()
    return reply


class Site:
    """The data actions of the page of a consolidated act."""

    def __init__(self):
        script = request("GET", f"{SITE}/scripts/OutSystems.js").text
        self.token = re.search(r'(?:AnonymousCSRFToken\s*=\s*|"X-CSRFToken",|csrfTokenValue\s*=\s*)"([^"]+)"', script)[1]
        self.module = request("GET", f"{SITE}/moduleservices/moduleversioninfo").json()["versionToken"]
        page = request("GET", f"{SITE}/scripts/dr.{VIEW}.mvc.js").text
        calls = r'callDataAction\s*\(\s*"([^"]+)"\s*,\s*(?:"[0-9a-f-]{36}"\s*,\s*)?"([^"]+)"\s*,\s*"([^"]+)"'
        self.actions = {m[1]: (m[2], m[3]) for m in re.finditer(calls, page)}

    def call(self, action: str, variables: dict) -> dict:
        path, api = self.actions[action]
        body = {"versionInfo": {"moduleVersion": self.module, "apiVersion": api}, "viewName": VIEW,
                "screenData": {"variables": variables}, "clientVariables": {}}
        data = request("POST", f"{SITE}/{path.lstrip('/')}", json=body, headers={"X-CSRFToken": self.token}).json()
        if data.get("exception"):
            raise RuntimeError(data["exception"])
        return data["data"]

    def rows(self, url: str) -> list[dict]:
        """The articles of the act at ``url``, each in its latest text."""
        tipo, key = url.split("/")
        year, fragment = key.split("-")
        screen = {"DiplomaLegisId": "0", "IsRended": True, "DiplomaFragId": fragment, "DataSelecionada": "2100-01-01",
                  "FragmentoVersaoId": "0", "Ano": int(year), "DataAux": "2100-01-01", "Tipo": tipo,
                  "_tipoInDataFetchStatus": 1, "Key": f"{year}-{fragment}", "_keyInDataFetchStatus": 1,
                  "ShowRevogados": True, "WithConteudoRevogado": True, "WithAlteracoes": True,
                  "IndiceList": {"List": [], "EmptyListItem": {}}, "GetDiplomaFragByIdAndApplicationSetting": {}}
        header = self.call("DataActionGetDiplomaFragByIdAndApplicationSetting", screen)
        screen["DiplomaLegisId"] = header["ConsolidadaConteudoDetalhe"]["DiplomaLegis"]["Id"]
        screen["GetDiplomaFragByIdAndApplicationSetting"] = header
        return self.call("DataActionGetData", screen)["LegConsBase"]["List"]


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text))
    return re.sub(r"\s+", "", text).replace("—", "-").replace("\\", "").replace("*", "")


def latest(rows: list[dict]) -> dict[str, tuple[str, str, str]]:
    """The text of each article of the code, the act that last changed it and the day that act gives for it. The
    articles of the decree that approves the code come before its signature."""
    start = next((i for i, row in enumerate(rows[:len(rows) // 2])
                  if row["ConsolidacaoFragmento"]["Name"].strip() == "Assinatura"), 0)
    found = {}
    for row in rows[start:]:
        if name := NAME.fullmatch(row["ConsolidacaoFragmento"]["Name"].strip()):
            version = row["FragmentoVersao"]
            note = row["ConsolidacaoFragmento"].get("AssociacaoDescription", "")
            act = re.search(r"\[L\](.*?)\s+-\s+Diário", note)
            act = act[1] if act else ""
            said = re.search(r"(?:em vigor|com efeitos) a partir de (\d{4}-\d\d-\d\d)", note)
            day = said[1] if said else version["DataEntradaVigor"][:10]
            day = "" if day.startswith("1900") else CORRECTED.get((act, day), day)
            found[name[1] + (name[2] or "").lower()] = (version["Texto"] or "", act, day)
    return found


def main(day: str):
    site = Site()
    official = {code.path: latest(site.rows(code.url)) for code in CODES}
    # an act that dates one of its changes and not another: the other takes the same day
    days = {act: when for rows in official.values() for _, act, when in rows.values() if act and when}
    for code in CODES:
        entries = COMMIT.findall(request("GET", FILES.format(code.path)).text)
        commit = next(sha for sha, when in entries if when <= day)
        text = request("GET", RAW.format(commit, code.path)).content.decode("utf-8")
        ours = articles(text, code.later)
        differ, later = [], 0
        for key, (theirs, act, when) in sorted(official[code.path].items(), key=lambda item: order(item[0])):
            if order(key)[0] > code.last or key in ours and clean(" ".join(ours[key][1])) == clean(theirs):
                continue
            when = when or days.get(act, "")
            if when > day:
                later += 1
            else:
                differ.append((key, when, act, "" if key in ours else "  # not in the file"))
        print(f"# {code.name}: {len(official[code.path])} articles, file {commit[:10]} of {DR + code.url}; "
              f"{len(differ)} to withhold on {day}, {later} with a later text")
        for key, when, act, note in differ:
            print(f'    ("{key}", "{when or "DATE UNKNOWN: read the act"}", "{act}"),{note}')


if __name__ == "__main__":
    main(sys.argv[1])
