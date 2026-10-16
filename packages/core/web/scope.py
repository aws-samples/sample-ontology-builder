"""Which URLs belong to a web source: the start URL's host, under its path (or under the
sections picked), never a search, login or pagination page. A URL is compared in its
normal form: scheme and host lower-cased, the default port, the query and the fragment
gone, dot segments resolved, `index.html` dropped, unreserved escapes decoded."""

import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
# A path segment that names one of these is not a document.
_NOT_DOCUMENTS = {
    "search": "search",
    "login": "login",
    "signin": "login",
    "sign-in": "login",
    "logout": "login",
    "signout": "login",
    "sign-out": "login",
    "register": "login",
    "signup": "login",
    "sign-up": "login",
    "auth": "login",
    "oauth": "login",
}
_PAGINATION = re.compile(r"/page/\d+/?$")
_NOT_PAGES = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js|mjs|map|json|xml|txt|pdf|zip|gz|tgz|mp4|webm|"
    r"mp3|woff2?|ttf|eot|yml|yaml)$",
    re.I,
)
_SAFE = "/-._~!$&'()*+,;=:@%"


def normal(url: str, base: str | None = None) -> str | None:
    """The URL's normal form, or None when it is no http(s) URL of a host."""
    try:
        parts = urlsplit(urljoin(base, url.strip()) if base else url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if scheme not in _DEFAULT_PORTS or not host or parts.username or parts.password:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        netloc += f":{port}"
    path = parts.path or "/"
    trailing = path.endswith("/")
    path = posixpath.normpath(path)
    if not path.startswith("/"):
        path = "/" + path
    path = path.replace("//", "/")
    if trailing and not path.endswith("/"):
        path += "/"
    if path.endswith(("/index.html", "/index.htm")):
        path = path.rsplit("/", 1)[0] + "/"
    path = quote(unquote(path), safe=_SAFE)
    return urlunsplit((scheme, netloc, path, "", ""))


def host_of(url: str) -> str:
    return urlsplit(url).netloc


def path_of(url: str) -> str:
    return urlsplit(url).path or "/"


@dataclass(frozen=True)
class Scope:
    """The start URL's scheme and host, and the path prefixes kept (the start URL's
    folder, or the sections picked under it)."""

    origin: str
    prefixes: tuple[str, ...]

    @classmethod
    def of(cls, start_url: str, sections: list[str] | None = None) -> Scope:
        start = normal(start_url)
        if start is None:
            raise ValueError("The start URL must be an http(s) URL of a host")
        parts = urlsplit(start)
        folder = parts.path if parts.path.endswith("/") else parts.path.rsplit("/", 1)[0] + "/"
        prefixes = [folder]
        if sections:
            prefixes = []
            for section in sections:
                section = section.strip().strip("/")
                if section:
                    prefixes.append(quote(unquote(folder + section + "/"), safe=_SAFE))
            if not prefixes:
                raise ValueError("No section was named")
        return cls(f"{parts.scheme}://{parts.netloc}", tuple(prefixes))

    @property
    def host(self) -> str:
        return host_of(self.origin)

    def refusal(self, url: str) -> str | None:
        """Why the URL (in its normal form) is not one of the source's pages, or None."""
        if not url.startswith(self.origin + "/"):
            return "other_host"
        path = path_of(url)
        if not any(path.startswith(p) or path + "/" == p for p in self.prefixes):
            return "outside_prefix"
        segments = [s.lower() for s in path.split("/") if s]
        for segment in segments:
            if segment in _NOT_DOCUMENTS:
                return _NOT_DOCUMENTS[segment]
        if _PAGINATION.search(path):
            return "pagination"
        if _NOT_PAGES.search(path):
            return "not_a_page"
        return None
