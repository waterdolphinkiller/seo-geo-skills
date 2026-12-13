#!/usr/bin/env python3
"""Multi-Signal Canonical Cluster Checker (v2.0) for static sites.

Zero external dependencies (Python 3.8+ stdlib only).
Checks:
- Missing, duplicate, relative, non-HTTPS, /index.html, host/subpath drift
- og:url parity and noindex + non-self canonical conflicts
- Pagination canonical traps (/page/2/ canonicalizing back to /page/1/ or root)
- hreflang bidirectional & absolute HTTPS validation
- sitemap.xml <loc> cross-validation against HTML canonicals
- Live HTTP Link: rel="canonical" header + full 3xx redirect chain & loop probe
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urljoin, urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

LINK_CANONICAL_HEADER_RE = re.compile(
    r'<([^>]+)>\s*;\s*[^,]*rel\s*=\s*"?canonical"?', re.IGNORECASE
)
PAGINATION_PATH_RE = re.compile(r"/page/([2-9]\d*)/?(?:index\.html)?$", re.IGNORECASE)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop automatic redirects so we can inspect every hop of a 3xx chain."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _CanonicalHtmlParser(HTMLParser):
    """Extract rel=canonical, rel=alternate hreflang, og:url, and robots meta (ignoring textarea/template/code)."""

    HEAD_TAGS = {"html", "head", "base", "link", "meta", "title", "style", "noscript", "script", "template"}
    RAW_CONTAINERS = {"title", "textarea", "script", "style", "template", "noscript", "code", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.canonicals: List[str] = []
        self.og_urls: List[str] = []
        self.robots_directives: List[str] = []
        self.hreflangs: List[Tuple[str, str]] = []
        self._skip_depth = 0
        self._in_head = False
        self._in_body = False
        self.head_end: Optional[Tuple[int, int]] = None
        self.canonical_spans: List[Tuple[int, int, int]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if not self._skip_depth:
            # An HTML document can omit <head> before its metadata.
            if t in ("html", "head") and not self._in_body and self.head_end is None:
                self._in_head = True
            elif t not in self.HEAD_TAGS:
                self._in_body = True
                self._in_head = False
        if t in self.RAW_CONTAINERS:
            self._skip_depth += 1
        if self._skip_depth:
            return
        amap = {k.lower(): (v or "").strip() for k, v in attrs}
        if t == "link":
            rels = [r.strip().lower() for r in amap.get("rel", "").split()]
            href = amap.get("href", "")
            if self._in_head and "canonical" in rels:
                self.canonical_spans.append((*self.getpos(), len(self.get_starttag_text())))
                self.canonicals.append(href)
            if "alternate" in rels and amap.get("hreflang"):
                self.hreflangs.append((amap["hreflang"].lower(), href))
        elif t == "meta":
            prop = amap.get("property", "").lower()
            name = amap.get("name", "").lower()
            content = amap.get("content", "")
            if prop == "og:url" and content:
                self.og_urls.append(content)
            elif name in ("robots", "googlebot") and content:
                for token in content.lower().split(","):
                    tok = token.strip()
                    if tok:
                        self.robots_directives.append(tok)

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and data.strip():
            self._in_body = True
            self._in_head = False

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self.RAW_CONTAINERS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif not self._skip_depth and tag == "head" and self._in_head:
            self.head_end = self.getpos()
            self._in_head = False


def expected_canonical_for_file(
    rel_posix_path: str,
    base_url: str,
    trailing_slash: str = "directory",
) -> str:
    base = base_url.rstrip("/")
    rel = quote(rel_posix_path.lstrip("/"), safe="/")
    if rel in ("", "index.html", "index.htm"):
        return base + "/"
    if rel.endswith("/index.html"):
        folder = rel[: -len("/index.html")]
        return f"{base}/{folder}" if trailing_slash == "never" else f"{base}/{folder}/"
    if trailing_slash == "always" and rel.endswith(".html"):
        return f"{base}/{rel[:-len('.html')]}/"
    if trailing_slash == "never" and rel.endswith(".html"):
        return f"{base}/{rel[:-len('.html')]}"
    return f"{base}/{rel}"


def parse_local_sitemap(sitemap_path: Path) -> Tuple[Set[str], List[str]]:
    """Parse local sitemap.xml (or sitemapindex) and return (set of <loc> URLs, warnings)."""
    locs: Set[str] = set()
    warnings: List[str] = []
    if not sitemap_path.is_file():
        return locs, warnings
    try:
        tree = ET.parse(sitemap_path)
        root = tree.getroot()
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag == "loc" and elem.text and elem.text.strip():
                locs.add(elem.text.strip())
    except ET.ParseError as exc:
        warnings.append(f"Invalid XML in {sitemap_path.name}: {exc}")
    return locs, warnings


def cross_check_sitemap_vs_canonicals(
    sitemap_locs: Set[str],
    page_canonicals: Dict[str, str],
    base_url: str = "",
) -> List[Dict[str, str]]:
    """Compare sitemap.xml <loc> entries against page canonicals for cluster drift."""
    issues: List[Dict[str, str]] = []
    if not sitemap_locs:
        return issues

    base_host = urlparse(base_url).netloc if base_url else ""
    for loc in sorted(sitemap_locs):
        p = urlparse(loc)
        if base_host and p.netloc and p.netloc != base_host:
            issues.append(
                {
                    "code": "SITEMAP_CANONICAL_HOST_SPLIT",
                    "severity": "BLOCKER",
                    "message": f"sitemap.xml <loc> '{loc}' uses host '{p.netloc}', conflicting with canonical host '{base_host}'.",
                }
            )
            break

    canon_set = {c for c in page_canonicals.values() if c}
    # Check trailing slash or .html drift between sitemap and canonicals
    mismatched = []
    for page, canon in page_canonicals.items():
        if not canon or canon in sitemap_locs:
            continue
        alt_slash = canon[:-1] if canon.endswith("/") else canon + "/"
        if alt_slash in sitemap_locs:
            mismatched.append(f"{page}: canonical='{canon}' vs sitemap='{alt_slash}'")
    if mismatched:
        issues.append(
            {
                "code": "SITEMAP_CANONICAL_SLASH_DRIFT",
                "severity": "WARNING",
                "message": f"Trailing-slash mismatch between sitemap.xml and HTML canonicals ({'; '.join(mismatched[:3])}).",
            }
        )
    return issues


def check_html_canonical(
    html: str,
    expected_url: Optional[str] = None,
    page_label: str = "",
) -> Dict[str, Any]:
    """Audit canonical tag, hreflang, og:url, and pagination traps for a single HTML document."""
    p = _CanonicalHtmlParser()
    p.feed(html)
    p.close()

    issues: List[Dict[str, str]] = []
    canonicals = p.canonicals
    primary = canonicals[0] if canonicals else ""
    is_noindex = "noindex" in p.robots_directives

    if not canonicals:
        issues.append(
            {
                "code": "CANONICAL_MISSING",
                "severity": "BLOCKER",
                "message": "Missing <link rel='canonical'> tag in <head>.",
            }
        )
    else:
        if len(canonicals) > 1:
            issues.append(
                {
                    "code": "CANONICAL_DUPLICATE",
                    "severity": "BLOCKER",
                    "message": f"Found {len(canonicals)} canonical tags ({canonicals}); Google may ignore all of them.",
                }
            )
        if not primary:
            issues.append(
                {
                    "code": "CANONICAL_EMPTY",
                    "severity": "BLOCKER",
                    "message": "Canonical tag has an empty href attribute.",
                }
            )
        else:
            parsed = urlparse(primary)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                issues.append(
                    {
                        "code": "CANONICAL_RELATIVE",
                        "severity": "BLOCKER",
                        "message": f"Canonical href must be an absolute URL (got '{primary}').",
                    }
                )
            elif parsed.scheme != "https":
                issues.append(
                    {
                        "code": "CANONICAL_NOT_HTTPS",
                        "severity": "WARNING",
                        "message": f"Canonical uses http:// instead of https:// ('{primary}').",
                    }
                )

            if primary.endswith("/index.html") or primary.endswith("/index.htm"):
                issues.append(
                    {
                        "code": "CANONICAL_INDEX_HTML_SUFFIX",
                        "severity": "WARNING",
                        "message": f"Canonical includes '/index.html' suffix ('{primary}'); normalize to trailing slash.",
                    }
                )

            # Pagination canonical trap: /page/2/ pointing back to /page/1/ or root
            if expected_url and PAGINATION_PATH_RE.search(urlparse(expected_url).path):
                if not PAGINATION_PATH_RE.search(parsed.path):
                    issues.append(
                        {
                            "code": "CANONICAL_PAGINATION_COLLAPSE",
                            "severity": "BLOCKER",
                            "message": f"Paginated page '{expected_url}' canonicalizes to '{primary}'; each paginated page must self-canonicalize.",
                        }
                    )

            if expected_url and primary != expected_url:
                exp_p = urlparse(expected_url)
                sev = "BLOCKER" if (parsed.netloc != exp_p.netloc) else "WARNING"
                issues.append(
                    {
                        "code": "CANONICAL_MISMATCH",
                        "severity": sev,
                        "message": f"Canonical '{primary}' does not match expected '{expected_url}'.",
                    }
                )

            if p.og_urls and p.og_urls[0] != primary:
                issues.append(
                    {
                        "code": "CANONICAL_OG_URL_MISMATCH",
                        "severity": "WARNING",
                        "message": f"og:url ('{p.og_urls[0]}') differs from canonical ('{primary}').",
                    }
                )

            if is_noindex and expected_url and primary != expected_url:
                issues.append(
                    {
                        "code": "CANONICAL_NOINDEX_CONFLICT",
                        "severity": "BLOCKER",
                        "message": "Page has meta robots 'noindex' combined with a non-self canonical (mixed signal).",
                    }
                )

            # hreflang checks when present
            if p.hreflangs:
                href_urls = [u for _, u in p.hreflangs]
                for lang, hurl in p.hreflangs:
                    hp = urlparse(hurl)
                    if hp.scheme != "https" or not hp.netloc:
                        issues.append(
                            {
                                "code": "HREFLANG_NOT_ABSOLUTE_HTTPS",
                                "severity": "WARNING",
                                "message": f"hreflang='{lang}' must be an absolute https:// URL (got '{hurl}').",
                            }
                        )
                if primary not in href_urls:
                    issues.append(
                        {
                            "code": "HREFLANG_MISSING_SELF_REF",
                            "severity": "WARNING",
                            "message": f"hreflang cluster is missing a self-referencing entry matching canonical '{primary}'.",
                        }
                    )

    return {
        "page": page_label,
        "canonical": primary,
        "canonical_count": len(canonicals),
        "expected_canonical": expected_url or "",
        "og_url": p.og_urls[0] if p.og_urls else "",
        "hreflangs": p.hreflangs,
        "noindex": is_noindex,
        "issues": issues,
    }


def fix_html_canonical(html: str, target_canonical: str) -> str:
    """Replace existing/duplicate canonical tags or inject a single canonical into <head>."""
    parser = _CanonicalHtmlParser()
    parser.feed(html)
    parser.close()
    # HTMLParser reports one-based lines and zero-based character offsets.
    starts = [0] + [match.end() for match in re.finditer("\n", html)]
    tag = f'<link rel="canonical" href="{escape(target_canonical, quote=True)}" />'
    if not parser.canonical_spans:
        if parser.head_end is None:
            return html
        line, column = parser.head_end
        index = starts[line - 1] + column
        return html[:index] + tag + html[index:]

    parts = []
    cursor = 0
    for line, column, length in parser.canonical_spans:
        start = starts[line - 1] + column
        parts.append(html[cursor:start])
        if cursor == 0:
            parts.append(tag)
        cursor = start + length
    parts.append(html[cursor:])
    return "".join(parts)


def trace_redirect_chain(url: str, max_hops: int = 8, timeout: int = 10) -> Dict[str, Any]:
    """Trace every HTTP redirect hop explicitly to detect redirect chains and loops."""
    opener = urllib.request.build_opener(_NoRedirectHandler)
    hops: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    current = url
    loop_detected = False

    for _ in range(max_hops):
        if current in seen:
            loop_detected = True
            break
        seen.add(current)
        req = urllib.request.Request(
            current,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"},
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                hops.append({"url": current, "status": resp.getcode(), "location": ""})
                break
        except urllib.error.HTTPError as exc:
            loc = exc.headers.get("Location", "") if exc.headers else ""
            hops.append({"url": current, "status": exc.code, "location": loc})
            if exc.code in (301, 302, 303, 307, 308) and loc:
                current = urljoin(current, loc)
                continue
            break
        except Exception as exc:
            hops.append({"url": current, "status": 0, "error": str(exc)})
            break

    return {
        "hops": hops,
        "final_url": hops[-1]["url"] if hops else url,
        "final_status": hops[-1].get("status", 0) if hops else 0,
        "redirect_count": max(0, len(hops) - 1),
        "loop_detected": loop_detected,
    }


def check_live_canonical(url: str, timeout: int = 12) -> Dict[str, Any]:
    """Fetch a live URL and inspect redirect chain, HTML canonical, HTTP Link header, and target."""
    chain = trace_redirect_chain(url, timeout=timeout)
    result: Dict[str, Any] = {
        "requested_url": url,
        "final_url": chain["final_url"],
        "status": chain["final_status"],
        "redirect_chain": chain["hops"],
        "http_link_canonical": "",
        "html_canonical": "",
        "canonical_target_chain": None,
        "issues": [],
    }
    if chain["loop_detected"]:
        result["issues"].append(
            {
                "code": "CANONICAL_REDIRECT_LOOP",
                "severity": "BLOCKER",
                "message": f"Redirect loop detected while fetching '{url}'.",
            }
        )
        return result

    req = urllib.request.Request(
        result["final_url"],
        headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result["status"] = resp.getcode()
            result["final_url"] = resp.geturl()
            link_header = resp.headers.get("Link", "")
            m = LINK_CANONICAL_HEADER_RE.search(link_header)
            if m:
                result["http_link_canonical"] = urljoin(result["final_url"], m.group(1).strip())
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        result["status"] = exc.code
        result["issues"].append(
            {"code": "LIVE_HTTP_ERROR", "severity": "BLOCKER", "message": f"HTTP {exc.code} fetching {url}"}
        )
        return result
    except Exception as exc:
        result["issues"].append(
            {"code": "LIVE_FETCH_ERROR", "severity": "BLOCKER", "message": f"Network error fetching {url}: {exc}"}
        )
        return result

    html_check = check_html_canonical(body, expected_url=result["final_url"], page_label=url)
    result["html_canonical"] = html_check["canonical"]
    result["issues"].extend(html_check["issues"])

    if result["http_link_canonical"] and result["html_canonical"]:
        if result["http_link_canonical"] != result["html_canonical"]:
            result["issues"].append(
                {
                    "code": "CANONICAL_HEADER_HTML_CONFLICT",
                    "severity": "BLOCKER",
                    "message": (
                        f"HTTP Link canonical ('{result['http_link_canonical']}') conflicts with "
                        f"HTML canonical ('{result['html_canonical']}')."
                    ),
                }
            )

    target = result["html_canonical"] or result["http_link_canonical"]
    if target and target.startswith(("http://", "https://")) and target != result["final_url"]:
        t_chain = trace_redirect_chain(target, timeout=timeout)
        result["canonical_target_chain"] = t_chain
        if t_chain["loop_detected"]:
            result["issues"].append(
                {"code": "CANONICAL_REDIRECT_LOOP", "severity": "BLOCKER", "message": f"Canonical target '{target}' loops."}
            )
        elif t_chain["final_status"] >= 400 or t_chain["final_status"] == 0:
            result["issues"].append(
                {
                    "code": "CANONICAL_TARGET_BROKEN",
                    "severity": "BLOCKER",
                    "message": f"Canonical target '{target}' returned HTTP {t_chain['final_status']}.",
                }
            )
        elif t_chain["redirect_count"] > 0:
            result["issues"].append(
                {
                    "code": "CANONICAL_TARGET_REDIRECTS",
                    "severity": "WARNING",
                    "message": f"Canonical target '{target}' redirects ({t_chain['redirect_count']} hop) to '{t_chain['final_url']}'.",
                }
            )

    return result
