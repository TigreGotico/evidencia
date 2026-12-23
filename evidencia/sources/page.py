"""The text of an HTML page or fragment, read once from start to end."""
from __future__ import annotations

import re
from html.parser import HTMLParser


HIDDEN = {"script", "style", "noscript", "template"}
BLOCKS = {"br", "p", "div", "li", "ul", "ol", "tr", "td", "h1", "h2", "h3", "h4", "h5", "h6"}
# control characters, and the characters that reorder the text around them
CONTROL = re.compile("[\\x00-\\x08\\x0e-\\x1b\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]")


def tidy(parts: list[str]) -> str:
    return " ".join(CONTROL.sub("", "".join(parts)).split())


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in HIDDEN:
            self.hidden += 1
        elif tag in BLOCKS:
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag in HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in BLOCKS:
            self.text.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def clean(html: str) -> str:
    """The visible text on one line, without tags, scripts, control characters or direction overrides."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    return tidy(parser.text)


class Items(_Text):
    """The values of each item of a listing page. ``item`` is the (tag, class) of the element that holds one item.
    ``parts`` names each value with the (tag, class, attribute) of the first element of the item, itself included,
    that holds it; an empty tag or class matches any, and an empty attribute gives the text of the element."""

    def __init__(self, item: tuple[str, str], parts: dict[str, tuple[str, str, str]]):
        super().__init__()
        self.item, self.parts = item, parts
        self.items: list[dict[str, str]] = []
        self.found: dict[str, list[str]] | None = None
        self.depth = 0
        self.open: dict[str, list] = {}     # part: [its tag, how many of that tag are open]

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == self.item[0] and self.item[1] in classes:
            self.end_item()     # items do not nest, so this also ends an item that was not closed
            self.found, self.depth = {}, 0
        if self.found is None:
            return
        self.depth += tag == self.item[0]
        for name, part in self.open.items():
            part[1] += tag == part[0]
            if tag in BLOCKS:
                self.found[name].append(" ")
        for name, (of_tag, of_class, attribute) in self.parts.items():
            if name not in self.found and of_tag in ("", tag) and (not of_class or of_class in classes):
                if attribute:
                    self.found[name] = [attrs.get(attribute) or ""]
                else:
                    self.found[name], self.open[name] = [], [tag, 1]

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if self.found is None:
            return
        for name, part in list(self.open.items()):
            part[1] -= tag == part[0]
            if not part[1]:
                del self.open[name]
        self.depth -= tag == self.item[0]
        if not self.depth:
            self.end_item()

    def handle_data(self, data):
        if not self.hidden:
            for name in self.open:
                self.found[name].append(data)

    def end_item(self):
        if self.found is not None:
            self.items.append({name: tidy(parts) for name, parts in self.found.items()})
        self.found, self.open = None, {}

    def close(self):
        super().close()
        self.end_item()
