"""The Portuguese tax number, NIF or NIPC, as a question names it."""
from __future__ import annotations

import re


NIF = re.compile(r"(?<![\d-])[1-9]\d{8}(?![\d-])")
# a phone number also has 9 digits, so a number is a NIF only in a question about a tax number
NIF_CONTEXT = re.compile(r"\b(?:nifs?|nipcs?|contribuintes?|iva|vat|fiscal|colec?tiva)\b|\b(?:pt|nif|nipc)\d{9}\b", re.I)


def nifs(question: str) -> list[str]:
    """The NIFs in a question that names a tax number, with a valid check digit."""
    return [n for n in NIF.findall(question) if valid_nif(n)] if NIF_CONTEXT.search(question) else []


def valid_nif(nif: str) -> bool:
    """The check digit of a Portuguese NIF or NIPC: the weighted sum of the first eight digits, modulo 11."""
    check = 11 - sum(int(d) * w for d, w in zip(nif[:8], range(9, 1, -1))) % 11
    return int(nif[8]) == (0 if check >= 10 else check)
