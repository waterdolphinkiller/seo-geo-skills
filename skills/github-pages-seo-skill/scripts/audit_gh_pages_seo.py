#!/usr/bin/env python3
"""Deterministic 20-point GitHub Pages SEO Auditor (Python 3 stdlib only).

Audits local static site directories (plain HTML, Jekyll _site, Vite/Astro dist,
Next.js out, Hugo public, docs/) for GitHub Pages-specific SEO & GSC traps:
  - Missing sitemap.xml / robots.txt / .nojekyll
  - .github.io vs custom domain canonical leakage & /repo/ subpath mismatches
  - Broken internal links & /repo/ subpath root-absolute asset 404 traps
  - Accidental noindex tags & soft-404 pages
  - Trailing-slash & index.html duplicate URL patterns
  - Thin content / empty JS-shell detection (Crawled - currently not indexed)
  - Internal link orphan page detection (Discovered - currently not indexed)
  - Framework persistence detection (Vite, Astro, Next.js, Hugo, Jekyll)
  - On-page titles, descriptions, H1, Open Graph, and JSON-LD validity
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

# Ensure UTF-8 stdout on Windows PowerShell (cp1252 / gbk)
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

EXCLUDED_DIRS = {
    ".git",
    ".github",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
}

UNDERSCORE_ASSET_DIRS = {
    "_next",
    "_astro",
    "_nuxt",
    "_assets",
    "_static",
    "_app",
    "_svelte",
}

IGNORED_BODY_TAGS = {"script", "style", "noscript", "svg", "template"}
GOOGLE_VERIFY_FILE_RE = re.compile(r"^google[a-f0-9]{16}\.html$", re.IGNORECASE)
WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

SITE_ROOT_CANDIDATES = ["docs", "dist", "_site", "out", "public", "."]


@dataclass
class PageSEOData:
    rel_path: str
    url_path: str
    title: str = ""
    meta_description: str = ""
    canonicals: List[str] = field(default_factory=list)
    robots_directives: List[str] = field(default_factory=list)
    h1_texts: List[str] = field(default_factory=list)
    og_tags: Dict[str, str] = field(default_factory=dict)
    twitter_tags: Dict[str, str] = field(default_factory=dict)
    gsc_meta_tokens: List[str] = field(default_factory=list)
    json_ld_blocks: List[str] = field(default_factory=list)
    internal_hrefs: List[str] = field(default_factory=list)
    asset_refs: List[str] = field(default_factory=list)
    word_count: int = 0
    is_meta_refresh_redirect: bool = False


@dataclass
class CheckResult:
    id: str
    category: str
    status: str  # PASS, WARN, FAIL
    weight: int
    earned: int
    message: str
    affected_files: List[str] = field(default_factory=list)
    fix_hint: str = ""


class SEOHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser for extracting SEO, text-depth, link, and asset signals."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self._in_h1 = False
        self._in_json_ld = False
        self._in_body = False
        self._ignored_depth = 0

        self._title_parts: List[str] = []
        self._h1_parts: List[str] = []
        self._json_ld_parts: List[str] = []
        self._body_parts: List[str] = []

        self.title = ""
        self.meta_description = ""
        self.canonicals: List[str] = []
        self.robots_directives: List[str] = []
        self.h1_texts: List[str] = []
        self.og_tags: Dict[str, str] = {}
        self.twitter_tags: Dict[str, str] = {}
        self.gsc_meta_tokens: List[str] = []
        self.json_ld_blocks: List[str] = []
        self.hrefs: List[str] = []
        self.asset_refs: List[str] = []
        self.is_meta_refresh_redirect = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "body":
            self._in_body = True
        elif t in IGNORED_BODY_TAGS:
            self._ignored_depth += 1

        if t == "title":
            self._in_title = True
            self._title_parts = []
        elif t == "h1":
            self._in_h1 = True
            self._h1_parts = []
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href:
                self.hrefs.append(href)
        elif t == "link":
            rel = attr_map.get("rel", "").lower().split()
            href = attr_map.get("href", "").strip()
            if "canonical" in rel and href:
                self.canonicals.append(href)
            elif href and any(r in rel for r in ("stylesheet", "icon", "preload", "modulepreload")):
                self.asset_refs.append(href)
        elif t == "img":
            src = attr_map.get("src", "").strip()
            if src:
                self.asset_refs.append(src)
        elif t == "script":
            stype = attr_map.get("type", "").lower().strip()
            src = attr_map.get("src", "").strip()
            if src:
                self.asset_refs.append(src)
            if stype == "application/ld+json":
                self._in_json_ld = True
                self._json_ld_parts = []
        elif t == "meta":
            name = attr_map.get("name", "").lower().strip()
            prop = attr_map.get("property", "").lower().strip()
            http_equiv = attr_map.get("http-equiv", "").lower().strip()
            content = attr_map.get("content", "").strip()

            if name == "description" and content and not self.meta_description:
                self.meta_description = content
            elif name in ("robots", "googlebot") and content:
                self.robots_directives.append(content.lower())
            elif name == "google-site-verification" and content:
                self.gsc_meta_tokens.append(content)
            elif name.startswith("twitter:") and content:
                self.twitter_tags[name] = content
            elif prop.startswith("og:") and content:
                self.og_tags[prop] = content
            elif http_equiv == "refresh" and "url=" in content.lower():
                self.is_meta_refresh_redirect = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "body":
            self._in_body = False
        elif t in IGNORED_BODY_TAGS and self._ignored_depth > 0:
            self._ignored_depth -= 1

        if t == "title" and self._in_title:
            self._in_title = False
            if not self.title:
                self.title = " ".join("".join(self._title_parts).split())
        elif t == "h1" and self._in_h1:
            self._in_h1 = False
            text = " ".join("".join(self._h1_parts).split())
            self.h1_texts.append(text)
        elif t == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw = "".join(self._json_ld_parts).strip()
            if raw:
                self.json_ld_blocks.append(raw)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if self._in_h1:
            self._h1_parts.append(data)
        if self._in_json_ld:
            self._json_ld_parts.append(data)
        if self._in_body and self._ignored_depth == 0:
            self._body_parts.append(data)

    @property
    def visible_word_count(self) -> int:
        text = " ".join(self._body_parts)
        return len(WORD_TOKEN_RE.findall(text))


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def auto_detect_site_root(start_dir: Path) -> Path:
    """Auto-detect the published GitHub Pages directory containing index.html."""
    start_dir = start_dir.resolve()
    for candidate in SITE_ROOT_CANDIDATES:
        p = (start_dir / candidate).resolve()
        if p.is_dir() and (p / "index.html").is_file():
            return p
    return start_dir


def detect_framework(site_root: Path) -> Dict[str, str]:
    """Detect static site generator in repo root to warn about build-time overwrites."""
    search_dirs = [site_root, site_root.parent]
    for d in search_dirs:
        if not d.is_dir():
            continue
        if any((d / f).is_file() for f in ("vite.config.ts", "vite.config.js", "vite.config.mjs")):
            return {
                "framework": "vite",
                "persistence_hint": "Vite overwrites dist/ on every build. Place .nojekyll and robots.txt in public/, set base: '/<repo>/' in vite.config.*, or run fix_gh_pages_seo.py in a package.json 'postbuild' script.",
            }
        if any((d / f).is_file() for f in ("astro.config.mjs", "astro.config.ts", "astro.config.js")):
            return {
                "framework": "astro",
                "persistence_hint": "Astro overwrites dist/ on build. Set 'site' and 'base' in astro.config.*, place .nojekyll in public/, and enable @astrojs/sitemap or a postbuild hook.",
            }
        if any((d / f).is_file() for f in ("next.config.mjs", "next.config.ts", "next.config.js")):
            return {
                "framework": "nextjs",
                "persistence_hint": "Next.js static export overwrites out/ on build. Set basePath (if /repo/) in next.config.*, place .nojekyll in public/, and run this fixer in postbuild.",
            }
        if any((d / f).is_file() for f in ("hugo.toml", "hugo.yaml", "config.toml")):
            return {
                "framework": "hugo",
                "persistence_hint": "Hugo overwrites public/ on build. Set baseURL to your canonical HTTPS URL in hugo.toml and place .nojekyll in static/.",
            }
        if (d / "_config.yml").is_file():
            return {
                "framework": "jekyll",
                "persistence_hint": "Jekyll rebuilds _site/. Set 'url' and 'baseurl' in _config.yml and add jekyll-sitemap / jekyll-seo-tag plugins.",
            }
    return {
        "framework": "static-html",
        "persistence_hint": "Direct static HTML detected — edits written by fix_gh_pages_seo.py persist in git.",
    }


def infer_base_url(root: Path) -> Tuple[Optional[str], str]:
    """Infer canonical base URL from CNAME or git remote origin."""
    cname_path = root / "CNAME"
    if cname_path.is_file():
        raw = cname_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        if raw and raw[0].strip():
            host = raw[0].strip()
            if not host.startswith(("http://", "https://")):
                return f"https://{host.rstrip('/')}", "CNAME"
            return host.rstrip("/"), "CNAME"

    try:
        out = subprocess.check_output(
            ["git", "-C", str(root), "config", "--get", "remote.origin.url"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        ).strip()
        m = re.search(r"github\.com[:/]([^/]+)/([^/.]+?)(?:\.git)?$", out)
        if m:
            owner, repo = m.group(1), m.group(2)
            if repo.lower() == f"{owner.lower()}.github.io":
                return f"https://{owner}.github.io", "git-remote"
            return f"https://{owner}.github.io/{repo}", "git-remote"
    except Exception:
        pass

    return None, "none"


def rel_path_to_url_path(rel_posix: str) -> str:
    """Convert relative HTML file path to canonical URL path."""
    if rel_posix == "index.html":
        return "/"
    if rel_posix.endswith("/index.html"):
        rel_posix = rel_posix[: -len("index.html")]
    return "/" + urllib.parse.quote(rel_posix, safe="/")


def discover_html_files(root: Path) -> List[Path]:
    html_files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        for fname in sorted(filenames):
            if fname.lower().endswith(".html"):
                html_files.append(Path(dirpath) / fname)
    return html_files


def parse_html_page(root: Path, file_path: Path) -> PageSEOData:
    rel_posix = file_path.relative_to(root).as_posix()
    content = file_path.read_text(encoding="utf-8", errors="replace")
    parser = SEOHTMLParser()
    parser.feed(content)
    return PageSEOData(
        rel_path=rel_posix,
        url_path=rel_path_to_url_path(rel_posix),
        title=parser.title,
        meta_description=parser.meta_description,
        canonicals=parser.canonicals,
        robots_directives=parser.robots_directives,
        h1_texts=parser.h1_texts,
        og_tags=parser.og_tags,
        twitter_tags=parser.twitter_tags,
        gsc_meta_tokens=parser.gsc_meta_tokens,
        json_ld_blocks=parser.json_ld_blocks,
        internal_hrefs=parser.hrefs,
        asset_refs=parser.asset_refs,
        word_count=parser.visible_word_count,
        is_meta_refresh_redirect=parser.is_meta_refresh_redirect,
    )


def is_special_non_indexable(rel_posix: str) -> bool:
    name = Path(rel_posix).name
    if rel_posix == "404.html" or GOOGLE_VERIFY_FILE_RE.match(name):
        return True
    return False


def has_noindex(page: PageSEOData) -> bool:
    return any("noindex" in d for d in page.robots_directives)


def normalize_internal_target(
    href: str,
    source_url_path: str,
    base_url: Optional[str],
    base_path_prefix: str,
) -> Optional[str]:
    """Resolve an <a href> into a site-relative canonical url_path (e.g., '/guide/')."""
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
        raw_path = parsed.path or "/"
        # On GitHub Pages project sites (username.github.io/<repo>), links to sibling
        # repos or the user homepage share the host but live outside this site's subpath.
        if base_path_prefix and not (
            raw_path == base_path_prefix or raw_path.startswith(base_path_prefix + "/")
        ):
            return None
    elif parsed.scheme or href.startswith("//"):
        return None
    else:
        raw_path = urllib.parse.urljoin(source_url_path, parsed.path)

    if base_path_prefix and (raw_path == base_path_prefix or raw_path.startswith(base_path_prefix + "/")):
        raw_path = raw_path[len(base_path_prefix):] or "/"

    if raw_path.endswith("/index.html"):
        raw_path = raw_path[: -len("index.html")]
    elif raw_path == "/index.html":
        raw_path = "/"

    return raw_path


def target_exists_on_disk(root: Path, url_path: str) -> bool:
    """Check whether a site-relative url_path resolves to a real file or directory index on disk."""
    clean = urllib.parse.unquote(url_path).lstrip("/")
    if not clean:
        return (root / "index.html").is_file()
    candidate = root / clean
    if candidate.is_file():
        return True
    if candidate.is_dir() and (candidate / "index.html").is_file():
        return True
    if not clean.endswith(".html") and (root / (clean.rstrip("/") + ".html")).is_file():
        return True
    return False


def make_result(
    check_id: str,
    category: str,
    status: str,
    weight: int,
    message: str,
    affected: Optional[List[str]] = None,
    fix_hint: str = "",
) -> CheckResult:
    earned = weight if status == "PASS" else (weight // 2 if status == "WARN" else 0)
    return CheckResult(
        id=check_id,
        category=category,
        status=status,
        weight=weight,
        earned=earned,
        message=message,
        affected_files=affected or [],
        fix_hint=fix_hint,
    )


def audit_live_url(base_url: str) -> Dict[str, object]:
    """Optional live HTTP probe for deployed GitHub Pages URL."""
    live: Dict[str, object] = {"base_url": base_url, "checks": {}}
    targets = [
        ("homepage", base_url + "/"),
        ("robots_txt", base_url + "/robots.txt"),
        ("sitemap_xml", base_url + "/sitemap.xml"),
    ]
    for label, url in targets:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "github-pages-seo-skill/0.3"},
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                live["checks"][label] = {
                    "status": resp.status,
                    "final_url": resp.geturl(),
                    "x_robots_tag": resp.headers.get("X-Robots-Tag", ""),
                    "content_type": resp.headers.get("Content-Type", ""),
                }
        except urllib.error.HTTPError as exc:
            live["checks"][label] = {"status": exc.code, "error": str(exc.reason)}
        except Exception as exc:
            live["checks"][label] = {"status": None, "error": str(exc)}
    return live


def run_audit(root: Path, base_url: Optional[str] = None, check_live: bool = False) -> Dict[str, object]:
    root = root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Site root directory not found: {root}")

    inferred_url, source = infer_base_url(root)
    effective_base = normalize_base_url(base_url) if base_url else inferred_url
    parsed_base = urllib.parse.urlparse(effective_base) if effective_base else None
    base_host = parsed_base.netloc.lower() if parsed_base else ""
    base_path_prefix = parsed_base.path.rstrip("/") if parsed_base and parsed_base.path not in ("", "/") else ""
    framework_info = detect_framework(root)

    html_files = discover_html_files(root)
    pages = [parse_html_page(root, f) for f in html_files]
    content_pages = [
        p for p in pages if not is_special_non_indexable(p.rel_path) and not p.is_meta_refresh_redirect
    ]
    indexable_pages = [p for p in content_pages if not has_noindex(p)]

    checks: List[CheckResult] = []

    # 1. NOINDEX_CHECK (7)
    blocked = [p.rel_path for p in content_pages if has_noindex(p)]
    if not content_pages:
        checks.append(make_result("NOINDEX_CHECK", "Crawl & Indexing", "FAIL", 7, "No HTML content pages found in site root.", fix_hint="Point --root to your built static output directory (e.g., docs/, dist/, _site/)."))
    elif blocked:
        checks.append(make_result("NOINDEX_CHECK", "Crawl & Indexing", "FAIL", 7, f"{len(blocked)} content page(s) contain a noindex directive blocking Google.", blocked, "Remove 'noindex' from <meta name=\"robots\"> on pages that should rank."))
    else:
        checks.append(make_result("NOINDEX_CHECK", "Crawl & Indexing", "PASS", 7, f"None of the {len(content_pages)} content page(s) block indexing with noindex."))

    # 2. ROBOTS_TXT (6)
    robots_path = root / "robots.txt"
    if not robots_path.is_file():
        checks.append(make_result("ROBOTS_TXT", "Crawl & Indexing", "FAIL", 6, "Missing robots.txt at site root.", ["robots.txt"], "Run gh_pages_seo.py --fix to generate robots.txt with a Sitemap directive."))
    else:
        robots_text = robots_path.read_text(encoding="utf-8", errors="replace")
        has_disallow_all = bool(re.search(r"(?im)^\s*Disallow:\s*/\s*$", robots_text))
        sitemap_lines = re.findall(r"(?im)^\s*Sitemap:\s*(\S+)", robots_text)
        expected_sitemap = f"{effective_base}/sitemap.xml" if effective_base else ""
        if has_disallow_all:
            checks.append(make_result("ROBOTS_TXT", "Crawl & Indexing", "FAIL", 6, "robots.txt contains 'Disallow: /', blocking all search engines.", ["robots.txt"], "Replace 'Disallow: /' with 'Allow: /'."))
        elif not sitemap_lines:
            checks.append(make_result("ROBOTS_TXT", "Crawl & Indexing", "WARN", 6, "robots.txt exists but has no Sitemap: directive.", ["robots.txt"], "Add 'Sitemap: https://<domain>/sitemap.xml' to robots.txt."))
        elif expected_sitemap and expected_sitemap not in sitemap_lines:
            checks.append(make_result("ROBOTS_TXT", "Crawl & Indexing", "WARN", 6, f"robots.txt Sitemap URL ({sitemap_lines[0]}) does not match expected {expected_sitemap}.", ["robots.txt"], f"Update Sitemap: line in robots.txt to '{expected_sitemap}'."))
        else:
            checks.append(make_result("ROBOTS_TXT", "Crawl & Indexing", "PASS", 6, f"robots.txt allows crawling and declares {sitemap_lines[0]}."))

    # 3. NOJEKYLL_CHECK (6)
    found_underscore_dirs = [
        d.name for d in root.iterdir() if d.is_dir() and d.name in UNDERSCORE_ASSET_DIRS
    ]
    has_nojekyll = (root / ".nojekyll").is_file()
    if found_underscore_dirs and not has_nojekyll:
        checks.append(make_result("NOJEKYLL_CHECK", "Crawl & Indexing", "FAIL", 6, f"Underscore asset dir(s) {found_underscore_dirs} found without .nojekyll — GitHub Pages Jekyll will 404 these assets.", found_underscore_dirs, "Run gh_pages_seo.py --fix to create an empty .nojekyll file."))
    else:
        msg = ".nojekyll present." if has_nojekyll else "No underscore asset directories requiring .nojekyll detected."
        checks.append(make_result("NOJEKYLL_CHECK", "Crawl & Indexing", "PASS", 6, msg))

    # 4. CUSTOM_404_CHECK (3)
    page_404 = next((p for p in pages if p.rel_path == "404.html"), None)
    if not page_404:
        checks.append(make_result("CUSTOM_404_CHECK", "Crawl & Indexing", "WARN", 3, "No custom 404.html found at site root.", ["404.html"], "Add a 404.html with <meta name=\"robots\" content=\"noindex\"> and a link back to the homepage."))
    elif not has_noindex(page_404):
        checks.append(make_result("CUSTOM_404_CHECK", "Crawl & Indexing", "WARN", 3, "404.html exists but lacks <meta name=\"robots\" content=\"noindex\">.", ["404.html"], "Add <meta name=\"robots\" content=\"noindex\"> to 404.html to prevent soft-404 indexing."))
    else:
        checks.append(make_result("CUSTOM_404_CHECK", "Crawl & Indexing", "PASS", 3, "Custom 404.html exists and properly sets noindex."))

    # 5. CNAME_CONSISTENCY (4)
    cname_path = root / "CNAME"
    if cname_path.is_file():
        cname_raw = cname_path.read_text(encoding="utf-8", errors="replace").strip()
        if "\n" in cname_raw or "://" in cname_raw or "/" in cname_raw or not cname_raw:
            checks.append(make_result("CNAME_CONSISTENCY", "Canonical & Domain", "FAIL", 4, f"Invalid CNAME content '{cname_raw}'. Must be a single bare hostname without protocol or slash.", ["CNAME"], "Write only the bare hostname in CNAME (e.g., example.com)."))
        elif base_host and cname_raw.lower() != base_host:
            checks.append(make_result("CNAME_CONSISTENCY", "Canonical & Domain", "WARN", 4, f"CNAME ({cname_raw}) differs from --base-url host ({base_host}).", ["CNAME"], "Ensure CNAME and --base-url point to the same canonical domain."))
        else:
            checks.append(make_result("CNAME_CONSISTENCY", "Canonical & Domain", "PASS", 4, f"CNAME is valid and matches canonical host ({cname_raw})."))
    else:
        checks.append(make_result("CNAME_CONSISTENCY", "Canonical & Domain", "PASS", 4, "No CNAME file (using default .github.io host or external DNS setup)."))

    # 6. CANONICAL_TAGS (9)
    missing_canon = [p.rel_path for p in indexable_pages if not p.canonicals]
    dup_canon = [p.rel_path for p in indexable_pages if len(p.canonicals) > 1]
    leaked_gh_io: List[str] = []
    wrong_host: List[str] = []
    missing_subpath: List[str] = []
    if base_host:
        for p in indexable_pages:
            for c in p.canonicals:
                c_parsed = urllib.parse.urlparse(c)
                c_host = c_parsed.netloc.lower()
                if not base_host.endswith(".github.io") and c_host.endswith(".github.io"):
                    leaked_gh_io.append(p.rel_path)
                elif c_host and c_host != base_host:
                    wrong_host.append(p.rel_path)
                elif base_path_prefix and not (
                    c_parsed.path == base_path_prefix or c_parsed.path.startswith(base_path_prefix + "/")
                ):
                    missing_subpath.append(p.rel_path)

    if leaked_gh_io:
        checks.append(make_result("CANONICAL_TAGS", "Canonical & Domain", "FAIL", 9, f"{len(leaked_gh_io)} page(s) leak a *.github.io canonical URL instead of {base_host}.", leaked_gh_io, "Run gh_pages_seo.py --fix to align canonical URLs."))
    elif missing_canon or dup_canon or wrong_host or missing_subpath:
        issues = sorted(set(missing_canon + dup_canon + wrong_host + missing_subpath))
        detail = []
        if missing_canon:
            detail.append(f"{len(missing_canon)} missing")
        if dup_canon:
            detail.append(f"{len(dup_canon)} duplicate")
        if wrong_host:
            detail.append(f"{len(wrong_host)} mismatched host")
        if missing_subpath:
            detail.append(f"{len(missing_subpath)} missing subpath '{base_path_prefix}'")
        checks.append(make_result("CANONICAL_TAGS", "Canonical & Domain", "FAIL", 9, f"Canonical tag issues ({', '.join(detail)}).", issues, "Run gh_pages_seo.py --fix to align canonical URLs."))
    else:
        checks.append(make_result("CANONICAL_TAGS", "Canonical & Domain", "PASS", 9, f"All {len(indexable_pages)} indexable page(s) have a single valid canonical tag."))

    # 7. HTTPS_LINKS (4)
    non_https = [
        p.rel_path for p in indexable_pages if any(c.startswith("http://") for c in p.canonicals)
    ]
    if non_https:
        checks.append(make_result("HTTPS_LINKS", "Canonical & Domain", "FAIL", 4, f"{len(non_https)} page(s) use insecure http:// in canonical URLs.", non_https, "Change canonical URLs to https:// and enable 'Enforce HTTPS' in GitHub Pages settings."))
    else:
        checks.append(make_result("HTTPS_LINKS", "Canonical & Domain", "PASS", 4, "All canonical URLs use HTTPS."))

    # 8. TRAILING_SLASH_CONSISTENCY (3)
    index_html_canon = [
        p.rel_path for p in indexable_pages if any(c.endswith("/index.html") for c in p.canonicals)
    ]
    if index_html_canon:
        checks.append(make_result("TRAILING_SLASH_CONSISTENCY", "Canonical & Domain", "WARN", 3, f"{len(index_html_canon)} page(s) include '/index.html' in canonical URL instead of clean trailing slash '/'.", index_html_canon, "Normalize canonical URLs to end with '/' instead of '/index.html'."))
    else:
        checks.append(make_result("TRAILING_SLASH_CONSISTENCY", "Canonical & Domain", "PASS", 3, "Canonical URLs avoid '/index.html' duplication."))

    # 9. SITEMAP_EXISTS_VALID (8)
    sitemap_path = root / "sitemap.xml"
    sitemap_locs: List[str] = []
    sitemap_valid = False
    if not sitemap_path.is_file():
        checks.append(make_result("SITEMAP_EXISTS_VALID", "Sitemap & GSC", "FAIL", 8, "Missing sitemap.xml at site root.", ["sitemap.xml"], "Run gh_pages_seo.py --fix to generate a valid sitemap.xml."))
    else:
        try:
            tree = ET.parse(sitemap_path)
            root_el = tree.getroot()
            for elem in root_el.iter():
                if elem.tag.endswith("loc") and elem.text and elem.text.strip():
                    sitemap_locs.append(elem.text.strip())
            if not sitemap_locs:
                checks.append(make_result("SITEMAP_EXISTS_VALID", "Sitemap & GSC", "FAIL", 8, "sitemap.xml is valid XML but contains zero <loc> URLs.", ["sitemap.xml"], "Regenerate sitemap.xml with gh_pages_seo.py --fix."))
            elif any(u.startswith("http://") for u in sitemap_locs):
                checks.append(make_result("SITEMAP_EXISTS_VALID", "Sitemap & GSC", "WARN", 8, "sitemap.xml contains non-HTTPS http:// URLs.", ["sitemap.xml"], "Regenerate sitemap.xml using an https:// --base-url."))
                sitemap_valid = True
            else:
                checks.append(make_result("SITEMAP_EXISTS_VALID", "Sitemap & GSC", "PASS", 8, f"sitemap.xml is valid XML with {len(sitemap_locs)} HTTPS URL(s)."))
                sitemap_valid = True
        except ET.ParseError as exc:
            checks.append(make_result("SITEMAP_EXISTS_VALID", "Sitemap & GSC", "FAIL", 8, f"sitemap.xml XML syntax error: {exc}", ["sitemap.xml"], "Regenerate sitemap.xml with gh_pages_seo.py --fix."))

    # 10. SITEMAP_COVERAGE (6)
    if not sitemap_valid or not effective_base:
        checks.append(make_result("SITEMAP_COVERAGE", "Sitemap & GSC", "FAIL", 6, "Cannot verify sitemap coverage without a valid sitemap.xml and canonical base URL.", ["sitemap.xml"], "Run gh_pages_seo.py --fix with a valid --base-url."))
    else:
        expected_urls: Dict[str, str] = {
            effective_base + p.url_path: p.rel_path for p in indexable_pages
        }
        loc_set: Set[str] = set(sitemap_locs)
        missing_from_sitemap = [rel for u, rel in expected_urls.items() if u not in loc_set]
        extra_in_sitemap = [u for u in sitemap_locs if u not in expected_urls]
        if missing_from_sitemap or extra_in_sitemap:
            affected = missing_from_sitemap + extra_in_sitemap
            checks.append(make_result("SITEMAP_COVERAGE", "Sitemap & GSC", "WARN", 6, f"Sitemap mismatch: {len(missing_from_sitemap)} page(s) missing from sitemap, {len(extra_in_sitemap)} extra/dead URL(s).", affected, "Run gh_pages_seo.py --fix to sync sitemap.xml with indexable HTML files."))
        else:
            checks.append(make_result("SITEMAP_COVERAGE", "Sitemap & GSC", "PASS", 6, f"sitemap.xml matches all {len(expected_urls)} indexable page(s) 1-to-1."))

    # 11. GSC_VERIFICATION (5)
    gsc_files = [f.name for f in root.iterdir() if f.is_file() and GOOGLE_VERIFY_FILE_RE.match(f.name)]
    home_page = next((p for p in pages if p.rel_path == "index.html"), None)
    gsc_meta = home_page.gsc_meta_tokens if home_page else []
    if gsc_files or gsc_meta:
        method = f"HTML file ({gsc_files[0]})" if gsc_files else "meta tag in index.html"
        checks.append(make_result("GSC_VERIFICATION", "Sitemap & GSC", "PASS", 5, f"Google Search Console verification detected via {method}."))
    else:
        checks.append(make_result("GSC_VERIFICATION", "Sitemap & GSC", "WARN", 5, "No Google Search Console HTML file or meta verification tag found (ignore if using DNS TXT verification).", ["index.html"], "Run gh_pages_seo.py --fix --gsc-token <token> or verify via DNS TXT record."))

    # 12. TITLE_TAGS (5)
    missing_titles = [p.rel_path for p in indexable_pages if not p.title]
    seen_titles: Dict[str, List[str]] = {}
    for p in indexable_pages:
        if p.title:
            seen_titles.setdefault(p.title.lower(), []).append(p.rel_path)
    dup_titles = [f for files in seen_titles.values() if len(files) > 1 for f in files]
    if missing_titles:
        checks.append(make_result("TITLE_TAGS", "On-Page Metadata", "FAIL", 5, f"{len(missing_titles)} page(s) are missing a <title> tag.", missing_titles, "Add a unique 15-65 character <title> tag to every indexable HTML page."))
    elif dup_titles:
        checks.append(make_result("TITLE_TAGS", "On-Page Metadata", "WARN", 5, f"{len(dup_titles)} page(s) share duplicate <title> tags.", dup_titles, "Make every page's <title> unique to target distinct search queries."))
    else:
        checks.append(make_result("TITLE_TAGS", "On-Page Metadata", "PASS", 5, f"All {len(indexable_pages)} indexable page(s) have unique <title> tags."))

    # 13. META_DESCRIPTION (4)
    missing_desc = [p.rel_path for p in indexable_pages if not p.meta_description]
    if missing_desc:
        checks.append(make_result("META_DESCRIPTION", "On-Page Metadata", "WARN", 4, f"{len(missing_desc)} page(s) lack a <meta name=\"description\"> tag.", missing_desc, "Add a 120-160 character meta description summarizing each page."))
    else:
        checks.append(make_result("META_DESCRIPTION", "On-Page Metadata", "PASS", 4, f"All {len(indexable_pages)} indexable page(s) have meta descriptions."))

    # 14. H1_STRUCTURE (4)
    bad_h1 = [p.rel_path for p in indexable_pages if len([h for h in p.h1_texts if h]) != 1]
    if bad_h1:
        checks.append(make_result("H1_STRUCTURE", "On-Page Metadata", "WARN", 4, f"{len(bad_h1)} page(s) do not have exactly one non-empty <h1> tag.", bad_h1, "Use one clear <h1> per page matching the primary search topic."))
    else:
        checks.append(make_result("H1_STRUCTURE", "On-Page Metadata", "PASS", 4, f"All {len(indexable_pages)} indexable page(s) have exactly one <h1> heading."))

    # 15. SOCIAL_META (3)
    missing_og = [
        p.rel_path for p in indexable_pages if not ("og:title" in p.og_tags and "og:description" in p.og_tags)
    ]
    if missing_og:
        checks.append(make_result("SOCIAL_META", "On-Page Metadata", "WARN", 3, f"{len(missing_og)} page(s) lack core Open Graph tags (og:title, og:description).", missing_og, "Add og:title, og:description, og:url, and twitter:card tags for social sharing."))
    else:
        checks.append(make_result("SOCIAL_META", "On-Page Metadata", "PASS", 3, "Open Graph tags present on all indexable pages."))

    # 16. STRUCTURED_DATA (3)
    if not home_page or not home_page.json_ld_blocks:
        checks.append(make_result("STRUCTURED_DATA", "On-Page Metadata", "WARN", 3, "No JSON-LD structured data found on index.html.", ["index.html"], "Add a <script type=\"application/ld+json\"> WebSite or SoftwareApplication schema block to index.html."))
    else:
        invalid_ld = []
        for idx, block in enumerate(home_page.json_ld_blocks):
            try:
                json.loads(block)
            except json.JSONDecodeError:
                invalid_ld.append(f"index.html#json-ld-{idx + 1}")
        if invalid_ld:
            checks.append(make_result("STRUCTURED_DATA", "On-Page Metadata", "FAIL", 3, "Invalid JSON syntax inside JSON-LD block on index.html.", invalid_ld, "Fix JSON syntax errors in <script type=\"application/ld+json\">."))
        else:
            checks.append(make_result("STRUCTURED_DATA", "On-Page Metadata", "PASS", 3, f"Valid JSON-LD structured data detected on index.html ({len(home_page.json_ld_blocks)} block(s))."))

    # 17. THIN_CONTENT_CHECK (5)
    empty_shells = [f"{p.rel_path} ({p.word_count} words)" for p in indexable_pages if p.word_count < 30]
    thin_pages = [f"{p.rel_path} ({p.word_count} words)" for p in indexable_pages if 30 <= p.word_count < 150]
    if empty_shells:
        checks.append(make_result("THIN_CONTENT_CHECK", "Content & Links", "FAIL", 5, f"{len(empty_shells)} page(s) have <30 visible words (empty JS-shell risk: 'Crawled - currently not indexed').", empty_shells, "Pre-render substantive static HTML copy (>=150 words) so Googlebot sees meaningful text without waiting for JS."))
    elif thin_pages:
        checks.append(make_result("THIN_CONTENT_CHECK", "Content & Links", "WARN", 5, f"{len(thin_pages)} page(s) have thin static copy (<150 words).", thin_pages, "Expand static HTML content to >=150 words to avoid 'Discovered - currently not indexed'."))
    else:
        checks.append(make_result("THIN_CONTENT_CHECK", "Content & Links", "PASS", 5, f"All {len(indexable_pages)} indexable page(s) have substantive static text (>=150 words)."))

    # 18. INTERNAL_LINK_ORPHANS (5)
    if len(indexable_pages) <= 1:
        checks.append(make_result("INTERNAL_LINK_ORPHANS", "Content & Links", "PASS", 5, "Single-page site; no subpage orphan risk."))
    else:
        inbound: Dict[str, Set[str]] = {p.url_path: set() for p in indexable_pages}
        valid_paths = set(inbound.keys())
        for src in indexable_pages:
            for href in src.internal_hrefs:
                target = normalize_internal_target(href, src.url_path, effective_base, base_path_prefix)
                if not target:
                    continue
                # Match file URL encoding for raw Unicode, spaces and lowercase escapes.
                target = urllib.parse.quote_from_bytes(urllib.parse.unquote_to_bytes(target), safe="/")
                if target == src.url_path:
                    continue
                if target in valid_paths:
                    inbound[target].add(src.rel_path)
                elif (target.rstrip("/") + "/") in valid_paths:
                    inbound[target.rstrip("/") + "/"].add(src.rel_path)

        orphans = [
            p.rel_path
            for p in indexable_pages
            if p.url_path != "/" and len(inbound.get(p.url_path, set())) == 0
        ]
        if orphans:
            checks.append(make_result("INTERNAL_LINK_ORPHANS", "Content & Links", "WARN", 5, f"{len(orphans)} subpage(s) have 0 inbound internal links (orphan pages risk 'Discovered - currently not indexed').", orphans, "Link to every subpage from index.html or a shared navigation/footer."))
        else:
            checks.append(make_result("INTERNAL_LINK_ORPHANS", "Content & Links", "PASS", 5, f"All {len(indexable_pages) - 1} subpage(s) receive at least 1 inbound internal link."))

    # 19. BROKEN_INTERNAL_LINKS (5)
    broken_links: List[str] = []
    for src in indexable_pages:
        for href in src.internal_hrefs:
            target = normalize_internal_target(href, src.url_path, effective_base, base_path_prefix)
            if not target:
                continue
            if not target_exists_on_disk(root, target):
                broken_links.append(f"{src.rel_path} -> {href}")
    if broken_links:
        checks.append(make_result("BROKEN_INTERNAL_LINKS", "Content & Links", "FAIL", 5, f"{len(broken_links)} broken internal link(s) point to missing files (404s waste crawl budget).", broken_links[:10], "Fix dead internal hrefs or create static redirect stubs via gh_pages_seo.py --redirect."))
    else:
        checks.append(make_result("BROKEN_INTERNAL_LINKS", "Content & Links", "PASS", 5, "Zero broken internal links detected."))

    # 20. SUBPATH_ASSET_PATHS (5)
    bad_assets: List[str] = []
    for src in indexable_pages:
        for ref in src.asset_refs:
            r = ref.strip()
            if not r or r.startswith(("http://", "https://", "//", "data:", "blob:")):
                continue
            path_only = urllib.parse.urlparse(r).path
            if base_path_prefix and path_only.startswith("/") and not (
                path_only == base_path_prefix or path_only.startswith(base_path_prefix + "/")
            ):
                bad_assets.append(f"{src.rel_path} -> {r} (missing '{base_path_prefix}')")
            else:
                resolved = normalize_internal_target(path_only, src.url_path, effective_base, base_path_prefix)
                if resolved and not target_exists_on_disk(root, resolved):
                    bad_assets.append(f"{src.rel_path} -> {r} (missing on disk)")
    if bad_assets:
        hint = (
            f"Prefix asset URLs with '{base_path_prefix}/' or use relative paths (e.g., set base: '{base_path_prefix}/' in vite/astro/next config)."
            if base_path_prefix
            else "Fix broken local CSS/JS/image asset references so Googlebot renders the page cleanly."
        )
        checks.append(make_result("SUBPATH_ASSET_PATHS", "Content & Links", "FAIL", 5, f"{len(bad_assets)} asset reference(s) will 404 on GitHub Pages.", bad_assets[:10], hint))
    else:
        checks.append(make_result("SUBPATH_ASSET_PATHS", "Content & Links", "PASS", 5, "All local CSS/JS/image asset paths resolve cleanly."))

    total_weight = sum(c.weight for c in checks)
    total_earned = sum(c.earned for c in checks)
    score = round((total_earned / total_weight) * 100) if total_weight else 0
    grade = "A" if score >= 90 else ("B" if score >= 80 else ("C" if score >= 70 else ("D" if score >= 60 else "F")))

    report: Dict[str, object] = {
        "site_root": str(root),
        "base_url": effective_base,
        "base_url_source": "cli" if base_url else source,
        "framework": framework_info["framework"],
        "persistence_hint": framework_info["persistence_hint"],
        "pages_scanned": len(pages),
        "indexable_pages": len(indexable_pages),
        "score": score,
        "grade": grade,
        "summary": {
            "pass": sum(1 for c in checks if c.status == "PASS"),
            "warn": sum(1 for c in checks if c.status == "WARN"),
            "fail": sum(1 for c in checks if c.status == "FAIL"),
        },
        "checks": [asdict(c) for c in checks],
    }

    if check_live and effective_base:
        report["live_probe"] = audit_live_url(effective_base)

    return report


def format_tiered_report(report: Dict[str, object]) -> str:
    """Format a Jobs-grade tiered report: BLOCKERS first, POLISH second."""
    blockers = [c for c in report["checks"] if c["status"] == "FAIL"]
    polish = [c for c in report["checks"] if c["status"] == "WARN"]

    lines = [
        f"# GitHub Pages SEO Audit — {report['score']}/100 (Grade {report['grade']})",
        f"Root: {report['site_root']} | URL: {report['base_url'] or 'Not detected'} | Framework: {report['framework']}",
        f"Summary: {report['summary']['pass']} PASS | {report['summary']['warn']} POLISH | {report['summary']['fail']} BLOCKERS",
        "",
    ]

    if blockers:
        lines.append(f"## BLOCKERS ({len(blockers)}) — Fix these first or Google will skip your site")
        for c in blockers:
            files = f" [{', '.join(c['affected_files'][:3])}]" if c["affected_files"] else ""
            lines.append(f"- [FAIL] {c['id']}: {c['message']}{files}")
            lines.append(f"         Fix: {c['fix_hint']}")
        lines.append("")
    else:
        lines.append("## BLOCKERS (0) — Clear for Google indexing!")
        lines.append("")

    if polish:
        lines.append(f"## POLISH ({len(polish)}) — Optional metadata & ranking upgrades")
        for c in polish:
            files = f" [{', '.join(c['affected_files'][:3])}]" if c["affected_files"] else ""
            lines.append(f"- [WARN] {c['id']}: {c['message']}{files}")
        lines.append("")

    if report.get("framework") != "static-html":
        lines.append(f"## Persistence Note ({report['framework']})")
        lines.append(f"- {report['persistence_hint']}")
        lines.append("")

    if "live_probe" in report:
        lines.append("## Live URL Probe")
        for label, info in report["live_probe"]["checks"].items():
            lines.append(f"- {label}: {json.dumps(info)}")

    return "\n".join(lines).rstrip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a GitHub Pages static site for SEO & GSC indexing issues.")
    parser.add_argument("--root", default=None, help="Path to published site root (auto-detected if omitted).")
    parser.add_argument("--base-url", default=None, help="Canonical HTTPS base URL (auto-detected from CNAME or git remote if omitted).")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output compact JSON instead of tiered report.")
    parser.add_argument("--check-live", action="store_true", help="Also send live HTTP requests to check deployed headers and sitemap.")
    parser.add_argument("--fail-under", type=int, default=None, help="Exit with code 1 if score is below this threshold (for CI).")
    args = parser.parse_args()

    site_root = Path(args.root) if args.root else auto_detect_site_root(Path("."))
    try:
        report = run_audit(site_root, base_url=args.base_url, check_live=args.check_live)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_tiered_report(report))

    if args.fail_under is not None and int(report["score"]) < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
