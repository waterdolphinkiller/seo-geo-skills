#!/usr/bin/env python3
"""Deterministic GitHub Pages SEO Auto-Fixer (Python 3 stdlib only).

Safely generates or patches:
  - sitemap.xml (excluding 404.html, google*.html verification files, noindex & redirect stubs)
  - robots.txt (preserves existing directives, adds Allow: / and Sitemap:)
  - .nojekyll (when underscore asset folders exist or explicitly requested)
  - <link rel="canonical"> injection & rewriting (fixes *.github.io leaks AND missing /repo/ subpaths)
  - <meta name="google-site-verification"> injection into index.html
  - Static redirect stubs (canonical + meta refresh + JS location.replace fallback)
"""

from __future__ import annotations

import argparse
import datetime
import html
import json
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Dict, List, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from audit_gh_pages_seo import (
    UNDERSCORE_ASSET_DIRS,
    discover_html_files,
    has_noindex,
    infer_base_url,
    is_special_non_indexable,
    normalize_base_url,
    parse_html_page,
)

HEAD_CLOSE_RE = re.compile(r"(</head>)", re.IGNORECASE)
CANONICAL_TAG_RE = re.compile(
    r"<link\b[^>]*\brel\s*=\s*[\"']canonical[\"'][^>]*>",
    re.IGNORECASE,
)
GSC_META_RE = re.compile(
    r"<meta\b[^>]*\bname\s*=\s*[\"']google-site-verification[\"'][^>]*>",
    re.IGNORECASE,
)

REDIRECT_STUB_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Redirecting...</title>
  <meta name="robots" content="noindex">
  <link rel="canonical" href="{target_attr}">
  <meta http-equiv="refresh" content="0; url={target_attr}">
  <script>window.location.replace({target_js});</script>
</head>
<body>
  <p>This page has moved to <a href="{target_attr}">{target_text}</a>.</p>
</body>
</html>
"""


def generate_sitemap(root: Path, base_url: str, dry_run: bool) -> Dict[str, object]:
    html_files = discover_html_files(root)
    url_entries: List[Tuple[str, str]] = []

    for fpath in html_files:
        page = parse_html_page(root, fpath)
        if is_special_non_indexable(page.rel_path) or page.is_meta_refresh_redirect or has_noindex(page):
            continue
        loc = base_url.rstrip("/") + page.url_path
        mtime = datetime.datetime.fromtimestamp(fpath.stat().st_mtime, tz=datetime.timezone.utc)
        lastmod = mtime.strftime("%Y-%m-%d")
        url_entries.append((loc, lastmod))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, lastmod in sorted(url_entries):
        lines.append("  <url>")
        lines.append(f"    <loc>{html.escape(loc)}</loc>")
        lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    xml_text = "\n".join(lines) + "\n"

    sitemap_path = root / "sitemap.xml"
    if not dry_run:
        sitemap_path.write_text(xml_text, encoding="utf-8")

    return {
        "action": "generate_sitemap",
        "file": str(sitemap_path),
        "url_count": len(url_entries),
        "dry_run": dry_run,
    }


def fix_robots_txt(root: Path, base_url: str, dry_run: bool) -> Dict[str, object]:
    robots_path = root / "robots.txt"
    target = f"{base_url.rstrip('/')}/sitemap.xml"
    sitemap_line = f"Sitemap: {target}"

    if robots_path.is_file():
        original = robots_path.read_text(encoding="utf-8")
        updated = original
        for line in original.lstrip("\ufeff").splitlines():
            key, _, value = line.partition("#")[0].partition(":")
            if key.strip().lower() == "sitemap" and value.strip() == target:
                break
        else:
            if updated and not updated.endswith("\n"):
                updated += "\n"
            updated += f"\n{sitemap_line}\n"
        changed = updated != original
        if changed and not dry_run:
            robots_path.write_text(updated, encoding="utf-8")
        return {
            "action": "update_robots_txt",
            "file": str(robots_path),
            "changed": changed,
            "dry_run": dry_run,
        }

    content = f"User-agent: *\nAllow: /\n\n{sitemap_line}\n"
    if not dry_run:
        robots_path.write_text(content, encoding="utf-8")
    return {
        "action": "create_robots_txt",
        "file": str(robots_path),
        "changed": True,
        "dry_run": dry_run,
    }


def ensure_nojekyll(root: Path, force: bool, dry_run: bool) -> Dict[str, object]:
    nojekyll_path = root / ".nojekyll"
    if nojekyll_path.is_file():
        return {"action": "ensure_nojekyll", "changed": False, "reason": "already_exists", "dry_run": dry_run}

    underscore_dirs = [d.name for d in root.iterdir() if d.is_dir() and d.name in UNDERSCORE_ASSET_DIRS]
    if not force and not underscore_dirs:
        return {"action": "ensure_nojekyll", "changed": False, "reason": "not_needed", "dry_run": dry_run}

    if not dry_run:
        nojekyll_path.write_text("", encoding="utf-8")
    return {
        "action": "create_nojekyll",
        "file": str(nojekyll_path),
        "changed": True,
        "detected_dirs": underscore_dirs,
        "dry_run": dry_run,
    }


def fix_canonicals(
    root: Path,
    base_url: str,
    rewrite_existing: bool,
    dry_run: bool,
) -> Dict[str, object]:
    modified_files: List[str] = []

    for fpath in discover_html_files(root):
        page = parse_html_page(root, fpath)
        if is_special_non_indexable(page.rel_path) or page.is_meta_refresh_redirect or has_noindex(page):
            continue

        expected_canonical = base_url + page.url_path
        canonical_tag = f'  <link rel="canonical" href="{html.escape(expected_canonical, quote=True)}">'
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        new_raw = raw

        if not page.canonicals:
            if HEAD_CLOSE_RE.search(raw):
                new_raw = HEAD_CLOSE_RE.sub(f"{canonical_tag}\n\\1", raw, count=1)
        elif rewrite_existing and page.canonicals[0] != expected_canonical:
            new_raw = CANONICAL_TAG_RE.sub(canonical_tag.strip(), raw, count=1)

        if new_raw != raw:
            modified_files.append(page.rel_path)
            if not dry_run:
                fpath.write_text(new_raw, encoding="utf-8")

    return {
        "action": "fix_canonicals",
        "modified_files": modified_files,
        "count": len(modified_files),
        "dry_run": dry_run,
    }


def inject_gsc_token(root: Path, token: str, dry_run: bool) -> Dict[str, object]:
    index_path = root / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"index.html not found in {root}")

    raw = index_path.read_text(encoding="utf-8", errors="replace")
    meta_tag = f'  <meta name="google-site-verification" content="{html.escape(token.strip(), quote=True)}">'

    if GSC_META_RE.search(raw):
        new_raw = GSC_META_RE.sub(meta_tag.strip(), raw, count=1)
    elif HEAD_CLOSE_RE.search(raw):
        new_raw = HEAD_CLOSE_RE.sub(f"{meta_tag}\n\\1", raw, count=1)
    else:
        raise ValueError("No </head> tag found in index.html")

    changed = new_raw != raw
    if changed and not dry_run:
        index_path.write_text(new_raw, encoding="utf-8")

    return {
        "action": "inject_gsc_token",
        "file": str(index_path),
        "changed": changed,
        "dry_run": dry_run,
    }


def create_redirect_stub(root: Path, mapping: str, dry_run: bool) -> Dict[str, object]:
    if "=" not in mapping:
        raise ValueError("Redirect mapping must be in format '<old_rel_path>=<target_url>'")
    old_rel, target_url = mapping.split("=", 1)
    old_rel = old_rel.strip().lstrip("/")
    target_url = target_url.strip()
    if not target_url.startswith(("http://", "https://")):
        raise ValueError(f"Target redirect URL must start with https:// or http:// (got '{target_url}')")

    out_path = (root / old_rel).resolve()
    if not str(out_path).startswith(str(root.resolve())):
        raise ValueError("Redirect source path must stay inside site root")
    if out_path.suffix.lower() != ".html":
        out_path = out_path / "index.html"

    stub_html = REDIRECT_STUB_TEMPLATE.format(
        target_attr=html.escape(target_url, quote=True),
        target_text=html.escape(target_url),
        target_js=json.dumps(target_url),
    )

    if not dry_run:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(stub_html, encoding="utf-8")

    return {
        "action": "create_redirect_stub",
        "file": str(out_path),
        "target_url": target_url,
        "dry_run": dry_run,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-fix GitHub Pages SEO files and HTML tags.")
    parser.add_argument("--root", default=".", help="Path to published site root (e.g., ., docs, dist, _site).")
    parser.add_argument("--base-url", default=None, help="Canonical HTTPS base URL (auto-detected from CNAME or git remote if omitted).")
    parser.add_argument("--all", action="store_true", help="Run --sitemap, --robots, --nojekyll (auto), and --canonical together.")
    parser.add_argument("--sitemap", action="store_true", help="Generate sitemap.xml from indexable HTML pages.")
    parser.add_argument("--robots", action="store_true", help="Create or update robots.txt with Sitemap directive.")
    parser.add_argument("--nojekyll", action="store_true", help="Create .nojekyll file at site root.")
    parser.add_argument("--canonical", action="store_true", help="Inject missing <link rel=\"canonical\"> tags into indexable HTML pages.")
    parser.add_argument("--rewrite-canonical", "--rewrite-github-io-canonical", dest="rewrite_canonical", action="store_true", help="Rewrite mismatched canonical URLs (e.g., *.github.io leaks or missing /repo/ subpaths) to --base-url.")
    parser.add_argument("--gsc-token", default=None, help="Inject Google Search Console verification meta tag into index.html.")
    parser.add_argument("--redirect", action="append", default=[], help="Create static redirect stub: old/path.html=https://example.com/new/")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying any files.")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"Error: Site root directory not found: {root}", file=sys.stderr)
        return 2

    inferred, _ = infer_base_url(root)
    effective_base = normalize_base_url(args.base_url) if args.base_url else inferred

    needs_base = args.all or args.sitemap or args.robots or args.canonical or args.rewrite_canonical
    if needs_base and not effective_base:
        print("Error: Could not infer canonical base URL. Pass --base-url https://yourdomain.com", file=sys.stderr)
        return 2

    actions: List[Dict[str, object]] = []
    if args.all or args.sitemap:
        actions.append(generate_sitemap(root, effective_base, args.dry_run))
    if args.all or args.robots:
        actions.append(fix_robots_txt(root, effective_base, args.dry_run))
    if args.all or args.nojekyll:
        actions.append(ensure_nojekyll(root, force=args.nojekyll, dry_run=args.dry_run))
    if args.all or args.canonical or args.rewrite_canonical:
        actions.append(fix_canonicals(root, effective_base, args.rewrite_canonical, args.dry_run))
    if args.gsc_token:
        actions.append(inject_gsc_token(root, args.gsc_token, args.dry_run))
    for mapping in args.redirect:
        actions.append(create_redirect_stub(root, mapping, args.dry_run))

    if not actions:
        parser.print_help()
        return 1

    print(json.dumps({"site_root": str(root), "base_url": effective_base, "actions": actions}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
