#!/usr/bin/env python3
"""Zero-API-key unified CLI for llms-txt-geo-skill (v0.2).

Two-verb simplicity:
  python scripts/llms_geo.py          # Audit (Dual-Dimension: AI Search 60% + Agentic Docs 40%)
  python scripts/llms_geo.py --fix    # One-command fix (llms.txt v2.1 + robots.txt + link tags)

Power options:
  --policy saas-oss|publisher         # Business-model-aware 2026 AI crawler policy
  --full / --md-companions            # Also build llms-full.txt & per-page .md companions
  --skeleton-json                     # Export compact page skeletons for $0 host-AI refinement
  --check-live                        # Multi-bot WAF/403 + SPA catch-all + Markdown-for-Agents probe
  --badge geo-badge.svg               # Generate README-ready AI GEO Score SVG badge
  --demo                              # Run instant zero-setup Before -> After showcase
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from audit_ai_geo import format_tiered_report, run_audit
from badge_svg import write_geo_badge
from fix_robots_ai import fix_robots_ai
from generate_llms_txt import export_site_skeleton, generate_llms_files, inject_discoverability_links
from html_extract import auto_detect_site_root, infer_base_url, normalize_base_url


def _run_demo() -> int:
    """Run a self-contained Before -> After demo on a temporary GitHub Pages site."""
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / "docs"
        site.mkdir()
        (site / "CNAME").write_text("demo-docs.example.dev\n", encoding="utf-8")
        (site / "robots.txt").write_text(
            "User-agent: *\nAllow: /\n\nUser-agent: OAI-SearchBot\nDisallow: /\n",
            encoding="utf-8",
        )
        (site / "index.html").write_text(
            """<!doctype html>
<html><head>
<title>PulseCLI - Local Static Docs Engine</title>
<meta name="description" content="PulseCLI compiles Markdown into static sites with zero runtime overhead.">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"SoftwareApplication","name":"PulseCLI","dateModified":"2026-12-01"}</script>
</head><body>
<div class="sidebar">Navigation link 1 Navigation link 2 Navigation link 3</div>
<main><h1>PulseCLI</h1><time datetime="2026-12-01">Dec 2026</time>
<h2>Overview</h2><p>PulseCLI builds clean HTML and Markdown docs for GitHub Pages and developer teams.</p>
<h2>Quickstart</h2><pre><code class="language-bash">npx pulsecli init</code></pre></main>
<div class="cookie-banner">We use cookies to track everything.</div>
</body></html>""",
            encoding="utf-8",
        )
        before = run_audit(site, base_url="https://demo-docs.example.dev")
        generate_llms_files(site, "https://demo-docs.example.dev", include_full=True, include_md_companions=True)
        inject_discoverability_links(site, "https://demo-docs.example.dev", include_md_alternate=True)
        fix_robots_ai(site, "https://demo-docs.example.dev", policy=before["recommended_policy"])
        (site / ".nojekyll").write_text("", encoding="utf-8")
        after = run_audit(site, base_url="https://demo-docs.example.dev")

        print("=== llms-txt-geo-skill v0.2 LIVE DEMO (Zero API Key) ===")
        print(
            f"Before -> After: {before['score']}/100 ({before['grade']}) -> {after['score']}/100 ({after['grade']}) "
            f"| AI Search: {before['scores']['ai_search']}->{after['scores']['ai_search']} "
            f"| Agentic Docs: {before['scores']['agentic_docs']}->{after['scores']['agentic_docs']}"
        )
        print("")
        print(format_tiered_report(after))
        print("\n--- Generated llms.txt (v2.1) ---")
        print((site / "llms.txt").read_text(encoding="utf-8").strip())
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Zero-API-key llms.txt v2.1 generator & 2026 Dual-Dimension AI GEO auditor (v0.2)."
    )
    parser.add_argument("--root", default=None, help="Static site directory (auto-detects dist/, build/, out/, _site/, site/, public/, docs/, .).")
    parser.add_argument("--base-url", default=None, help="Canonical HTTPS base URL (auto-detects from CNAME, canonical tag, or git remote).")
    parser.add_argument("--title", default=None, help="Override H1 project/site title in llms.txt.")
    parser.add_argument("--summary", default=None, help="Override top blockquote summary in llms.txt.")
    parser.add_argument("--fix", "--fix-all", action="store_true", dest="fix_all", help="One-command fix: generate llms.txt v2.1, inject link tags, and apply AI crawler policy.")
    parser.add_argument("--generate", action="store_true", help="Generate spec-compliant llms.txt (v2.1) locally.")
    parser.add_argument("--full", action="store_true", help="Also generate concatenated llms-full.txt companion.")
    parser.add_argument("--md-companions", action="store_true", help="Also generate per-page .md files and link them in llms.txt.")
    parser.add_argument("--inject-links", action="store_true", help="Inject <link rel='describedby'> (and markdown alternate) into HTML <head>.")
    parser.add_argument(
        "--policy",
        "--fix-robots",
        dest="policy",
        choices=["saas-oss", "publisher", "allow-all", "search-only"],
        default=None,
        help="2026 AI crawler policy: 'saas-oss' (allow search + training) or 'publisher' (allow search, block training).",
    )
    parser.add_argument("--skeleton-json", action="store_true", help="Export compact page skeletons as JSON for zero-API-key host-AI description refinement.")
    parser.add_argument("--badge", default=None, help="Write a README-ready AI GEO Score SVG badge to this path.")
    parser.add_argument("--demo", action="store_true", help="Run a zero-setup self-contained Before -> After demo.")
    parser.add_argument("--dry-run", action="store_true", help="Preview file writes without modifying disk.")
    parser.add_argument("--check-live", action="store_true", help="Multi-bot live probe (OAI-SearchBot/Claude-SearchBot/PerplexityBot/Googlebot + /llms.txt).")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output.")
    parser.add_argument("--fail-under", type=int, default=None, help="Exit with code 1 if overall score is below threshold (CI gate).")
    args = parser.parse_args()

    if args.demo:
        return _run_demo()

    site_root = Path(args.root).resolve() if args.root else auto_detect_site_root(Path("."))
    inferred, _ = infer_base_url(site_root)
    effective_base = normalize_base_url(args.base_url) if args.base_url else inferred

    if args.skeleton_json:
        print(json.dumps(export_site_skeleton(site_root, effective_base), indent=2, ensure_ascii=False))
        return 0

    try:
        before = run_audit(site_root, base_url=effective_base, check_live=args.check_live)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    do_generate = args.generate or args.fix_all or args.full or args.md_companions
    do_inject = args.inject_links or args.fix_all
    robots_policy = args.policy or (before["recommended_policy"] if args.fix_all else None)

    if not do_generate and not do_inject and not robots_policy and not args.badge:
        if args.as_json:
            print(json.dumps(before, indent=2, ensure_ascii=False))
        else:
            print(format_tiered_report(before))
            if before["summary"]["fail"] > 0:
                print(f"\nNext step: Run `python scripts/llms_geo.py --fix --dry-run` (recommended policy: {before['recommended_policy']}).")
        if args.fail_under is not None and int(before["score"]) < args.fail_under:
            return 1
        return 0

    actions: List[Dict[str, Any]] = []
    if do_generate:
        actions.append(
            generate_llms_files(
                site_root=site_root,
                base_url=effective_base,
                site_title=args.title,
                site_summary=args.summary,
                include_full=args.full,
                include_md_companions=args.md_companions,
                dry_run=args.dry_run,
            )
        )
    if do_inject:
        actions.append(
            inject_discoverability_links(
                site_root=site_root,
                base_url=effective_base,
                include_md_alternate=args.md_companions,
                dry_run=args.dry_run,
            )
        )
    if robots_policy:
        actions.append(
            fix_robots_ai(
                site_root=site_root,
                base_url=effective_base,
                policy=robots_policy,
                dry_run=args.dry_run,
            )
        )

    after = before if args.dry_run else run_audit(site_root, base_url=effective_base, check_live=False)

    if args.badge:
        actions.append(write_geo_badge(Path(args.badge), after["score"], after["grade"], dry_run=args.dry_run))

    if args.as_json:
        print(
            json.dumps(
                {
                    "dry_run": args.dry_run,
                    "before_scores": before["scores"],
                    "after_scores": after["scores"],
                    "actions": actions,
                    "after": after,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        tag = "[DRY-RUN] " if args.dry_run else ""
        bs, as_ = before["scores"], after["scores"]
        print(
            f"{tag}AI GEO Fix Summary: {bs['overall']}/100 ({bs['grade']}) -> {as_['overall']}/100 ({as_['grade']}) "
            f"[AI Search {bs['ai_search']}->{as_['ai_search']} | Agentic Docs {bs['agentic_docs']}->{as_['agentic_docs']}]"
        )
        for act in actions:
            print(f"  - {act['action']}: {json.dumps(act, ensure_ascii=False)}")
        if not args.dry_run:
            print("")
            print(format_tiered_report(after))

    if args.fail_under is not None and int(after["score"]) < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
