"""The errors of a source that cannot answer."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET

import requests


class SourceUnavailable(RuntimeError):
    """A remote source could not be reached or returned something unreadable."""


class SourceFault(SourceUnavailable):
    """A source replied in a form evidencia could not use, or evidencia's code for that source failed."""
    reported = False        # counted and logged; readers of one fetch receive one error


class SourceLoading(SourceUnavailable):
    """The source is not ready to answer yet: neither a failure of the service nor a fault."""


# the service cannot be reached, or the text to or from it cannot be encoded or decoded. RuntimeError: a challenge or a
# solver that failed
OUTAGE = (SourceUnavailable, requests.RequestException, OSError, RuntimeError, json.JSONDecodeError, UnicodeError,
          ET.ParseError)


def classify(name: str, error: Exception) -> Exception:
    """``error`` itself for an outage or a fault, else a SourceFault that it caused."""
    # both are RuntimeError, and neither says that the service is down
    if isinstance(error, OUTAGE) and not isinstance(error, (RecursionError, NotImplementedError)):
        return error
    fault = SourceFault(f"{name}: {type(error).__name__}: {error}")
    fault.__cause__ = error
    return fault
