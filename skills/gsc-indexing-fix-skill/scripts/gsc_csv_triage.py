#!/usr/bin/env python3
"""
gsc_csv_triage.py v2.0 - Zero-OAuth Google Search Console CSV export parser &
root-cause cross-reference engine.

Supports:
  - UTF-8 BOM stripping
  - Comma AND semicolon-delimited CSVs (European Excel/GSC exports)
  - Multi-language headers (EN / ZH / JA / DE / FR / ES)
  - Percent-decoded URL paths (urllib.parse.unquote) so CJK/UTF-8 paths match local files
  - Compact token-bounded JSON buckets (<= 25 sample rows per bucket)
"""

from __future__ import annotations

import csv
import io
import os
import urllib.parse
import zipfile
from collections import Counter
from typing import Any, Dict, List, Optional

URL_COL_CANDIDATES = (
    "url",
    "page",
    "top pages",
    "网址",
    "网页",
    "页面",
    "ページ",
    "seite",
    "página",
    "address",
)
DATE_COL_CANDIDATES = (
    "last crawled",
    "上次抓取时间",
    "上次抓取日期",
    "最終クロール日",
    "zuletzt gecrawlt",
    "dernière exploration",
    "último rastreo",
    "crawled",
    "date",
)
REASON_COL_CANDIDATES = (
    "reason",
    "status",
    "原因",
    "状态",
    "理由",
    "grund",
    "motif",
)
MAX_BUCKET_ITEMS = 25


def _detect_delimiter(sample: str) -> str:
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    if first_line.count(";") > first_line.count(","):
        return ";"
    if first_line.count("\t") > first_line.count(","):
        return "\t"
    return ","


def _read_csv_bytes_maybe_zip(csv_path: str) -> bytes:
    with open(csv_path, "rb") as f:
        raw = f.read()
    if csv_path.lower().endswith(".zip") or raw.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                names = zf.namelist()
                preferred = [
                    n for n in names
                    if n.lower().endswith(".csv") and os.path.basename(n).lower() in ("table.csv", "pages.csv")
                ]
                fallback = [n for n in names if n.lower().endswith(".csv") and "chart" not in n.lower() and "metadata" not in n.lower()]
                candidates = preferred or fallback or [n for n in names if n.lower().endswith(".csv")]
                if not candidates:
                    raise ValueError(f"No CSV file found inside ZIP archive: {csv_path}")
                return zf.read(candidates[0])
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Invalid or corrupt ZIP archive: {csv_path}") from exc
    return raw


def parse_gsc_csv(csv_path: str) -> Dict[str, Any]:
    """Parse a Google Search Console exported CSV or .zip archive (Table.csv / Pages.csv)."""
    if not os.path.isfile(csv_path):
        raise FileNotFoundError(f"GSC CSV file not found: {csv_path}")

    raw = _read_csv_bytes_maybe_zip(csv_path)

    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]

    text = raw.decode("utf-8", errors="replace")
    delim = _detect_delimiter(text[:2048])
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    if not reader.fieldnames:
        return {"rows": [], "url_column": None, "date_column": None, "delimiter": delim, "total": 0}

    fields_lower = {fn.strip().lower(): fn for fn in reader.fieldnames if fn}
    url_col = next((fields_lower[c] for c in URL_COL_CANDIDATES if c in fields_lower), None)
    if not url_col:
        url_col = reader.fieldnames[0]

    date_col = next((fields_lower[c] for c in DATE_COL_CANDIDATES if c in fields_lower), None)
    reason_col = next((fields_lower[c] for c in REASON_COL_CANDIDATES if c in fields_lower), None)

    rows: List[Dict[str, str]] = []
    for row in reader:
        u = (row.get(url_col) or "").strip()
        if not u or not (u.startswith("http://") or u.startswith("https://") or u.startswith("/")):
            continue
        entry = {
            "url": u,
            "last_crawled": (row.get(date_col) or "").strip() if date_col else "",
            "reason": (row.get(reason_col) or "").strip() if reason_col else "",
        }
        rows.append(entry)

    diagnostic_hint = ""
    if not rows and reader.fieldnames:
        fn_lower = {fn.strip().lower() for fn in reader.fieldnames if fn}
        if "reason" in fn_lower and "pages" in fn_lower:
            diagnostic_hint = "Detected GSC summary table (Reason/Pages). Click a specific status row (e.g. 'Discovered - currently not indexed') in Search Console before exporting Table.csv."
        elif "not indexed" in fn_lower or "date" in fn_lower:
            diagnostic_hint = "Detected GSC Chart.csv (aggregate counts). Use Table.csv from the same export archive instead."

    return {
        "source_csv": csv_path,
        "delimiter": delim,
        "url_column": url_col,
        "date_column": date_col,
        "reason_column": reason_col,
        "total": len(rows),
        "diagnostic_hint": diagnostic_hint,
        "rows": rows,
    }


def _url_to_rel_path(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    path = urllib.parse.unquote(parsed.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    return path


def _folder_prefix(path: str) -> str:
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return "/"
    if len(parts) == 1 and "." in parts[0]:
        return "/"
    return f"/{parts[0]}/"


def triage_gsc_urls(
    csv_data: Dict[str, Any],
    site_pages: Dict[str, Dict[str, Any]],
    sitemap_urls: set,
    base_url: str,
    error_context: Optional[str] = None,
) -> Dict[str, Any]:
    folder_counts: Counter = Counter()
    buckets_full: Dict[str, List[Dict[str, Any]]] = {
        "FIX_IMMEDIATELY": [],
        "IMPROVE_OR_MERGE_CONTENT": [],
        "EXPECTED_OR_IGNORE": [],
    }
    cause_summary: Counter = Counter()

    norm_lookup: Dict[str, Dict[str, Any]] = {}
    for route, info in site_pages.items():
        decoded_route = urllib.parse.unquote(route)
        for r in (route, decoded_route):
            norm_lookup[r] = info
            norm_lookup[r.rstrip("/") or "/"] = info
            if r.endswith("/index.html"):
                alt = r[: -len("index.html")]
                norm_lookup[alt] = info
                norm_lookup[alt.rstrip("/") or "/"] = info
            elif r.endswith(".html"):
                norm_lookup[r[:-5]] = info
                norm_lookup[r[:-5] + "/"] = info

    norm_sitemap = {urllib.parse.unquote(su).rstrip("/") for su in sitemap_urls}

    for row in csv_data.get("rows", []):
        url = row["url"]
        last_crawled = row.get("last_crawled", "")
        rel_path = _url_to_rel_path(url)
        folder_counts[_folder_prefix(rel_path)] += 1

        inferred_stage = (
            "NEVER_CRAWLED (Discovered)"
            if not last_crawled or last_crawled.lower() in ("n/a", "-", "none", "无")
            else f"CRAWLED ({last_crawled})"
        )

        parsed = urllib.parse.urlparse(url)
        page_info = norm_lookup.get(rel_path) or norm_lookup.get(rel_path.rstrip("/") or "/")

        if parsed.query and any(
            k in parsed.query.lower() for k in ("utm_", "fbclid", "gclid", "ref=", "sort=", "filter=")
        ):
            cause = "TRACKING_OR_FILTER_PARAM"
            cause_summary[cause] += 1
            buckets_full["EXPECTED_OR_IGNORE"].append(
                {
                    "url": url,
                    "stage": inferred_stage,
                    "root_cause": cause,
                    "action": "Expected exclusion for parameterized URL. Ensure canonical points to clean URL without query params.",
                }
            )
            continue

        if not page_info:
            in_sm = urllib.parse.unquote(url).rstrip("/") in norm_sitemap
            cause = "MISSING_LOCAL_FILE_STILL_IN_SITEMAP" if in_sm else "MISSING_LOCAL_FILE_404"
            cause_summary[cause] += 1
            target_bucket = "FIX_IMMEDIATELY" if in_sm else "EXPECTED_OR_IGNORE"
            action = (
                "Remove this 404 URL from sitemap.xml or add a 301 redirect to its replacement."
                if in_sm
                else "URL no longer exists locally. Leave as 404 unless it has backlinks (then 301 redirect)."
            )
            buckets_full[target_bucket].append(
                {
                    "url": url,
                    "stage": inferred_stage,
                    "root_cause": cause,
                    "action": action,
                }
            )
            continue

        causes: List[str] = []
        actions: List[str] = []
        severity_bucket = "FIX_IMMEDIATELY"

        if page_info.get("noindex"):
            causes.append("EXCLUDED_BY_NOINDEX")
            actions.append("Remove <meta name='robots' content='noindex'> if this page should rank.")
        if page_info.get("is_js_shell"):
            causes.append("EMPTY_JS_SHELL")
            actions.append("Pre-render HTML content (SSG/SSR) so Googlebot sees text without executing JS.")
        if page_info.get("soft_404"):
            causes.append("SOFT_404_CONTENT")
            actions.append("Page looks like a Soft 404 ('not found'/'coming soon' on HTTP 200). Add real content or return HTTP 404.")
        if page_info.get("over_2mb"):
            causes.append("HTML_OVER_2MB_LIMIT")
            actions.append("Trim inline scripts/base64 assets so HTML stays well below Googlebot's 2MB truncation limit.")
        if not page_info.get("canonical"):
            causes.append("MISSING_CANONICAL")
            actions.append("Add self-referencing <link rel='canonical'> matching your preferred https:// host.")
        elif base_url and not page_info["canonical"].startswith(base_url.rstrip("/")):
            causes.append("CANONICAL_HOST_MISMATCH")
            actions.append(f"Align canonical host with {base_url.rstrip('/')}.")
        if urllib.parse.unquote(url).rstrip("/") not in norm_sitemap:
            causes.append("NOT_IN_SITEMAP")
            actions.append("Add this canonical URL to sitemap.xml.")
        if page_info.get("inlinks", 0) == 0 and rel_path not in ("/", "/index.html"):
            causes.append("ORPHAN_PAGE_ZERO_INLINKS")
            actions.append("Link to this page from your homepage or an already-indexed hub page (0 internal links found).")
        if page_info.get("is_duplicate"):
            causes.append("NEAR_DUPLICATE_CONTENT")
            actions.append("Consolidate/merge near-duplicate pages or differentiate copy (>75% text overlap detected).")
            if not any(c in causes for c in ("EXCLUDED_BY_NOINDEX", "EMPTY_JS_SHELL", "MISSING_CANONICAL")):
                severity_bucket = "IMPROVE_OR_MERGE_CONTENT"
        if page_info.get("word_count", 0) < 250 and not page_info.get("is_js_shell"):
            causes.append(f"THIN_CONTENT ({page_info.get('word_count', 0)} words)")
            actions.append("Expand substantive unique content (>300 words) or noindex/merge thin utility pages.")
            if len(causes) == 1:
                severity_bucket = "IMPROVE_OR_MERGE_CONTENT"

        if not causes:
            cause = "CRAWL_QUEUE_WAIT_OR_QUALITY_SIGNAL"
            cause_summary[cause] += 1
            buckets_full["IMPROVE_OR_MERGE_CONTENT"].append(
                {
                    "url": url,
                    "stage": inferred_stage,
                    "root_cause": cause,
                    "action": (
                        "Technically clean locally. Strengthen internal links from top indexed pages and request indexing once in GSC."
                        if "NEVER_CRAWLED" in inferred_stage
                        else "Google crawled it cleanly but deferred indexing. Deepen unique value, add original data/examples, and build internal links."
                    ),
                }
            )
        else:
            for c in causes:
                cause_summary[c.split(" ")[0]] += 1
            buckets_full[severity_bucket].append(
                {
                    "url": url,
                    "stage": inferred_stage,
                    "file": page_info.get("file", ""),
                    "root_cause": ", ".join(causes),
                    "action": " ".join(actions),
                }
            )

    counts = {k: len(v) for k, v in buckets_full.items()}
    truncated_buckets = {k: v[:MAX_BUCKET_ITEMS] for k, v in buckets_full.items()}

    return {
        "total_urls_analyzed": csv_data.get("total", 0),
        "delimiter": csv_data.get("delimiter", ","),
        "error_context": error_context or "auto",
        "folder_clusters": folder_counts.most_common(10),
        "top_root_causes": cause_summary.most_common(10),
        "counts": counts,
        "buckets_truncated_at": MAX_BUCKET_ITEMS,
        "buckets": truncated_buckets,
    }
