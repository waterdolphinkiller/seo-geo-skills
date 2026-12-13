#!/usr/bin/env python3
"""
gsc_fix.py v2.0 - Unified zero-dependency CLI for Google Search Console
Indexing Error Diagnostics & Deterministic Auto-Fix (gsc-indexing-fix-skill).

v2.0 Upgrades:
  - <sitemapindex> 1-level recursion & mass same-day <lastmod> detection
  - Git-history <lastmod> (never fabricates CI build-date timestamps)
  - Strict trailing-slash canonical alignment (catches /a vs /a/ drift)
  - Googlebot 2MB HTML truncation check (HTML_SIZE_2MB)
  - RFC 9309 directory-level & wildcard robots.txt block check (Disallow: /*)
  - Percent-decoded CJK URLs & semicolon CSV support in --gsc-csv
  - Before -> After 4-line Delta Battle Card + --share-card Markdown export
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape as xml_escape

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from gsc_csv_triage import parse_gsc_csv, triage_gsc_urls
from sitemap_doctor import (
    CheckResult,
    diagnose_live_sitemap,
    diagnose_local_sitemap,
    parse_robots_blocks,
    probe_live_urls,
)

SKIP_DIRS = {
    ".git",
    ".github",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".next",
    ".astro",
    ".nuxt",
    ".cache",
}
EPHEMERAL_BUILD_DIRS = {"dist", "out", "_site", "build"}
NON_INDEXABLE_FILENAMES = {"404.html", "403.html", "500.html", "offline.html"}
VERIFICATION_FILE_RE = re.compile(r"^google[0-9a-f]{16}\.html$", re.IGNORECASE)
GOOGLEBOT_HTML_LIMIT_BYTES = 2 * 1024 * 1024  # 2 MB Googlebot HTML cutoff
SOFT_404_PHRASES = (
    "page not found",
    "404 not found",
    "we couldn't find",
    "could not be found",
    "does not exist",
    "coming soon",
    "under construction",
    "no results found",
)
JS_SHELL_IDS = {"root", "app", "__next", "__nuxt", "svelte"}

GSC_ERROR_CATALOG: Dict[str, Dict[str, Any]] = {
    "sitemap-couldnt-fetch": {
        "gsc_label": "Sitemap couldn't fetch",
        "category": "SITEMAP",
        "meaning": "Googlebot failed to retrieve or parse your sitemap XML, or deferred fetching due to low crawl demand / cached GSC glitch.",
        "primary_checks": ["SITEMAP_DOCTOR", "ROBOTS_TXT"],
        "first_step": "Run `python scripts/gsc_fix.py --sitemap <path_or_url>` to classify REAL_FETCH_BLOCKER vs LIKELY_GSC_DEFERRED.",
    },
    "discovered-not-indexed": {
        "gsc_label": "Discovered - currently not indexed",
        "category": "CRAWL_QUEUE",
        "meaning": "Google knows the URL exists (via sitemap or link) but has NOT crawled it yet. Usually caused by weak internal linking (orphan pages), host load / crawl budget waste, or low crawl demand.",
        "primary_checks": ["ORPHAN_PAGES", "SITEMAP_COVERAGE", "ROBOTS_TXT", "CANONICAL_CONSISTENCY"],
        "first_step": "Do NOT rewrite content first. Fix internal linking from indexed hub pages, clean sitemap.xml of junk/redirects, and verify no WAF/robots block.",
    },
    "crawled-not-indexed": {
        "gsc_label": "Crawled - currently not indexed",
        "category": "QUALITY_OR_RENDER",
        "meaning": "Googlebot fetched the page, evaluated it, and chose NOT to index it yet. Usually caused by thin content, near-duplicate pages, empty JS-shell rendering, >2MB HTML truncation, or Soft 404 signals.",
        "primary_checks": ["THIN_CONTENT", "NEAR_DUPLICATES", "JS_SHELL_PAGES", "SOFT_404_PAGES", "HTML_SIZE_2MB"],
        "first_step": "Inspect word count, near-duplicate overlap, 2MB size limit, and pre-rendered HTML text. Improve, consolidate, or noindex weak pages before requesting re-indexing.",
    },
    "duplicate-no-canonical": {
        "gsc_label": "Duplicate without user-selected canonical",
        "category": "CANONICAL",
        "meaning": "Google found duplicate versions (http/https, www/apex, trailing slash, or copy) with no explicit canonical tag and chose one itself.",
        "primary_checks": ["CANONICAL_CONSISTENCY", "NEAR_DUPLICATES"],
        "first_step": "Add self-referencing absolute https:// <link rel='canonical'> on every indexable page and align sitemap.xml URLs.",
    },
    "google-chose-different-canonical": {
        "gsc_label": "Duplicate, Google chose different canonical than user",
        "category": "CANONICAL",
        "meaning": "Your canonical tag conflicts with stronger signals (internal links, redirects, trailing slashes, sitemap URLs, or duplicate content pointing elsewhere).",
        "primary_checks": ["CANONICAL_CONSISTENCY", "SITEMAP_COVERAGE", "NEAR_DUPLICATES"],
        "first_step": "Align all 4 signals to the exact same URL: <link rel='canonical'>, sitemap.xml <loc>, internal <a href> links, and 301 redirects.",
    },
    "alternate-canonical": {
        "gsc_label": "Alternate page with proper canonical tag",
        "category": "EXPECTED_OFTEN",
        "meaning": "This URL correctly points its canonical to another preferred page (e.g., UTM params, AMP, or mobile variant). Usually expected and needs NO fix.",
        "primary_checks": ["CANONICAL_CONSISTENCY"],
        "first_step": "Verify the canonical target is the page you actually want indexed. If yes, ignore this status.",
    },
    "page-with-redirect": {
        "gsc_label": "Page with redirect",
        "category": "REDIRECT",
        "meaning": "The URL redirects to another URL, so Google does not index the redirecting URL itself.",
        "primary_checks": ["SITEMAP_POLLUTION", "SITEMAP_COVERAGE"],
        "first_step": "Remove redirecting URLs from sitemap.xml and update internal links to point directly to the final destination URL.",
    },
    "excluded-noindex": {
        "gsc_label": "Excluded by 'noindex' tag",
        "category": "DIRECTIVE",
        "meaning": "The page returned <meta name='robots' content='noindex'> or HTTP header X-Robots-Tag: noindex.",
        "primary_checks": ["NOINDEX_PAGES", "SITEMAP_POLLUTION"],
        "first_step": "Remove accidental staging/template noindex tags on money pages, or remove intentional noindex pages from sitemap.xml.",
    },
    "blocked-robots": {
        "gsc_label": "Blocked by robots.txt",
        "category": "DIRECTIVE",
        "meaning": "A Disallow rule in robots.txt prevents Googlebot from crawling the URL.",
        "primary_checks": ["ROBOTS_TXT"],
        "first_step": "Remove overly broad Disallow rules (especially staging 'Disallow: /' or 'Disallow: /*') and re-test robots.txt.",
    },
    "soft-404": {
        "gsc_label": "Soft 404",
        "category": "QUALITY_OR_RENDER",
        "meaning": "The page returns HTTP 200 OK but looks empty, thin, or contains 'not found' / 'coming soon' text.",
        "primary_checks": ["SOFT_404_PAGES", "THIN_CONTENT", "JS_SHELL_PAGES"],
        "first_step": "Either return a true HTTP 404/410 for missing routes or populate meaningful unique HTML content.",
    },
    "not-found-404": {
        "gsc_label": "Not found (404)",
        "category": "REDIRECT",
        "meaning": "Googlebot received HTTP 404. Only fix 404s that you cause (broken internal links or stale sitemap entries) or deleted pages with backlinks.",
        "primary_checks": ["BROKEN_INTERNAL_LINKS", "SITEMAP_POLLUTION"],
        "first_step": "Remove 404 URLs from sitemap.xml and fix broken internal links; leave external junk 404s alone.",
    },
    "sitemap-blocked-robots": {
        "gsc_label": "Sitemap contains URLs blocked by robots.txt",
        "category": "SITEMAP",
        "meaning": "Your sitemap.xml tells Google to index URLs that your robots.txt forbids Googlebot from crawling.",
        "primary_checks": ["ROBOTS_TXT", "SITEMAP_DOCTOR"],
        "first_step": "Decide which file is right: unblock the URLs in robots.txt or remove them from sitemap.xml.",
    },
}


class _PageInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.h1 = ""
        self.canonical = ""
        self.canonical_count = 0
        self.hreflangs: List[Tuple[str, str]] = []
        self.render_assets: List[str] = []
        self.meta_robots: List[str] = []
        self.meta_refresh = False
        self.links: List[str] = []
        self.text_chunks: List[str] = []
        self.has_js_root_id = False
        self._in_title = False
        self._in_h1 = False
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg", "template"):
            if t == "script" and attr_map.get("src"):
                self.render_assets.append(attr_map["src"].strip())
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t == "h1":
            self._in_h1 = True
        elif t == "link":
            rel = attr_map.get("rel", "").lower().split()
            href = attr_map.get("href", "").strip()
            if "canonical" in rel and href:
                self.canonical_count += 1
                if not self.canonical:
                    self.canonical = href
            if "alternate" in rel and attr_map.get("hreflang") and href:
                self.hreflangs.append((attr_map["hreflang"].strip().lower(), href))
            if "stylesheet" in rel and href:
                self.render_assets.append(href)
        elif t == "meta":
            name = attr_map.get("name", "").lower()
            http_equiv = attr_map.get("http-equiv", "").lower()
            content = attr_map.get("content", "").lower()
            if name in ("robots", "googlebot") and content:
                self.meta_robots.append(content)
            if http_equiv == "refresh":
                self.meta_refresh = True
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href:
                self.links.append(href)
        if attr_map.get("id", "").lower() in JS_SHELL_IDS:
            self.has_js_root_id = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t == "h1":
            self._in_h1 = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_h1:
            self.h1 += data
        if self._skip_depth == 0:
            s = data.strip()
            if s:
                self.text_chunks.append(s)


def _count_words(text: str) -> int:
    latin = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", text)
    cjk = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", text)
    return len(latin) + len(cjk)


def _text_shingles(text: str, k: int = 3) -> Set[str]:
    tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text.lower())
    if len(tokens) < k:
        return set(tokens)
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _git_lastmod(file_path: str) -> Optional[str]:
    """Return genuine YYYY-MM-DD last commit date from Git, or None if unavailable."""
    try:
        out = subprocess.check_output(
            ["git", "log", "-1", "--format=%cs", "--", os.path.basename(file_path)],
            cwd=os.path.dirname(os.path.abspath(file_path)),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", out):
            return out
    except Exception:
        pass
    return None


def detect_framework(project_dir: str) -> Tuple[str, str]:
    pkg_path = os.path.join(project_dir, "package.json")
    if os.path.isfile(pkg_path):
        try:
            with open(pkg_path, "r", encoding="utf-8", errors="replace") as f:
                pkg = json.load(f)
            deps = {}
            deps.update(pkg.get("dependencies", {}) or {})
            deps.update(pkg.get("devDependencies", {}) or {})
            if "next" in deps:
                return (
                    "nextjs",
                    "Next.js detected: place permanent robots.txt/sitemap.xml in public/ or generate via app/sitemap.ts, because 'out/' is overwritten on build.",
                )
            if "astro" in deps:
                return (
                    "astro",
                    "Astro detected: place permanent files in public/ or use @astrojs/sitemap, because 'dist/' is overwritten on build.",
                )
            if "vite" in deps:
                return (
                    "vite",
                    "Vite detected: place permanent robots.txt/sitemap.xml in public/ or run gsc_fix.py in a postbuild script, because 'dist/' is overwritten on build.",
                )
        except Exception:
            pass
    if os.path.isfile(os.path.join(project_dir, "hugo.toml")) or os.path.isfile(
        os.path.join(project_dir, "config.toml")
    ):
        return (
            "hugo",
            "Hugo detected: configure baseURL in hugo.toml and place static overrides in static/, because 'public/' is overwritten on build.",
        )
    if os.path.isfile(os.path.join(project_dir, "_config.yml")):
        return (
            "jekyll",
            "Jekyll detected: use jekyll-sitemap or edit source templates, because '_site/' is overwritten on build.",
        )
    return ("static-html", "Static HTML site: fixes written directly to the site root persist across commits.")


def detect_site_root(cwd: str) -> str:
    for candidate in ("docs", "dist", "out", "_site", "public"):
        p = os.path.join(cwd, candidate)
        if os.path.isfile(os.path.join(p, "index.html")):
            return p
    return cwd


def detect_base_url(root_dir: str, project_dir: str) -> str:
    for base in (root_dir, project_dir):
        cname_path = os.path.join(base, "CNAME")
        if os.path.isfile(cname_path):
            with open(cname_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().strip().splitlines()
                host = lines[0].strip() if lines else ""
            host = re.sub(r"^https?://", "", host).strip("/")
            if host:
                return f"https://{host}"

    index_path = os.path.join(root_dir, "index.html")
    if os.path.isfile(index_path):
        with open(index_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read(65536)
        m = re.search(
            r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\'](https?://[^"\']+)["\']',
            raw,
            re.IGNORECASE,
        )
        if m:
            parsed = urllib.parse.urlparse(m.group(1))
            if parsed.netloc:
                path_prefix = parsed.path.rstrip("/")
                if path_prefix and not path_prefix.endswith(".html"):
                    return f"https://{parsed.netloc}{path_prefix}"
                return f"https://{parsed.netloc}"

    try:
        out = subprocess.check_output(
            ["git", "remote", "get-url", "origin"],
            cwd=project_dir,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        ).strip()
        m = re.search(r"github\.com[:/]([^/]+)/([^/.]+)(?:\.git)?$", out)
        if m:
            user, repo = m.group(1), m.group(2)
            if repo.lower() == f"{user.lower()}.github.io":
                return f"https://{user}.github.io"
            return f"https://{user}.github.io/{repo}"
    except Exception:
        pass

    return ""


def _rel_file_to_route(rel_path: str) -> str:
    rel_posix = rel_path.replace("\\", "/")
    if rel_posix == "index.html":
        return "/"
    if rel_posix.endswith("/index.html"):
        return "/" + rel_posix[: -len("index.html")]
    return "/" + rel_posix


def _route_to_canonical(base_url: str, route: str) -> str:
    base = base_url.rstrip("/")
    if route == "/":
        return f"{base}/"
    return f"{base}{route}"


def _resolve_internal_href(current_route: str, href: str, base_url: str) -> Optional[str]:
    href = href.strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    parsed = urllib.parse.urlparse(href)
    if parsed.scheme in ("http", "https"):
        if not base_url:
            return None
        base_parsed = urllib.parse.urlparse(base_url)
        if parsed.netloc.lower() != base_parsed.netloc.lower():
            return None
        raw_path = urllib.parse.unquote(parsed.path or "/")
        base_prefix = base_parsed.path.rstrip("/")
        if base_prefix and base_prefix != "/":
            if raw_path == base_prefix or raw_path.startswith(base_prefix + "/"):
                return raw_path[len(base_prefix):] or "/"
            return None
        return raw_path
    if parsed.scheme or href.startswith("//"):
        return None
    joined = urllib.parse.urljoin(current_route, urllib.parse.unquote(parsed.path))
    return joined or "/"


def scan_site(root_dir: str, base_url: str) -> Dict[str, Any]:
    pages: Dict[str, Dict[str, Any]] = {}
    shingles_map: Dict[str, Set[str]] = {}

    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in sorted(filenames):
            if not fname.lower().endswith(".html"):
                continue
            full_path = os.path.join(dirpath, fname)
            rel_path = os.path.relpath(full_path, root_dir).replace("\\", "/")
            route = _rel_file_to_route(rel_path)

            file_size = os.path.getsize(full_path)
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                raw_html = f.read()

            parser = _PageInspector()
            try:
                parser.feed(raw_html)
            except Exception:
                pass

            visible_text = " ".join(parser.text_chunks)
            word_count = _count_words(visible_text)
            robots_joined = " ".join(parser.meta_robots)
            is_noindex = "noindex" in robots_joined
            is_system_page = (
                fname.lower() in NON_INDEXABLE_FILENAMES
                or bool(VERIFICATION_FILE_RE.match(fname))
            )
            is_js_shell = parser.has_js_root_id and word_count < 35 and not is_system_page
            lower_text = (parser.title + " " + parser.h1 + " " + visible_text[:600]).lower()
            is_soft_404 = (
                not is_system_page
                and not parser.meta_refresh
                and word_count < 120
                and any(phrase in lower_text for phrase in SOFT_404_PHRASES)
            )
            over_2mb = file_size > GOOGLEBOT_HTML_LIMIT_BYTES

            pages[route] = {
                "route": route,
                "file": rel_path,
                "full_path": full_path,
                "size_bytes": file_size,
                "over_2mb": over_2mb,
                "title": parser.title.strip(),
                "h1": parser.h1.strip(),
                "canonical": parser.canonical,
                "canonical_count": parser.canonical_count,
                "hreflangs": parser.hreflangs,
                "render_assets": parser.render_assets,
                "noindex": is_noindex,
                "meta_refresh": parser.meta_refresh,
                "is_system_page": is_system_page,
                "is_js_shell": is_js_shell,
                "soft_404": is_soft_404,
                "word_count": word_count,
                "raw_links": parser.links,
                "inlinks": 0,
                "broken_links": [],
                "is_duplicate": False,
                "duplicate_of": [],
                "lastmod": _git_lastmod(full_path),
            }
            if not is_system_page and not is_noindex and not parser.meta_refresh and word_count >= 40:
                shingles_map[route] = _text_shingles(visible_text)

    valid_routes: Dict[str, str] = {}
    for route in pages:
        valid_routes[route] = route
        valid_routes[route.rstrip("/") or "/"] = route
        if route.endswith(".html"):
            valid_routes[route[:-5]] = route
            valid_routes[route[:-5] + "/"] = route
        if route.endswith("/") and route != "/":
            valid_routes[route + "index.html"] = route
        if route == "/":
            valid_routes["/index.html"] = route

    for route, info in pages.items():
        seen_targets: Set[str] = set()
        for href in info["raw_links"]:
            target = _resolve_internal_href(route, href, base_url)
            if not target:
                continue
            ext = os.path.splitext(target)[1].lower()
            if ext and ext not in (".html", ".htm"):
                continue
            matched = valid_routes.get(target) or valid_routes.get(target.rstrip("/") or "/")
            if matched:
                if matched != route and matched not in seen_targets:
                    pages[matched]["inlinks"] += 1
                    seen_targets.add(matched)
            else:
                disk_candidate = os.path.join(root_dir, target.lstrip("/"))
                if not os.path.exists(disk_candidate):
                    info["broken_links"].append(href)

    indexable_routes = list(shingles_map.keys())
    duplicate_pairs: List[Dict[str, Any]] = []
    for i in range(len(indexable_routes)):
        r1 = indexable_routes[i]
        s1 = shingles_map[r1]
        for j in range(i + 1, len(indexable_routes)):
            r2 = indexable_routes[j]
            sim = _jaccard(s1, shingles_map[r2])
            if sim >= 0.75:
                pages[r1]["is_duplicate"] = True
                pages[r2]["is_duplicate"] = True
                pages[r1]["duplicate_of"].append(r2)
                pages[r2]["duplicate_of"].append(r1)
                duplicate_pairs.append({"page_a": r1, "page_b": r2, "similarity": round(sim, 3)})

    return {
        "pages": pages,
        "duplicate_pairs": duplicate_pairs,
    }


def run_audit(
    root_dir: str,
    base_url: str,
    sitemap_arg: Optional[str] = None,
    check_live: bool = False,
    check_live_urls: bool = False,
    max_live_urls: int = 20,
    error_slug: Optional[str] = None,
    gsc_csv_path: Optional[str] = None,
) -> Dict[str, Any]:
    project_dir = os.path.dirname(root_dir) if os.path.basename(root_dir) in (
        "docs",
        "dist",
        "out",
        "_site",
        "public",
    ) else root_dir
    framework, persistence_hint = detect_framework(project_dir)
    if not base_url:
        base_url = detect_base_url(root_dir, project_dir)

    scan = scan_site(root_dir, base_url)
    pages = scan["pages"]
    duplicate_pairs = scan["duplicate_pairs"]

    robots_path = os.path.join(root_dir, "robots.txt")
    robots_text = None
    if os.path.isfile(robots_path):
        with open(robots_path, "r", encoding="utf-8", errors="replace") as rf:
            robots_text = rf.read()

    if sitemap_arg and sitemap_arg.startswith(("http://", "https://")):
        sitemap_report = diagnose_live_sitemap(sitemap_arg, expected_base_url=base_url or None)
    elif check_live and base_url:
        live_sm_url = base_url.rstrip("/") + "/sitemap.xml"
        sitemap_report = diagnose_live_sitemap(live_sm_url, expected_base_url=base_url)
    else:
        sm_file = sitemap_arg if sitemap_arg else os.path.join(root_dir, "sitemap.xml")
        sitemap_report = diagnose_local_sitemap(
            sm_file,
            expected_base_url=base_url or None,
            robots_file=robots_path if os.path.isfile(robots_path) else None,
        )

    sitemap_url_set = set(sitemap_report.get("all_urls", []))
    decoded_sitemap_set = {urllib.parse.unquote(u) for u in sitemap_url_set}

    indexable_pages = [
        p
        for p in pages.values()
        if not p["is_system_page"] and not p["noindex"] and not p["meta_refresh"]
    ]
    noindex_pages = [p for p in pages.values() if p["noindex"] and not p["is_system_page"]]
    js_shell_pages = [p for p in indexable_pages if p["is_js_shell"]]
    soft_404_pages = [p for p in indexable_pages if p["soft_404"]]
    over_2mb_pages = [p for p in indexable_pages if p["over_2mb"]]
    thin_pages = [p for p in indexable_pages if not p["is_js_shell"] and p["word_count"] < 250]
    orphan_pages = [
        p for p in indexable_pages if p["inlinks"] == 0 and p["route"] not in ("/", "/index.html")
    ]

    checks: List[CheckResult] = []

    # 1. Sitemap Doctor rollup
    if sitemap_report["verdict"] == "REAL_FETCH_BLOCKER":
        fail_titles = [c["code"] for c in sitemap_report["checks"] if c["status"] == "FAIL"]
        checks.append(
            CheckResult(
                "SITEMAP_DOCTOR",
                "FAIL",
                "Sitemap Couldn't Fetch Doctor",
                f"REAL_FETCH_BLOCKER ({sitemap_report['fail_count']} fail(s): {', '.join(fail_titles)}).",
                "Run with --fix to regenerate a clean UTF-8 (no BOM) sitemap.xml and unblock robots.txt.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        checks.append(
            CheckResult(
                "SITEMAP_DOCTOR",
                "PASS",
                "Sitemap Couldn't Fetch Doctor",
                f"Sitemap XML is technically valid ({sitemap_report['url_count']} URL(s)). Verdict if GSC still complains: LIKELY_GSC_DEFERRED.",
            )
        )

    # 2. RFC 9309 robots.txt check across all indexable routes (catches Disallow: /, Disallow: /*, and directory blocks)
    if robots_text is None:
        checks.append(
            CheckResult(
                "ROBOTS_TXT",
                "WARN",
                "robots.txt Presence",
                "No robots.txt found in site root.",
                "Run --fix to generate a clean robots.txt declaring your Sitemap: URL.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        blocked_routes: List[str] = []
        for p in indexable_pages:
            if parse_robots_blocks(robots_text, p["route"]):
                blocked_routes.append(p["route"])
        if blocked_routes:
            checks.append(
                CheckResult(
                    "ROBOTS_TXT",
                    "FAIL",
                    "robots.txt Crawl Block (RFC 9309)",
                    f"robots.txt blocks Googlebot from {len(blocked_routes)} indexable route(s), e.g.: {blocked_routes[:5]}.",
                    "Remove overly broad Disallow rules (including 'Disallow: /' or 'Disallow: /*') in robots.txt.",
                    f"python scripts/gsc_fix.py --root {root_dir} --fix",
                )
            )
        else:
            checks.append(
                CheckResult("ROBOTS_TXT", "PASS", "robots.txt Crawlability", "0 indexable routes blocked by robots.txt.")
            )

    # 3. Strict Canonical consistency (exact trailing-slash & host/scheme match)
    missing_canonicals = [p for p in indexable_pages if not p["canonical"]]
    mismatched_canonicals = []
    if base_url:
        for p in indexable_pages:
            expected = _route_to_canonical(base_url, p["route"])
            if p["canonical"] and urllib.parse.unquote(p["canonical"]) != expected:
                mismatched_canonicals.append(
                    {"route": p["route"], "found": p["canonical"], "expected": expected}
                )

    if missing_canonicals or mismatched_canonicals:
        detail_parts = []
        if missing_canonicals:
            detail_parts.append(f"{len(missing_canonicals)} missing canonical")
        if mismatched_canonicals:
            detail_parts.append(f"{len(mismatched_canonicals)} strict host/slash mismatch")
        checks.append(
            CheckResult(
                "CANONICAL_CONSISTENCY",
                "FAIL",
                "Strict Canonical Tag Alignment",
                "Canonical issues found (" + ", ".join(detail_parts) + "). Causes 'Duplicate without user-selected canonical'.",
                "Run --fix to inject/normalize exact https:// canonical tags.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        checks.append(
            CheckResult(
                "CANONICAL_CONSISTENCY",
                "PASS",
                "Strict Canonical Tag Alignment",
                f"All {len(indexable_pages)} indexable page(s) have exact self-referencing canonical tags.",
            )
        )

    # 4. Sitemap pollution
    polluted_sitemap: List[str] = []
    if base_url and decoded_sitemap_set:
        for p in pages.values():
            full_url = _route_to_canonical(base_url, p["route"])
            if (full_url in decoded_sitemap_set or full_url.rstrip("/") in {u.rstrip("/") for u in decoded_sitemap_set}) and (
                p["noindex"] or p["meta_refresh"] or p["is_system_page"]
            ):
                polluted_sitemap.append(p["route"])
    if polluted_sitemap:
        checks.append(
            CheckResult(
                "SITEMAP_POLLUTION",
                "FAIL",
                "Non-Indexable URLs in Sitemap",
                f"Sitemap includes {len(polluted_sitemap)} noindex/404/redirect URL(s): {polluted_sitemap[:5]}.",
                "Run --fix to strip non-indexable URLs from sitemap.xml.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        checks.append(
            CheckResult("SITEMAP_POLLUTION", "PASS", "Clean Sitemap Entries", "No noindex, 404, or redirect-stub pages found in sitemap.xml.")
        )

    # 5. Sitemap coverage (strict exact URL match, works with recursed <sitemapindex>)
    missing_from_sitemap: List[str] = []
    if base_url:
        for p in indexable_pages:
            full_url = _route_to_canonical(base_url, p["route"])
            if full_url not in decoded_sitemap_set:
                missing_from_sitemap.append(p["route"])
    if missing_from_sitemap:
        checks.append(
            CheckResult(
                "SITEMAP_COVERAGE",
                "FAIL",
                "Indexable Pages Missing From Sitemap",
                f"{len(missing_from_sitemap)} indexable page(s) omitted or trailing-slash mismatched in sitemap.xml: {missing_from_sitemap[:5]}.",
                "Run --fix to rebuild sitemap.xml with all exact canonical URLs.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        checks.append(
            CheckResult("SITEMAP_COVERAGE", "PASS", "Sitemap Coverage", "All indexable pages match sitemap.xml exactly.")
        )

    # 6. Orphan pages
    if orphan_pages:
        checks.append(
            CheckResult(
                "ORPHAN_PAGES",
                "WARN",
                "Orphan Pages (0 Internal Inlinks)",
                f"{len(orphan_pages)} page(s) have 0 internal links pointing to them: {[p['route'] for p in orphan_pages[:5]]}. Primary cause of 'Discovered - currently not indexed'.",
                "Link to these pages from index.html or run `--fix --generate-html-sitemap`.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix --generate-html-sitemap",
            )
        )
    else:
        checks.append(
            CheckResult("ORPHAN_PAGES", "PASS", "Internal Link Discovery", "Every non-root indexable page has at least 1 internal link.")
        )

    # 7. Empty JS shells
    if js_shell_pages:
        checks.append(
            CheckResult(
                "JS_SHELL_PAGES",
                "FAIL",
                "Empty Client-Side JS Shells",
                f"{len(js_shell_pages)} page(s) look like empty SPA shells (<35 words): {[p['route'] for p in js_shell_pages[:5]]}.",
                "Pre-render HTML content (SSG/SSR) so Googlebot reads real text without JS execution.",
            )
        )
    else:
        checks.append(
            CheckResult("JS_SHELL_PAGES", "PASS", "Pre-Rendered HTML Content", "No empty JS-shell pages detected.")
        )

    # 8. Soft 404 detection
    if soft_404_pages:
        checks.append(
            CheckResult(
                "SOFT_404_PAGES",
                "FAIL",
                "Soft 404 Signals",
                f"{len(soft_404_pages)} page(s) contain 'not found'/'coming soon' phrases with thin text: {[p['route'] for p in soft_404_pages[:5]]}.",
                "Replace placeholder text with full content or return a genuine HTTP 404.",
            )
        )
    else:
        checks.append(
            CheckResult("SOFT_404_PAGES", "PASS", "Soft 404 Signals", "No Soft 404 pages detected.")
        )

    # 9. Googlebot 2MB HTML truncation check
    if over_2mb_pages:
        checks.append(
            CheckResult(
                "HTML_SIZE_2MB",
                "FAIL",
                "Googlebot 2MB HTML Truncation Limit",
                f"{len(over_2mb_pages)} page(s) exceed Googlebot's 2 MB HTML cutoff: {[(p['route'], round(p['size_bytes']/(1024*1024), 2)) for p in over_2mb_pages[:3]]}.",
                "Move inline base64 images or huge JSON blobs into external files so HTML stays under 2 MB.",
            )
        )
    else:
        checks.append(
            CheckResult("HTML_SIZE_2MB", "PASS", "Googlebot 2MB HTML Limit", "All HTML files are within Googlebot's 2 MB cutoff.")
        )

    # 10. Thin content
    if thin_pages:
        checks.append(
            CheckResult(
                "THIN_CONTENT",
                "WARN",
                "Thin Content (<250 Words)",
                f"{len(thin_pages)} page(s) have <250 visible words: {[(p['route'], p['word_count']) for p in thin_pages[:5]]}. Common cause of 'Crawled - currently not indexed'.",
                "Expand unique substantive content (>300 words) or noindex/consolidate thin pages.",
            )
        )
    else:
        checks.append(
            CheckResult("THIN_CONTENT", "PASS", "Content Depth", "All indexable pages have >=250 visible words.")
        )

    # 11. Near-duplicates
    if duplicate_pairs:
        checks.append(
            CheckResult(
                "NEAR_DUPLICATES",
                "WARN",
                "Near-Duplicate Pages (>=75% Overlap)",
                f"Detected {len(duplicate_pairs)} near-duplicate pair(s), e.g.: {duplicate_pairs[:3]}.",
                "Merge duplicate pages with a 301 redirect or differentiate content substantially.",
            )
        )
    else:
        checks.append(
            CheckResult("NEAR_DUPLICATES", "PASS", "Content Uniqueness", "No near-duplicate page pairs detected.")
        )

    # 12. Broken internal links
    broken_list = [
        {"from": p["route"], "href": b}
        for p in pages.values()
        for b in p["broken_links"]
    ]
    if broken_list:
        checks.append(
            CheckResult(
                "BROKEN_INTERNAL_LINKS",
                "FAIL",
                "Broken Internal Links",
                f"{len(broken_list)} broken internal link(s) found, e.g.: {broken_list[:3]}. Causes GSC 'Not found (404)'.",
                "Update or remove broken <a href> links in the listed HTML files.",
            )
        )
    else:
        checks.append(
            CheckResult("BROKEN_INTERNAL_LINKS", "PASS", "Internal Link Integrity", "0 broken internal links found.")
        )

    # 13. Accidental noindex
    if noindex_pages:
        checks.append(
            CheckResult(
                "NOINDEX_PAGES",
                "WARN",
                "Pages Marked 'noindex'",
                f"{len(noindex_pages)} non-system page(s) have meta robots noindex: {[p['route'] for p in noindex_pages[:5]]}.",
                "Confirm each noindex is intentional; remove it from any page meant to rank.",
            )
        )

    # 14. Duplicate canonical tags on a single page
    dup_canon_pages = [p for p in indexable_pages if p.get("canonical_count", 0) > 1]
    if dup_canon_pages:
        checks.append(
            CheckResult(
                "DUPLICATE_CANONICAL_TAGS",
                "FAIL",
                "Multiple Canonical Tags Per Page",
                f"{len(dup_canon_pages)} page(s) emit >1 <link rel='canonical'> tag: {[p['route'] for p in dup_canon_pages[:5]]}. Google ignores conflicting canonicals.",
                "Run --fix to deduplicate canonical tags to a single self-referencing tag.",
                f"python scripts/gsc_fix.py --root {root_dir} --fix",
            )
        )
    else:
        checks.append(
            CheckResult(
                "DUPLICATE_CANONICAL_TAGS",
                "PASS",
                "Single Canonical Per Page",
                "No pages emit duplicate <link rel='canonical'> tags.",
            )
        )

    # 15. Hreflang self-reference & bidirectional reciprocity check
    hreflang_conflicts: List[str] = []
    if base_url:
        url_to_page = {_route_to_canonical(base_url, p["route"]): p for p in pages.values()}
        for p in indexable_pages:
            hls = p.get("hreflangs") or []
            if not hls:
                continue
            self_url = _route_to_canonical(base_url, p["route"])
            hl_urls = {urllib.parse.unquote(u) for _, u in hls}
            if self_url not in hl_urls:
                hreflang_conflicts.append(f"{p['route']} missing self-referencing hreflang")
            for lang, target_u in hls:
                norm_target = urllib.parse.unquote(target_u)
                target_page = url_to_page.get(norm_target)
                if target_page and target_page is not p:
                    target_hl_urls = {urllib.parse.unquote(u) for _, u in (target_page.get("hreflangs") or [])}
                    if self_url not in target_hl_urls:
                        hreflang_conflicts.append(f"{p['route']} -> {target_page['route']} ({lang}) lacks return hreflang")
    if hreflang_conflicts:
        checks.append(
            CheckResult(
                "HREFLANG_CONFLICT",
                "WARN",
                "Hreflang Self-Ref / Reciprocity Conflict",
                f"{len(hreflang_conflicts)} hreflang issue(s): {hreflang_conflicts[:3]}.",
                "Ensure every hreflang cluster includes a self-referencing tag and reciprocal return tags.",
            )
        )

    # 16. Render-critical JS/CSS blocked by robots.txt or >2MB
    blocked_assets: List[str] = []
    oversized_assets: List[str] = []
    seen_assets: Set[str] = set()
    for p in indexable_pages:
        for asset_href in p.get("render_assets", []):
            resolved = _resolve_internal_href(p["route"], asset_href, base_url)
            if not resolved or resolved in seen_assets:
                continue
            seen_assets.add(resolved)
            if robots_text and parse_robots_blocks(robots_text, resolved):
                blocked_assets.append(resolved)
            disk_asset = os.path.join(root_dir, resolved.lstrip("/"))
            if os.path.isfile(disk_asset):
                sz = os.path.getsize(disk_asset)
                if sz > GOOGLEBOT_HTML_LIMIT_BYTES:
                    oversized_assets.append(f"{resolved} ({round(sz / (1024 * 1024), 2)} MB)")

    if blocked_assets:
        checks.append(
            CheckResult(
                "ROBOTS_BLOCKS_RENDER_ASSET",
                "FAIL",
                "robots.txt Blocks Render JS/CSS",
                f"robots.txt blocks {len(blocked_assets)} render-critical asset(s): {blocked_assets[:5]}. Causes partial rendering and Soft 404.",
                "Allow CSS/JS asset directories in robots.txt.",
            )
        )
    if oversized_assets:
        checks.append(
            CheckResult(
                "ASSET_SIZE_2MB",
                "WARN",
                "Render Asset Exceeds 2MB Googlebot Limit",
                f"{len(oversized_assets)} local JS/CSS bundle(s) exceed 2 MB: {oversized_assets[:3]}.",
                "Code-split or minify oversized JS/CSS bundles under 2 MB.",
            )
        )

    # 17. Optional live per-URL HTTP probe (X-Robots-Tag, redirect chains, non-200)
    live_url_probe = None
    if check_live_urls:
        probe_targets: List[str] = []
        if sitemap_report.get("all_urls"):
            probe_targets = list(sitemap_report["all_urls"])
        elif base_url:
            probe_targets = [_route_to_canonical(base_url, p["route"]) for p in indexable_pages]
        if probe_targets:
            live_url_probe = probe_live_urls(probe_targets, max_urls=max_live_urls)
            if live_url_probe["x_robots_noindex"]:
                checks.append(
                    CheckResult(
                        "LIVE_X_ROBOTS_NOINDEX",
                        "FAIL",
                        "Live HTTP X-Robots-Tag: noindex",
                        f"{len(live_url_probe['x_robots_noindex'])} live URL(s) return X-Robots-Tag: noindex: {live_url_probe['x_robots_noindex'][:3]}.",
                        "Remove X-Robots-Tag: noindex header on production host (common on preview deployments).",
                    )
                )
            if live_url_probe["redirect_chains"]:
                checks.append(
                    CheckResult(
                        "LIVE_REDIRECT_CHAINS",
                        "WARN",
                        "Live URL Redirects / Chains",
                        f"{len(live_url_probe['redirect_chains'])} live URL(s) redirected: {live_url_probe['redirect_chains'][:3]}.",
                        "Update sitemap.xml and internal links to point directly to the final 200 URL.",
                    )
                )
            if live_url_probe["non_200"]:
                checks.append(
                    CheckResult(
                        "LIVE_NON_200",
                        "FAIL",
                        "Live URL Non-200 Status",
                        f"{len(live_url_probe['non_200'])} live URL(s) returned non-200 status: {live_url_probe['non_200'][:3]}.",
                        "Remove broken URLs from sitemap.xml or restore HTTP 200 responses.",
                    )
                )

    csv_triage_result = None
    if gsc_csv_path:
        csv_data = parse_gsc_csv(gsc_csv_path)
        csv_triage_result = triage_gsc_urls(
            csv_data=csv_data,
            site_pages=pages,
            sitemap_urls=sitemap_url_set,
            base_url=base_url,
            error_context=error_slug,
        )

    blockers = [c for c in checks if c.status == "FAIL"]
    warnings = [c for c in checks if c.status == "WARN"]

    return {
        "version": "2.2.0",
        "root_dir": os.path.abspath(root_dir),
        "framework": framework,
        "persistence_hint": persistence_hint,
        "base_url": base_url,
        "error_playbook": GSC_ERROR_CATALOG.get(error_slug) if error_slug else None,
        "summary": {
            "total_html_pages": len(pages),
            "indexable_pages": len(indexable_pages),
            "blockers": len(blockers),
            "warnings": len(warnings),
            "sitemap_verdict": sitemap_report["verdict"],
            "orphan_pages": len(orphan_pages),
            "thin_pages": len(thin_pages),
            "duplicate_pairs": len(duplicate_pairs),
            "broken_internal_links": len(broken_list),
            "over_2mb_pages": len(over_2mb_pages),
        },
        "checks": [c.to_dict() for c in checks],
        "sitemap_doctor": {k: v for k, v in sitemap_report.items() if k != "all_urls"},
        "orphan_routes": [p["route"] for p in orphan_pages][:20],
        "missing_canonicals": [p["route"] for p in missing_canonicals][:20],
        "mismatched_canonicals": mismatched_canonicals[:20],
        "gsc_csv_triage": csv_triage_result,
        "live_url_probe": live_url_probe,
    }


def _inject_or_replace_canonical(raw_html: str, canonical_url: str) -> Tuple[str, bool]:
    tag = f'<link rel="canonical" href="{html.escape(canonical_url, quote=True)}">'
    existing_re = re.compile(
        r'[ \t]*<link\b[^>]*\brel=["\']canonical["\'][^>]*>\r?\n?',
        re.IGNORECASE,
    )
    matches = list(existing_re.finditer(raw_html))
    if matches:
        seen = False
        def _repl(m: re.Match) -> str:
            nonlocal seen
            if not seen:
                seen = True
                leading = re.match(r"^[ \t]*", m.group(0)).group(0)
                trailing = "\n" if m.group(0).endswith("\n") else ""
                return f"{leading}{tag}{trailing}"
            return ""
        new_html = existing_re.sub(_repl, raw_html)
        return new_html, new_html != raw_html

    head_close = re.search(r"</head>", raw_html, re.IGNORECASE)
    if head_close:
        idx = head_close.start()
        new_html = raw_html[:idx] + f"  {tag}\n" + raw_html[idx:]
        return new_html, True
    return raw_html, False


def apply_fixes(
    root_dir: str,
    base_url: str,
    dry_run: bool = False,
    force_build_dir: bool = False,
    generate_html_sitemap: bool = False,
    max_urls_per_sitemap: int = 50000,
) -> Dict[str, Any]:
    root_name = os.path.basename(os.path.abspath(root_dir)).lower()
    if root_name in EPHEMERAL_BUILD_DIRS and not force_build_dir and not dry_run:
        return {
            "status": "BLOCKED_EPHEMERAL_BUILD_DIR",
            "message": (
                f"Refusing to silently modify ephemeral build output directory '{root_name}/'. "
                "Your next framework build would overwrite these files. Edit your source/public "
                "directory instead, or pass --force-build-dir to proceed anyway."
            ),
            "actions": [],
        }

    if not base_url:
        project_dir = os.path.dirname(root_dir) if root_name in (
            "docs",
            "dist",
            "out",
            "_site",
            "public",
        ) else root_dir
        base_url = detect_base_url(root_dir, project_dir)
    if not base_url:
        return {
            "status": "ERROR_MISSING_BASE_URL",
            "message": "Could not auto-detect canonical base URL. Pass --base-url https://yourdomain.com.",
            "actions": [],
        }

    base_url = base_url.rstrip("/")
    scan = scan_site(root_dir, base_url)
    pages = scan["pages"]
    actions: List[Dict[str, str]] = []

    indexable_pages = sorted(
        [
            p
            for p in pages.values()
            if not p["is_system_page"] and not p["noindex"] and not p["meta_refresh"]
        ],
        key=lambda x: (0 if x["route"] == "/" else 1, x["route"]),
    )

    # 1. Align canonical tags (strict idempotency: skip if already exact)
    canonicals_updated = 0
    for p in indexable_pages:
        if p["is_js_shell"]:
            actions.append(
                {
                    "type": "SKIP_CANONICAL_JS_SHELL",
                    "target": p["file"],
                    "detail": "Skipped canonical injection on empty JS shell to prevent duplicate-route canonical pollution.",
                }
            )
            continue
        expected = _route_to_canonical(base_url, p["route"])
        if p["canonical"] == expected and p.get("canonical_count", 1) == 1:
            continue
        with open(p["full_path"], "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        updated, changed = _inject_or_replace_canonical(raw, expected)
        if changed:
            canonicals_updated += 1
            actions.append(
                {
                    "type": "UPDATE_CANONICAL",
                    "target": p["file"],
                    "detail": f"Set <link rel='canonical' href='{expected}'>",
                }
            )
            if not dry_run:
                with open(p["full_path"], "w", encoding="utf-8", newline="\n") as wf:
                    wf.write(updated)

    # 2. Optional HTML Sitemap to rescue zero-inlink orphan pages
    if generate_html_sitemap:
        html_sm_path = os.path.join(root_dir, "sitemap-links.html")
        items = []
        for p in indexable_pages:
            if p["route"] == "/sitemap-links.html":
                continue
            label = html.escape(p["title"] or p["h1"] or p["route"])
            href = html.escape(p["route"], quote=True)
            items.append(f'    <li><a href="{href}">{label}</a></li>')
        html_sm_content = (
            "<!DOCTYPE html>\n"
            '<html lang="en">\n'
            "<head>\n"
            '  <meta charset="UTF-8">\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
            "  <title>Site Directory &amp; Index</title>\n"
            f'  <link rel="canonical" href="{html.escape(base_url + "/sitemap-links.html", quote=True)}">\n'
            "</head>\n"
            "<body>\n"
            "  <main>\n"
            "    <h1>Site Directory</h1>\n"
            "    <p>Complete index of canonical pages for users and search crawlers.</p>\n"
            "    <ul>\n"
            + "\n".join(items)
            + "\n    </ul>\n"
            "  </main>\n"
            "</body>\n"
            "</html>\n"
        )
        existing_html_sm = None
        if os.path.isfile(html_sm_path):
            with open(html_sm_path, "r", encoding="utf-8", errors="replace") as ef:
                existing_html_sm = ef.read()
        if existing_html_sm != html_sm_content:
            actions.append(
                {
                    "type": "GENERATE_HTML_SITEMAP",
                    "target": "sitemap-links.html",
                    "detail": f"Generated HTML directory linking to {len(items)} canonical page(s) to rescue orphans.",
                }
            )
            if not dry_run:
                with open(html_sm_path, "w", encoding="utf-8", newline="\n") as hf:
                    hf.write(html_sm_content)
        index_html_path = os.path.join(root_dir, "index.html")
        if os.path.isfile(index_html_path):
            with open(index_html_path, "r", encoding="utf-8", errors="replace") as idxf:
                idx_raw = idxf.read()
            if "sitemap-links.html" not in idx_raw:
                dir_link = '  <p class="site-directory-link"><a href="/sitemap-links.html">Site Directory</a></p>\n'
                insert_match = re.search(r"</body>", idx_raw, re.IGNORECASE) or re.search(r"</html>", idx_raw, re.IGNORECASE)
                if insert_match:
                    pos = insert_match.start()
                    idx_updated = idx_raw[:pos] + dir_link + idx_raw[pos:]
                else:
                    idx_updated = idx_raw.rstrip() + "\n" + dir_link
                if idx_updated != idx_raw:
                    actions.append(
                        {
                            "type": "LINK_HTML_SITEMAP_IN_INDEX",
                            "target": "index.html",
                            "detail": "Added link to /sitemap-links.html inside index.html so crawlers reach the directory.",
                        }
                    )
                    if not dry_run:
                        with open(index_html_path, "w", encoding="utf-8", newline="\n") as idxwf:
                            idxwf.write(idx_updated)

    # 3. Rebuild clean UTF-8 (no BOM) sitemap.xml using git lastmod only (never fake CI mtime)
    loc_to_lastmod: Dict[str, Optional[str]] = {}
    for p in indexable_pages:
        loc = _route_to_canonical(base_url, p["route"])
        if loc not in loc_to_lastmod:
            loc_to_lastmod[loc] = p.get("lastmod")
    if generate_html_sitemap:
        sm_html_loc = f"{base_url}/sitemap-links.html"
        loc_to_lastmod.setdefault(sm_html_loc, None)
    sorted_locs = sorted(loc_to_lastmod.keys(), key=lambda u: (0 if u == f"{base_url}/" else 1, u))
    url_entries: List[str] = []
    for loc in sorted_locs:
        lm = loc_to_lastmod[loc]
        lm_line = f"    <lastmod>{lm}</lastmod>\n" if lm else ""
        url_entries.append(
            "  <url>\n"
            f"    <loc>{xml_escape(loc)}</loc>\n"
            f"{lm_line}"
            "  </url>"
        )

    sitemap_path = os.path.join(root_dir, "sitemap.xml")
    if len(url_entries) > max_urls_per_sitemap:
        shard_refs: List[str] = []
        for idx_shard in range(0, len(url_entries), max_urls_per_sitemap):
            shard_num = (idx_shard // max_urls_per_sitemap) + 1
            shard_name = f"sitemap-{shard_num}.xml"
            shard_entries = url_entries[idx_shard : idx_shard + max_urls_per_sitemap]
            shard_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "\n".join(shard_entries)
                + "\n</urlset>\n"
            )
            shard_path = os.path.join(root_dir, shard_name)
            shard_bytes = shard_xml.encode("utf-8")
            existing_shard = None
            if os.path.isfile(shard_path):
                with open(shard_path, "rb") as srf:
                    existing_shard = srf.read()
            if existing_shard != shard_bytes:
                actions.append(
                    {
                        "type": "WRITE_SITEMAP_SHARD",
                        "target": shard_name,
                        "detail": f"Wrote shard {shard_name} with {len(shard_entries)} URL(s).",
                    }
                )
                if not dry_run:
                    with open(shard_path, "wb") as swf:
                        swf.write(shard_bytes)
            shard_refs.append(f"  <sitemap>\n    <loc>{xml_escape(base_url + '/' + shard_name)}</loc>\n  </sitemap>")
        sitemap_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(shard_refs)
            + "\n</sitemapindex>\n"
        )
    else:
        sitemap_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(url_entries)
            + "\n</urlset>\n"
        )
    existing_sm_bytes = None
    if os.path.isfile(sitemap_path):
        with open(sitemap_path, "rb") as sf_r:
            existing_sm_bytes = sf_r.read()
    new_sm_bytes = sitemap_xml.encode("utf-8")
    if existing_sm_bytes != new_sm_bytes:
        actions.append(
            {
                "type": "WRITE_SITEMAP_XML",
                "target": "sitemap.xml",
                "detail": f"Wrote clean UTF-8 (no BOM) sitemap.xml covering {len(url_entries)} canonical indexable URL(s).",
            }
        )
        if not dry_run:
            with open(sitemap_path, "wb") as sf:
                sf.write(new_sm_bytes)

    # 4. Repair or create robots.txt (strictly idempotent)
    robots_path = os.path.join(root_dir, "robots.txt")
    sitemap_directive = f"Sitemap: {base_url}/sitemap.xml"
    if os.path.isfile(robots_path):
        with open(robots_path, "r", encoding="utf-8", errors="replace") as rf:
            orig_robots = rf.read()
        r_lines = orig_robots.splitlines()
        cleaned: List[str] = []
        removed_blocks = 0
        for line in r_lines:
            stripped = line.strip()
            if (
                re.match(r"(?i)^Disallow:\s*/\*?\s*$", stripped)
                or re.match(r"(?i)^Disallow:\s*/sitemap.*\.xml", stripped)
            ):
                removed_blocks += 1
                continue
            if re.match(r"(?i)^Sitemap:", stripped):
                continue
            cleaned.append(line)
        if not any(re.match(r"(?i)^User-agent:", l.strip()) for l in cleaned):
            cleaned.insert(0, "User-agent: *")
            cleaned.insert(1, "Allow: /")
        body = "\n".join(cleaned).strip()
        new_robots = f"{body}\n\n{sitemap_directive}\n"
        if orig_robots != new_robots:
            actions.append(
                {
                    "type": "REPAIR_ROBOTS_TXT",
                    "target": "robots.txt",
                    "detail": f"Repaired robots.txt (removed {removed_blocks} blocking Disallow line(s), set {sitemap_directive}).",
                }
            )
            if not dry_run:
                with open(robots_path, "w", encoding="utf-8", newline="\n") as rf:
                    rf.write(new_robots)
    else:
        new_robots = f"User-agent: *\nAllow: /\n\n{sitemap_directive}\n"
        actions.append(
            {
                "type": "CREATE_ROBOTS_TXT",
                "target": "robots.txt",
                "detail": f"Created robots.txt with Allow: / and {sitemap_directive}.",
            }
        )
        if not dry_run:
            with open(robots_path, "w", encoding="utf-8", newline="\n") as rf:
                rf.write(new_robots)

    return {
        "status": "DRY_RUN" if dry_run else "APPLIED",
        "base_url": base_url,
        "action_count": len(actions),
        "canonicals_updated": canonicals_updated,
        "actions": actions,
    }


def render_share_card(report: Dict[str, Any], before_summary: Optional[Dict[str, Any]] = None) -> str:
    """Render a compact Markdown diagnostic card ready for r/TechSEO, X, or GitHub Issues."""
    s = report["summary"]
    lines = [
        "### GSC Indexing Diagnostic Card (`gsc-indexing-fix-skill` v2.0)",
        f"- **Site**: `{report['base_url'] or report['root_dir']}` ({report['framework']})",
        f"- **Sitemap Doctor**: `{s['sitemap_verdict']}` ({report['sitemap_doctor']['url_count']} URLs)",
    ]
    if before_summary:
        lines.append(
            f"- **Before -> After**: Blockers `{before_summary['blockers']} -> {s['blockers']}` | "
            f"Orphans `{before_summary['orphan_pages']} -> {s['orphan_pages']}` | "
            f"Warnings `{before_summary['warnings']} -> {s['warnings']}`"
        )
    else:
        lines.append(
            f"- **Audit Summary**: `{s['blockers']} BLOCKER(S)` | `{s['warnings']} WARNING(S)` | "
            f"`{s['orphan_pages']} orphan(s)` | `{s['thin_pages']} thin`"
        )
    failed = [c for c in report["checks"] if c["status"] == "FAIL"]
    if failed:
        lines.append("- **Active Blockers**: " + ", ".join(f"`{c['code']}`" for c in failed))
    else:
        lines.append("- **Status**: Clean (0 technical blockers; if GSC still says Couldn't fetch, submit `sitemap.xml?v=1`).")
    return "\n".join(lines)


def _print_delta_card(
    before: Dict[str, Any],
    after: Dict[str, Any],
    fix_result: Dict[str, Any],
) -> None:
    print("+----------------------------------------------------------------------+")
    print("| GSC INDEXING FIX - BEFORE -> AFTER DELTA CARD                        |")
    print("+----------------------------------------------------------------------+")
    print(
        f"| Blockers : {before['blockers']} -> {after['blockers']}   | "
        f"Orphans  : {before['orphan_pages']} -> {after['orphan_pages']}   | "
        f"Canonicals : +{fix_result.get('canonicals_updated', 0)}"
    )
    print(
        f"| Sitemap  : {before['sitemap_verdict']} -> {after['sitemap_verdict']}"
    )
    print(
        f"| Actions  : {fix_result['action_count']} file change(s) ({fix_result['status']})"
    )
    print("+----------------------------------------------------------------------+")


def _print_github_annotations(report: Dict[str, Any]) -> None:
    for c in report["checks"]:
        if c["status"] == "PASS":
            continue
        level = "error" if c["status"] == "FAIL" else "warning"
        msg = f"{c['detail']} Fix: {c.get('fix_hint', '')}".strip().replace("%", "%25").replace("\n", "%0A")
        title = f"{c['code']} - {c['title']}"
        print(f"::{level} title={title}::{msg}")
    s = report["summary"]
    print(
        f"::notice title=GSC Indexing Audit::"
        f"Pages {s['indexable_pages']}/{s['total_html_pages']} | "
        f"Sitemap {s['sitemap_verdict']} | "
        f"Blockers {s['blockers']} | Warnings {s['warnings']}"
    )


def _build_sarif_report(report: Dict[str, Any]) -> Dict[str, Any]:
    rules = []
    results = []
    for c in report["checks"]:
        if c["status"] == "PASS":
            continue
        level = "error" if c["status"] == "FAIL" else "warning"
        rules.append(
            {
                "id": c["code"],
                "name": c["title"],
                "shortDescription": {"text": c["title"]},
                "help": {"text": c.get("fix_hint") or c["detail"]},
            }
        )
        results.append(
            {
                "ruleId": c["code"],
                "level": level,
                "message": {"text": c["detail"]},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": "sitemap.xml"},
                        }
                    }
                ],
            }
        )
    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "gsc-indexing-fix-skill",
                        "version": report.get("version", "2.2.0"),
                        "informationUri": "https://waterdolphinkiller.github.io/gsc-indexing-fix-skill/",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def _print_human_report(report: Dict[str, Any]) -> None:
    s = report["summary"]
    print(f"GSC INDEXING FIXER v2.2.0 | {report['base_url'] or report['root_dir']} ({report['framework']})")
    print(
        f"Verdict: {s['blockers']} BLOCKER(S), {s['warnings']} WARNING(S) | "
        f"Sitemap: {s['sitemap_verdict']} | Pages: {s['indexable_pages']}/{s['total_html_pages']}"
    )
    print("-" * 72)

    if report.get("error_playbook"):
        ep = report["error_playbook"]
        print(f"TARGET ERROR: {ep['gsc_label']} [{ep['category']}]")
        print(f"  First Step: {ep['first_step']}")
        print("-" * 72)

    for c in report["checks"]:
        if c["status"] == "PASS":
            continue
        print(f"[{c['status']}] {c['code']}: {c['detail']}")
        if c.get("fix_hint"):
            print(f"       Fix: {c['fix_hint']}")
    if s["blockers"] == 0 and s["warnings"] == 0:
        print("[PASS] All 12 local indexing & sitemap checks passed (0 blockers, 0 warnings).")

    if report.get("gsc_csv_triage"):
        ct = report["gsc_csv_triage"]
        print("-" * 72)
        print(
            f"GSC CSV TRIAGE ({ct['total_urls_analyzed']} URLs) -> "
            f"Fix Now: {ct['counts']['FIX_IMMEDIATELY']} | "
            f"Improve/Merge: {ct['counts']['IMPROVE_OR_MERGE_CONTENT']} | "
            f"Ignore: {ct['counts']['EXPECTED_OR_IGNORE']}"
        )
        if ct["folder_clusters"]:
            print(f"  Top Folders: {ct['folder_clusters'][:4]}")

    print("-" * 72)
    print(f"Next: {report['sitemap_doctor']['next_actions'][0]}")
    print(f"Persistence: {report['persistence_hint']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Google Search Console Indexing Error Triage & Auto-Fix CLI v2.0 (zero dependencies)."
    )
    parser.add_argument("--root", help="Path to published site root (auto-detected if omitted).")
    parser.add_argument("--base-url", default="", help="Canonical site base URL (e.g. https://example.com).")
    parser.add_argument(
        "--sitemap",
        help="Path to local sitemap.xml OR live https://.../sitemap.xml URL for 15-point forensic doctor.",
    )
    parser.add_argument("--check-live", action="store_true", help="Probe live deployed sitemap.xml and robots.txt via HTTP.")
    parser.add_argument(
        "--check-live-urls",
        action="store_true",
        help="Probe live URLs from sitemap.xml/site for X-Robots-Tag: noindex, redirect chains, and non-200 HTTP codes.",
    )
    parser.add_argument(
        "--max-live-urls",
        type=int,
        default=20,
        help="Maximum number of live URLs to probe with --check-live-urls (default: 20).",
    )
    parser.add_argument(
        "--error",
        choices=sorted(GSC_ERROR_CATALOG.keys()),
        help="Target GSC error slug for focused diagnosis.",
    )
    parser.add_argument(
        "--gsc-csv",
        help="Path to exported Google Search Console Table.csv, Pages.csv, or GSC .zip for zero-OAuth URL triage.",
    )
    parser.add_argument("--fix", action="store_true", help="Auto-fix sitemap.xml, robots.txt, and canonicals.")
    parser.add_argument("--dry-run", action="store_true", help="Preview --fix changes without modifying files.")
    parser.add_argument(
        "--force-build-dir",
        "--allow-build-dir",
        dest="force_build_dir",
        action="store_true",
        help="Allow --fix inside ephemeral build directories (dist/, out/, _site/, build/).",
    )
    parser.add_argument(
        "--generate-html-sitemap",
        action="store_true",
        help="With --fix, also generate sitemap-links.html and link it in index.html to rescue orphan pages.",
    )
    parser.add_argument("--share-card", action="store_true", help="Output a compact Markdown diagnostic card for Reddit/X.")
    parser.add_argument("--list-errors", action="store_true", help="List all 12 supported GSC error slugs and exit.")
    parser.add_argument(
        "--output",
        choices=("text", "json", "github", "sarif"),
        default="text",
        help="Output format for CI/CD and agents (text, json, github, sarif).",
    )
    parser.add_argument(
        "--fail-on",
        choices=("none", "blocker", "warning"),
        default="blocker",
        help="CI exit-code gate: fail on blockers (default), warning+blocker, or none.",
    )
    parser.add_argument("--json", action="store_true", help="Alias for --output json.")

    args = parser.parse_args(argv)

    if args.list_errors:
        if args.json:
            print(json.dumps(GSC_ERROR_CATALOG, indent=2, ensure_ascii=False))
        else:
            for slug, meta in GSC_ERROR_CATALOG.items():
                print(f"{slug:34s} | {meta['gsc_label']} [{meta['category']}]")
        return 0

    if args.sitemap and args.sitemap.startswith(("http://", "https://")) and not args.root and not args.fix and not args.gsc_csv:
        sm_res = diagnose_live_sitemap(args.sitemap, expected_base_url=args.base_url or None)
        if args.json:
            print(json.dumps({k: v for k, v in sm_res.items() if k != "all_urls"}, indent=2, ensure_ascii=False))
        else:
            print(f"SITEMAP DOCTOR VERDICT: {sm_res['verdict']}")
            print(sm_res["verdict_summary"])
            for c in sm_res["checks"]:
                print(f"[{c['status']}] {c['code']}: {c['detail']}")
            for a in sm_res["next_actions"]:
                print(f"  -> {a}")
        return 1 if sm_res["fail_count"] > 0 else 0

    root_dir = os.path.abspath(args.root) if args.root else detect_site_root(os.getcwd())

    before_summary = None
    fix_result = None
    output_fmt = "json" if args.json else args.output
    if args.fix:
        before_report = run_audit(
            root_dir=root_dir,
            base_url=args.base_url,
            sitemap_arg=args.sitemap,
            check_live=args.check_live,
            check_live_urls=args.check_live_urls,
            max_live_urls=args.max_live_urls,
            error_slug=args.error,
            gsc_csv_path=args.gsc_csv,
        )
        before_summary = before_report["summary"]
        fix_result = apply_fixes(
            root_dir=root_dir,
            base_url=args.base_url,
            dry_run=args.dry_run,
            force_build_dir=args.force_build_dir,
            generate_html_sitemap=args.generate_html_sitemap,
        )
        if fix_result["status"].startswith(("BLOCKED_", "ERROR_")):
            if output_fmt == "json":
                print(json.dumps(fix_result, indent=2, ensure_ascii=False))
            else:
                print(f"[BLOCKED] {fix_result['message']}")
            return 2

    try:
        report = run_audit(
            root_dir=root_dir,
            base_url=args.base_url,
            sitemap_arg=args.sitemap,
            check_live=args.check_live,
            check_live_urls=args.check_live_urls,
            max_live_urls=args.max_live_urls,
            error_slug=args.error,
            gsc_csv_path=args.gsc_csv,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    if fix_result is not None:
        report["fix_result"] = fix_result
        report["before_summary"] = before_summary

    if args.share_card:
        print(render_share_card(report, before_summary))
    elif output_fmt == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif output_fmt == "sarif":
        print(json.dumps(_build_sarif_report(report), indent=2, ensure_ascii=False))
    elif output_fmt == "github":
        _print_github_annotations(report)
    else:
        if fix_result is not None and before_summary is not None:
            _print_delta_card(before_summary, report["summary"], fix_result)
            print()
        _print_human_report(report)

    if args.fail_on == "none":
        return 0
    if args.fail_on == "warning":
        return 1 if (report["summary"]["blockers"] > 0 or report["summary"]["warnings"] > 0) else 0
    return 1 if report["summary"]["blockers"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
