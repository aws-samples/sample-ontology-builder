"""A docs-site Markdown file is read as its site shows it, its code exactly as written."""

import io
import json

from core.documents.markdown import VERSION, definitions, normalize, referenced_images
from core.documents.prepare import prepare


def test_yaml_front_matter_goes_and_its_title_and_description_open_the_text():
    text = normalize(
        "---\n"
        'title: "Dashboard: overview"\n'
        "description: >\n"
        "  How the dashboard\n"
        "  shows tiles.\n"
        "weight: 10\n"
        "tags: [a, b]\n"
        "---\n\n"
        "## Tiles\n\nA tile is a chart.\n"
    )
    assert (text.title, text.description) == (
        "Dashboard: overview",
        "How the dashboard shows tiles.",
    )
    assert text.text == (
        "# Dashboard: overview\n\nHow the dashboard shows tiles.\n\n## Tiles\n\nA tile is a chart."
    )
    assert "weight" not in text.text and "---" not in text.text


def test_toml_front_matter_and_a_heading_of_the_text_own_are_kept_as_its_title():
    text = normalize('+++\ntitle = "Setup"\ndescription = "Install it."\n+++\n# Install\n\nRun.')
    assert text.title == "Setup"
    # The text's own first heading stays its title; the description comes beneath it.
    assert text.text == "# Install\n\nInstall it.\n\nRun."


def test_a_text_without_front_matter_is_left_as_written():
    source = "# Notes\n\n---\n\nA rule above.\n\n| a | b |\n| --- | --- |\n| 1 | 2 |"
    assert normalize(source).text == source


def test_paired_shortcodes_keep_their_content_labelled_with_their_own_name():
    text = normalize(
        "{{< note >}}\nThe dashboard refreshes every minute.\n{{< /note >}}\n\n"
        '{{% alert title="Heads up" color="warning" %}}\n- first\n- second\n{{% /alert %}}\n\n'
        "{{< hint danger >}}Do not delete it.{{< /hint >}}"
    ).text
    assert "{{" not in text
    assert "**Note:** The dashboard refreshes every minute." in text
    assert "**Heads up:**\n\n- first\n- second" in text
    assert "**Danger:** Do not delete it." in text


def test_nested_shortcodes_close_where_they_are_closed():
    text = normalize(
        "{{< tabs >}}\n"
        '{{< tab "Mac" >}}\nOpen the app {{< badge "new" >}} first.\n{{< /tab >}}\n'
        '{{< tab name="Linux" >}}\n{{< note >}}Run it as root.{{< /note >}}\n{{< /tab >}}\n'
        "{{< /tabs >}}"
    ).text
    assert "{{" not in text
    assert "**Mac**\n\nOpen the app first." in text
    assert "**Linux**\n\n**Note:** Run it as root." in text


def test_display_only_shortcodes_go_and_their_line_keeps_its_spacing():
    text = normalize(
        "Click {{< youtube w7Ft2ymGmfc >}} to open the menu.\n\n"
        '{{< button href="/start" />}}\n\n'
        "{{< vimeo 1 >}}\n\n"
        "Done {{< badge >}}."
    ).text
    assert text == "Click to open the menu.\n\nDone."


def test_an_icon_is_said_by_its_name_and_a_button_by_its_words():
    text = normalize(
        'Open the {{< icon type="ellipsis" >}} menu, then {{< fa "fa-solid fa-gear" >}}.\n\n'
        '{{< button href="/help/mute" >}}How muting works{{< /button >}}\n\n'
        '{{< button text="Start" >}}'
    ).text
    assert text == "Open the ellipsis menu, then gear.\n\n[How muting works](/help/mute)\n\nStart"


def test_image_shortcodes_and_img_tags_become_image_references():
    text = normalize(
        '{{< image-block src="kai-dashboard-main.jpg" alt="Main dashboard" >}}\n\n'
        '{{< figure src="tiles.png" caption="Tiles explained" >}}\n\n'
        '<img src="img/legend.png" alt="Legend" width="300">'
    ).text
    assert text == (
        "![Main dashboard](kai-dashboard-main.jpg)\n\n"
        "![Tiles explained](tiles.png)\n\n"
        "![Legend](img/legend.png)"
    )


def test_a_ref_shortcode_is_the_link_target_it_stands_for():
    assert (
        normalize('See [the guide]({{< ref "guide.md" >}}).').text == "See [the guide](guide.md)."
    )


def test_admonitions_of_docusaurus_and_mkdocs_keep_their_content():
    text = normalize(
        ":::tip Pro tip\nUse the ellipsis menu.\n:::\n\n"
        "::::tabs\n:::tab[Linux]\nRun it.\n:::\n::::\n\n"
        ":::warning\n```bash\nrm -rf {{< x >}}\n```\n:::\n\n"
        '!!! note "Careful"\n    Indented content.\n\nAfter it.'
    ).text
    assert ":::" not in text and "!!!" not in text
    assert "**Pro tip:** Use the ellipsis menu." in text
    assert "**Linux**\n\nRun it." in text
    assert "**Warning:**\n\n```bash\nrm -rf {{< x >}}\n```" in text
    assert "**Careful:** Indented content.\n\nAfter it." in text


def test_liquid_tags_go_and_a_highlight_block_becomes_a_fence():
    text = normalize(
        "{% include footer.html %}\nBefore.\n\n"
        "{% highlight python %}\nprint('{{< note >}}')\n{% endhighlight %}\n\n"
        "{% raw %}{{ page.title }}{% endraw %} stays.\n\n"
        "{% comment %}not shown{% endcomment %}After."
    ).text
    assert (
        text
        == "Before.\n\n```python\nprint('{{< note >}}')\n```\n\n{{ page.title }} stays.\n\nAfter."
    )


def test_code_is_kept_exactly_shortcodes_inside_it_included():
    fence = (
        "```markdown\n"
        "# not a heading\n"
        '{{< note >}}keep {{< icon "x" >}}{{< /note >}}\n'
        ":::tip\n:::\n"
        "<!-- kept --> {% include a.html %} ![alt](not-an-image.png)\n"
        "```"
    )
    tilde = "~~~~\n{{% alert %}}\n```\nstill code\n```\n{{% /alert %}}\n~~~~"
    note = "{{< note >}}x{{< /note >}}"
    source = f"Use `{{{{< note >}}}}` inline.\n\n{fence}\n\n{tilde}\n\n{note}"
    text = normalize(source).text
    assert "Use `{{< note >}}` inline." in text
    assert fence in text and tilde in text
    assert text.endswith("**Note:** x")
    assert referenced_images(text, definitions(text)) == []


def test_a_shortcode_written_to_be_shown_is_shown_and_comments_go():
    text = normalize("{{</* note */>}} writes a note.<!-- draft -->\n\n{{/* hidden */}}Shown.")
    assert text.text == "{{< note >}} writes a note.\n\nShown."


def test_html_comments_end_before_the_following_visible_text():
    for end in ("-->", "--!>"):
        assert normalize(f"<!-- draft {end}Published.").text == "Published."
        assert normalize(f"`<!-- draft {end}`").text == f"`<!-- draft {end}`"


def test_referenced_images_are_collected_where_they_are_outside_code():
    text = (
        "![Main](main.jpg)\n\n"
        '![Tiles](tiles.png "Tiles explained")\n\n'
        "`![inline](no.png)`\n\n"
        "![logo][brand]\n\n"
        "[brand]: <images/logo one.svg>"
    )
    found = referenced_images(text, definitions(text))
    assert [(i.alt, i.src) for i in found] == [
        ("Main", "main.jpg"),
        ("Tiles", "tiles.png"),
        ("logo", "images/logo one.svg"),
    ]
    assert all(text[i.start : i.end].startswith("![") for i in found)


def test_a_markdown_file_is_cut_into_sections_each_with_its_images_and_no_heading_in_code():
    source = (
        "---\ntitle: Overview\n---\n"
        "Intro {{< icon x >}}.\n\n"
        '{{< image-block src="main.jpg" alt="Main dashboard" >}}\n\n'
        "## Install\n\n```bash\n# a comment, not a heading\n```\n\n![Legend](legend.png)\n"
    )
    prepared = prepare("overview.md", "text/markdown", source.encode())
    first, second = prepared.segments
    assert (first.title, second.title) == ("Overview", "Install")
    assert "# a comment, not a heading" in second.text
    assert [(i.alt, i.src) for i in first.referenced_images] == [("Main dashboard", "main.jpg")]
    assert [(i.alt, i.src) for i in second.referenced_images] == [("Legend", "legend.png")]
    for segment in prepared.segments:
        assert segment.prepared_by == VERSION
        for image in segment.referenced_images:
            assert segment.text[image.start : image.end].startswith("![")
    assert prepared.images == {} and prepared.unread == []


def test_plain_text_is_not_rendered_as_markdown():
    [segment] = prepare("a.txt", "text/plain", b"Literal {{< note >}} text.").segments
    assert segment.text == "Literal {{< note >}} text."
    assert segment.prepared_by == "" and segment.referenced_images == []


def test_a_section_s_pictures_not_uploaded_are_told_to_its_reader_up_front():
    from PIL import Image

    from core.documents.pages import analyze_page, images_not_included, prompt_for, text_only

    IMAGES_NOT_INCLUDED, TEXT_ONLY = images_not_included(), text_only()
    from core.untrusted import BLOCK

    asked = []

    def converse(**request):
        asked.append(request)
        said = {"summary": "대시보드", "uncertainties": []}
        record = {"toolUse": {"name": "record_page", "toolUseId": "t", "input": said}}
        return {"output": {"message": {"content": [record]}}}

    source = '{{< image-block src="main.jpg" alt="Main dashboard" >}}\n\nIt refreshes.'
    [section] = prepare("o.md", "text/markdown", source.encode()).segments
    page = analyze_page(section, None, converse, "model")
    [request] = asked
    body = json.loads(request["messages"][0]["content"][-1]["text"])
    assert body["images_not_included"] == [{"alt": "Main dashboard", "file": "main.jpg"}]
    assert {"text": IMAGES_NOT_INCLUDED} in request["system"]
    # It has no page image either, and is told that is expected.
    assert {"text": TEXT_ONLY} in request["system"]
    assert page.status == "complete"

    # A section with no picture is asked as before.
    asked.clear()
    [plain] = prepare("o.md", "text/markdown", b"It refreshes.").segments
    analyze_page(plain, None, converse, "model")
    body = json.loads(asked[0]["messages"][0]["content"][-1]["text"])
    assert "images_not_included" not in body
    assert {"text": IMAGES_NOT_INCLUDED} not in asked[0]["system"]
    assert {"text": TEXT_ONLY} in asked[0]["system"]

    # A page with its image is asked as it was: its rules and the untrusted-data block.
    asked.clear()
    out = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(out, "PNG")
    analyze_page(plain, out.getvalue(), converse, "model")
    assert asked[0]["system"] == [{"text": prompt_for("ko")}, BLOCK]


def test_a_hugo_highlight_block_becomes_a_fence_kept_as_written():
    text = normalize(
        '{{< highlight go "linenos=table" >}}\nfmt.Println("{{< note >}}")\n{{< /highlight >}}'
    ).text
    assert text == '```go\nfmt.Println("{{< note >}}")\n```'


def test_openings_never_closed_are_read_in_time_proportional_to_the_file():
    import time

    for unit in ("{{< a b ", "<!-- x ", "{% x ", "{% raw %} x ", "`a ", ":::note\n", "{{< a >}}"):
        started = time.monotonic()
        normalize(unit * (300_000 // len(unit)))
        assert time.monotonic() - started < 2.5, unit
