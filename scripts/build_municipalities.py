"""Write evidencia/locale/pt-municipalities.json from the legislative election files: python scripts/build_municipalities.py"""
import json
import time
from pathlib import Path

import requests

FILES = "https://www.eleicoes.mai.gov.pt/legislativas2025/assets/static/territory-children/territory-children-{}.json"
OUT = Path(__file__).parent.parent / "evidencia" / "locale" / "pt-municipalities.json"


def main():
    http = requests.Session()
    http.headers["User-Agent"] = "evidencia/1.0 (https://github.com/TigreGotico/evidencia)"

    def children(key):
        time.sleep(1)
        reply = http.get(FILES.format(key), timeout=60)
        reply.raise_for_status()
        return reply.json()

    found: dict[str, list[str]] = {}
    for district in children("LOCAL-500000"):
        for row in children(district["territoryKey"]):
            found.setdefault(row["name"], []).append(district["name"])
    rows = ",\n".join(f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
                      for k, v in sorted(found.items()))
    source = "eleicoes.mai.gov.pt, legislativas 2025: each municipality with its district, or region"
    OUT.write_text(f'{{\n"source": "{source}",\n"municipalities": {{\n{rows}\n}}\n}}\n', encoding="utf-8")
    print(f"{len(found)} names, {sum(map(len, found.values()))} municipalities")


if __name__ == "__main__":
    main()
