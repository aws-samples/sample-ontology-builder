"""robots.txt as RFC 9309 reads it: the group naming our product token (else `*`), its
longest matching rule deciding (Allow on a tie), `*` and `$` in a rule's path, and the
sitemaps it lists. The standard library's robotparser takes the first rule that matches
and no wildcards, which lets a `Disallow: /*?` through: so not that.

A robots.txt that could not be fetched for a server error disallows everything (RFC 9309
§2.3.1.4); one that does not exist (4xx) allows everything."""

import re
from contextlib import suppress
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

PRODUCT = "knoria"
MAX_BYTES = 500 * 1024


@dataclass(frozen=True)
class Rule:
    allow: bool
    path: str

    def matches(self, path: str) -> bool:
        return _pattern(self.path).match(path) is not None


@dataclass
class Robots:
    rules: list[Rule] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)
    crawl_delay: float | None = None
    disallow_all: bool = False

    def allowed(self, url: str) -> bool:
        if self.disallow_all:
            return False
        parts = urlsplit(url)
        path = _decoded(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if path == "/robots.txt":
            return True
        best: Rule | None = None
        for rule in self.rules:
            if not rule.path or not rule.matches(path):
                continue
            if (
                best is None
                or len(rule.path) > len(best.path)
                or (len(rule.path) == len(best.path) and rule.allow)
            ):
                best = rule
        return best is None or best.allow


def _decoded(path: str) -> str:
    # %2F stays encoded: it is not a separator.
    return unquote(path.replace("%2F", "%252F").replace("%2f", "%252F"))


def _pattern(path: str) -> re.Pattern[str]:
    anchored = path.endswith("$")
    body = _decoded(path[:-1] if anchored else path)
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""))


def parse(text: str, product: str = PRODUCT) -> Robots:
    """The rules of the group for `product` (case-insensitive), else of `*`."""
    groups: list[tuple[list[str], list[Rule], float | None]] = []
    sitemaps: list[str] = []
    agents: list[str] = []
    rules: list[Rule] = []
    delay: float | None = None
    in_rules = False
    for raw in text[:MAX_BYTES].splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "sitemap":
            if value:
                sitemaps.append(value)
            continue
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules, delay))
                agents, rules, delay, in_rules = [], [], None, False
            agents.append(value.lower())
        elif key in {"allow", "disallow"}:
            in_rules = True
            if agents:
                rules.append(Rule(allow=key == "allow", path=value))
        elif key == "crawl-delay":
            in_rules = True
            with suppress(ValueError):
                delay = float(value)
    if agents:
        groups.append((agents, rules, delay))
    mine = [g for g in groups if any(a != "*" and a in product.lower() for a in g[0])]
    chosen = mine or [g for g in groups if "*" in g[0]]
    merged: list[Rule] = [r for g in chosen for r in g[1]]
    delays = [g[2] for g in chosen if g[2] is not None]
    return Robots(rules=merged, sitemaps=sitemaps, crawl_delay=max(delays) if delays else None)


def of_status(status: int, text: str) -> Robots:
    """The robots.txt a response says: its rules (2xx), none (4xx), all refused (else)."""
    if 200 <= status < 300:
        return parse(text)
    if 400 <= status < 500:
        return Robots()
    return Robots(disallow_all=True)
