import re
from importlib.metadata import version
from pathlib import Path

import evidencia


def test_package_version_equals_the_version_file():
    text = (Path(__file__).parent.parent / "evidencia" / "version.py").read_text()
    parts = dict(re.findall(r"^VERSION_(\w+) = (\d+)$", text, re.M))
    expected = "{MAJOR}.{MINOR}.{BUILD}".format(**parts)
    if int(parts["ALPHA"]):
        expected += f"a{parts['ALPHA']}"
    assert evidencia.__version__ == expected
    assert version("evidencia") == expected
