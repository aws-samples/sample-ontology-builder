"""Every SVG the web app serves as a file is well-formed XML: one a browser cannot parse is
a broken image everywhere it is used (2026-11-30: a comment holding "--" broke the brand
mark in the progress row, the sign-in page and the tab's icon)."""

from pathlib import Path
from xml.etree import ElementTree

PUBLIC = Path(__file__).parents[2] / "packages" / "apps" / "web" / "public"


def test_every_served_svg_parses():
    svgs = sorted(PUBLIC.rglob("*.svg"))
    assert svgs
    for svg in svgs:
        ElementTree.parse(svg)  # raises on a malformed file
