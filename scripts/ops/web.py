"""A web site measured as a document source, all by code, no model call (web-probe):
its pages found (robots.txt, sitemaps), previewed, fetched politely (cached under --out,
so a second run asks only what changed), read as Markdown, deduplicated and tiered; the
collection folder the document import takes written beside the measurement.

    <out>/preview.json     sections, page counts, lastmod ranges, the estimate
    <out>/report.json      the measurement (also printed, summed)
    <out>/pages.jsonl      every page read: tier and why, size, ratios, duplicates, JS
    <out>/collection/      one .md a page, _manifest.csv, _menu.json
    <out>/sample/          a stratified sample: each page's content HTML and Markdown
    <out>/cache/           the fetch cache (ETag, Last-Modified, bodies)

--out must be ignored by git: a site's pages are not the repository's."""

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ops import Commands


def add(commands: Commands) -> None:
    probe = commands.add_parser(
        "web-probe", help="a web site's pages found, read and tiered by code (no model call)"
    )
    probe.add_argument("start_url")
    probe.add_argument("--out", required=True, help="a folder ignored by git (docs/local/...)")
    probe.add_argument(
        "--sections", help="comma-separated folders under the start URL's (default: all)"
    )
    probe.add_argument("--max-pages", type=int, help="fetch at most this many pages")
    probe.add_argument("--per-second", type=float, default=3.0, help="requests a second")
    probe.add_argument("--workers", type=int, default=4, help="requests in flight")
    probe.add_argument("--preview-only", action="store_true", help="stop after the preview")
    probe.add_argument(
        "--from-cache", action="store_true", help="read the cache alone, fetching nothing"
    )
    probe.add_argument("--site-rules", help="a JSON file of site rules (core.web.site_rules)")
    probe.add_argument("--tier-rules", help="a JSON file of tier rules (core.web.tiers)")
    probe.set_defaults(handler=web_probe)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), "utf-8")


def _slug(url: str) -> str:
    return re.sub(r"[^\w-]+", "-", url.split("://", 1)[-1]).strip("-")[-80:]


def summary_lines(report: dict[str, Any]) -> list[str]:
    """The measurement in a few lines."""
    d, f, c = report["discovery"], report["fetch"], report["content"]
    out = [
        f"discovered {d['listed']} listed, in scope {d['in_scope']}, "
        f"left out {d['left_out']}, robots-blocked {d['robots_blocked']}",
        f"fetched {f['fetched_ok']} of {f['requested']} ({f['from_cache']} unchanged), "
        f"kinds {f['by_kind']}, failed {f['failed']}",
        f"linked in scope but not listed: {f['linked_in_scope_not_listed']}",
        f"html {c['html_bytes']:,} B -> markdown {c['markdown_chars']:,} chars "
        f"({c['markdown_chars_unique']:,} unique), tokens {c['tokens_unique']:,}, "
        f"per page {c['tokens_per_page']}",
        f"rules {c['rules']}, documents {c['documents']} of {c['pages_read']} read",
    ]
    for tier, row in report["tiers"].items():
        out.append(f"tier {tier}: {row['pages']} pages, {row['tokens']:,} tokens {row['reasons']}")
    dup = report["duplicates"]
    out.append(
        f"duplicates: aliases {dup['aliases']}, exact {dup['exact_pages']} in "
        f"{dup['exact_groups']} groups, near pairs {dup['near_pairs']} in "
        f"{dup['near_groups']} groups"
    )
    js = report["needs_js"]
    out.append(f"needs JS: {js['pages']} pages {js['by_reason']}")
    out.append(
        f"embedded frames: {report['embeds']['frames']} on {report['embeds']['pages']} pages"
    )
    for scenario in report["cost"]["scenarios"]:
        out.append(
            f"cost {scenario['scenario']}: ${scenario['dollars']} ({scenario['calls']} calls, "
            f"in {scenario['input_tokens']:,}, cached prompt {scenario['prompt_cache_tokens']:,}, "
            f"out {scenario['output_tokens']:,}, ~{scenario['hours']} h)"
        )
    out.append(f"took {report['seconds']} s (reading {report['read_seconds']} s of it)")
    return out


def web_probe(args: argparse.Namespace) -> None:
    from adapters.web.fetcher import Fetcher
    from application.documents.web_site import assemble, crawl, discover
    from core.web import preview, site_rules, tiers
    from core.web.scope import Scope
    from ops.leftovers import ignored

    started = time.monotonic()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ignored(str(out))
    sections = [s for s in (args.sections or "").split(",") if s.strip()] or None
    scope = Scope.of(args.start_url, sections)
    port = int(scope.origin.rsplit(":", 1)[1]) if scope.origin.count(":") > 1 else None
    fetcher = Fetcher(
        hosts={scope.host},
        ports={80, 443, *([port] if port else [])},
        per_second=args.per_second,
        connections=args.workers,
        cache_dir=out / "cache",
        cache_only=args.from_cache,
    )
    found = discover(fetcher, args.start_url, sections)
    tree = preview.tree(sorted(found.pages.items()), scope.prefixes[0], levels=2)
    guess = preview.guess(len(found.pages))
    _write_json(
        out / "preview.json",
        {
            "start_url": args.start_url,
            "mode": found.mode,
            "sitemaps": found.sitemaps,
            "sitemap_errors": found.sitemap_errors,
            "left_out": dict(found.left_out),
            "robots_blocked": found.robots_blocked,
            "sections": tree.said(),
            "estimate": guess,
        },
    )
    print("\n".join(preview.lines(tree)[:80]))
    print(f"estimate before fetching: {guess}")
    if args.preview_only:
        return
    rules = (
        site_rules.rules_from_json(Path(args.site_rules).read_text("utf-8"))
        if args.site_rules
        else site_rules.DEFAULT_RULES
    )
    tier_rules = (
        tiers.rules_from_json(Path(args.tier_rules).read_text("utf-8"))
        if args.tier_rules
        else tiers.DEFAULT_RULES
    )

    def progress(done: int, total: int) -> None:
        if done % 200 == 0 or done == total:
            print(f"  fetched {done}/{total} ({time.monotonic() - started:.0f} s)", flush=True)

    crawled = crawl(
        fetcher,
        found,
        workers=args.workers,
        max_pages=args.max_pages,
        rules=rules,
        progress=progress,
    )
    result = assemble(found, crawled, tiers=tier_rules, seconds=time.monotonic() - started)
    result.report["fetcher"] = vars(fetcher.counts)
    collection = out / "collection"
    shutil.rmtree(collection, ignore_errors=True)
    for path, data in result.files.items():
        target = collection / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    with (out / "pages.jsonl").open("w", encoding="utf-8") as pages:
        for row in result.pages:
            pages.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    samples = out / "sample"
    shutil.rmtree(samples, ignore_errors=True)
    samples.mkdir()
    index = []
    for number, sample in enumerate(result.samples, start=1):
        stem = f"{number:02d}-{sample['tier']}-{_slug(sample['url'])}"
        (samples / f"{stem}.html").write_text(sample["content_html"], "utf-8")
        (samples / f"{stem}.md").write_text(sample["markdown"], "utf-8")
        index.append({k: v for k, v in sample.items() if k not in {"content_html", "markdown"}})
    _write_json(samples / "index.json", index)
    _write_json(out / "report.json", result.report)
    print("\n".join(summary_lines(result.report)))
    if not result.pages:
        sys.exit("no page was read")
