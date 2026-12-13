#!/usr/bin/env python3
"""Audit engine for vibe-coded web apps (Lovable, Bolt.new, v0, Replit, Cursor, Vite SPAs)."""

import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BOILERPLATE_TITLES = [
    "vite + react",
    "vite + vue",
    "vite app",
    "lovable app",
    "lovable project",
    "react app",
    "create next app",
    "bolt.new",
    "v0 app",
    "document",
    "my app",
    "untitled",
]

BOILERPLATE_OG_URL_MARKERS = [
    "lovable.dev/opengraph-image",
    "lovable.app/opengraph",
    "placeholder",
    "example.com/og",
    "todo",
]

PLATFORM_SUBDOMAINS = (
    ".lovable.app",
    ".lovableproject.com",
    ".bolt.host",
    ".bolt.new",
    ".replit.app",
    ".repl.co",
    ".vercel.app",
    ".netlify.app",
    ".pages.dev",
    "localhost",
    "127.0.0.1",
)

PRIVATE_ROUTE_PREFIXES = (
    "/admin",
    "/login",
    "/signin",
    "/sign-in",
    "/signup",
    "/sign-up",
    "/register",
    "/auth",
    "/dashboard",
    "/account",
    "/settings",
    "/profile",
    "/checkout",
    "/cart",
    "/api",
    "/callback",
    "/reset-password",
    "/404",
)

NON_ROUTE_EXTENSIONS = (
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".scss",
    ".json", ".xml", ".txt", ".md", ".woff", ".woff2", ".ttf", ".map",
)

SOURCE_EXTS = {".tsx", ".ts", ".jsx", ".js", ".vue", ".svelte"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", "out", ".next", ".nuxt", ".output", ".venv", "__pycache__"}

WAF_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "challenges.cloudflare.com",
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "access denied |",
    "bot protection",
    "ddos-guard",
)


class _HeadMetaParser(HTMLParser):
    """Attribute-order-independent parser for <title>, <meta>, <link>, JSON-LD, and visible text."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.title_parts: List[str] = []
        self.metas: List[Dict[str, str]] = []
        self.links: List[Dict[str, str]] = []
        self.has_jsonld = False
        self.has_h1 = False
        self._skip_depth = 0
        self._text_chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg", "template"):
            self._skip_depth += 1
        if t == "title":
            self.in_title = True
        elif t == "h1":
            self.has_h1 = True
        elif t == "meta":
            self.metas.append(attr_map)
        elif t == "link":
            self.links.append(attr_map)
        elif t == "script" and "application/ld+json" in attr_map.get("type", "").lower():
            self.has_jsonld = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template") and self._skip_depth > 0:
            self._skip_depth -= 1
        if t == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            cleaned = data.strip()
            if cleaned:
                self._text_chunks.append(cleaned)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    @property
    def visible_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._text_chunks)).strip()

    @property
    def visible_words(self) -> int:
        txt = self.visible_text
        if not txt:
            return 0
        return len(re.findall(r"\b\w+\b", txt))

    def get_meta(self, key: str) -> str:
        kl = key.lower()
        for m in self.metas:
            if m.get("name", "").lower() == kl or m.get("property", "").lower() == kl:
                return m.get("content", "").strip()
        return ""

    def get_canonical(self) -> str:
        for l in self.links:
            rels = [r.strip().lower() for r in l.get("rel", "").split()]
            if "canonical" in rels:
                return l.get("href", "").strip()
        return ""


def parse_html_head(html: str) -> _HeadMetaParser:
    parser = _HeadMetaParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    return parser


def read_text_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def load_package_json(root: Path) -> Dict[str, Any]:
    pkg_path = root / "package.json"
    if not pkg_path.exists():
        return {}
    try:
        return json.loads(read_text_safe(pkg_path))
    except json.JSONDecodeError:
        return {}


def iter_source_files(root: Path) -> List[Path]:
    files: List[Path] = []
    seen: Set[Path] = set()
    for base in [root / "src", root / "app", root / "pages"]:
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                p = (Path(dirpath) / fn).resolve()
                if p.suffix.lower() in SOURCE_EXTS and p not in seen:
                    seen.add(p)
                    files.append(p)
    return files


def find_ssr_layout_text(root: Path) -> str:
    candidates = [
        root / "app" / "layout.tsx",
        root / "app" / "layout.ts",
        root / "app" / "layout.jsx",
        root / "src" / "app" / "layout.tsx",
        root / "src" / "app" / "layout.ts",
        root / "src" / "app" / "layout.jsx",
        root / "src" / "routes" / "__root.tsx",
        root / "app" / "routes" / "__root.tsx",
    ]
    parts = [read_text_safe(c) for c in candidates if c.exists()]
    return "\n".join(parts)


def detect_platform_and_stack(root: Path, pkg: Dict[str, Any]) -> Dict[str, Any]:
    deps: Dict[str, Any] = {}
    deps.update(pkg.get("dependencies", {}) or {})
    deps.update(pkg.get("devDependencies", {}) or {})
    dep_names = set(deps.keys())

    has_next = "next" in dep_names
    has_astro = "astro" in dep_names
    has_nuxt = "nuxt" in dep_names
    has_remix = "@remix-run/react" in dep_names or "@react-router/node" in dep_names
    has_tanstack_start = "@tanstack/react-start" in dep_names or "@tanstack/start" in dep_names
    has_vite = "vite" in dep_names
    has_lovable_tagger = "lovable-tagger" in dep_names or (root / ".lovable").exists()
    has_bolt_dir = (root / ".bolt").exists()
    has_replit = (root / ".replit").exists() or (root / "replit.nix").exists()

    index_html = read_text_safe(root / "index.html")
    if not has_lovable_tagger and "lovable" in index_html.lower():
        has_lovable_tagger = True

    is_ssr = has_next or has_astro or has_nuxt or has_remix or has_tanstack_start
    has_prerender = any(
        k in dep_names
        for k in (
            "vite-react-ssg",
            "vite-ssg",
            "vite-plugin-prerender",
            "prerender-spa-plugin",
            "react-snap",
            "vike",
        )
    )
    scripts = pkg.get("scripts", {}) or {}
    build_cmd = " ".join(str(v) for v in scripts.values()).lower()
    if "prerender" in build_cmd or (root / "scripts" / "prerender.mjs").exists() or (root / "prerender.mjs").exists():
        has_prerender = True

    if has_lovable_tagger and has_tanstack_start:
        platform = "lovable-tanstack-ssr"
    elif has_lovable_tagger:
        platform = "lovable-vite-spa"
    elif has_bolt_dir:
        platform = "bolt-vite-spa" if not is_ssr else "bolt-ssr"
    elif has_replit:
        platform = "replit-app"
    elif has_next:
        platform = "v0-nextjs"
    elif has_astro:
        platform = "astro"
    elif has_vite:
        platform = "generic-vite-spa"
    else:
        platform = "static-or-unknown"

    build_dir = None
    for candidate in ("dist", "build", "out", ".next"):
        if (root / candidate).exists():
            build_dir = candidate
            break

    return {
        "platform": platform,
        "is_ssr": is_ssr,
        "has_next": has_next,
        "has_prerender": has_prerender,
        "has_vite": has_vite,
        "build_dir": build_dir,
        "dependencies": sorted(dep_names),
    }


def _is_valid_route_path(raw: str) -> bool:
    if not raw or " " in raw or "\t" in raw or "\n" in raw:
        return False
    lower = raw.lower()
    if lower.startswith(("http://", "https://", "mailto:", "tel:", "#")):
        return False
    if any(lower.endswith(ext) for ext in NON_ROUTE_EXTENSIONS):
        return False
    if lower.startswith(("src/", "./", "../", "assets/", "public/")):
        return False
    return True


def discover_routes(root: Path, source_files: List[Path]) -> Dict[str, Any]:
    public_routes: Set[str] = {"/"}
    all_routes: Set[str] = {"/"}
    dynamic_routes: Set[str] = set()
    has_catchall = False

    route_jsx_re = re.compile(r"<Route\b[^>]*\bpath\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
    route_obj_re = re.compile(r"\bpath\s*:\s*[\"'](/[^\"']*)[\"']")
    router_file_marker = re.compile(r"\b(createBrowserRouter|createHashRouter|useRoutes|Routes|RouterProvider|createFileRoute)\b")

    def add_route(raw: str) -> None:
        nonlocal has_catchall
        raw = raw.strip()
        if raw in ("*", "/*"):
            has_catchall = True
            return
        if not _is_valid_route_path(raw):
            return
        if not raw.startswith("/"):
            raw = "/" + raw
        all_routes.add(raw)
        if ":" in raw or "*" in raw or "[" in raw or "$" in raw:
            dynamic_routes.add(raw)
            return
        lower = raw.lower()
        if any(lower == p or lower.startswith(p + "/") for p in PRIVATE_ROUTE_PREFIXES):
            return
        public_routes.add(raw)

    for sf in source_files:
        content = read_text_safe(sf)
        for match in route_jsx_re.findall(content):
            add_route(match)
        if router_file_marker.search(content):
            for match in route_obj_re.findall(content):
                add_route(match)

    for app_dir in (root / "app", root / "src" / "app"):
        if not app_dir.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(app_dir):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            if any(fn in ("page.tsx", "page.ts", "page.jsx", "page.js") for fn in filenames):
                rel = Path(dirpath).relative_to(app_dir)
                parts = [p for p in rel.parts if not (p.startswith("(") and p.endswith(")"))]
                route = "/" + "/".join(parts) if parts else "/"
                add_route(route)

    for routes_dir in (root / "src" / "routes", root / "app" / "routes"):
        if not routes_dir.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(routes_dir):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.suffix.lower() not in {".tsx", ".ts", ".jsx", ".js"}:
                    continue
                stem = p.stem
                if stem.startswith("__") or stem.startswith("_"):
                    continue
                rel = p.relative_to(routes_dir).with_suffix("")
                parts = list(rel.parts)
                if parts and parts[-1] == "index":
                    parts = parts[:-1]
                flat_parts: List[str] = []
                for part in parts:
                    for sub in part.split("."):
                        if sub and sub != "index" and not sub.startswith("_"):
                            flat_parts.append(sub)
                route = "/" + "/".join(flat_parts) if flat_parts else "/"
                add_route(route)

    return {
        "public_routes": sorted(public_routes),
        "all_routes": sorted(all_routes),
        "dynamic_routes": sorted(dynamic_routes),
        "has_catchall": has_catchall,
    }


def detect_base_url(root: Path, pkg: Dict[str, Any], override: Optional[str]) -> Optional[str]:
    if override:
        url = override.strip().rstrip("/")
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url
        return url

    for cname in (root / "CNAME", root / "public" / "CNAME"):
        if cname.exists():
            host = read_text_safe(cname).strip().splitlines()
            if host:
                h = host[0].strip().replace("https://", "").replace("http://", "").rstrip("/")
                if h:
                    return f"https://{h}"

    index_html = read_text_safe(root / "index.html")
    if index_html:
        head = parse_html_head(index_html)
        for candidate in (head.get_canonical(), head.get_meta("og:url")):
            if candidate.startswith("http://") or candidate.startswith("https://"):
                parsed = urlparse(candidate)
                if parsed.scheme and parsed.netloc:
                    return f"{parsed.scheme}://{parsed.netloc}"

    ssr_layout = find_ssr_layout_text(root)
    if ssr_layout:
        m = re.search(r"metadataBase\s*:\s*new\s+URL\(\s*[\"'](https?://[^\"']+)[\"']\s*\)", ssr_layout)
        if m:
            parsed = urlparse(m.group(1))
            if parsed.scheme and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"

    homepage = pkg.get("homepage")
    if isinstance(homepage, str) and homepage.startswith(("http://", "https://")):
        parsed = urlparse(homepage)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"

    robots = read_text_safe(root / "public" / "robots.txt")
    m = re.search(r"^\s*Sitemap:\s*(https?://\S+)", robots, re.IGNORECASE | re.MULTILINE)
    if m:
        parsed = urlparse(m.group(1))
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"

    return None


def is_platform_subdomain(url: Optional[str]) -> bool:
    if not url:
        return False
    host = urlparse(url).netloc.lower().split(":")[0]
    return any(host == d.lstrip(".") or host.endswith(d) for d in PLATFORM_SUBDOMAINS)


def make_check(
    check_id: str,
    status: str,
    severity: str,
    message: str,
    details: Optional[Dict[str, Any]] = None,
    fix_hint: str = "",
) -> Dict[str, Any]:
    return {
        "id": check_id,
        "status": status,
        "tier": "BLOCKER" if severity == "BLOCKER" else "POLISH",
        "message": message,
        "details": details or {},
        "fix_hint": fix_hint,
    }


def _detect_waf_block(status: int, headers: Dict[str, str], body: str) -> bool:
    if status in (403, 429, 503):
        return True
    lower_headers = {k.lower(): v.lower() for k, v in headers.items()}
    if "cf-mitigated" in lower_headers:
        return True
    lower_body = body[:8192].lower()
    return any(marker in lower_body for marker in WAF_CHALLENGE_MARKERS)


def check_live_url(url: str) -> Dict[str, Any]:
    """Fetch live URL with browser and crawler UAs; inspect empty shell, WAF blocks, word count, and Soft 404."""
    agents = {
        "browser": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
        "Googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "GPTBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2; +https://openai.com/gptbot",
        "PerplexityBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; PerplexityBot/1.0",
        "Twitterbot": "Twitterbot/1.0",
    }
    results: Dict[str, Any] = {"url": url, "agents": {}, "endpoints": {}}
    empty_root_re = re.compile(r'<div\s+id=["\'](?:root|app)["\'][^>]*>\s*</div>', re.IGNORECASE)

    for name, ua in agents.items():
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "text/html"})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_bytes = resp.read()
                body = raw_bytes.decode("utf-8", errors="ignore")
                parsed_head = parse_html_head(body)
                resp_headers = dict(resp.headers.items())
                waf_blocked = _detect_waf_block(resp.status, resp_headers, body)
                vis_text = parsed_head.visible_text
                vis_words = parsed_head.visible_words
                byte_len = len(raw_bytes)
                text_ratio = round((len(vis_text.encode("utf-8")) / byte_len), 4) if byte_len else 0.0
                results["agents"][name] = {
                    "status": resp.status,
                    "bytes": byte_len,
                    "empty_root_shell": bool(empty_root_re.search(body)),
                    "waf_blocked": waf_blocked,
                    "visible_words": vis_words,
                    "text_to_html_ratio": text_ratio,
                    "title": parsed_head.title,
                    "description": parsed_head.get_meta("description"),
                    "og_title": parsed_head.get_meta("og:title"),
                    "og_image": parsed_head.get_meta("og:image"),
                    "canonical": parsed_head.get_canonical(),
                    "has_h1": parsed_head.has_h1,
                    "x_robots_tag": resp.headers.get("X-Robots-Tag", ""),
                }
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read(4096).decode("utf-8", errors="ignore")
            except Exception:
                pass
            waf_blocked = _detect_waf_block(e.code, dict(e.headers.items()) if e.headers else {}, err_body)
            results["agents"][name] = {
                "status": e.code,
                "waf_blocked": waf_blocked,
                "error": f"HTTP {e.code}",
            }
        except Exception as exc:
            results["agents"][name] = {"error": str(exc)}

    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    for ep in ("/robots.txt", "/sitemap.xml", "/llms.txt", "/vibe-seo-nonexistent-404-probe"):
        ep_url = origin + ep
        req = urllib.request.Request(ep_url, headers={"User-Agent": agents["Googlebot"]})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                text = resp.read(2048).decode("utf-8", errors="ignore")
                results["endpoints"][ep] = {
                    "status": resp.status,
                    "has_noindex": "noindex" in text.lower(),
                }
        except urllib.error.HTTPError as e:
            results["endpoints"][ep] = {"status": e.code}
        except Exception as exc:
            results["endpoints"][ep] = {"error": str(exc)}

    gbot = results["agents"].get("Googlebot", {})
    gptbot = results["agents"].get("GPTBot", {})
    probe_404 = results["endpoints"].get("/vibe-seo-nonexistent-404-probe", {})
    results["verdict"] = {
        "crawler_gets_rendered_html": bool(
            gbot.get("status") == 200
            and not gbot.get("empty_root_shell")
            and not gbot.get("waf_blocked")
            and gbot.get("visible_words", 0) >= 20
        ),
        "googlebot_visible_words": gbot.get("visible_words", 0),
        "gptbot_visible_words": gptbot.get("visible_words", 0),
        "waf_blocking_ai_bots": bool(
            gptbot.get("waf_blocked") or results["agents"].get("PerplexityBot", {}).get("waf_blocked")
        ),
        "soft_404_detected": bool(probe_404.get("status") == 200 and not probe_404.get("has_noindex")),
        "robots_ok": results["endpoints"].get("/robots.txt", {}).get("status") == 200,
        "sitemap_ok": results["endpoints"].get("/sitemap.xml", {}).get("status") == 200,
    }
    return results


def _has_next_metadata_file(root: Path, stem: str) -> bool:
    for base in (root / "app", root / "src" / "app"):
        for ext in (".ts", ".js", ".tsx", ".jsx", ".txt", ".xml"):
            if (base / f"{stem}{ext}").exists():
                return True
    return False


def blocks_all_agents(text: str) -> bool:
    """Detect a blanket wildcard policy, respecting grouped agents and exceptions."""
    wildcard = has_rules = blocked = allowed = False
    for line in text.lstrip("\ufeff").splitlines():
        name, sep, value = line.partition("#")[0].partition(":")
        if not sep:
            continue
        name, value = name.strip().lower(), value.strip()
        if name == "user-agent":
            if has_rules:
                wildcard = has_rules = False
            wildcard = wildcard or value == "*"
        elif name in ("allow", "disallow"):
            has_rules = True
            if wildcard:
                if name == "disallow" and value in ("/", "/*"):
                    blocked = True
                elif name == "allow" and value.startswith("/"):
                    allowed = True
    return blocked and not allowed


def audit_project(
    root: Path,
    base_url_override: Optional[str] = None,
    live_url: Optional[str] = None,
) -> Dict[str, Any]:
    pkg = load_package_json(root)
    stack = detect_platform_and_stack(root, pkg)
    source_files = iter_source_files(root)
    routes = discover_routes(root, source_files)
    base_url = detect_base_url(root, pkg, base_url_override)

    index_path = root / "index.html"
    index_html = read_text_safe(index_path) if index_path.exists() else ""
    head = parse_html_head(index_html) if index_html else _HeadMetaParser()
    ssr_layout = find_ssr_layout_text(root)
    use_ssr_meta = stack["is_ssr"] and not index_html and bool(ssr_layout)

    dist_index_path = (root / stack["build_dir"] / "index.html") if stack["build_dir"] else None
    dist_index_html = read_text_safe(dist_index_path) if (dist_index_path and dist_index_path.exists()) else ""

    checks: List[Dict[str, Any]] = []

    # 1. EMPTY_SPA_SHELL
    empty_root_re = re.compile(r'<div\s+id=["\'](?:root|app)["\'][^>]*>\s*</div>', re.IGNORECASE)
    if stack["is_ssr"]:
        checks.append(make_check("EMPTY_SPA_SHELL", "PASS", "BLOCKER", f"SSR framework detected ({stack['platform']})."))
    elif stack["has_prerender"] and (not dist_index_html or not empty_root_re.search(dist_index_html)):
        checks.append(make_check("EMPTY_SPA_SHELL", "PASS", "BLOCKER", "Build-time prerendering detected."))
    else:
        shell_in_dist = bool(dist_index_html and empty_root_re.search(dist_index_html))
        shell_in_src = bool(index_html and empty_root_re.search(index_html))
        if shell_in_dist or shell_in_src:
            checks.append(
                make_check(
                    "EMPTY_SPA_SHELL",
                    "FAIL",
                    "BLOCKER",
                    "Client-only SPA returns an empty root shell (<div id=\"root\"></div>) with no SSR or build-time prerendering.",
                    {"platform": stack["platform"], "dist_checked": bool(dist_index_html)},
                    "Enable platform prerendering, migrate to SSR, or wire assets/prerender-vite.mjs into postbuild.",
                )
            )
        else:
            checks.append(make_check("EMPTY_SPA_SHELL", "PASS", "BLOCKER", "No empty SPA root shell detected."))

    # 2. DEFAULT_BOILERPLATE_META
    has_boilerplate_og = False
    if use_ssr_meta:
        title_m = re.search(r"\btitle\s*:\s*[\"']([^\"']+)[\"']", ssr_layout)
        desc_m = re.search(r"\bdescription\s*:\s*[\"']([^\"']+)[\"']", ssr_layout)
        title_val = title_m.group(1).strip() if title_m else ""
        desc_val = desc_m.group(1).strip() if desc_m else ""
    else:
        title_val = head.title
        desc_val = head.get_meta("description")
        og_img = head.get_meta("og:image").lower()
        tw_img = head.get_meta("twitter:image").lower()
        has_boilerplate_og = any(m in og_img or m in tw_img for m in BOILERPLATE_OG_URL_MARKERS)

    lower_title = title_val.lower()
    is_boilerplate_title = (not title_val) or any(bp == lower_title or bp in lower_title for bp in BOILERPLATE_TITLES)

    if is_boilerplate_title or not desc_val or has_boilerplate_og:
        checks.append(
            make_check(
                "DEFAULT_BOILERPLATE_META",
                "FAIL",
                "BLOCKER",
                f"Default boilerplate or missing metadata (title='{title_val}', description_len={len(desc_val)}).",
                {"title": title_val, "description": desc_val, "boilerplate_og": has_boilerplate_og},
                "Replace placeholder title, meta description, and OG image URLs.",
            )
        )
    else:
        checks.append(make_check("DEFAULT_BOILERPLATE_META", "PASS", "BLOCKER", f"Custom title and meta description found ('{title_val[:60]}')."))

    # 3. HASH_ROUTER_TRAP
    hash_hits: List[str] = []
    for sf in source_files:
        txt = read_text_safe(sf)
        if re.search(r"\b(HashRouter|createHashRouter|createWebHashHistory)\b", txt) or re.search(r'href\s*=\s*["\']/#/', txt):
            hash_hits.append(str(sf.relative_to(root)))
    if hash_hits:
        checks.append(
            make_check(
                "HASH_ROUTER_TRAP",
                "FAIL",
                "BLOCKER",
                f"Hash-based routing detected in {len(hash_hits)} file(s); Google ignores URL fragments after '#'.",
                {"files": hash_hits[:10]},
                "Switch from HashRouter to BrowserRouter and add SPA host fallback rules.",
            )
        )
    else:
        checks.append(make_check("HASH_ROUTER_TRAP", "PASS", "BLOCKER", "No HashRouter or /#/ link traps found."))

    # 4. NON_CRAWLABLE_NAV
    onclick_nav_hits: List[str] = []
    onclick_re = re.compile(
        r"<(?:div|span|button|li)\b[^>]*onClick\s*=\s*\{[^}]*\b(?:navigate|router\.push)\s*\(\s*[\"'](/[^\"']*)[\"']",
        re.IGNORECASE,
    )
    for sf in source_files:
        txt = read_text_safe(sf)
        for target_path in onclick_re.findall(txt):
            tl = target_path.lower()
            if not any(tl == p or tl.startswith(p + "/") for p in PRIVATE_ROUTE_PREFIXES):
                onclick_nav_hits.append(str(sf.relative_to(root)))
                break
    if onclick_nav_hits:
        checks.append(
            make_check(
                "NON_CRAWLABLE_NAV",
                "FAIL",
                "BLOCKER",
                f"Non-crawlable onClick navigate()/router.push() to public routes found in {len(onclick_nav_hits)} file(s).",
                {"files": onclick_nav_hits[:10]},
                "Replace clickable <div>/<button> navigation with <Link to=\"...\"> or <a href=\"...\">.",
            )
        )
    else:
        checks.append(make_check("NON_CRAWLABLE_NAV", "PASS", "BLOCKER", "No non-crawlable public-route onClick navigation traps detected."))

    # 5. PLATFORM_SUBDOMAIN_LOCK
    if not base_url:
        checks.append(
            make_check(
                "PLATFORM_SUBDOMAIN_LOCK",
                "FAIL",
                "BLOCKER",
                "No production custom domain detected in CNAME, canonical tag, metadataBase, package.json homepage, or robots.txt.",
                {},
                "Pass --base-url https://yourdomain.com and bind a custom domain before submitting to GSC.",
            )
        )
    elif is_platform_subdomain(base_url):
        checks.append(
            make_check(
                "PLATFORM_SUBDOMAIN_LOCK",
                "FAIL",
                "BLOCKER",
                f"Base URL points to a temporary platform subdomain ({base_url}).",
                {"base_url": base_url},
                "Connect a custom domain and re-run with --base-url https://yourdomain.com --fix.",
            )
        )
    else:
        checks.append(make_check("PLATFORM_SUBDOMAIN_LOCK", "PASS", "BLOCKER", f"Custom production domain detected ({base_url})."))

    # 6. NOINDEX_TRAP
    noindex_in_index = "noindex" in head.get_meta("robots").lower()
    headers_text = read_text_safe(root / "public" / "_headers") + read_text_safe(root / "vercel.json") + read_text_safe(root / "netlify.toml")
    noindex_in_headers = bool(re.search(r"X-Robots-Tag[\"']?\s*[:=]\s*[\"']?[^\"'\n]*noindex", headers_text, re.IGNORECASE))
    if noindex_in_index or noindex_in_headers:
        checks.append(
            make_check(
                "NOINDEX_TRAP",
                "FAIL",
                "BLOCKER",
                "Global noindex directive found in index.html or hosting header config.",
                {"index_html": noindex_in_index, "headers_config": noindex_in_headers},
                "Remove global noindex from index.html and hosting headers; apply noindex only on 404/private routes.",
            )
        )
    else:
        checks.append(make_check("NOINDEX_TRAP", "PASS", "BLOCKER", "No global noindex blockers found."))

    # 7. ROBOTS_TXT
    has_next_robots = stack["has_next"] and _has_next_metadata_file(root, "robots")
    robots_path = root / "public" / "robots.txt"
    if not robots_path.exists():
        robots_path = root / "robots.txt"
    robots_txt = read_text_safe(robots_path) if robots_path.exists() else ""
    blocks_all = blocks_all_agents(robots_txt)
    has_sitemap_line = bool(re.search(r"^\s*Sitemap:\s*https?://", robots_txt, re.IGNORECASE | re.MULTILINE))
    if has_next_robots and not blocks_all:
        checks.append(make_check("ROBOTS_TXT", "PASS", "BLOCKER", "Next.js App Router robots route detected."))
    elif not robots_txt or blocks_all or not has_sitemap_line:
        checks.append(
            make_check(
                "ROBOTS_TXT",
                "FAIL",
                "BLOCKER",
                "Missing public/robots.txt, blocking Disallow: /, or missing Sitemap directive.",
                {"exists": robots_path.exists(), "blocks_all": blocks_all, "has_sitemap_line": has_sitemap_line},
                "Review the wildcard crawl restriction manually before permitting access."
                if blocks_all else "Run --fix to add the sitemap directive to robots.txt.",
            )
        )
    else:
        checks.append(make_check("ROBOTS_TXT", "PASS", "BLOCKER", "Valid robots.txt with Sitemap directive found."))

    # 8. SITEMAP_XML
    has_next_sitemap = stack["has_next"] and _has_next_metadata_file(root, "sitemap")
    sitemap_path = root / "public" / "sitemap.xml"
    if not sitemap_path.exists():
        sitemap_path = root / "sitemap.xml"
    sitemap_issue = None
    sitemap_urls: List[str] = []
    if has_next_sitemap:
        checks.append(make_check("SITEMAP_XML", "PASS", "BLOCKER", "Next.js App Router sitemap route detected."))
    else:
        if not sitemap_path.exists():
            sitemap_issue = "public/sitemap.xml is missing."
        else:
            try:
                tree = ET.fromstring(read_text_safe(sitemap_path))
                for elem in tree.iter():
                    if elem.tag.endswith("loc") and elem.text:
                        sitemap_urls.append(elem.text.strip())
                if not sitemap_urls:
                    sitemap_issue = "sitemap.xml contains zero <loc> entries."
                elif any(is_platform_subdomain(u) for u in sitemap_urls):
                    sitemap_issue = "sitemap.xml contains temporary platform subdomain URLs."
                elif base_url:
                    sitemap_paths = {urlparse(u).path.rstrip("/") or "/" for u in sitemap_urls}
                    missing = [r for r in routes["public_routes"] if (r.rstrip("/") or "/") not in sitemap_paths]
                    if missing:
                        sitemap_issue = f"sitemap.xml is missing {len(missing)} discovered route(s): {', '.join(missing[:5])}."
            except ET.ParseError as exc:
                sitemap_issue = f"sitemap.xml is invalid XML: {exc}"

        if sitemap_issue:
            checks.append(
                make_check(
                    "SITEMAP_XML",
                    "FAIL",
                    "BLOCKER",
                    sitemap_issue,
                    {"sitemap_url_count": len(sitemap_urls), "discovered_public_routes": routes["public_routes"]},
                    "Run --fix with --base-url to regenerate public/sitemap.xml from discovered routes.",
                )
            )
        else:
            checks.append(make_check("SITEMAP_XML", "PASS", "BLOCKER", f"Valid sitemap.xml covering {len(sitemap_urls)} URL(s)."))

    # 9. SPA_FALLBACK_CONFIG
    if stack["is_ssr"] or len(routes["public_routes"]) <= 1:
        checks.append(make_check("SPA_FALLBACK_CONFIG", "PASS", "BLOCKER", "SPA fallback rule not required for SSR or single-route site."))
    else:
        has_redirects = (root / "public" / "_redirects").exists() or (root / "_redirects").exists()
        has_vercel = (root / "vercel.json").exists() and "rewrites" in read_text_safe(root / "vercel.json")
        has_netlify = (root / "netlify.toml").exists() and "redirects" in read_text_safe(root / "netlify.toml")
        if has_redirects or has_vercel or has_netlify:
            checks.append(make_check("SPA_FALLBACK_CONFIG", "PASS", "BLOCKER", "SPA host rewrite fallback config found."))
        else:
            checks.append(
                make_check(
                    "SPA_FALLBACK_CONFIG",
                    "FAIL",
                    "BLOCKER",
                    "Multi-route SPA has no host rewrite fallback (public/_redirects, vercel.json, or netlify.toml); direct URL hits will 404.",
                    {"routes": routes["public_routes"]},
                    "Run --fix to create strict route manifest public/_redirects + noindex 404.html.",
                )
            )

    # 10. SOFT_404_TRAP
    notfound_files = [sf for sf in source_files if re.search(r"notfound|404", sf.name, re.IGNORECASE)]
    notfound_has_noindex = any("noindex" in read_text_safe(sf).lower() for sf in notfound_files)
    static_404_html = root / "public" / "404.html"
    static_404_ok = static_404_html.exists() and "noindex" in read_text_safe(static_404_html).lower()
    redirects_txt = read_text_safe(root / "public" / "_redirects")
    strict_404_rule = "/404.html 404" in redirects_txt or static_404_ok
    if not stack["is_ssr"] and (routes["has_catchall"] or notfound_files) and not (notfound_has_noindex or strict_404_rule):
        checks.append(
            make_check(
                "SOFT_404_TRAP",
                "FAIL",
                "BLOCKER",
                "SPA NotFound / catch-all route returns HTTP 200 without noindex or strict 404.html fallback (causes Google Soft 404 errors).",
                {"notfound_files": [str(f.relative_to(root)) for f in notfound_files]},
                "Run --fix to generate public/404.html (HTTP 404 + noindex) and add <SeoHead noindex={true} /> to NotFound.",
            )
        )
    else:
        checks.append(make_check("SOFT_404_TRAP", "PASS", "BLOCKER", "No SPA Soft 404 trap detected."))

    # 11. PER_ROUTE_METADATA
    deps = set(stack["dependencies"])
    has_head_lib = bool(
        deps.intersection({"react-helmet-async", "react-helmet", "@unhead/react", "react-head"})
        or stack["is_ssr"]
    )
    all_src_text = "\n".join(read_text_safe(sf) for sf in source_files)
    uses_doc_title_or_helmet = bool(
        re.search(r"(<Helmet\b|<SeoHead\b|document\.title\s*=|export\s+const\s+metadata\b|generateMetadata)", all_src_text)
    )
    if len(routes["public_routes"]) > 1 and not (has_head_lib or uses_doc_title_or_helmet):
        checks.append(
            make_check(
                "PER_ROUTE_METADATA",
                "FAIL",
                "BLOCKER",
                f"App has {len(routes['public_routes'])} routes but no per-route title/meta manager; every URL shares the same title.",
                {"routes": routes["public_routes"]},
                "Add assets/SeoHead.tsx and render unique title, description, and canonical on every page (paired with prerender/SSR).",
            )
        )
    else:
        checks.append(make_check("PER_ROUTE_METADATA", "PASS", "BLOCKER", "Per-route metadata mechanism detected (or single-route app)."))

    # 12. CANONICAL_TAG (P0 Fix: do not force a global homepage canonical into multi-route un-prerendered SPA index.html)
    is_multi_route_unprerendered_spa = (not stack["is_ssr"]) and (not stack["has_prerender"]) and len(routes["public_routes"]) > 1
    if use_ssr_meta:
        has_ssr_canon = bool(re.search(r"\bcanonical\b", ssr_layout)) and bool(base_url and not is_platform_subdomain(base_url))
        if has_ssr_canon:
            checks.append(make_check("CANONICAL_TAG", "PASS", "BLOCKER", f"SSR canonical configuration detected ({base_url})."))
        else:
            checks.append(
                make_check(
                    "CANONICAL_TAG",
                    "FAIL",
                    "BLOCKER",
                    "SSR layout is missing metadataBase or alternates.canonical configuration.",
                    {},
                    "Set metadataBase and alternates.canonical in app/layout.tsx or __root.tsx.",
                )
            )
    else:
        canon_href = head.get_canonical()
        if canon_href and is_platform_subdomain(canon_href):
            checks.append(
                make_check(
                    "CANONICAL_TAG",
                    "FAIL",
                    "BLOCKER",
                    f"Canonical tag in index.html points to a temporary platform subdomain ('{canon_href}').",
                    {"canonical": canon_href},
                    "Remove the platform subdomain canonical or update it to your custom domain.",
                )
            )
        elif is_multi_route_unprerendered_spa:
            if canon_href:
                checks.append(
                    make_check(
                        "CANONICAL_TAG",
                        "FAIL",
                        "BLOCKER",
                        f"Shared SPA index.html hardcodes canonical '{canon_href}' across {len(routes['public_routes'])} routes without prerendering; subpages will be de-indexed.",
                        {"canonical": canon_href, "routes": routes["public_routes"]},
                        "Remove the static canonical from shared index.html and inject per-route canonicals via SeoHead + prerender-vite.mjs.",
                    )
                )
            else:
                checks.append(
                    make_check(
                        "CANONICAL_TAG",
                        "PASS",
                        "BLOCKER",
                        "Shared SPA index.html avoids hardcoding a homepage canonical across un-prerendered subpages.",
                    )
                )
        else:
            if not canon_href or not canon_href.startswith("http"):
                checks.append(
                    make_check(
                        "CANONICAL_TAG",
                        "FAIL",
                        "BLOCKER",
                        f"Missing or relative canonical tag in index.html ('{canon_href}').",
                        {"canonical": canon_href},
                        "Run --fix with --base-url https://yourdomain.com to set an absolute canonical tag.",
                    )
                )
            else:
                checks.append(make_check("CANONICAL_TAG", "PASS", "BLOCKER", f"Absolute canonical tag present ({canon_href})."))

    # 13. SOCIAL_OG_META (POLISH)
    if use_ssr_meta:
        has_og = "opengraph" in ssr_layout.lower() and "twitter" in ssr_layout.lower()
        if has_og:
            checks.append(make_check("SOCIAL_OG_META", "PASS", "POLISH", "SSR Open Graph and Twitter metadata detected."))
        else:
            checks.append(make_check("SOCIAL_OG_META", "WARN", "POLISH", "Missing openGraph or twitter metadata in SSR layout.", {}, "Add openGraph and twitter fields to layout metadata."))
    else:
        required_og = ["og:title", "og:description", "og:image", "twitter:card"]
        missing_og = [tag for tag in required_og if not head.get_meta(tag)]
        if missing_og or has_boilerplate_og:
            checks.append(
                make_check(
                    "SOCIAL_OG_META",
                    "WARN",
                    "POLISH",
                    f"Missing or placeholder social preview tags: {', '.join(missing_og) if missing_og else 'placeholder og:image'}.",
                    {"missing": missing_og},
                    "Add og:title, og:description, 1200x630 og:image, and twitter:card in index.html.",
                )
            )
        else:
            checks.append(make_check("SOCIAL_OG_META", "PASS", "POLISH", "Open Graph and Twitter Card tags present."))

    # 14. STRUCTURED_DATA (POLISH)
    if not head.has_jsonld and "application/ld+json" not in all_src_text.lower():
        checks.append(
            make_check(
                "STRUCTURED_DATA",
                "WARN",
                "POLISH",
                "No JSON-LD structured data found.",
                {},
                "Add page-specific SoftwareApplication, FAQPage, or Article JSON-LD.",
            )
        )
    else:
        checks.append(make_check("STRUCTURED_DATA", "PASS", "POLISH", "JSON-LD structured data detected."))

    # 15. LLMS_TXT_AI_READINESS (POLISH)
    if (root / "public" / "llms.txt").exists() or (root / "llms.txt").exists():
        checks.append(make_check("LLMS_TXT_AI_READINESS", "PASS", "POLISH", "llms.txt present for AI crawler discovery."))
    else:
        checks.append(
            make_check(
                "LLMS_TXT_AI_READINESS",
                "WARN",
                "POLISH",
                "No public/llms.txt file found (optional; prioritize Bing/IndexNow & prerendered HTML first).",
                {},
                "Run --fix to generate public/llms.txt if desired.",
            )
        )

    # 16. ASYNC_USEEFFECT_CONTENT (POLISH)
    useeffect_fetch_files = []
    for sf in source_files:
        txt = read_text_safe(sf)
        if "useEffect" in txt and re.search(r"\b(fetch\s*\(|supabase\.from|axios\.)", txt):
            if re.search(r"(page|index|home|blog|landing)", sf.name, re.IGNORECASE):
                useeffect_fetch_files.append(str(sf.relative_to(root)))
    if useeffect_fetch_files and not stack["is_ssr"]:
        checks.append(
            make_check(
                "ASYNC_USEEFFECT_CONTENT",
                "WARN",
                "POLISH",
                f"Page component(s) fetch data inside useEffect ({len(useeffect_fetch_files)} file(s)); late async calls can miss crawler prerender snapshots.",
                {"files": useeffect_fetch_files[:8]},
                "Keep primary headlines/copy static in JSX or move data fetching to server loaders.",
            )
        )
    else:
        checks.append(make_check("ASYNC_USEEFFECT_CONTENT", "PASS", "POLISH", "No high-risk useEffect primary-content fetch detected."))

    # 17. IMAGE_ALT_TAGS (POLISH)
    img_missing_alt = 0
    for sf in source_files:
        for m in re.findall(r"<img\b[^>]*>", read_text_safe(sf), re.IGNORECASE):
            if not re.search(r"\balt\s*=", m, re.IGNORECASE):
                img_missing_alt += 1
    if img_missing_alt > 0:
        checks.append(
            make_check(
                "IMAGE_ALT_TAGS",
                "WARN",
                "POLISH",
                f"{img_missing_alt} <img> tag(s) in source files are missing alt attributes.",
                {"count": img_missing_alt},
                "Add descriptive alt text to all content images (use alt=\"\" only for decorative icons).",
            )
        )
    else:
        checks.append(make_check("IMAGE_ALT_TAGS", "PASS", "POLISH", "All scanned <img> tags include alt attributes."))

    # 18. H1_HIERARCHY (POLISH)
    h1_count = len(re.findall(r"<h1\b", all_src_text + index_html, re.IGNORECASE))
    if h1_count == 0:
        checks.append(
            make_check(
                "H1_HIERARCHY",
                "WARN",
                "POLISH",
                "No <h1> heading detected in scanned source files or index.html.",
                {},
                "Add one semantic <h1> per public page matching the page's primary search intent.",
            )
        )
    else:
        checks.append(make_check("H1_HIERARCHY", "PASS", "POLISH", f"Found {h1_count} <h1> element(s) across project components."))

    blockers = [c for c in checks if c["tier"] == "BLOCKER" and c["status"] == "FAIL"]
    polish = [c for c in checks if c["tier"] == "POLISH" and c["status"] == "WARN"]
    passed = [c for c in checks if c["status"] == "PASS"]

    report: Dict[str, Any] = {
        "root": str(root.resolve()),
        "platform": stack["platform"],
        "is_ssr": stack["is_ssr"],
        "has_prerender": stack["has_prerender"],
        "base_url": base_url,
        "routes": routes,
        "summary": {
            "total_checks": len(checks),
            "passed": len(passed),
            "blockers": len(blockers),
            "polish_warnings": len(polish),
            "score": max(0, 100 - len(blockers) * 10 - len(polish) * 3),
        },
        "checks": checks,
    }

    if live_url:
        report["live_probe"] = check_live_url(live_url)

    return report


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    print(json.dumps(audit_project(target), indent=2, ensure_ascii=False))
