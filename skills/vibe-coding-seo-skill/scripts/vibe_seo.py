#!/usr/bin/env python3
"""Unified CLI for vibe-coding-seo-skill (audit, dry-run preview, auto-fix, live bot probe)."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from audit_vibe_seo import audit_project
from fix_vibe_seo import fix_project


def print_human_report(report: Dict[str, Any]) -> None:
    s = report["summary"]
    print(f"Vibe Coding SEO Audit | Platform: {report['platform']} | Score: {s['score']}/100")
    print(f"Root: {report['root']}")
    print(f"Base URL: {report.get('base_url') or '(not detected)'}")
    print(f"Routes ({len(report['routes']['public_routes'])} public): {', '.join(report['routes']['public_routes'][:10])}")
    print(f"Summary: {s['passed']} PASS | {s['blockers']} BLOCKERS | {s['polish_warnings']} POLISH")
    print("")

    blockers = [c for c in report["checks"] if c["tier"] == "BLOCKER" and c["status"] == "FAIL"]
    polish = [c for c in report["checks"] if c["tier"] == "POLISH" and c["status"] == "WARN"]

    if blockers:
        print("BLOCKERS (Fix first):")
        for c in blockers:
            print(f"  [FAIL] {c['id']}: {c['message']}")
            if c.get("fix_hint"):
                print(f"         -> {c['fix_hint']}")
        print("")

    if polish:
        print("POLISH (Recommended):")
        for c in polish:
            print(f"  [WARN] {c['id']}: {c['message']}")
            if c.get("fix_hint"):
                print(f"         -> {c['fix_hint']}")
        print("")

    if not blockers and not polish:
        print("All 18 checks passed.")

    if "live_probe" in report:
        lp = report["live_probe"]
        print(f"Live Bot Probe ({lp['url']}):")
        for agent, info in lp.get("agents", {}).items():
            if "error" in info:
                print(f"  {agent}: ERROR ({info['error']})")
            else:
                state = "WAF_BLOCKED" if info.get("waf_blocked") else ("EMPTY_SPA_SHELL" if info.get("empty_root_shell") else "RENDERED_HTML")
                print(
                    f"  {agent}: HTTP {info.get('status')} | {info.get('bytes', 0)}B | "
                    f"words={info.get('visible_words', 0)} | {state} | h1={info.get('has_h1')} | title='{info.get('title', '')[:40]}'"
                )
        print(f"  Verdict: {lp.get('verdict')}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit and auto-fix SEO issues in vibe-coded apps (Lovable, Bolt.new, v0, Replit, Cursor)."
    )
    parser.add_argument("--root", default=".", help="Project root directory (default: current directory)")
    parser.add_argument("--base-url", default=None, help="Canonical production URL (e.g. https://example.com)")
    parser.add_argument("--fix", action="store_true", help="Apply deterministic SEO fixes to public/ and index.html")
    parser.add_argument("--dry-run", action="store_true", help="Preview fixes without writing files (use with --fix)")
    parser.add_argument("--gsc-token", default=None, help="Google Search Console verification token to inject")
    parser.add_argument("--check-live", default=None, help="Live URL to probe with browser, Googlebot, GPTBot, PerplexityBot, Twitterbot")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        print(f"Error: directory not found: {root}", file=sys.stderr)
        return 2

    if args.fix:
        result = fix_project(
            root=root,
            base_url_override=args.base_url,
            dry_run=args.dry_run,
            gsc_token=args.gsc_token,
        )
        if args.as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"Fix status: {result['status']}")
            if result.get("message"):
                print(result["message"])
            for act in result.get("actions", []):
                print(f"  - {act['file']}: {act['action']}")
            if "post_audit" in result:
                print("")
                print_human_report(result["post_audit"])
        return 0 if result["status"] in ("applied", "dry_run") else 1

    report = audit_project(root=root, base_url_override=args.base_url, live_url=args.check_live)
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_human_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
