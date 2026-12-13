#!/usr/bin/env python3
"""Unified CLI for json-ld-schema-skill v2.0 (CanonLD — Yoast for Static Sites).

Zero external dependencies (Python 3.8+ stdlib only).
Features:
- Two-tier Indexing Gate (PASS / INDEXING_BLOCKED, caps score <= 40 on fatal blockers)
- 19 checks across JSON-LD Schema, Multi-Signal Canonical/Sitemap/hreflang/Pagination, and Robots.txt
- SSG source-persistence guard (refuses to silently patch ephemeral dist/ unless --patch-build-output)
- In-place JSON-LD repair & @graph merger (strictly idempotent)
- Generalized visible FAQ extraction (<details>, <dl>, <h2>/<h3>+<p>, excluding hidden nodes)
- Self-hosted flat SVG badge generator (--badge) and CI exit-code gate (--ci)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from badge_svg import write_badge_svg
from canonical_checker import (
    check_html_canonical,
    check_live_canonical,
    cross_check_sitemap_vs_canonicals,
    expected_canonical_for_file,
    fix_html_canonical,
    parse_local_sitemap,
)
from robots_generator import audit_robots_txt, generate_robots_txt
from schema_generator import (
    SCHEMA_CONTEXT,
    build_article,
    build_breadcrumb_from_url,
    build_faqpage,
    build_howto,
    build_organization,
    build_person,
    build_product,
    build_profile_page,
    build_software_application,
    build_website,
    repair_or_inject_jsonld,
    wrap_in_script_tag,
)
from schema_validator import validate_html_jsonld

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".astro",
    ".vercel",
    ".cache",
    "__pycache__",
    ".venv",
    "venv",
}

SSG_STATIC_DIR = {
    "astro": "public",
    "nextjs": "public",
    "vite": "public",
    "hugo": "static",
    "docusaurus": "static",
    "jekyll": ".",
    "eleventy": ".",
    "github-pages-static": ".",
}

SSG_PERSISTENCE = {
    "astro": "Keep robots.txt in public/robots.txt and wire canonical + JSON-LD in src/components/JsonLdHead.astro (see assets/JsonLdHead.astro.txt).",
    "nextjs": "Keep robots.txt in public/robots.txt (or app/robots.ts) and set metadataBase + alternates.canonical in app/layout.tsx (see assets/jsonld-nextjs-helper.ts.txt).",
    "vite": "Keep robots.txt in public/robots.txt and inject canonical + JSON-LD in index.html or your prerender script.",
    "hugo": "Keep robots.txt in static/robots.txt and render canonical + JSON-LD in layouts/partials/head.html.",
    "jekyll": "Keep robots.txt at repo root and render canonical + JSON-LD in _includes/head.html.",
    "docusaurus": "Keep robots.txt in static/robots.txt and set url/trailingSlash in docusaurus.config.js.",
    "eleventy": "Add passthroughCopy('robots.txt') in .eleventy.js and render canonical + JSON-LD in your base layout.",
    "github-pages-static": "Keep robots.txt, sitemap.xml, CNAME, and .nojekyll at the published root (repo root or docs/).",
}


def detect_ssg(project_dir: Path) -> str:
    if any((project_dir / f).exists() for f in ("astro.config.mjs", "astro.config.ts", "astro.config.js")):
        return "astro"
    if any((project_dir / f).exists() for f in ("next.config.js", "next.config.mjs", "next.config.ts")):
        return "nextjs"
    if any((project_dir / f).exists() for f in ("hugo.toml", "hugo.yaml", "hugo.json", "config.toml")):
        return "hugo"
    if (project_dir / "_config.yml").exists():
        return "jekyll"
    if any((project_dir / f).exists() for f in ("docusaurus.config.js", "docusaurus.config.ts")):
        return "docusaurus"
    if any((project_dir / f).exists() for f in (".eleventy.js", "eleventy.config.js", "eleventy.config.mjs")):
        return "eleventy"
    if any((project_dir / f).exists() for f in ("vite.config.ts", "vite.config.js", "vite.config.mjs")):
        return "vite"
    return "github-pages-static"


def detect_site_root(project_dir: Path) -> Path:
    for candidate in ("dist", "out", "_site", "build"):
        p = project_dir / candidate
        if p.is_dir() and any(p.glob("*.html")):
            return p
    if (project_dir / "index.html").is_file() or (project_dir / "index.htm").is_file():
        return project_dir
    for candidate in ("public", "docs"):
        p = project_dir / candidate
        if p.is_dir() and any(p.glob("*.html")):
            return p
    return project_dir


def detect_base_url(project_dir: Path, site_root: Path) -> str:
    for cname_dir in (site_root, project_dir, project_dir / "public", project_dir / "static"):
        cname = cname_dir / "CNAME"
        if cname.is_file():
            domain = cname.read_text(encoding="utf-8", errors="replace").strip().splitlines()[0].strip()
            if domain:
                return domain if domain.startswith("http") else f"https://{domain}"
    for cfg_name in ("astro.config.mjs", "astro.config.ts", "astro.config.js"):
        cfg = project_dir / cfg_name
        if cfg.is_file():
            m = re.search(r"site\s*:\s*['\"](https?://[^'\"]+)['\"]", cfg.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1).rstrip("/")
    for cfg_name in ("hugo.toml", "config.toml"):
        cfg = project_dir / cfg_name
        if cfg.is_file():
            m = re.search(r"baseURL\s*=\s*['\"](https?://[^'\"]+)['\"]", cfg.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1).rstrip("/")
    jekyll_cfg = project_dir / "_config.yml"
    if jekyll_cfg.is_file():
        txt = jekyll_cfg.read_text(encoding="utf-8", errors="replace")
        m_url = re.search(r"^\s*url\s*:\s*['\"]?(https?://[^\s'\"]+)['\"]?", txt, re.MULTILINE)
        m_base = re.search(r"^\s*baseurl\s*:\s*['\"]?([^\s'\"]*)['\"]?", txt, re.MULTILINE)
        if m_url:
            base = m_url.group(1).rstrip("/")
            if m_base and m_base.group(1).strip("/"):
                return f"{base}/{m_base.group(1).strip('/')}"
            return base
    return ""


def collect_html_files(site_root: Path, max_files: int = 200) -> List[Path]:
    files: List[Path] = []
    for root, dirs, filenames in os.walk(site_root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if not fname.lower().endswith((".html", ".htm")):
                continue
            if fname.lower() in ("404.html", "google_site_verification.html"):
                continue
            files.append(Path(root) / fname)
            if len(files) >= max_files:
                return files
    return files


def run_audit(
    project_dir: Path,
    site_root: Optional[Path] = None,
    base_url: str = "",
    trailing_slash: str = "directory",
) -> Dict[str, Any]:
    """Run the 19-check two-tier (Indexing Gate + Score) audit."""
    ssg = detect_ssg(project_dir)
    root = site_root if site_root else detect_site_root(project_dir)
    resolved_base = base_url.rstrip("/") if base_url else detect_base_url(project_dir, root)
    html_files = collect_html_files(root)

    page_reports: List[Dict[str, Any]] = []
    page_canonicals: Dict[str, str] = {}
    patch_plan: List[Dict[str, str]] = []
    notices_2026: List[str] = []

    schema_pages_with_blocks = 0
    schema_invalid_json = 0
    schema_context_errors = 0
    schema_required_errors = 0
    schema_recommended_warnings = 0
    schema_format_errors = 0
    schema_faq_parity_warnings = 0
    schema_dangling_ids = 0

    canon_missing = 0
    canon_duplicate = 0
    canon_non_https_or_rel = 0
    canon_mismatch = 0
    canon_og_mismatch = 0
    canon_noindex_conflict = 0
    canon_pagination_collapse = 0
    canon_hreflang_issues = 0

    for hf in html_files:
        rel_posix = hf.relative_to(root).as_posix()
        is_home = rel_posix in ("index.html", "index.htm")
        html = hf.read_text(encoding="utf-8", errors="replace")
        exp_url = (
            expected_canonical_for_file(rel_posix, resolved_base, trailing_slash=trailing_slash)
            if resolved_base
            else None
        )

        s_res = validate_html_jsonld(html, page_label=rel_posix, expected_canonical=exp_url, is_home=is_home)
        c_res = check_html_canonical(html, expected_url=exp_url, page_label=rel_posix)
        page_canonicals[rel_posix] = c_res["canonical"]
        notices_2026.extend(s_res.get("notices", []))

        if s_res["block_count"] > 0:
            schema_pages_with_blocks += 1
        if s_res["block_count"] > 0 and not s_res["valid_json_all"]:
            schema_invalid_json += 1
            patch_plan.append({"file": rel_posix, "node": "script[type='application/ld+json']", "severity": "GATE_BLOCKER", "fix": "Repair broken JSON-LD syntax and escape </script>."})
        elif s_res["block_count"] == 0:
            patch_plan.append({"file": rel_posix, "node": "head", "severity": "BLOCKER", "fix": "Inject connected @graph JSON-LD structured data."})

        schema_dangling_ids += len(s_res.get("dangling_ids", []))
        for err in s_res["errors"]:
            el = err.lower()
            if "@context" in el:
                schema_context_errors += 1
            elif "absolute" in el or "iso-8601" in el or "datemodified" in el or "iso-4217" in el:
                schema_format_errors += 1
            else:
                schema_required_errors += 1
        for warn in s_res["warnings"]:
            wl = warn.lower()
            if "visible html" in wl:
                schema_faq_parity_warnings += 1
            elif "dangling @id" not in wl:
                schema_recommended_warnings += 1

        for iss in c_res["issues"]:
            code = iss["code"]
            if code in ("CANONICAL_MISSING", "CANONICAL_EMPTY"):
                canon_missing += 1
            elif code == "CANONICAL_DUPLICATE":
                canon_duplicate += 1
            elif code in ("CANONICAL_RELATIVE", "CANONICAL_NOT_HTTPS"):
                canon_non_https_or_rel += 1
            elif code in ("CANONICAL_MISMATCH", "CANONICAL_INDEX_HTML_SUFFIX"):
                canon_mismatch += 1
            elif code == "CANONICAL_OG_URL_MISMATCH":
                canon_og_mismatch += 1
            elif code == "CANONICAL_NOINDEX_CONFLICT":
                canon_noindex_conflict += 1
            elif code == "CANONICAL_PAGINATION_COLLAPSE":
                canon_pagination_collapse += 1
            elif code.startswith("HREFLANG_"):
                canon_hreflang_issues += 1

            patch_plan.append(
                {
                    "file": rel_posix,
                    "node": "head > link[rel='canonical']",
                    "severity": iss["severity"],
                    "fix": f"Set canonical to '{exp_url}'." if exp_url else iss["message"],
                }
            )

        page_reports.append(
            {
                "page": rel_posix,
                "expected_canonical": exp_url or "",
                "canonical": c_res["canonical"],
                "schema_types": s_res["types"],
                "schema_errors": s_res["errors"],
                "schema_warnings": s_res["warnings"],
                "dangling_ids": s_res.get("dangling_ids", []),
                "canonical_issues": c_res["issues"],
            }
        )

    # Sitemap cross-validation
    sitemap_path = root / "sitemap.xml"
    sitemap_locs, sitemap_parse_warns = parse_local_sitemap(sitemap_path)
    sitemap_issues = cross_check_sitemap_vs_canonicals(sitemap_locs, page_canonicals, base_url=resolved_base)
    sitemap_host_split = any(i["code"] == "SITEMAP_CANONICAL_HOST_SPLIT" for i in sitemap_issues)
    sitemap_slash_drift = any(i["code"] == "SITEMAP_CANONICAL_SLASH_DRIFT" for i in sitemap_issues)

    robots_res = audit_robots_txt(root / "robots.txt", base_url=resolved_base)
    total_pages = len(html_files)

    def _chk(cid: str, dim: str, passed: bool, severity: str, detail: str, gate: bool = False) -> Dict[str, Any]:
        return {
            "id": cid,
            "dimension": dim,
            "status": "PASS" if passed else ("GATE_BLOCKER" if gate else severity),
            "gate": gate,
            "detail": detail,
        }

    checks: List[Dict[str, Any]] = [
        # JSON-LD Schema (8 checks, 45% weight)
        _chk("JSONLD_PRESENT", "schema", total_pages > 0 and schema_pages_with_blocks == total_pages, "BLOCKER", f"{schema_pages_with_blocks}/{total_pages} HTML pages contain JSON-LD."),
        _chk("JSONLD_VALID_JSON", "schema", schema_invalid_json == 0, "BLOCKER", "All JSON-LD blocks parse cleanly." if schema_invalid_json == 0 else f"{schema_invalid_json} page(s) have broken JSON-LD syntax.", gate=True),
        _chk("JSONLD_CONTEXT_VALID", "schema", schema_context_errors == 0, "BLOCKER", "All JSON-LD blocks use https://schema.org." if schema_context_errors == 0 else f"{schema_context_errors} @context error(s)."),
        _chk("JSONLD_REQUIRED_FIELDS", "schema", schema_required_errors == 0, "BLOCKER", "All Schema.org entities include required 2026 fields." if schema_required_errors == 0 else f"{schema_required_errors} missing required field(s)."),
        _chk("JSONLD_RECOMMENDED_FIELDS", "schema", schema_recommended_warnings == 0, "WARNING", "Recommended Schema.org fields are populated." if schema_recommended_warnings == 0 else f"{schema_recommended_warnings} missing recommended field(s)."),
        _chk("JSONLD_URL_DATE_CURRENCY", "schema", schema_format_errors == 0, "BLOCKER", "URLs, ISO-8601 date order, and ISO-4217 currencies are valid." if schema_format_errors == 0 else f"{schema_format_errors} URL/date/currency format error(s)."),
        _chk("JSONLD_GRAPH_ID_CLOSURE", "schema", schema_dangling_ids == 0, "WARNING", "All @graph @id references resolve cleanly." if schema_dangling_ids == 0 else f"{schema_dangling_ids} dangling @id reference(s)."),
        _chk("JSONLD_FAQ_VISIBLE_PARITY", "schema", schema_faq_parity_warnings == 0, "WARNING", "FAQPage Q&As match visible (non-hidden) HTML." if schema_faq_parity_warnings == 0 else f"{schema_faq_parity_warnings} FAQ question(s) missing from visible HTML."),
        # Multi-Signal Canonical Integrity (8 checks, 40% weight)
        _chk("CANONICAL_PRESENT", "canonical", total_pages > 0 and canon_missing == 0, "BLOCKER", f"{total_pages - canon_missing}/{total_pages} pages declare <link rel='canonical'>."),
        _chk("CANONICAL_SINGLE", "canonical", canon_duplicate == 0, "BLOCKER", "No duplicate canonical tags." if canon_duplicate == 0 else f"{canon_duplicate} page(s) have multiple canonical tags.", gate=True),
        _chk("CANONICAL_ABSOLUTE_HTTPS", "canonical", canon_non_https_or_rel == 0, "BLOCKER", "All canonicals are absolute https:// URLs." if canon_non_https_or_rel == 0 else f"{canon_non_https_or_rel} relative or http:// canonical(s).", gate=True),
        _chk("CANONICAL_SELF_CONSISTENT", "canonical", canon_mismatch == 0, "BLOCKER" if resolved_base else "WARNING", "All canonicals match expected route URLs." if canon_mismatch == 0 else f"{canon_mismatch} canonical path/host mismatch(es)."),
        _chk("CANONICAL_OG_URL_PARITY", "canonical", canon_og_mismatch == 0, "WARNING", "og:url matches rel=canonical." if canon_og_mismatch == 0 else f"{canon_og_mismatch} og:url mismatch(es)."),
        _chk("CANONICAL_NOINDEX_CONFLICT", "canonical", canon_noindex_conflict == 0, "BLOCKER", "No noindex + conflicting canonical signals." if canon_noindex_conflict == 0 else f"{canon_noindex_conflict} noindex/canonical conflict(s).", gate=True),
        _chk("CANONICAL_PAGINATION_SAFE", "canonical", canon_pagination_collapse == 0, "BLOCKER", "Paginated pages self-canonicalize properly." if canon_pagination_collapse == 0 else f"{canon_pagination_collapse} paginated page(s) collapse to page 1.", gate=True),
        _chk("SITEMAP_AND_HREFLANG_ALIGNMENT", "canonical", not sitemap_host_split and not sitemap_slash_drift and canon_hreflang_issues == 0 and not sitemap_parse_warns, "BLOCKER" if sitemap_host_split else "WARNING", "sitemap.xml and hreflang signals align with canonicals." if (not sitemap_host_split and not sitemap_slash_drift and canon_hreflang_issues == 0 and not sitemap_parse_warns) else "; ".join([i["message"] for i in sitemap_issues] + sitemap_parse_warns + ([f"{canon_hreflang_issues} hreflang issue(s)"] if canon_hreflang_issues else [])), gate=sitemap_host_split),
        # Robots & Crawl Hygiene (3 checks, 15% weight)
        _chk("ROBOTS_TXT_EXISTS", "robots", robots_res["exists"], "BLOCKER", "robots.txt exists at site root." if robots_res["exists"] else "robots.txt is missing at site root."),
        _chk("ROBOTS_NO_ACCIDENTAL_DISALLOW_ALL", "robots", not robots_res["blocks_all"], "BLOCKER", "robots.txt does not block all crawlers." if not robots_res["blocks_all"] else "FATAL: robots.txt has 'User-agent: *' + 'Disallow: /'.", gate=True),
        _chk("ROBOTS_SITEMAP_DECLARED", "robots", bool(robots_res["sitemaps"]), "WARNING", f"Declared Sitemap: {robots_res['sitemaps'][0]}" if robots_res["sitemaps"] else "robots.txt is missing a Sitemap directive."),
    ]

    def _dim_score(dim: str) -> int:
        dim_checks = [c for c in checks if c["dimension"] == dim]
        earned = sum(1.0 if c["status"] == "PASS" else (0.5 if c["status"] == "WARNING" else 0.0) for c in dim_checks)
        return round((earned / len(dim_checks)) * 100)

    schema_score = _dim_score("schema")
    canonical_score = _dim_score("canonical")
    robots_score = _dim_score("robots")
    raw_overall = round(schema_score * 0.45 + canonical_score * 0.40 + robots_score * 0.15)

    gate_blockers = [c for c in checks if c["status"] == "GATE_BLOCKER"]
    indexing_gate = "INDEXING_BLOCKED" if gate_blockers else "PASS"
    overall_score = min(raw_overall, 40) if indexing_gate == "INDEXING_BLOCKED" else raw_overall

    blockers = [c for c in checks if c["status"] in ("BLOCKER", "GATE_BLOCKER")]
    warnings = [c for c in checks if c["status"] == "WARNING"]

    return {
        "version": "2.0.0",
        "ssg": ssg,
        "site_root": str(root),
        "base_url": resolved_base,
        "pages_scanned": total_pages,
        "indexing_gate": indexing_gate,
        "scores": {
            "overall": overall_score,
            "raw_overall": raw_overall,
            "schema_45pct": schema_score,
            "canonical_40pct": canonical_score,
            "robots_15pct": robots_score,
        },
        "summary": {
            "gate_blockers": len(gate_blockers),
            "blockers": len(blockers),
            "warnings": len(warnings),
            "passed": len(checks) - len(blockers) - len(warnings),
            "total_checks": len(checks),
        },
        "checks": checks,
        "notices_2026": sorted(set(notices_2026)),
        "patch_plan": patch_plan[:50],
        "robots": robots_res,
        "sitemap": {"exists": sitemap_path.is_file(), "url_count": len(sitemap_locs), "issues": sitemap_issues},
        "pages": page_reports,
        "persistence_hint": SSG_PERSISTENCE.get(ssg, SSG_PERSISTENCE["github-pages-static"]),
    }


def apply_fixes(
    project_dir: Path,
    site_root: Optional[Path],
    base_url: str,
    trailing_slash: str = "directory",
    robots_preset: str = "standard",
    dry_run: bool = False,
    patch_build_output: bool = False,
) -> Dict[str, Any]:
    """Deterministically repair canonicals, existing/missing JSON-LD @graph, and robots.txt.

    Refuses to silently patch ephemeral SSG build outputs (dist/, out/, _site/, build/)
    unless patch_build_output=True; writes persistent robots.txt to SSG static/public dir.
    """
    ssg = detect_ssg(project_dir)
    root = site_root if site_root else detect_site_root(project_dir)
    resolved_base = base_url.rstrip("/") if base_url else detect_base_url(project_dir, root)
    if not resolved_base:
        return {
            "ok": False,
            "error": "Could not auto-detect base URL (no CNAME or SSG config found). Pass --base-url https://example.com.",
        }

    is_ephemeral_build = ssg != "github-pages-static" and root.resolve() != project_dir.resolve()
    actions: List[Dict[str, str]] = []

    # Always persist robots.txt into SSG source static dir (public/ or static/) so builds keep it
    static_sub = SSG_STATIC_DIR.get(ssg, ".")
    persistent_robots_dir = (project_dir / static_sub) if static_sub != "." else root
    robots_targets = [root / "robots.txt"]
    if persistent_robots_dir.is_dir() and persistent_robots_dir.resolve() != root.resolve():
        robots_targets.append(persistent_robots_dir / "robots.txt")

    if is_ephemeral_build and not patch_build_output:
        # Write persistent robots.txt to source static dir, and return source-level guidance instead of ephemeral dist/ edits
        for r_target in robots_targets:
            r_audit = audit_robots_txt(r_target, base_url=resolved_base)
            if not r_audit["exists"] or r_audit["blocks_all"] or not r_audit["sitemaps"]:
                rel_r = r_target.relative_to(project_dir).as_posix() if project_dir in r_target.parents else r_target.name
                actions.append(
                    {
                        "file": rel_r,
                        "action": "write_robots_txt",
                        "detail": f"Persisted robots.txt (preset={robots_preset}) in source/static directory.",
                    }
                )
                if not dry_run:
                    r_target.write_text(generate_robots_txt(resolved_base, preset=robots_preset), encoding="utf-8")
        return {
            "ok": True,
            "dry_run": dry_run,
            "ssg_source_guard": True,
            "ssg": ssg,
            "base_url": resolved_base,
            "message": (
                f"Detected {ssg} build directory ({root.name}/). Skipped patching ephemeral HTML so your next build "
                "does not wipe fixes. Wire canonical + JSON-LD into your source layout (or pass --patch-build-output for CI post-build)."
            ),
            "persistence_hint": SSG_PERSISTENCE.get(ssg, ""),
            "actions_count": len(actions),
            "actions": actions,
        }

    # Direct static HTML patching (github-pages-static or explicit --patch-build-output)
    skipped_canonicals: List[str] = []
    for hf in collect_html_files(root):
        rel_posix = hf.relative_to(root).as_posix()
        is_home = rel_posix in ("index.html", "index.htm")
        html = hf.read_text(encoding="utf-8", errors="replace")
        updated = html
        exp_url = expected_canonical_for_file(rel_posix, resolved_base, trailing_slash=trailing_slash)

        c_res = check_html_canonical(updated, expected_url=exp_url, page_label=rel_posix)
        if any(
            i["code"] in ("CANONICAL_MISSING", "CANONICAL_EMPTY", "CANONICAL_DUPLICATE", "CANONICAL_RELATIVE", "CANONICAL_NOT_HTTPS", "CANONICAL_MISMATCH", "CANONICAL_INDEX_HTML_SUFFIX", "CANONICAL_PAGINATION_COLLAPSE")
            for i in c_res["issues"]
        ):
            patched = fix_html_canonical(updated, exp_url)
            if patched == updated:
                skipped_canonicals.append(rel_posix)
            else:
                updated = patched
                actions.append({"file": rel_posix, "action": "fix_canonical", "detail": f"Set canonical to '{exp_url}'"})

        updated, jsonld_action = repair_or_inject_jsonld(updated, page_url=exp_url, base_url=resolved_base, is_home=is_home)
        if jsonld_action:
            actions.append({"file": rel_posix, "action": "repair_or_inject_jsonld", "detail": jsonld_action})

        if updated != html and not dry_run:
            hf.write_text(updated, encoding="utf-8")

    for r_target in robots_targets:
        r_audit = audit_robots_txt(r_target, base_url=resolved_base)
        if not r_audit["exists"] or r_audit["blocks_all"] or not r_audit["sitemaps"]:
            rel_r = r_target.name if r_target.parent == root else str(r_target)
            actions.append(
                {
                    "file": rel_r,
                    "action": "write_robots_txt",
                    "detail": f"Generated robots.txt (preset={robots_preset}) with Sitemap: {resolved_base}/sitemap.xml",
                }
            )
            if not dry_run:
                r_target.write_text(generate_robots_txt(resolved_base, preset=robots_preset), encoding="utf-8")

    return {
        "ok": True,
        "dry_run": dry_run,
        "ssg_source_guard": False,
        "skipped_canonicals": skipped_canonicals,
        "base_url": resolved_base,
        "actions_count": len(actions),
        "actions": actions,
    }


def check_live_url(url: str) -> Dict[str, Any]:
    canon = check_live_canonical(url)
    schema_res: Dict[str, Any] = {}
    try:
        req = urllib.request.Request(
            canon.get("final_url") or url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="replace")
            schema_res = validate_html_jsonld(html, page_label=url, expected_canonical=canon.get("final_url"))
    except Exception as exc:
        schema_res = {"error": str(exc)}
    return {"url": url, "canonical": canon, "jsonld": schema_res}


def run_demo() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jsonld_schema_v2_demo_"))
    try:
        (tmp / "CNAME").write_text("demo-static.dev\n", encoding="utf-8")
        (tmp / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
        (tmp / "index.html").write_text(
            "<!doctype html><html><head><title>Demo Static Tool</title>"
            "<meta name='description' content='Fast local static site utility.' />"
            "<link rel='canonical' href='/index.html' />"
            "<link rel='canonical' href='http://demo-static.dev/index.html' />"
            "<script type='application/ld+json'>{\"@context\":\"http://schema.org\",\"@type\":\"WebSite\",\"name\":\"Demo\",}</script>"
            "</head><body><h1>Demo Static Tool</h1>"
            "<h2>How fast is this static SEO engine?</h2>"
            "<p>It runs locally in milliseconds with zero API keys.</p>"
            "</body></html>",
            encoding="utf-8",
        )
        (tmp / "docs").mkdir()
        (tmp / "docs" / "index.html").write_text(
            "<!doctype html><html><head><title>Docs | Demo Static Tool</title>"
            "<meta name='description' content='Setup guide.' />"
            "</head><body><h1>Docs</h1><p>Install and run.</p></body></html>",
            encoding="utf-8",
        )

        before = run_audit(tmp)
        fix_res = apply_fixes(tmp, site_root=tmp, base_url="https://demo-static.dev", robots_preset="saas-oss")
        after = run_audit(tmp)
        second_fix = apply_fixes(tmp, site_root=tmp, base_url="https://demo-static.dev", robots_preset="saas-oss")

        print("=== json-ld-schema-skill v2.0 DEMO (Before -> After) ===")
        print(f"BEFORE: Gate={before['indexing_gate']} | Score {before['scores']['overall']}/100 (raw {before['scores']['raw_overall']}) | Gate Blockers: {before['summary']['gate_blockers']}")
        print(f"FIXES APPLIED ({fix_res['actions_count']}):")
        for act in fix_res["actions"]:
            print(f"  - [{act['action']}] {act['file']}: {act['detail']}")
        print(f"AFTER:  Gate={after['indexing_gate']} | Score {after['scores']['overall']}/100 | Blockers: {after['summary']['blockers']}")
        print(f"IDEMPOTENCY CHECK (2nd --fix): {second_fix['actions_count']} changes (0 = strictly idempotent)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


SCHEMA_TYPE_ALIASES = {
    "faqpage": "faq",
    "softwareapplication": "software",
    "webapplication": "webapp",
    "breadcrumblist": "breadcrumb",
    "techarticle": "article",
    "newsarticle": "article",
}


def handle_generate_schema(args: argparse.Namespace) -> None:
    raw_type = args.generate_schema.strip().lower()
    stype = SCHEMA_TYPE_ALIASES.get(raw_type, raw_type)
    url = args.url or args.base_url or "https://example.com/"
    title = args.title or "Example Page"
    desc = args.description or ""

    if stype == "faq":
        pairs: List[Tuple[str, str]] = []
        for item in args.qa or []:
            if "|" in item:
                q, a = item.split("|", 1)
                pairs.append((q.strip(), a.strip()))
        if not pairs:
            pairs = [
                ("What does this tool do?", "It generates and validates JSON-LD structured data locally."),
                ("Does it require WordPress?", "No, it works on any static site such as GitHub Pages, Astro, or Next.js."),
            ]
        entity = build_faqpage(pairs, url=url, name=title)
    elif stype in ("article", "blogposting"):
        entity = build_article(
            headline=title,
            url=url,
            author_name=args.author or "Author Name",
            description=desc,
            image=args.image or "",
            publisher_name=args.publisher or "",
            article_type="BlogPosting" if stype == "blogposting" else "Article",
        )
    elif stype in ("software", "webapp"):
        entity = build_software_application(
            name=title,
            url=url,
            category=args.category or "DeveloperApplication",
            price=args.price or "0",
            currency=args.currency or "USD",
            description=desc,
            app_type="WebApplication" if stype == "webapp" else "SoftwareApplication",
        )
    elif stype == "product":
        entity = build_product(name=title, url=url, price=args.price or "29.00", currency=args.currency or "USD", description=desc, image=args.image or "", brand=args.brand or "")
    elif stype == "organization":
        entity = build_organization(name=title, url=url, logo=args.image or "")
    elif stype == "website":
        entity = build_website(name=title, url=url, description=desc)
    elif stype in ("profile", "profilepage"):
        entity = build_profile_page(name=args.author or title, url=url, job_title=desc)
    elif stype == "person":
        entity = build_person(name=args.author or title, url=url, job_title=desc)
    elif stype == "breadcrumb":
        entity = build_breadcrumb_from_url(page_url=url, base_url=args.base_url or url, page_title=title)
    elif stype == "howto":
        steps = args.step or ["Run the audit command", "Apply source-level fixes", "Deploy your static site"]
        entity = build_howto(name=title, steps=steps, description=desc, url=url)
    else:
        print(f"Unsupported schema type: {stype}", file=sys.stderr)
        sys.exit(2)

    payload = {"@context": SCHEMA_CONTEXT, **entity}
    print(json.dumps(payload, indent=2, ensure_ascii=False) if args.raw_json else wrap_in_script_tag(payload))


def print_human_audit(report: Dict[str, Any]) -> None:
    s = report["scores"]
    sm = report["summary"]
    print(f"CanonLD v{report['version']} | SSG: {report['ssg']} | Root: {report['site_root']}")
    print(f"Base URL: {report['base_url'] or '(auto-detect failed)'} | Pages Scanned: {report['pages_scanned']}")
    print(
        f"Indexing Gate: [{report['indexing_gate']}] | Overall Score: {s['overall']}/100 "
        f"(Schema: {s['schema_45pct']} | Canonical: {s['canonical_40pct']} | Robots: {s['robots_15pct']})"
    )
    print(f"Checks: {sm['passed']} PASS, {sm['warnings']} WARNING, {sm['blockers']} BLOCKER ({sm['gate_blockers']} GATE_BLOCKER)\n")
    for chk in report["checks"]:
        print(f"  [{chk['status']:12s}] {chk['id']}: {chk['detail']}")
    if report["notices_2026"]:
        print("\n2026 Google Rich Results Notes:")
        for n in report["notices_2026"]:
            print(f"  - {n}")
    print(f"\nSSG Persistence Hint: {report['persistence_hint']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="CanonLD v2.0 — Zero-dependency JSON-LD, Canonical & Robots.txt Engine for Static Sites.")
    parser.add_argument("--root", default="", help="Static HTML directory (auto-detected if omitted).")
    parser.add_argument("--project", default=".", help="Project root directory (default: current directory).")
    parser.add_argument("--base-url", default="", help="Canonical site base URL (e.g. https://example.com).")
    parser.add_argument("--trailing-slash", choices=("directory", "always", "never"), default="directory")
    parser.add_argument("--json", action="store_true", help="Emit actionable JSON audit contract.")
    parser.add_argument("--ci", action="store_true", help="Exit with code 1 if indexing_gate is INDEXING_BLOCKED or blockers > 0.")
    parser.add_argument("--badge", default="", help="Write a self-hosted flat SVG score badge to this path.")
    parser.add_argument("--fix", action="store_true", help="Repair canonicals, broken/missing JSON-LD, and robots.txt.")
    parser.add_argument("--patch-build-output", action="store_true", help="Allow --fix to patch ephemeral SSG build dirs (for CI post-build).")
    parser.add_argument("--dry-run", action="store_true", help="Preview --fix changes without modifying files.")
    parser.add_argument("--robots-preset", choices=("standard", "saas-oss", "publisher", "staging"), default="standard")
    parser.add_argument("--generate-robots", action="store_true", help="Print generated robots.txt to stdout.")
    parser.add_argument("--generate-schema", default="", help="Generate JSON-LD: faq, article, blogposting, software, webapp, product, organization, website, profile, person, breadcrumb, howto.")
    parser.add_argument("--title", "--name", dest="title", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--description", default="")
    parser.add_argument("--author", default="")
    parser.add_argument("--publisher", default="")
    parser.add_argument("--image", default="")
    parser.add_argument("--price", default="")
    parser.add_argument("--currency", default="USD")
    parser.add_argument("--category", default="DeveloperApplication")
    parser.add_argument("--brand", default="")
    parser.add_argument("--qa", action="append")
    parser.add_argument("--step", action="append")
    parser.add_argument("--raw-json", action="store_true")
    parser.add_argument("--check-canonical", default="", help="Check a live URL or local HTML file.")
    parser.add_argument("--check-live", default="", help="Run live canonical + redirect chain + JSON-LD audit.")
    parser.add_argument("--demo", action="store_true", help="Run instant self-contained Before -> After demo.")
    args = parser.parse_args()

    if args.demo:
        run_demo()
        return
    if args.generate_schema:
        handle_generate_schema(args)
        return
    if args.generate_robots:
        base = args.base_url or detect_base_url(Path(args.project).resolve(), Path(args.root or args.project).resolve()) or "https://example.com"
        print(generate_robots_txt(base, preset=args.robots_preset))
        return
    if args.check_canonical:
        target = args.check_canonical
        if target.startswith(("http://", "https://")):
            res = check_live_canonical(target)
        else:
            p = Path(target)
            if not p.exists():
                print(f"ERROR: File or directory not found: {target}", file=sys.stderr)
                sys.exit(2)
            if p.is_dir():
                html_files = sorted(f for f in p.rglob("*.html") if not any(part in {"node_modules", ".git", ".next", "dist"} for part in f.parts))
                base = (args.base_url or args.url or "").rstrip("/")
                results = []
                total_issues = 0
                for hf in html_files:
                    rel = hf.relative_to(p).as_posix()
                    exp = None
                    if base:
                        if rel == "index.html":
                            exp = base + "/"
                        elif rel.endswith("/index.html"):
                            exp = f"{base}/{rel[:-10]}"
                        else:
                            exp = f"{base}/{rel}"
                    r_item = check_html_canonical(hf.read_text(encoding="utf-8", errors="replace"), expected_url=exp, page_label=rel)
                    total_issues += len(r_item.get("issues", []))
                    results.append(r_item)
                res = {"mode": "directory", "root": str(p.resolve()), "pages_checked": len(results), "issues_total": total_issues, "results": results}
            else:
                res = check_html_canonical(p.read_text(encoding="utf-8", errors="replace"), expected_url=args.url or None, page_label=target)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    if args.check_live:
        print(json.dumps(check_live_url(args.check_live), indent=2, ensure_ascii=False))
        return

    project_dir = Path(args.project).resolve()
    site_root = Path(args.root).resolve() if args.root else None

    if args.fix:
        fix_out = apply_fixes(
            project_dir=project_dir,
            site_root=site_root,
            base_url=args.base_url,
            trailing_slash=args.trailing_slash,
            robots_preset=args.robots_preset,
            dry_run=args.dry_run,
            patch_build_output=args.patch_build_output,
        )
        if args.json:
            print(json.dumps(fix_out, indent=2, ensure_ascii=False))
        else:
            if not fix_out.get("ok"):
                print(f"ERROR: {fix_out.get('error')}", file=sys.stderr)
                sys.exit(1)
            mode = "DRY-RUN" if args.dry_run else "APPLIED"
            print(f"[{mode}] {fix_out['actions_count']} change(s) for {fix_out['base_url']}:")
            if fix_out.get("ssg_source_guard"):
                print(f"  NOTE: {fix_out['message']}")
            for path in fix_out.get("skipped_canonicals", []):
                print(f"  NOTE: Skipped canonical for {path} (no safe insertion point in <head>).")
            for a in fix_out["actions"]:
                print(f"  - [{a['action']}] {a['file']}: {a['detail']}")
        return

    report = run_audit(project_dir=project_dir, site_root=site_root, base_url=args.base_url, trailing_slash=args.trailing_slash)
    if args.badge:
        write_badge_svg(Path(args.badge), score=report["scores"]["overall"], indexing_gate=report["indexing_gate"])
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_human_audit(report)
    if args.ci and (report["indexing_gate"] == "INDEXING_BLOCKED" or report["summary"]["blockers"] > 0):
        sys.exit(1)


if __name__ == "__main__":
    main()
