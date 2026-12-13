#!/usr/bin/env python3
"""Zero-argument unified CLI for github-pages-seo-skill v0.3.

Usage:
  python scripts/gh_pages_seo.py               # Auto-detect site root & audit (BLOCKERS -> POLISH)
  python scripts/gh_pages_seo.py --fix         # Auto-fix all technical blockers & show Before -> After
  python scripts/gh_pages_seo.py --fix --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from audit_gh_pages_seo import (
    auto_detect_site_root,
    format_tiered_report,
    infer_base_url,
    normalize_base_url,
    run_audit,
)
from fix_gh_pages_seo import (
    create_redirect_stub,
    ensure_nojekyll,
    fix_canonicals,
    fix_robots_txt,
    generate_sitemap,
    inject_gsc_token,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Zero-friction GitHub Pages SEO audit & auto-fix CLI."
    )
    parser.add_argument("--root", default=None, help="Published site directory (auto-detects docs/, dist/, _site/, out/, public/, .).")
    parser.add_argument("--base-url", default=None, help="Canonical HTTPS base URL (auto-detects from CNAME or git remote).")
    parser.add_argument("--fix", action="store_true", help="Auto-fix sitemap.xml, robots.txt, .nojekyll, and canonical tags.")
    parser.add_argument("--dry-run", action="store_true", help="Preview --fix changes without modifying files.")
    parser.add_argument("--gsc-token", default=None, help="Inject Google Search Console verification meta tag into index.html.")
    parser.add_argument("--redirect", action="append", default=[], help="Create static redirect stub: old.html=https://domain.com/new/")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON.")
    parser.add_argument("--check-live", action="store_true", help="Probe live deployed URL headers and sitemap.")
    parser.add_argument("--fail-under", type=int, default=None, help="Exit with code 1 if score is below threshold.")
    args = parser.parse_args()

    site_root = Path(args.root).resolve() if args.root else auto_detect_site_root(Path("."))
    inferred, _ = infer_base_url(site_root)
    effective_base = normalize_base_url(args.base_url) if args.base_url else inferred

    try:
        before = run_audit(site_root, base_url=effective_base, check_live=args.check_live)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not args.fix and not args.gsc_token and not args.redirect:
        if args.as_json:
            print(json.dumps(before, indent=2, ensure_ascii=False))
        else:
            print(format_tiered_report(before))
            if before["summary"]["fail"] > 0:
                print("\nNext step: Run `python scripts/gh_pages_seo.py --fix` to resolve technical blockers automatically.")
        if args.fail_under is not None and int(before["score"]) < args.fail_under:
            return 1
        return 0

    if not effective_base and args.fix:
        print("Error: Could not infer canonical base URL. Pass --base-url https://yourdomain.com", file=sys.stderr)
        return 2

    actions = []
    if args.fix:
        actions.append(generate_sitemap(site_root, effective_base, args.dry_run))
        actions.append(fix_robots_txt(site_root, effective_base, args.dry_run))
        actions.append(ensure_nojekyll(site_root, force=False, dry_run=args.dry_run))
        actions.append(fix_canonicals(site_root, effective_base, rewrite_existing=True, dry_run=args.dry_run))
    if args.gsc_token:
        actions.append(inject_gsc_token(site_root, args.gsc_token, args.dry_run))
    for mapping in args.redirect:
        actions.append(create_redirect_stub(site_root, mapping, args.dry_run))

    after = before if args.dry_run else run_audit(site_root, base_url=effective_base, check_live=False)

    if args.as_json:
        print(
            json.dumps(
                {
                    "dry_run": args.dry_run,
                    "before_score": before["score"],
                    "after_score": after["score"],
                    "actions": actions,
                    "after": after,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        tag = "[DRY-RUN] " if args.dry_run else ""
        print(f"{tag}GitHub Pages SEO Fix Summary: {before['score']}/100 ({before['grade']}) -> {after['score']}/100 ({after['grade']})")
        for act in actions:
            print(f"  - {act['action']}: {json.dumps(act)}")
        if not args.dry_run:
            print("")
            print(format_tiered_report(after))

    if args.fail_under is not None and int(after["score"]) < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
