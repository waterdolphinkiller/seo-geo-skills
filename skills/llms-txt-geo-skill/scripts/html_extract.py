#!/usr/bin/env python3
"""Zero-dependency HTML/Markdown extractor, noise filter, and site-metadata detector (v0.2).

Python 3.8+ standard library only. Extracts clean Markdown, titles,
descriptions, semantic skeletons (H2/H3, tables, <time> freshness),
raw-vs-clean token compression metrics, canonical URLs, JSON-LD, and
link relations without external packages or API keys.
"""

from __future__ import annotations

import html
import json
import re
import subprocess
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

SKIP_DIRS = {
    ".git",
    ".github",
    ".vscode",
    ".idea",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".next",
    ".nuxt",
    ".astro",
    ".cache",
    "vendor",
}

EXCLUDE_HTML_NAMES = {
    "404.html",
    "500.html",
    "offline.html",
}

GOOGLE_VERIFY_RE = re.compile(r"^google[0-9a-f]{8,}\.html$", re.IGNORECASE)

NOISE_ATTR_RE = re.compile(
    r"(?:^|[\s_-])("
    r"sidebar|toc|table-of-contents|breadcrumb|breadcrumbs|cookie|consent|"
    r"pagination|pager|edit-page|edit-link|social-share|share-buttons|"
    r"newsletter-popup|modal|sr-only|visually-hidden|navbar|site-footer|site-header"
    r")(?:$|[\s_-])",
    re.IGNORECASE,
)


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars per token for mixed prose/code)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


@dataclass
class PageRecord:
    rel_path: str
    url_path: str
    title: str
    description: str
    h1: str
    markdown_body: str
    word_count: int
    section: str
    raw_bytes: int = 0
    raw_tokens: int = 0
    clean_tokens: int = 0
    headings: List[str] = field(default_factory=list)
    code_languages: List[str] = field(default_factory=list)
    has_table: bool = False
    has_freshness_signal: bool = False
    has_faq_signal: bool = False
    is_redirect_stub: bool = False
    is_noindex: bool = False
    is_spa_shell: bool = False
    has_describedby: bool = False
    describedby_href: str = ""
    has_md_alternate: bool = False
    md_alternate_href: str = ""
    has_json_ld: bool = False
    json_ld_types: List[str] = field(default_factory=list)
    canonical: str = ""
    source_kind: str = "html"


class _CleanHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser with chrome/noise class filtering and skeleton capture."""

    IGNORE_TAGS = {"script", "style", "noscript", "svg", "iframe", "template"}
    CHROME_TAGS = {"nav", "header", "footer", "aside"}
    CONTAINER_TAGS = {"div", "section", "ul", "ol", "nav", "aside", "header", "footer"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: List[str] = []
        self.h1_parts: List[str] = []
        self.headings: List[str] = []
        self.code_languages: List[str] = []
        self.meta_desc: str = ""
        self.og_desc: str = ""
        self.robots_meta: str = ""
        self.has_meta_refresh: bool = False
        self.canonical: str = ""
        self.has_describedby: bool = False
        self.describedby_href: str = ""
        self.has_md_alternate: bool = False
        self.md_alternate_href: str = ""
        self.json_ld_blocks: List[str] = []
        self.has_root_div: bool = False
        self.has_table: bool = False
        self.has_freshness_signal: bool = False
        self.has_faq_signal: bool = False

        self._in_title = False
        self._in_h1 = False
        self._in_heading_level = 0
        self._heading_buf: List[str] = []
        self._in_json_ld = False
        self._json_ld_buf: List[str] = []
        self._ignore_depth = 0
        self._chrome_depth = 0
        self._noise_stack: List[str] = []
        self._in_main = False
        self._main_depth = 0
        self._has_main_tag = False

        self._all_blocks: List[str] = []
        self._main_blocks: List[str] = []
        self._cur_text: List[str] = []
        self._cur_prefix: str = ""
        self._in_code = False
        self._in_pre = False
        self._in_a = False
        self._a_href = ""
        self._a_text: List[str] = []

    def _flush_block(self) -> None:
        raw = "".join(self._cur_text)
        if not self._in_pre:
            raw = re.sub(r"\s+", " ", raw).strip()
        else:
            raw = raw.strip("\n")
        if raw:
            line = f"{self._cur_prefix}{raw}" if self._cur_prefix else raw
            self._all_blocks.append(line)
            if self._in_main:
                self._main_blocks.append(line)
        self._cur_text = []
        self._cur_prefix = ""

    def _is_suppressed(self) -> bool:
        return self._ignore_depth > 0 or self._chrome_depth > 0 or bool(self._noise_stack)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "script":
            stype = attr_map.get("type", "").lower()
            if "ld+json" in stype:
                self._in_json_ld = True
                self._json_ld_buf = []
                return
            self._ignore_depth += 1
            return

        if t in self.IGNORE_TAGS:
            self._ignore_depth += 1
            return

        if t == "title":
            self._in_title = True
            return

        if t == "meta":
            name = attr_map.get("name", "").lower()
            prop = attr_map.get("property", "").lower()
            http_equiv = attr_map.get("http-equiv", "").lower()
            content = attr_map.get("content", "").strip()
            if name == "description" and content and not self.meta_desc:
                self.meta_desc = content
            elif prop == "og:description" and content and not self.og_desc:
                self.og_desc = content
            elif name == "robots" and content:
                self.robots_meta = content.lower()
            elif http_equiv == "refresh":
                self.has_meta_refresh = True
            elif prop in {"article:modified_time", "article:published_time"} or name in {"last-modified", "date"}:
                if content:
                    self.has_freshness_signal = True
            return

        if t == "link":
            rel_tokens = set(attr_map.get("rel", "").lower().split())
            href = attr_map.get("href", "").strip()
            ltype = attr_map.get("type", "").lower().strip()
            if "canonical" in rel_tokens and href:
                self.canonical = href
            if "describedby" in rel_tokens and href:
                self.has_describedby = True
                self.describedby_href = href
            if "alternate" in rel_tokens and ltype == "text/markdown" and href:
                self.has_md_alternate = True
                self.md_alternate_href = href
            return

        if t == "div":
            div_id = attr_map.get("id", "").lower()
            if div_id in {"root", "app", "__next", "__nuxt"}:
                self.has_root_div = True

        if self._ignore_depth > 0:
            return

        if t in {"main", "article"}:
            self._has_main_tag = True
            self._in_main = True
            self._main_depth += 1
        elif t in self.CHROME_TAGS and not self._in_main:
            self._chrome_depth += 1
            return

        # Class/id noise container filter (catches sidebar, toc, cookie banners inside or outside main)
        if self._noise_stack:
            if t in self.CONTAINER_TAGS:
                self._noise_stack.append(t)
            return
        if t in self.CONTAINER_TAGS and t not in {"main", "article"}:
            cls_id = f"{attr_map.get('class', '')} {attr_map.get('id', '')}".strip()
            aria = attr_map.get("aria-hidden", "").lower()
            if aria == "true" or (cls_id and NOISE_ATTR_RE.search(cls_id)):
                self._noise_stack.append(t)
                return

        if self._is_suppressed():
            return

        if t == "time":
            self.has_freshness_signal = True
        elif t == "table":
            self.has_table = True
        elif t == "details":
            self.has_faq_signal = True

        if t in {"h1", "h2", "h3", "h4"}:
            self._flush_block()
            level = int(t[1])
            self._cur_prefix = "#" * level + " "
            self._in_heading_level = level
            self._heading_buf = []
            if t == "h1":
                self._in_h1 = True
        elif t == "p":
            self._flush_block()
        elif t == "li":
            self._flush_block()
            self._cur_prefix = "- "
        elif t == "blockquote":
            self._flush_block()
            self._cur_prefix = "> "
        elif t == "pre":
            self._flush_block()
            self._in_pre = True
            self._cur_prefix = "```\n"
        elif t == "code":
            cls = attr_map.get("class", "")
            lm = re.search(r"(?:language|lang)-([a-z0-9_+#-]+)", cls, re.IGNORECASE)
            if lm:
                lang = lm.group(1).lower()
                if lang not in self.code_languages:
                    self.code_languages.append(lang)
            if not self._in_pre:
                self._in_code = True
                self._cur_text.append("`")
        elif t == "a":
            self._in_a = True
            self._a_href = attr_map.get("href", "").strip()
            self._a_text = []
        elif t == "br":
            self._cur_text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()

        if t == "script" and self._in_json_ld:
            self._in_json_ld = False
            self.json_ld_blocks.append("".join(self._json_ld_buf).strip())
            self._json_ld_buf = []
            return

        if t in self.IGNORE_TAGS:
            if self._ignore_depth > 0:
                self._ignore_depth -= 1
            return

        if t == "title":
            self._in_title = False
            return

        if self._ignore_depth > 0:
            return

        if self._noise_stack:
            if t == self._noise_stack[-1]:
                self._noise_stack.pop()
            return

        if t in {"main", "article"} and self._main_depth > 0:
            self._flush_block()
            self._main_depth -= 1
            if self._main_depth == 0:
                self._in_main = False
            return

        if t in self.CHROME_TAGS and self._chrome_depth > 0:
            self._chrome_depth -= 1
            return

        if self._is_suppressed():
            return

        if t in {"h1", "h2", "h3", "h4"}:
            heading_text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if heading_text and self._in_heading_level in {2, 3}:
                self.headings.append(heading_text)
                if "faq" in heading_text.lower() or "frequently asked" in heading_text.lower():
                    self.has_faq_signal = True
            self._in_heading_level = 0
            self._heading_buf = []
            if t == "h1":
                self._in_h1 = False
            self._flush_block()
        elif t in {"p", "li", "blockquote"}:
            self._flush_block()
        elif t == "pre":
            self._cur_text.append("\n```")
            self._flush_block()
            self._in_pre = False
        elif t == "code" and self._in_code:
            self._cur_text.append("`")
            self._in_code = False
        elif t == "a" and self._in_a:
            label = re.sub(r"\s+", " ", "".join(self._a_text)).strip()
            href = self._a_href
            if label and href and not href.startswith(("javascript:", "#")):
                self._cur_text.append(f"[{label}]({href})")
            elif label:
                self._cur_text.append(label)
            self._in_a = False
            self._a_href = ""
            self._a_text = []

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_ld_buf.append(data)
            return
        if self._in_title:
            self.title_parts.append(data)
        if self._is_suppressed():
            return
        if self._in_h1:
            self.h1_parts.append(data)
        if self._in_heading_level > 0:
            self._heading_buf.append(data)
        if self._in_a:
            self._a_text.append(data)
        else:
            self._cur_text.append(data)

    def get_markdown(self) -> str:
        self._flush_block()
        blocks = self._main_blocks if (self._has_main_tag and len(self._main_blocks) >= 2) else self._all_blocks
        return "\n\n".join(blocks).strip()


def normalize_base_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned:
        return ""
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = "https://" + cleaned
    return cleaned.rstrip("/")


def detect_framework(project_root: Path) -> Tuple[str, str]:
    """Return (framework_name, persistence_hint) for the repository."""
    root = project_root.resolve()
    candidates = [root, root.parent]
    for base in candidates:
        if (base / "astro.config.mjs").exists() or (base / "astro.config.ts").exists():
            return ("astro", "Place llms.txt and robots.txt in public/ so Astro copies them into dist/ on every build.")
        if (base / "next.config.js").exists() or (base / "next.config.mjs").exists() or (base / "next.config.ts").exists():
            return ("nextjs", "Place llms.txt and robots.txt in public/ so Next.js exports them to out/ on every build.")
        if (base / "docusaurus.config.js").exists() or (base / "docusaurus.config.ts").exists():
            return ("docusaurus", "Place llms.txt and robots.txt in static/ so Docusaurus copies them to build/ on every build.")
        if (base / "hugo.toml").exists() or (base / "hugo.yaml").exists() or (base / "config.toml").exists():
            return ("hugo", "Place llms.txt and robots.txt in static/ so Hugo copies them to public/ on every build.")
        if (base / "mkdocs.yml").exists():
            return ("mkdocs", "Place llms.txt in docs/ or wire llms_geo.py --fix into CI after mkdocs build.")
        if (base / ".vitepress").exists() or (base / "docs" / ".vitepress").exists():
            return ("vitepress", "Place llms.txt and robots.txt in docs/public/ so VitePress preserves them across builds.")
        if (base / "_config.yml").exists():
            return ("jekyll", "Keep llms.txt in repo root and verify _config.yml does not exclude .txt files.")
        if (base / "eleventy.config.js").exists() or (base / ".eleventy.js").exists():
            return ("eleventy", "Add addPassthroughCopy('llms.txt') in your Eleventy config so builds preserve it.")
        if (base / "vite.config.ts").exists() or (base / "vite.config.js").exists() or (base / "vite.config.mjs").exists():
            return ("vite", "Place llms.txt and robots.txt in public/ or run llms_geo.py --fix in package.json postbuild.")
    return ("static-html", "Files are written directly into the published root directory and persist across pushes.")


def recommend_crawler_policy(pages: List[PageRecord], framework: str) -> Tuple[str, str]:
    """Recommend 'saas-oss' vs 'publisher' based on empirical 2026 site signals."""
    doc_signals = 0
    pub_signals = 0
    if framework in {"docusaurus", "vitepress", "mkdocs"}:
        doc_signals += 3
    for p in pages:
        sec = p.section.lower()
        if sec in {"documentation", "api reference", "reference", "guides", "tools", "products"}:
            doc_signals += 1
        elif sec in {"blog & articles"}:
            pub_signals += 2
        if p.code_languages:
            doc_signals += 1
        for jt in p.json_ld_types:
            if jt in {"SoftwareApplication", "TechArticle", "WebApplication"}:
                doc_signals += 2
            elif jt in {"NewsArticle", "BlogPosting", "Article"}:
                pub_signals += 2
    if pub_signals > doc_signals:
        return (
            "publisher",
            "Content/blog signals dominate -> recommend 'publisher' (allow AI search citations, opt out of model training).",
        )
    return (
        "saas-oss",
        "Docs/software/tool signals dominate -> recommend 'saas-oss' (allow AI search + training for maximum non-search brand recall).",
    )


def auto_detect_site_root(start_dir: Path) -> Path:
    """Auto-detect the published static site directory."""
    start = start_dir.resolve()
    for name in ("dist", "build", "out", "_site", "site", "public", "docs"):
        candidate = start / name
        if candidate.is_dir() and (candidate / "index.html").is_file():
            return candidate
    if (start / "index.html").is_file():
        return start
    for name in ("docs", "content", "src"):
        candidate = start / name
        if candidate.is_dir() and list(candidate.rglob("*.md")):
            return candidate
    return start


def infer_base_url(site_root: Path) -> Tuple[str, str]:
    """Infer canonical HTTPS base URL from CNAME, index.html canonical, or git remote."""
    search_dirs = [site_root.resolve(), site_root.resolve().parent]
    for d in search_dirs:
        cname = d / "CNAME"
        if cname.is_file():
            raw = cname.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
            if raw:
                host = raw[0].strip().lstrip("https://").lstrip("http://").rstrip("/")
                if host:
                    return (f"https://{host}", f"CNAME ({cname})")

    idx = site_root / "index.html"
    if idx.is_file():
        text = idx.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']', text, re.IGNORECASE)
        if m:
            parsed = urlparse(m.group(1).strip())
            if parsed.scheme and parsed.netloc:
                path = parsed.path.rstrip("/")
                if path.endswith("/index.html"):
                    path = path[:-11]
                return (f"{parsed.scheme}://{parsed.netloc}{path}".rstrip("/"), "index.html canonical")

    try:
        proc = subprocess.run(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=str(site_root.resolve()),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        remote = proc.stdout.strip()
        m = re.search(r"github\.com[:/]([^/]+)/([^/.]+?)(?:\.git)?$", remote)
        if m:
            user, repo = m.group(1), m.group(2)
            if repo.lower() == f"{user.lower()}.github.io":
                return (f"https://{user}.github.io", "git remote (user site)")
            return (f"https://{user}.github.io/{repo}", "git remote (project subpath)")
    except Exception:
        pass

    return ("", "not-detected")


def _extract_json_ld_types(blocks: List[str]) -> Tuple[List[str], bool]:
    types: List[str] = []
    has_date = False
    for raw in blocks:
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if "@graph" in item and isinstance(item["@graph"], list):
                items.extend(item["@graph"])
            if item.get("dateModified") or item.get("datePublished"):
                has_date = True
            t = item.get("@type")
            if isinstance(t, str) and t not in types:
                types.append(t)
            elif isinstance(t, list):
                for sub in t:
                    if isinstance(sub, str) and sub not in types:
                        types.append(sub)
    return types, has_date


def _infer_section(rel_path: str) -> str:
    parts = Path(rel_path).parts
    if len(parts) <= 1:
        stem = Path(rel_path).stem.lower()
        if stem in {"index", "readme"}:
            return "Core Pages"
        if any(k in stem for k in ("api", "reference", "cli", "sdk")):
            return "Reference"
        if any(k in stem for k in ("guide", "tutorial", "quickstart", "start", "doc")):
            return "Documentation"
        if any(k in stem for k in ("pricing", "about", "contact", "faq", "privacy", "terms")):
            return "Company & Info"
        return "Core Pages"
    top = parts[0].strip("-_ ").lower()
    mapping = {
        "docs": "Documentation",
        "doc": "Documentation",
        "guides": "Guides",
        "guide": "Guides",
        "tutorials": "Tutorials",
        "api": "API Reference",
        "reference": "Reference",
        "blog": "Blog & Articles",
        "posts": "Blog & Articles",
        "articles": "Blog & Articles",
        "examples": "Examples",
        "tools": "Tools",
        "products": "Products",
    }
    return mapping.get(top, top.replace("-", " ").replace("_", " ").title())


def _first_meaningful_sentence(markdown_text: str, max_len: int = 160) -> str:
    for line in markdown_text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "```", ">", "- ", "* ")):
            continue
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"[`*_]", "", s).strip()
        if len(s) >= 20:
            if len(s) > max_len:
                return s[: max_len - 3].rstrip() + "..."
            return s
    return ""


def parse_html_file(path: Path, site_root: Path) -> PageRecord:
    raw_bytes_data = path.read_bytes()
    raw = raw_bytes_data.decode("utf-8", errors="ignore")
    parser = _CleanHTMLParser()
    parser.feed(raw)
    parser.close()

    rel = path.relative_to(site_root).as_posix()
    if rel == "index.html":
        url_path = ""
    elif rel.endswith("/index.html"):
        url_path = rel[:-10]
    else:
        url_path = rel

    title = re.sub(r"\s+", " ", html.unescape("".join(parser.title_parts))).strip()
    h1 = re.sub(r"\s+", " ", html.unescape("".join(parser.h1_parts))).strip()
    md_body = parser.get_markdown()
    desc = parser.meta_desc or parser.og_desc or _first_meaningful_sentence(md_body)
    words = len(re.findall(r"\b\w+\b", md_body))
    is_noindex = "noindex" in parser.robots_meta
    is_redirect = parser.has_meta_refresh or (
        "location.replace(" in raw and words < 30
    )
    is_spa = parser.has_root_div and words < 25 and not is_redirect
    json_ld_types, ld_has_date = _extract_json_ld_types(parser.json_ld_blocks)

    return PageRecord(
        rel_path=rel,
        url_path=url_path,
        title=title or h1 or Path(rel).stem.replace("-", " ").title(),
        description=desc,
        h1=h1,
        markdown_body=md_body,
        word_count=words,
        section=_infer_section(rel),
        raw_bytes=len(raw_bytes_data),
        raw_tokens=estimate_tokens(raw),
        clean_tokens=estimate_tokens(md_body),
        headings=parser.headings[:12],
        code_languages=parser.code_languages[:6],
        has_table=parser.has_table,
        has_freshness_signal=parser.has_freshness_signal or ld_has_date,
        has_faq_signal=parser.has_faq_signal or ("FAQPage" in json_ld_types),
        is_redirect_stub=is_redirect,
        is_noindex=is_noindex,
        is_spa_shell=is_spa,
        has_describedby=parser.has_describedby,
        describedby_href=parser.describedby_href,
        has_md_alternate=parser.has_md_alternate,
        md_alternate_href=parser.md_alternate_href,
        has_json_ld=bool(json_ld_types),
        json_ld_types=json_ld_types,
        canonical=parser.canonical,
        source_kind="html",
    )


def parse_markdown_file(path: Path, site_root: Path) -> PageRecord:
    raw_bytes_data = path.read_bytes()
    raw = raw_bytes_data.decode("utf-8", errors="ignore")
    body = raw
    fm_title = ""
    fm_desc = ""
    has_freshness = False
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            fm = parts[1]
            body = parts[2].strip()
            mt = re.search(r"^title:\s*['\"]?(.+?)['\"]?\s*$", fm, re.MULTILINE)
            md = re.search(r"^description:\s*['\"]?(.+?)['\"]?\s*$", fm, re.MULTILINE)
            if re.search(r"^(?:date|updated|lastmod):", fm, re.MULTILINE | re.IGNORECASE):
                has_freshness = True
            if mt:
                fm_title = mt.group(1).strip()
            if md:
                fm_desc = md.group(1).strip()

    h1_m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    h1 = h1_m.group(1).strip() if h1_m else ""
    headings = [m.group(1).strip() for m in re.finditer(r"^#{2,3}\s+(.+)$", body, re.MULTILINE)][:12]
    code_langs = sorted({m.group(1).lower() for m in re.finditer(r"^```([a-z0-9_+#-]+)", body, re.MULTILINE | re.IGNORECASE)})
    rel = path.relative_to(site_root).as_posix()
    title = fm_title or h1 or Path(rel).stem.replace("-", " ").title()
    desc = fm_desc or _first_meaningful_sentence(body)
    words = len(re.findall(r"\b\w+\b", body))

    return PageRecord(
        rel_path=rel,
        url_path=rel,
        title=title,
        description=desc,
        h1=h1,
        markdown_body=body.strip(),
        word_count=words,
        section=_infer_section(rel),
        raw_bytes=len(raw_bytes_data),
        raw_tokens=estimate_tokens(raw),
        clean_tokens=estimate_tokens(body),
        headings=headings,
        code_languages=code_langs[:6],
        has_table=("| ---" in body or "|---" in body),
        has_freshness_signal=has_freshness,
        has_faq_signal=any("faq" in h.lower() for h in headings),
        source_kind="markdown",
    )


def scan_site_pages(site_root: Path, include_markdown: bool = False) -> List[PageRecord]:
    """Scan local static site HTML (or Markdown fallback) files deterministically."""
    root = site_root.resolve()
    html_files: List[Path] = []
    md_files: List[Path] = []

    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS or part.startswith(".") for part in p.relative_to(root).parts[:-1]):
            continue
        name_lower = p.name.lower()
        if p.suffix.lower() in {".html", ".htm"}:
            if name_lower in EXCLUDE_HTML_NAMES or GOOGLE_VERIFY_RE.match(name_lower):
                continue
            html_files.append(p)
        elif p.suffix.lower() == ".md":
            if name_lower in {"llms.txt", "llms-full.txt", "license.md", "changelog.md"}:
                continue
            md_files.append(p)

    records: List[PageRecord] = []
    if html_files:
        for f in html_files:
            rec = parse_html_file(f, root)
            if rec.is_redirect_stub:
                continue
            records.append(rec)
    if include_markdown or not records:
        existing_stems = {Path(r.rel_path).with_suffix("").as_posix() for r in records}
        for f in md_files:
            stem = f.relative_to(root).with_suffix("").as_posix()
            if stem in existing_stems:
                continue
            records.append(parse_markdown_file(f, root))

    records.sort(key=lambda r: (0 if r.url_path == "" else 1, r.section, r.url_path))
    return records


def compute_token_efficiency(pages: List[PageRecord]) -> Dict[str, Any]:
    """Compute aggregate raw HTML vs clean Markdown token compression metrics."""
    raw_tokens = sum(p.raw_tokens for p in pages if not p.is_noindex)
    clean_tokens = sum(p.clean_tokens for p in pages if not p.is_noindex)
    saved_tokens = max(0, raw_tokens - clean_tokens)
    compression_pct = round((saved_tokens / raw_tokens) * 100.0, 1) if raw_tokens > 0 else 0.0
    return {
        "raw_html_tokens": raw_tokens,
        "clean_markdown_tokens": clean_tokens,
        "tokens_saved": saved_tokens,
        "compression_pct": compression_pct,
    }
