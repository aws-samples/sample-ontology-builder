"""A Markdown file as its site would show it: the text a reader sees, to read and cite.

Docs-site Markdown carries what its generator renders: front matter, shortcodes (Hugo's
`{{< note >}}…{{< /note >}}` and `{{% … %}}`), admonitions (Docusaurus' `:::note … :::`,
MkDocs' `!!! note`), Liquid tags (Jekyll's `{% include … %}`). Left raw, a reader of the
text takes them for defects of the document. Here:

- front matter goes; its title (unless the text has its own first heading) and
  description open the text;
- a paired shortcode or an admonition keeps what it holds, labelled with its own name or
  title ("**Note:** …"); a disclosure or a tab keeps its title above its content;
- a shortcode that shows an image becomes an image reference, `![alt](src)`, as an
  `<img>` does; an icon is said by its name ("the ellipsis menu"), a button by its words
  (a link when it goes somewhere); one that only shows something (a video) is dropped;
- Liquid tags are dropped (a `{% highlight %}` block becomes a code fence, a
  `{% raw %}` block keeps its content as written), and so are HTML comments.

Code is the source's exactly: nothing inside a fence or a `code span` is rewritten.

The file is stored as it came; this text is what the segments hold, and so what every
quote is found in. `referenced_images` lists, in a segment's text, the pictures it
refers to: a Markdown file is uploaded alone, so none of them is there to look at.
"""

import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field

from core.documents.model import ReferencedImage

# What prepares a Markdown file: bumped when the text it makes of one changes.
VERSION = "markdown-3"

# Paired shortcodes and admonitions said as a labelled paragraph.
_ADMONITIONS = {
    "abstract",
    "admonition",
    "alert",
    "attention",
    "bug",
    "callout",
    "caution",
    "danger",
    "error",
    "example",
    "failure",
    "hint",
    "important",
    "info",
    "note",
    "notice",
    "question",
    "quote",
    "success",
    "summary",
    "tip",
    "todo",
    "warning",
}
# Names whose kind is said in an argument ({{< hint warning >}}, {{< alert color="info" >}}).
_GENERIC = {"admonition", "alert", "callout", "hint", "notice"}
# Paired ones whose title is a heading over their content.
_TITLED = {"accordion", "collapse", "details", "expand", "spoiler", "tab", "tabitem", "toggle"}
# Standalone ones that put a picture on the page.
_IMAGES = {"figure", "gallery", "image", "image-block", "imageblock", "img", "picture"}
# Standalone ones that stand for a link's target.
_LINKS = {"ref", "relref"}
# Ones that show a glyph of the screen ("open the {{< icon ellipsis >}} menu"): said by
# its name, as the sentence needs it.
_ICONS = {"bi", "emoji", "fa", "fab", "far", "fas", "octicon"}
# Ones that show a button: said by their words, a link when they go somewhere.
_BUTTONS = {"btn", "button", "cta", "link-button"}

# A shortcode's arguments never hold another opening ({{ or {%): a match ends there, so a
# file of openings never closed is still read in time proportional to its length.
_SHORTCODE = re.compile(
    r"\{\{(?P<delim>[<%])\s*(?P<close>/)?\s*"
    r"(?P<name>[A-Za-z_][\w-]*(?:/[\w-]+)*)"
    r"(?P<args>(?:[^>%{]|\{(?![{%])|>(?!\}\})|%(?!\}\})){0,2000}?)"
    r"\s*(?P<self>/)?\s*[>%]\}\}",
)
_ARGUMENT = re.compile(
    r"""(?:(?P<key>[\w-]+)\s*=\s*)?"""
    r"""(?:"(?P<double>(?:[^"\\]|\\.)*)"|'(?P<single>[^']*)'|`(?P<tick>[^`]*)`|(?P<bare>[^\s"'`=]+))"""
)
_FENCE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(.{1,2000}?)(?<!`)\1(?!`)")
# Paired spans, each an opening and its closing (see _spans).
_ESCAPED = (re.compile(r"\{\{([<%])/\*\s*"), re.compile(r"\s*\*/([>%])\}\}"))
_HUGO_COMMENT = (re.compile(r"\{\{/\*"), re.compile(r"\*/\}\}"))
_HUGO_HIGHLIGHT = (
    re.compile(r"\{\{[<%]\s*highlight\b(?P<args>[^>%{\n]{0,500})[>%]\}\}\n?"),
    re.compile(r"\{\{[<%]\s*/highlight\s*[>%]\}\}"),
)
_LIQUID_HIGHLIGHT = (
    re.compile(r"\{%-?\s*highlight\s+(?P<lang>[\w+#.-]+)[^%{\n]{0,500}%\}\n?"),
    re.compile(r"\{%-?\s*endhighlight\s*-?%\}"),
)
_LIQUID_RAW = (re.compile(r"\{%-?\s*raw\s*-?%\}"), re.compile(r"\{%-?\s*endraw\s*-?%\}"))
_LIQUID_COMMENT = (
    re.compile(r"\{%-?\s*comment\s*-?%\}"),
    re.compile(r"\{%-?\s*endcomment\s*-?%\}"),
)
_HTML_COMMENT = (re.compile(r"<!--"), re.compile(r"--!?>"))
_LIQUID_TAG = re.compile(r"(?<!\{)\{%(?:[^%{]|%(?!\})|\{(?![{%])){0,2000}%\}(?!\})")
# How deep shortcodes and admonitions nest before an opening is taken as standing alone.
MOST_NESTED = 32
_IMG_TAG = re.compile(r"<img\b(?P<attrs>[^>]*?)/?>", re.I)
_ATTRIBUTE = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_HEADING_ID = re.compile(r"(?m)^(#{1,6}[ \t].*?)[ \t]*\{#[\w:.-]+\}[ \t]*$")
_GITHUB_ALERT = re.compile(r"(?m)^(>[ \t]*)\[!(\w+)\][ \t]*$")
_COLON_OPEN = re.compile(
    r"^(?P<indent>[ \t]*)(?P<colons>:{3,})[ \t]*(?P<kind>[A-Za-z][\w-]*)"
    r"(?:\[(?P<bracket>[^\]]*)\])?[ \t]*(?P<title>.*?)[ \t]*(?:\{[^}]*\})?[ \t]*$"
)
_COLON_CLOSE = re.compile(r"^[ \t]*(?P<colons>:{3,})[ \t]*$")
_BANG = re.compile(r"^(?P<indent>[ \t]*)(?:!!!|\?\?\?\+?)[ \t]+(?P<kind>[\w-]+)(?P<title>.*)$")
_IMAGE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<src><[^>]*>|[^)\s]+)(?:\s+[\"'(][^)]*)?\)")
_IMAGE_BY_LABEL = re.compile(r"!\[(?P<alt>[^\]]*)\]\[(?P<label>[^\]]*)\]")
_DEFINITION = re.compile(r"(?m)^[ \t]{0,3}\[(?P<label>[^\]]+)\]:[ \t]*(?P<url><[^>]*>|\S+)")
_YAML = re.compile(r"\A---[ \t]*\n(?P<body>.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.S)
_TOML = re.compile(r"\A\+\+\+[ \t]*\n(?P<body>.*?)\n\+\+\+[ \t]*(?:\n|\Z)", re.S)

# Marks in the text while it is rewritten: code kept aside (block, inline) and what was
# dropped from a line (its spacing mended at the end). No Markdown file has them: they
# are removed from the input first.
_BLOCK = "\x02"
_INLINE = "\x03"
_DROPPED = "\x01"
_MARKS = re.compile(r"[\x01\x02\x03]")


@dataclass
class Normalized:
    text: str
    # The front matter's, when it had them.
    title: str = ""
    description: str = ""


def normalize(markdown: str) -> Normalized:
    text = _MARKS.sub("", markdown.replace("\r\n", "\n").replace("\r", "\n"))
    text, title, description = _front_matter(text)
    kept = _Kept()
    text = kept.code(text)
    # A shortcode written to be shown ({{</* note */>}}) is shown as written.
    text = _spans(
        text, _ESCAPED, lambda o, inner, c: kept.inline(f"{{{{{o[1]} {inner.strip()} {c[1]}}}}}")
    )
    text = _spans(
        text, _HUGO_HIGHLIGHT, lambda o, code, _: kept.block(_fenced(_language(o["args"]), code))
    )
    text = _spans(text, _LIQUID_HIGHLIGHT, lambda o, code, _: kept.block(_fenced(o["lang"], code)))
    text = _spans(text, _LIQUID_RAW, lambda _, body, __: kept.inline(body))
    for comment in (_HUGO_COMMENT, _LIQUID_COMMENT, _HTML_COMMENT):
        text = _spans(text, comment, lambda *_: _DROPPED)
    text = _LIQUID_TAG.sub(_DROPPED, text)
    text = _admonitions(text)
    text = _shortcodes(text)
    text = _IMG_TAG.sub(_img, text)
    text = _HEADING_ID.sub(r"\1", text)
    text = _GITHUB_ALERT.sub(lambda m: f"{m[1]}**{m[2].capitalize()}:**", text)
    text = kept.restore(_mended(text)).strip("\n")
    return Normalized(text=_opened(text, title, description), title=title, description=description)


def _spans(
    text: str,
    pair: tuple[re.Pattern[str], re.Pattern[str]],
    replace: Callable[[re.Match[str], str, re.Match[str]], str],
) -> str:
    """Each span from an opening to the closing after it, replaced by what `replace` makes
    of the two and what is between. Read once, front to back: an opening with no closing
    after it ends the reading, there being none for any later one either."""
    opening, closing = pair
    out, at = [], 0
    while (start := opening.search(text, at)) is not None:
        end = closing.search(text, start.end())
        if end is None:
            break
        out += [text[at : start.start()], replace(start, text[start.end() : end.start()], end)]
        at = end.end()
    out.append(text[at:])
    return "".join(out)


def _opened(text: str, title: str, description: str) -> str:
    """The text opened by the front matter's title, unless it has a first heading of its
    own, and its description below that heading, unless the text says it already."""
    heading, rest = "", text
    if re.match(r"#[ \t]", text):
        heading, _, rest = text.partition("\n")
    elif title:
        heading = f"# {title}"
    lead = [heading] if heading else []
    if description and description not in text:
        lead.append(description)
    return "\n\n".join([*lead, rest.strip("\n")]) if lead else text


def referenced_images(text: str, definitions: dict[str, str]) -> list[ReferencedImage]:
    """The pictures `text` refers to outside its code, where; `definitions` are the
    file's link reference definitions (`[label]: url`) by lower-cased label."""
    seen = _without_code(text)
    found = [
        ReferencedImage(src=_url(m["src"]), alt=m["alt"].strip(), start=m.start(), end=m.end())
        for m in _IMAGE.finditer(seen)
    ]
    for m in _IMAGE_BY_LABEL.finditer(seen):
        label = (m["label"] or m["alt"]).strip().lower()
        if label in definitions:
            found.append(
                ReferencedImage(
                    src=definitions[label], alt=m["alt"].strip(), start=m.start(), end=m.end()
                )
            )
    return sorted(found, key=lambda image: image.start)


def definitions(text: str) -> dict[str, str]:
    """The file's link reference definitions, `[label]: url`, by lower-cased label."""
    found = _DEFINITION.finditer(_without_code(text))
    return {m["label"].strip().lower(): _url(m["url"]) for m in found}


class _Kept:
    """Code taken out of the text while the rest is rewritten, and put back as it was."""

    def __init__(self) -> None:
        self.kept: list[str] = []

    def _mark(self, mark: str, original: str) -> str:
        self.kept.append(original)
        return f"{mark}{len(self.kept) - 1}{mark}"

    def block(self, original: str) -> str:
        return self._mark(_BLOCK, original)

    def inline(self, original: str) -> str:
        return self._mark(_INLINE, original)

    def code(self, text: str) -> str:
        """Each fenced block, as one line, and each code span, out of the text."""
        lines, out = text.split("\n"), []
        fences = dict(_fences(lines))
        index = 0
        while index < len(lines):
            if index not in fences:
                out.append(_INLINE_CODE.sub(lambda m: self.inline(m[0]), lines[index]))
                index += 1
                continue
            end = fences[index]
            # Marked at its indentation: inside an admonition it is part of its content.
            indent = re.match(r"[ \t]*", lines[index])
            out.append((indent[0] if indent else "") + self.block("\n".join(lines[index:end])))
            index = end
        return "\n".join(out)

    def restore(self, text: str) -> str:
        # A block put back as its lines were, the indentation it was marked with included.
        text = re.sub(rf"[ \t]*{_BLOCK}(\d+){_BLOCK}", lambda m: self.kept[int(m[1])], text)
        while _INLINE in text:
            text = re.sub(rf"{_INLINE}(\d+){_INLINE}", lambda m: self.kept[int(m[1])], text)
        return text


def _front_matter(text: str) -> tuple[str, str, str]:
    """The text without its front matter, and the front matter's title and description."""
    found = _YAML.match(text)
    if found and re.search(r"(?m)^[\w-]+[ \t]*:", found["body"]):
        values = _yaml_values(found["body"])
    else:
        found = _TOML.match(text)
        if not found:
            return text, "", ""
        try:
            parsed = tomllib.loads(found["body"])
            values = {k: v for k, v in parsed.items() if isinstance(v, str)}
        except tomllib.TOMLDecodeError:
            values = {}
    rest = text[found.end() :]
    return rest, _one_line(values.get("title", "")), _one_line(values.get("description", ""))


def _yaml_values(body: str) -> dict[str, str]:
    """The top-level `title` and `description` of YAML front matter: a plain or quoted
    scalar, or a block (`>` folded, `|` literal). Nothing else of it is read."""
    values: dict[str, str] = {}
    lines = body.split("\n")
    for index, line in enumerate(lines):
        key = re.match(r"^(title|description)[ \t]*:[ \t]*(.*?)[ \t]*$", line)
        if key is None:
            continue
        value = key[2]
        if re.fullmatch(r"[>|][+-]?", value):
            block = []
            for following in lines[index + 1 :]:
                if following.strip() and not following.startswith((" ", "\t")):
                    break
                block.append(following.strip())
            value = (" " if value.startswith(">") else "\n").join(block).strip()
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote, value = value[0], value[1:-1]
            value = value.replace("''", "'") if quote == "'" else value.replace('\\"', '"')
        else:
            value = re.sub(r"[ \t]+#.*$", "", value)
        values[key[1]] = value
    return values


def _one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _fenced(language: str, code: str) -> str:
    return f"```{language}\n{code.strip(chr(10))}\n```"


def _language(arguments: str) -> str:
    parsed = _arguments(arguments)
    return parsed.positional[0] if parsed.positional else parsed.named.get("lang", "")


@dataclass
class _Arguments:
    named: dict[str, str] = field(default_factory=dict)
    positional: list[str] = field(default_factory=list)

    def first(self, *keys: str) -> str:
        return next((self.named[k] for k in keys if self.named.get(k)), "")


def _arguments(text: str) -> _Arguments:
    parsed = _Arguments()
    for m in _ARGUMENT.finditer(text):
        value = next(v for v in (m["double"], m["single"], m["tick"], m["bare"]) if v is not None)
        if m["key"]:
            parsed.named[m["key"].lower()] = value
        else:
            parsed.positional.append(value)
    return parsed


def _block(label: str, inner: str, colon: bool = True) -> str:
    """A labelled paragraph: the label beside a first line of plain words, above a list,
    a table, a heading or code."""
    inner = inner.strip("\n")
    said = f"**{label}:**" if colon else f"**{label}**"
    if not inner.strip():
        return f"\n\n{said}\n\n"
    first = inner.lstrip().split("\n", 1)[0]
    plain = colon and not re.match(rf"([-*+>|#]|\d+[.)]|{_BLOCK})", first)
    return f"\n\n{said} {inner.lstrip()}\n\n" if plain else f"\n\n{said}\n\n{inner}\n\n"


def _admonitions(text: str) -> str:
    """Docusaurus' `:::kind Title … :::` and MkDocs' `!!! kind "Title"` (content indented)
    as labelled paragraphs."""
    lines = text.split("\n")
    out: list[str] = []
    # Each open `:::`: how many colons, its label, where its content starts in `out`.
    opened: list[tuple[int, _Label, int]] = []

    def closed() -> int:
        colons, label, start = opened.pop()
        inner = "\n".join(out[start:])
        del out[start:]
        said = _block(label.text, inner, colon=label.colon) if label.text else inner
        out.append(said.strip("\n"))
        return colons

    index = 0
    while index < len(lines):
        line = lines[index]
        close = _COLON_CLOSE.match(line)
        if close and any(n == len(close["colons"]) for n, _, _ in opened):
            # One left open inside it ends with it.
            while opened and closed() != len(close["colons"]):
                pass
            index += 1
            continue
        opening = _COLON_OPEN.match(line)
        if opening and len(opened) < MOST_NESTED:
            opened.append((len(opening["colons"]), _label_of(opening), len(out)))
            index += 1
            continue
        bang = _BANG.match(line)
        if bang:
            indent = len(bang["indent"].expandtabs(4))
            body, index = [], index + 1
            while index < len(lines) and (
                not lines[index].strip()
                or len(lines[index].expandtabs(4)) - len(lines[index].expandtabs(4).lstrip())
                > indent
            ):
                body.append(lines[index].expandtabs(4)[indent + 4 :])
                index += 1
            while body and not body[-1].strip():  # the blank line after it is not its
                body.pop()
                index -= 1
            title = bang["title"].strip().strip("\"'")
            label = title or bang["kind"].capitalize()
            out.append(_block(label, _admonitions("\n".join(body))).strip("\n"))
            continue
        out.append(line)
        index += 1
    while opened:  # never closed: it runs to the end
        closed()
    return "\n".join(out)


@dataclass
class _Label:
    text: str
    # An admonition's is said "**Note:** …"; a disclosure's or a tab's is a heading.
    colon: bool = True


def _label_of(opening: re.Match[str]) -> _Label:
    kind = opening["kind"].lower()
    title = (opening["bracket"] or opening["title"] or "").strip().strip("\"'")
    if kind in _TITLED or kind == "tabs":
        return _Label(title, colon=False)
    return _Label(title or opening["kind"].capitalize())


@dataclass
class _Node:
    name: str
    arguments: _Arguments
    raw: str
    paired: bool = False
    children: list[str | _Node] = field(default_factory=list)


def _shortcodes(text: str) -> str:
    """Hugo's shortcodes, nested as they are: one closed later holds what is between."""
    root = _Node("", _Arguments(), "", paired=True)
    stack = [root]
    at = 0

    def unclosed(node: _Node, parent: _Node) -> None:
        # Never closed: it stands alone, and what followed it is its parent's. It is
        # nearly always the parent's last child: looked for from the end, by identity.
        position = next(
            i for i in range(len(parent.children) - 1, -1, -1) if parent.children[i] is node
        )
        parent.children[position + 1 : position + 1] = node.children
        node.children = []

    for m in _SHORTCODE.finditer(text):
        stack[-1].children.append(text[at : m.start()])
        at = m.end()
        name = m["name"].lower()
        if m["close"]:
            depth = next((d for d in range(len(stack) - 1, 0, -1) if stack[d].name == name), 0)
            if depth == 0:
                stack[-1].children.append(_DROPPED)
                continue
            while len(stack) - 1 > depth:
                node = stack.pop()
                unclosed(node, stack[-1])
            stack.pop().paired = True
            continue
        node = _Node(name, _arguments(m["args"]), m[0])
        stack[-1].children.append(node)
        if not m["self"] and len(stack) <= MOST_NESTED:
            stack.append(node)
    stack[-1].children.append(text[at:])
    while len(stack) > 1:
        node = stack.pop()
        unclosed(node, stack[-1])
    return _rendered(root)


def _rendered(node: _Node) -> str:
    inner = "".join(c if isinstance(c, str) else _rendered(c) for c in node.children)
    if not node.name:  # the text itself
        return inner
    name = node.name.rsplit("/", 1)[-1]
    arguments = node.arguments
    if not node.paired:
        return _standalone(name, arguments)
    if _is_image(name):  # a figure with its caption inside
        return _standalone(name, arguments) + inner
    if name in _BUTTONS:
        return _button(inner.strip(), arguments)
    if name in _ADMONITIONS:
        title = arguments.first("title", "header", "heading", "label")
        kind = (
            arguments.first("type", "kind", "color", "level", "context")
            or (arguments.positional[0] if name in _GENERIC and arguments.positional else "")
            or name
        )
        return _block(title or kind.capitalize(), inner)
    if name in _TITLED:
        # tab-name: a docs-site tab's (a condition its content holds under: "OAuth 2.0").
        title = arguments.first(
            "title", "summary", "header", "heading", "name", "tab-name", "label"
        ) or (arguments.positional[0] if arguments.positional else "")
        return _block(title, inner, colon=False) if title else inner
    return inner


def _is_image(name: str) -> bool:
    return name in _IMAGES or "image" in name or name.startswith("img")


def _is_icon(name: str) -> bool:
    return name in _ICONS or "icon" in name


def _standalone(name: str, arguments: _Arguments) -> str:
    """What a shortcode with no content stands for: a link's target, an image reference,
    an icon's name, a button's words; or nothing (a video, a badge: only shown)."""
    if name in _LINKS:
        target = arguments.positional[0] if arguments.positional else arguments.first("path")
        return target or _DROPPED
    if name in _BUTTONS:
        return _button(arguments.first("text", "label", "title", "content", "name"), arguments)
    if _is_icon(name):
        glyph = arguments.first("type", "name", "icon", "id", "glyph") or (
            arguments.positional[0] if arguments.positional else ""
        )
        # "fa-solid fa-gear" -> gear, "mdi:account-circle" -> account circle
        glyph = glyph.split()[-1].rsplit(":", 1)[-1] if glyph.strip() else ""
        glyph = re.sub(r"^(fa|bi|mdi|icon|octicon)-", "", glyph).replace("-", " ").replace("_", " ")
        return glyph.strip() or _DROPPED
    if _is_image(name):
        source = arguments.first("src", "source", "image", "file", "path", "url", "name") or (
            arguments.positional[0] if arguments.positional else ""
        )
        alt = arguments.first("alt", "caption", "title", "description", "label")
        if not alt and len(arguments.positional) > 1:
            alt = arguments.positional[1]
        if source:
            return f"![{_one_line(alt)}]({_link_target(source)})"
    return _DROPPED


def _button(words: str, arguments: _Arguments) -> str:
    target = arguments.first("href", "link", "url", "path")
    if not words:
        return _DROPPED
    return f"[{_one_line(words)}]({_link_target(target)})" if target else _one_line(words)


def _img(found: re.Match[str]) -> str:
    attributes = {
        m[1].lower(): next(v for v in m.groups()[1:] if v is not None)
        for m in _ATTRIBUTE.finditer(found["attrs"])
    }
    source = attributes.get("src", "")
    if not source:
        return _DROPPED
    alt = attributes.get("alt") or attributes.get("title", "")
    return f"![{_one_line(alt)}]({_link_target(source)})"


def _link_target(source: str) -> str:
    return f"<{source}>" if re.search(r"[\s()]", source) else source


def _url(target: str) -> str:
    return target[1:-1] if target.startswith("<") and target.endswith(">") else target


def _mended(text: str) -> str:
    """Where something was dropped from a line, the line's spacing mended: one space
    between the words it stood between, none at either end or before a stop."""
    text = re.sub(rf"(?m)^([ \t]*){_DROPPED}[ \t]*", r"\1", text)
    text = re.sub(rf"[ \t]*{_DROPPED}[ \t]*(?=\n|\Z)", "", text)
    text = re.sub(rf"[ \t]+{_DROPPED}(?=[.,;:!?)\]])", "", text)
    text = re.sub(rf"[ \t]+{_DROPPED}[ \t]+", " ", text)
    text = text.replace(_DROPPED, "")
    # A line left with only spaces is blank; at most one blank line in a row.
    text = re.sub(r"(?m)^[ \t]+$", "", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def _fences(lines: list[str]) -> list[tuple[int, int]]:
    """Each fenced code block's lines, [start, end): from its opening fence through its
    closing one (a fence of the same character, at least as long), or to the end."""
    found, index = [], 0
    while index < len(lines):
        opening = _FENCE.match(lines[index])
        if opening is None:
            index += 1
            continue
        fence = opening["fence"]
        close = re.compile(rf"^[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$")
        end = next((i + 1 for i in range(index + 1, len(lines)) if close.match(lines[i])), None)
        found.append((index, end or len(lines)))
        index = end or len(lines)
    return found


def code_lines(lines: list[str]) -> set[int]:
    """Which of the lines are in a fenced code block, its fences included."""
    return {i for start, end in _fences(lines) for i in range(start, end)}


def _without_code(text: str) -> str:
    """`text` with its fenced blocks and code spans blanked out, of the same length."""
    lines = text.split("\n")
    code = code_lines(lines)
    return "\n".join(
        " " * len(line) if i in code else _INLINE_CODE.sub(lambda m: " " * len(m[0]), line)
        for i, line in enumerate(lines)
    )
