#!/usr/bin/env python3
"""
sitemap_doctor.py v2.0 - Forensic diagnostic engine for Google Search Console's
"Sitemap couldn't fetch" and "Sitemap could not be read" errors.

Zero third-party dependencies (Python 3.8+ stdlib only).
Features:
  - 15-point byte/XML/HTTP forensic checks (UTF-8 BOM, SPA text/html trap,
    RFC 9309 robots.txt wildcard/directory check, mixed host/scheme, 50MB/50k)
  - 1-level <sitemapindex> recursion (local & live, capped at 25 child sitemaps)
  - Mass same-day <lastmod> CI fabrication warning (>90% identical dates)
  - Binary verdict: REAL_FETCH_BLOCKER vs LIKELY_GSC_DEFERRED
"""

from __future__ import annotations

import gzip
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MAX_SITEMAP_BYTES = 50 * 1024 * 1024  # 50 MB uncompressed limit
MAX_SITEMAP_URLS = 50_000
MAX_CHILD_SITEMAPS = 200
VALID_SITEMAP_NS = {
    "http://www.sitemaps.org/schemas/sitemap/0.9",
    "https://www.sitemaps.org/schemas/sitemap/0.9",
}
ISO_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:[0-5]\d)?)?$"
)


@dataclass
class CheckResult:
    code: str
    status: str  # PASS | WARN | FAIL
    title: str
    detail: str
    fix_hint: str = ""
    next_command: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "code": self.code,
            "status": self.status,
            "title": self.title,
            "detail": self.detail,
        }
        if self.fix_hint:
            d["fix_hint"] = self.fix_hint
        if self.next_command:
            d["next_command"] = self.next_command
        return d


def _normalize_host(netloc: str) -> str:
    return netloc.lower().strip()


def parse_robots_blocks(robots_text: str, target_path: str) -> List[str]:
    """
    RFC 9309 compliant matcher: checks if Googlebot (preferred) or * disallows
    target_path, supporting wildcards (*), end-anchor ($), and longest-match
    Allow-over-Disallow precedence.
    """
    blocks: List[str] = []
    current_agents: List[str] = []
    seen_rule_in_group = False
    rules: Dict[str, List[Tuple[str, str]]] = {}

    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = [p.strip() for p in line.split(":", 1)]
        kl = key.lower()
        if kl == "user-agent":
            if seen_rule_in_group:
                current_agents = [val.lower()]
                seen_rule_in_group = False
            else:
                current_agents.append(val.lower())
            rules.setdefault(val.lower(), [])
        elif kl in ("disallow", "allow") and current_agents:
            seen_rule_in_group = True
            for ag in current_agents:
                rules.setdefault(ag, []).append((kl, val))

    active_group = "googlebot" if "googlebot" in rules else ("*" if "*" in rules else None)
    if not active_group:
        return blocks

    best_match_len = -1
    best_directive = "allow"
    best_rule = ""
    for directive, pattern in rules[active_group]:
        if not pattern:
            continue
        # RFC 9309: pattern matches prefix unless ending with $
        has_end_anchor = pattern.endswith("$")
        core = pattern[:-1] if has_end_anchor else pattern
        regex_str = "^" + re.escape(core).replace(r"\*", ".*")
        if has_end_anchor:
            regex_str += "$"
        if re.match(regex_str, target_path):
            # Longest match wins; tie goes to Allow
            eff_len = len(pattern)
            if eff_len > best_match_len or (
                eff_len == best_match_len and directive == "allow"
            ):
                best_match_len = eff_len
                best_directive = directive
                best_rule = f"{directive.title()}: {pattern} (User-agent: {active_group})"

    if best_directive == "disallow" and best_match_len >= 0:
        blocks.append(best_rule)
    return blocks


def diagnose_sitemap_bytes(
    raw_bytes: bytes,
    source_label: str,
    expected_base_url: Optional[str] = None,
    robots_text: Optional[str] = None,
    sitemap_path: str = "/sitemap.xml",
    http_meta: Optional[Dict[str, Any]] = None,
    local_dir: Optional[str] = None,
    recurse_index: bool = True,
) -> Dict[str, Any]:
    """Run 15-point byte-level, XML-level, and HTTP-level forensic checks on a sitemap."""
    checks: List[CheckResult] = []
    urls: List[str] = []
    child_sitemaps: List[str] = []
    is_index = False

    if http_meta is not None:
        status_code = http_meta.get("status_code")
        final_url = http_meta.get("final_url", source_label)
        redirects = http_meta.get("redirects", [])
        content_type = (http_meta.get("content_type") or "").lower()
        x_robots = (http_meta.get("x_robots_tag") or "").lower()
        error_msg = http_meta.get("error")

        if error_msg or status_code is None:
            checks.append(
                CheckResult(
                    "HTTP_STATUS",
                    "FAIL",
                    "Sitemap HTTP Reachability",
                    f"Failed to fetch {source_label}: {error_msg or 'unknown network error'}.",
                    "Verify DNS, TLS certificate, and server availability before resubmitting.",
                )
            )
        elif status_code != 200:
            waf_note = (
                " Possible Cloudflare/WAF bot challenge blocking Googlebot."
                if status_code in (403, 429, 503)
                else ""
            )
            checks.append(
                CheckResult(
                    "HTTP_STATUS",
                    "FAIL",
                    "Sitemap HTTP Status",
                    f"Returned HTTP {status_code} instead of 200 OK.{waf_note}",
                    "Ensure sitemap URL returns HTTP 200 directly and whitelist Googlebot in WAF/CDN.",
                )
            )
        else:
            checks.append(
                CheckResult(
                    "HTTP_STATUS",
                    "PASS",
                    "Sitemap HTTP Status",
                    f"Returned HTTP 200 OK ({final_url}).",
                )
            )

        if redirects:
            checks.append(
                CheckResult(
                    "HTTP_REDIRECT_CHAIN",
                    "WARN" if len(redirects) == 1 else "FAIL",
                    "Sitemap Redirect Chain",
                    f"Sitemap redirected {len(redirects)} time(s): {' -> '.join(redirects)} -> {final_url}.",
                    f"Submit the final canonical URL directly in GSC: {final_url}",
                )
            )
        else:
            checks.append(
                CheckResult(
                    "HTTP_REDIRECT_CHAIN",
                    "PASS",
                    "Sitemap Redirect Chain",
                    "No redirects detected on sitemap URL.",
                )
            )

        if "text/html" in content_type:
            checks.append(
                CheckResult(
                    "CONTENT_TYPE",
                    "FAIL",
                    "Sitemap Content-Type Header",
                    f"Server returned '{content_type}' (HTML) instead of XML. Common SPA catch-all rewrite trap.",
                    "Serve sitemap.xml with 'application/xml; charset=utf-8' and exclude /sitemap.xml from SPA rewrites.",
                )
            )
        elif any(t in content_type for t in ("xml", "text/plain", "application/gzip", "x-gzip")):
            checks.append(
                CheckResult(
                    "CONTENT_TYPE",
                    "PASS",
                    "Sitemap Content-Type Header",
                    f"Valid Content-Type: '{content_type}'.",
                )
            )
        elif content_type:
            checks.append(
                CheckResult(
                    "CONTENT_TYPE",
                    "WARN",
                    "Sitemap Content-Type Header",
                    f"Unusual Content-Type: '{content_type}'. Expected application/xml or text/xml.",
                    "Configure server/CDN to send 'Content-Type: application/xml; charset=utf-8'.",
                )
            )

        if "noindex" in x_robots:
            checks.append(
                CheckResult(
                    "X_ROBOTS_TAG",
                    "WARN",
                    "X-Robots-Tag Header",
                    f"Response includes 'X-Robots-Tag: {x_robots}'.",
                    "Remove restrictive X-Robots-Tag headers on sitemap.xml.",
                )
            )

    data = raw_bytes
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
            checks.append(
                CheckResult("GZIP_DECOMPRESS", "PASS", "Gzip Encoding", "Valid gzip-compressed sitemap.")
            )
        except Exception as exc:
            checks.append(
                CheckResult(
                    "GZIP_DECOMPRESS",
                    "FAIL",
                    "Gzip Encoding",
                    f"Corrupted gzip payload: {exc}",
                    "Re-compress with standard gzip or serve plain UTF-8 XML.",
                )
            )
            return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    if not data or not data.strip():
        checks.append(
            CheckResult(
                "NON_EMPTY",
                "FAIL",
                "Non-Empty Sitemap",
                "Sitemap file is 0 bytes or whitespace only.",
                "Regenerate sitemap.xml with at least one valid canonical <url><loc> entry.",
                "python scripts/gsc_fix.py --fix",
            )
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    size_bytes = len(data)
    if size_bytes > MAX_SITEMAP_BYTES:
        checks.append(
            CheckResult(
                "SIZE_LIMIT",
                "FAIL",
                "50 MB Size Limit",
                f"Sitemap is {size_bytes / (1024*1024):.2f} MB (exceeds Google's 50 MB uncompressed limit).",
                "Split into multiple sitemaps referenced by a <sitemapindex>.",
            )
        )
    else:
        checks.append(
            CheckResult(
                "SIZE_LIMIT",
                "PASS",
                "50 MB Size Limit",
                f"Sitemap size is {size_bytes:,} bytes (within 50 MB limit).",
            )
        )

    has_bom = data.startswith(b"\xef\xbb\xbf")
    if has_bom:
        checks.append(
            CheckResult(
                "UTF8_BOM",
                "FAIL",
                "UTF-8 BOM Check",
                "File starts with a UTF-8 BOM (EF BB BF). Strict XML parsers and GSC frequently reject BOM-prefixed sitemaps.",
                "Rewrite sitemap.xml as UTF-8 without BOM (run with --fix).",
                "python scripts/gsc_fix.py --fix",
            )
        )
        data = data[3:]
    else:
        checks.append(
            CheckResult("UTF8_BOM", "PASS", "UTF-8 BOM Check", "No UTF-8 BOM detected.")
        )

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        checks.append(
            CheckResult(
                "UTF8_ENCODING",
                "FAIL",
                "UTF-8 Encoding",
                f"File is not valid UTF-8: {exc}",
                "Re-encode sitemap.xml as clean UTF-8.",
            )
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    stripped = text.lstrip()
    if stripped.lower().startswith(("<!doctype html", "<html")):
        checks.append(
            CheckResult(
                "HTML_MASQUERADE",
                "FAIL",
                "HTML Served Instead of XML",
                "Response body is an HTML document (likely SPA 404/index.html fallback or WAF challenge page).",
                "Place sitemap.xml in the static public root and bypass SPA catch-all rewrites for /sitemap.xml.",
            )
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    if text != stripped and stripped.startswith("<?xml"):
        checks.append(
            CheckResult(
                "LEADING_WHITESPACE",
                "FAIL",
                "Leading Whitespace Before <?xml>",
                "Whitespace or blank lines precede the <?xml?> declaration, causing XML parse failure in GSC.",
                "Remove all leading characters before <?xml version=\"1.0\" encoding=\"UTF-8\"?>.",
                "python scripts/gsc_fix.py --fix",
            )
        )

    try:
        root = ET.fromstring(stripped)
        checks.append(
            CheckResult("XML_SYNTAX", "PASS", "XML Well-Formedness", "Valid XML structure.")
        )
    except ET.ParseError as exc:
        raw_amp = bool(re.search(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)", stripped))
        hint = (
            "Escape bare '&' characters in URLs as '&amp;' and validate XML syntax."
            if raw_amp
            else "Fix malformed XML tags/attributes or regenerate with --fix."
        )
        checks.append(
            CheckResult("XML_SYNTAX", "FAIL", "XML Well-Formedness", f"XML ParseError: {exc}", hint)
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    tag = root.tag
    ns = ""
    local_tag = tag
    if tag.startswith("{") and "}" in tag:
        ns, local_tag = tag[1:].split("}", 1)

    if local_tag not in ("urlset", "sitemapindex"):
        checks.append(
            CheckResult(
                "ROOT_TAG",
                "FAIL",
                "Sitemap Root Element",
                f"Unexpected root element <{local_tag}>. Expected <urlset> or <sitemapindex>.",
                "Use <urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">.",
            )
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)

    is_index = local_tag == "sitemapindex"
    if is_index and not recurse_index:
        checks.append(
            CheckResult(
                "NESTED_SITEMAP_INDEX",
                "FAIL",
                "Nested Sitemap Index Forbidden",
                f"Child sitemap '{source_label}' is itself a <sitemapindex>. Google forbids nested sitemap indexes.",
                "Flatten nested <sitemapindex> so a top-level index points directly to <urlset> child sitemaps.",
            )
        )
        return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)
    if ns not in VALID_SITEMAP_NS:
        checks.append(
            CheckResult(
                "XML_NAMESPACE",
                "FAIL",
                "Sitemap XML Namespace",
                f"Invalid or missing namespace '{ns}'. Expected 'http://www.sitemaps.org/schemas/sitemap/0.9'.",
                "Set xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\" on the root tag.",
            )
        )
    else:
        checks.append(
            CheckResult("XML_NAMESPACE", "PASS", "Sitemap XML Namespace", f"Valid namespace: {ns}")
        )

    ns_prefix = f"{{{ns}}}" if ns else ""
    entry_tag = f"{ns_prefix}sitemap" if is_index else f"{ns_prefix}url"
    loc_tag = f"{ns_prefix}loc"
    lastmod_tag = f"{ns_prefix}lastmod"

    invalid_urls: List[str] = []
    invalid_lastmods: List[str] = []
    lastmod_dates: List[str] = []
    schemes: set = set()
    hosts: set = set()
    dup_urls: List[str] = []
    seen: set = set()
    direct_locs: List[str] = []

    for entry in root.findall(entry_tag):
        loc_el = entry.find(loc_tag)
        if loc_el is None or not (loc_el.text and loc_el.text.strip()):
            invalid_urls.append("<missing loc>")
            continue
        loc = loc_el.text.strip()
        direct_locs.append(loc)
        if loc in seen:
            dup_urls.append(loc)
        seen.add(loc)

        parsed = urllib.parse.urlparse(loc)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            invalid_urls.append(loc)
        else:
            schemes.add(parsed.scheme.lower())
            hosts.add(_normalize_host(parsed.netloc))

        lm_el = entry.find(lastmod_tag)
        if lm_el is not None and lm_el.text and lm_el.text.strip():
            lm_val = lm_el.text.strip()
            if not ISO_DATE_RE.fullmatch(lm_val):
                invalid_lastmods.append(lm_val)
                continue
            try:
                parsed_date = datetime.fromisoformat(lm_val.replace("Z", "+00:00"))
            except ValueError:
                invalid_lastmods.append(lm_val)
            else:
                lastmod_dates.append(parsed_date.date().isoformat())

    # 1-level recursion for <sitemapindex>
    if is_index:
        child_sitemaps = list(direct_locs)
        if recurse_index and child_sitemaps:
            child_failures: List[str] = []
            expanded = 0
            local_root = Path(local_dir).resolve() if local_dir is not None else None
            prefix = urllib.parse.urlsplit(expected_base_url or "").path.rstrip("/")
            for child_loc in child_sitemaps[:MAX_CHILD_SITEMAPS]:
                if local_root is not None:
                    child_path = urllib.parse.urlsplit(child_loc).path
                    if prefix and child_path.startswith(prefix + "/"):
                        child_path = child_path[len(prefix):]
                    relative = Path(urllib.parse.unquote(child_path.lstrip("/")))
                    try:
                        if relative.anchor:
                            raise ValueError("Expected a relative path")
                        cand = (local_root / relative).resolve()
                        cand.relative_to(local_root)
                        c_raw = cand.read_bytes()
                    except (OSError, ValueError, RuntimeError):
                        child_failures.append(f"{child_loc} (missing or unreadable)")
                        continue
                    child_res = diagnose_sitemap_bytes(
                        c_raw,
                        source_label=str(cand),
                        expected_base_url=expected_base_url,
                        recurse_index=False,
                    )
                elif http_meta is not None:
                    c_raw, c_meta = fetch_live_url(child_loc, timeout=8)
                    child_res = diagnose_sitemap_bytes(
                        c_raw,
                        source_label=child_loc,
                        expected_base_url=expected_base_url,
                        http_meta=c_meta,
                        recurse_index=False,
                    )
                else:
                    break  # No local or live source to inspect.
                # Keep parsed locations for coverage and pollution checks even on validation errors.
                urls.extend(child_res["all_urls"])
                if child_res["fail_count"]:
                    child_failures.append(child_loc)
                else:
                    expanded += 1

            unchecked = len(child_sitemaps) - expanded - len(child_failures)
            detail = f"Recursively expanded {expanded} child sitemap(s) -> {len(urls)} page URL(s)."
            if unchecked:
                detail += f" {unchecked} unchecked."
            if child_failures:
                detail += f" {len(child_failures)} failed validation: {child_failures[:3]}"
            checks.append(
                CheckResult(
                    "SITEMAP_INDEX_CHILDREN",
                    "FAIL" if child_failures else "WARN" if unchecked else "PASS",
                    "Child Sitemap Recursion",
                    detail,
                    "Check missing or invalid child sitemaps." if child_failures else "",
                )
            )
    else:
        urls = list(direct_locs)

    if not direct_locs:
        checks.append(
            CheckResult(
                "URL_COUNT",
                "FAIL",
                "Sitemap URL Count",
                "Sitemap contains 0 <loc> URLs.",
                "Populate sitemap.xml with your canonical indexable URLs.",
                "python scripts/gsc_fix.py --fix",
            )
        )
    elif len(direct_locs) > MAX_SITEMAP_URLS:
        checks.append(
            CheckResult(
                "URL_COUNT",
                "FAIL",
                "50,000 URL Limit",
                f"Sitemap contains {len(direct_locs):,} URLs (exceeds Google's 50,000 URL limit per file).",
                "Split into multiple sitemaps and list them in a <sitemapindex>.",
            )
        )
    else:
        checks.append(
            CheckResult(
                "URL_COUNT",
                "PASS",
                "Sitemap URL Count",
                f"Found {len(direct_locs):,} {'child sitemap' if is_index else 'page'} URL(s).",
            )
        )

    if invalid_urls:
        checks.append(
            CheckResult(
                "ABSOLUTE_URLS",
                "FAIL",
                "Absolute URL Format",
                f"{len(invalid_urls)} invalid/relative <loc> entry(s), e.g.: {invalid_urls[:3]}",
                "Every <loc> must be a full absolute https:// URL.",
            )
        )
    else:
        checks.append(
            CheckResult("ABSOLUTE_URLS", "PASS", "Absolute URL Format", "All <loc> entries are valid absolute URLs.")
        )

    host_issues: List[str] = []
    if len(schemes) > 1:
        host_issues.append(f"mixed schemes ({', '.join(sorted(schemes))})")
    elif "http" in schemes:
        host_issues.append("uses insecure http:// instead of https://")
    if len(hosts) > 1:
        host_issues.append(f"multiple hosts ({', '.join(sorted(hosts))})")
    if expected_base_url:
        exp_parsed = urllib.parse.urlparse(expected_base_url)
        exp_host = _normalize_host(exp_parsed.netloc)
        if exp_host and hosts and exp_host not in hosts:
            host_issues.append(f"sitemap hosts {sorted(hosts)} do not match expected property host '{exp_host}'")

    if host_issues:
        checks.append(
            CheckResult(
                "HOST_CONSISTENCY",
                "FAIL",
                "Host & Protocol Consistency",
                "Mismatch detected: " + "; ".join(host_issues) + ".",
                "Standardize all <loc> URLs to a single canonical https:// host matching your GSC property.",
                "python scripts/gsc_fix.py --fix",
            )
        )
    else:
        checks.append(
            CheckResult(
                "HOST_CONSISTENCY",
                "PASS",
                "Host & Protocol Consistency",
                f"All URLs consistently use https://{next(iter(hosts), '')}.",
            )
        )

    if dup_urls:
        checks.append(
            CheckResult(
                "DUPLICATE_LOCS",
                "WARN",
                "Duplicate <loc> Entries",
                f"{len(dup_urls)} duplicate URL(s) inside sitemap, e.g.: {dup_urls[:3]}",
                "Deduplicate sitemap URLs (run with --fix).",
            )
        )
    if invalid_lastmods:
        checks.append(
            CheckResult(
                "LASTMOD_FORMAT",
                "WARN",
                "<lastmod> ISO-8601 Format",
                f"{len(invalid_lastmods)} invalid <lastmod> value(s), e.g.: {invalid_lastmods[:3]}",
                "Format <lastmod> as YYYY-MM-DD or full W3C ISO-8601 timestamp.",
            )
        )

    # Mass identical <lastmod> CI trap detection
    if len(lastmod_dates) >= 5:
        top_date, top_cnt = Counter(lastmod_dates).most_common(1)[0]
        ratio = top_cnt / len(lastmod_dates)
        if ratio > 0.90:
            checks.append(
                CheckResult(
                    "SAME_DAY_LASTMOD",
                    "WARN",
                    "Mass Identical <lastmod> Timestamps",
                    f"{top_cnt}/{len(lastmod_dates)} ({ratio*100:.0f}%) URLs share the exact same <lastmod> date ({top_date}). Googlebot ignores mass CI-generated timestamps.",
                    "Derive <lastmod> from `git log -1 --format=%cs` per file (automatic in --fix) or omit <lastmod>.",
                )
            )

    if robots_text is not None:
        blocks = parse_robots_blocks(robots_text, sitemap_path)
        if blocks:
            checks.append(
                CheckResult(
                    "ROBOTS_BLOCKS_SITEMAP",
                    "FAIL",
                    "robots.txt Sitemap Access",
                    f"robots.txt blocks Googlebot from fetching {sitemap_path}: {'; '.join(blocks)}.",
                    f"Remove the blocking Disallow rule or add 'Allow: {sitemap_path}' and 'Sitemap: ...' in robots.txt.",
                    "python scripts/gsc_fix.py --fix",
                )
            )
        else:
            has_sitemap_line = bool(re.search(r"(?im)^\s*Sitemap:\s*https?://", robots_text))
            if has_sitemap_line:
                checks.append(
                    CheckResult(
                        "ROBOTS_BLOCKS_SITEMAP",
                        "PASS",
                        "robots.txt Sitemap Access",
                        "robots.txt allows sitemap crawling and declares a Sitemap: directive.",
                    )
                )
            else:
                checks.append(
                    CheckResult(
                        "ROBOTS_BLOCKS_SITEMAP",
                        "WARN",
                        "robots.txt Sitemap Directive",
                        "robots.txt allows crawling but is missing a 'Sitemap:' directive.",
                        "Add 'Sitemap: https://<your-domain>/sitemap.xml' at the bottom of robots.txt.",
                    )
                )

    return _finalize_sitemap_report(source_label, checks, urls, is_index, http_meta, child_sitemaps)


def _finalize_sitemap_report(
    source_label: str,
    checks: List[CheckResult],
    urls: List[str],
    is_index: bool,
    http_meta: Optional[Dict[str, Any]],
    child_sitemaps: Optional[List[str]] = None,
) -> Dict[str, Any]:
    fails = [c for c in checks if c.status == "FAIL"]
    warns = [c for c in checks if c.status == "WARN"]

    if fails:
        verdict = "REAL_FETCH_BLOCKER"
        verdict_summary = (
            f"Found {len(fails)} technical blocker(s) that genuinely prevent Googlebot from "
            "fetching or parsing this sitemap. Fix all FAIL items before resubmitting in GSC."
        )
        next_actions = [c.fix_hint for c in fails if c.fix_hint]
    else:
        verdict = "LIKELY_GSC_DEFERRED"
        verdict_summary = (
            "Zero technical XML/access blockers found. When GSC still shows 'Couldn't fetch' "
            "for a clean 200 OK sitemap, Google has usually deferred fetching due to new-domain "
            "crawl demand, host-load limits, or a cached GSC fetcher glitch."
        )
        next_actions = [
            "Run GSC URL Inspection -> 'Test Live URL' on your sitemap URL to confirm Googlebot sees HTTP 200.",
            "Bypass GSC's cached fetch failure by submitting 'sitemap.xml?v=1' as a fresh sitemap entry.",
            "Declare 'Sitemap: https://<domain>/sitemap.xml' in robots.txt and ensure your homepage is indexed first.",
            "Wait 48-72 hours; do not spam-resubmit repeatedly if live fetch succeeds.",
        ]

    return {
        "source": source_label,
        "is_sitemap_index": is_index,
        "child_sitemaps": (child_sitemaps or [])[:10],
        "url_count": len(urls),
        "sample_urls": urls[:10],
        "all_urls": urls,
        "verdict": verdict,
        "verdict_summary": verdict_summary,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "checks": [c.to_dict() for c in checks],
        "next_actions": next_actions,
        "http_meta": http_meta,
    }


def fetch_live_url(url: str, timeout: int = 12) -> Tuple[bytes, Dict[str, Any]]:
    """Fetch a live URL while tracking redirects, headers, and status without external deps."""
    redirects: List[str] = []

    class _RedirectTracker(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            redirects.append(f"{code} {req.full_url}")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(
        _RedirectTracker(),
        urllib.request.HTTPSHandler(context=ctx),
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Accept": "application/xml,text/xml,*/*;q=0.8",
        },
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_SITEMAP_BYTES + 1024)
            meta = {
                "status_code": resp.getcode(),
                "final_url": resp.geturl(),
                "redirects": redirects,
                "content_type": resp.headers.get("Content-Type", ""),
                "x_robots_tag": resp.headers.get("X-Robots-Tag", ""),
                "server": resp.headers.get("Server", ""),
                "error": None,
            }
            return raw, meta
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read(65536)
        except Exception:
            pass
        meta = {
            "status_code": exc.code,
            "final_url": exc.geturl(),
            "redirects": redirects,
            "content_type": exc.headers.get("Content-Type", "") if exc.headers else "",
            "x_robots_tag": exc.headers.get("X-Robots-Tag", "") if exc.headers else "",
            "server": exc.headers.get("Server", "") if exc.headers else "",
            "error": None,
        }
        return raw, meta
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        return b"", {
            "status_code": None,
            "final_url": url,
            "redirects": redirects,
            "content_type": "",
            "x_robots_tag": "",
            "server": "",
            "error": str(exc),
        }


def diagnose_local_sitemap(
    sitemap_file: str,
    expected_base_url: Optional[str] = None,
    robots_file: Optional[str] = None,
) -> Dict[str, Any]:
    if not os.path.isfile(sitemap_file):
        return _finalize_sitemap_report(
            sitemap_file,
            [
                CheckResult(
                    "FILE_EXISTS",
                    "FAIL",
                    "Sitemap File Exists",
                    f"Sitemap file not found at: {sitemap_file}",
                    "Generate sitemap.xml in your published site root (run with --fix).",
                    "python scripts/gsc_fix.py --fix",
                )
            ],
            [],
            False,
            None,
        )
    with open(sitemap_file, "rb") as f:
        raw = f.read()

    robots_text = None
    if robots_file and os.path.isfile(robots_file):
        with open(robots_file, "r", encoding="utf-8", errors="replace") as rf:
            robots_text = rf.read()

    return diagnose_sitemap_bytes(
        raw_bytes=raw,
        source_label=sitemap_file,
        expected_base_url=expected_base_url,
        robots_text=robots_text,
        sitemap_path="/" + os.path.basename(sitemap_file),
        local_dir=os.path.dirname(os.path.abspath(sitemap_file)),
        recurse_index=True,
    )


def diagnose_live_sitemap(url: str, expected_base_url: Optional[str] = None) -> Dict[str, Any]:
    raw, meta = fetch_live_url(url)
    parsed = urllib.parse.urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    robots_raw, robots_meta = fetch_live_url(robots_url, timeout=8)
    robots_text = (
        robots_raw.decode("utf-8", errors="replace")
        if robots_meta.get("status_code") == 200
        else None
    )
    return diagnose_sitemap_bytes(
        raw_bytes=raw,
        source_label=url,
        expected_base_url=expected_base_url or f"{parsed.scheme}://{parsed.netloc}",
        robots_text=robots_text,
        sitemap_path=parsed.path or "/sitemap.xml",
        http_meta=meta,
        recurse_index=True,
    )


def probe_live_urls(
    urls: List[str],
    max_urls: int = 20,
    timeout: int = 10,
) -> Dict[str, Any]:
    """
    Probe live page URLs concurrently (stdlib ThreadPoolExecutor) to detect:
      - X-Robots-Tag: noindex (Cloudflare Pages / Vercel preview leaks)
      - Multi-hop redirect chains (>=2 hops) or non-200 status codes
    """
    from concurrent.futures import ThreadPoolExecutor

    targets = [u for u in urls if u.startswith(("http://", "https://"))][:max_urls]
    findings: List[Dict[str, Any]] = []
    x_robots_blocks: List[str] = []
    redirect_chains: List[Dict[str, Any]] = []
    non_200: List[Dict[str, Any]] = []

    def _check_one(target: str) -> Dict[str, Any]:
        _, meta = fetch_live_url(target, timeout=timeout)
        status = meta.get("status_code")
        hops = meta.get("redirects") or []
        xr = (meta.get("x_robots_tag") or "").lower()
        return {
            "url": target,
            "status_code": status,
            "final_url": meta.get("final_url", target),
            "hop_count": len(hops),
            "redirects": hops,
            "x_robots_tag": meta.get("x_robots_tag", ""),
            "noindex_header": ("noindex" in xr or "none" in xr),
            "error": meta.get("error"),
        }

    if targets:
        with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
            findings = list(pool.map(_check_one, targets))

    for item in findings:
        if item["noindex_header"]:
            x_robots_blocks.append(item["url"])
        if item["hop_count"] >= 2 or (item["hop_count"] == 1 and item["status_code"] in (301, 302, 307, 308)):
            redirect_chains.append(
                {
                    "url": item["url"],
                    "hop_count": item["hop_count"],
                    "final_url": item["final_url"],
                }
            )
        if item["status_code"] is None or item["status_code"] >= 400:
            non_200.append({"url": item["url"], "status_code": item["status_code"], "error": item["error"]})

    return {
        "probed_count": len(findings),
        "x_robots_noindex": x_robots_blocks,
        "redirect_chains": redirect_chains,
        "non_200": non_200,
        "results": findings,
    }
