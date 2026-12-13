#!/usr/bin/env python3
"""Reproducible Before/After Demo for github-pages-seo-skill v0.3."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
CLI_SCRIPT = SCRIPTS_DIR / "gh_pages_seo.py"

SUBSTANTIVE_PARAGRAPH = (
    "Static sites hosted on GitHub Pages deliver fast global performance, free HTTPS certificates, "
    "and seamless Git-based publishing directly from your repository. However, GitHub Pages lacks "
    "server-side 301 redirect rules, does not automatically generate a sitemap.xml for non-Jekyll "
    "frameworks such as Vite, Astro, React, or Next.js static exports, and strips underscore-prefixed "
    "asset directories unless a .nojekyll file is present at the published root. When migrating from "
    "a default username.github.io project URL to a custom domain, mismatched canonical tags and "
    "inconsistent trailing slashes frequently trigger Duplicate without user-selected canonical "
    "exclusions inside Google Search Console. Running automated pre-deploy checks guarantees every "
    "indexable page declares a clean HTTPS canonical URL, appears in sitemap.xml, receives internal "
    "navigation links, and renders substantive static HTML text for Googlebot without requiring "
    "fragile client-side hydration workarounds. Adding a continuous integration SEO gate ensures "
    "every pull request keeps your static documentation crawlable, fast, and consistently indexed."
)


def build_demo_site(root: Path) -> None:
    (root / "CNAME").write_text("docs.acme-demo.dev\n", encoding="utf-8")
    (root / "_assets").mkdir()
    (root / "_assets" / "bundle.css").write_text("body { margin: 0; }", encoding="utf-8")

    (root / "index.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Acme Static Docs — GitHub Pages Demo</title>
  <meta name="description" content="Technical documentation hosted on GitHub Pages with automated SEO checks.">
  <meta property="og:title" content="Acme Static Docs">
  <meta property="og:description" content="Technical documentation hosted on GitHub Pages.">
  <link rel="stylesheet" href="/_assets/bundle.css">
  <script type="application/ld+json">{{"@context":"https://schema.org","@type":"WebSite","name":"Acme Static Docs"}}</script>
</head>
<body>
  <h1>Acme Static Docs</h1>
  <p>{SUBSTANTIVE_PARAGRAPH}</p>
  <nav><a href="/guide/">Read the Setup Guide</a></nav>
</body>
</html>
""",
        encoding="utf-8",
    )

    guide_dir = root / "guide"
    guide_dir.mkdir()
    (guide_dir / "index.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Setup Guide — Acme Static Docs</title>
  <meta name="description" content="Step-by-step GitHub Pages deployment and Google Search Console setup guide.">
  <meta property="og:title" content="Setup Guide">
  <meta property="og:description" content="Step-by-step GitHub Pages setup guide.">
  <link rel="canonical" href="https://acme-org.github.io/docs/guide/">
</head>
<body>
  <h1>Setup Guide</h1>
  <p>{SUBSTANTIVE_PARAGRAPH}</p>
  <p><a href="/">Back to Home</a></p>
</body>
</html>
""",
        encoding="utf-8",
    )

    (root / "404.html").write_text(
        """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Page Not Found</title>
  <meta name="robots" content="noindex">
</head>
<body><h1>404 Not Found</h1></body>
</html>
""",
        encoding="utf-8",
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="gh_pages_seo_demo_") as tmp:
        root = Path(tmp)
        build_demo_site(root)

        before = json.loads(
            subprocess.check_output(
                [sys.executable, str(CLI_SCRIPT), "--root", str(root), "--json"],
                text=True,
            )
        )

        fix_out = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    str(CLI_SCRIPT),
                    "--root",
                    str(root),
                    "--fix",
                    "--gsc-token",
                    "demo-verification-token",
                    "--redirect",
                    "old-guide.html=https://docs.acme-demo.dev/guide/",
                    "--json",
                ],
                text=True,
            )
        )
        after = fix_out["after"]

        failed_before = [c["id"] for c in before["checks"] if c["status"] == "FAIL"]
        warned_before = [c["id"] for c in before["checks"] if c["status"] == "WARN"]

        print("=== GitHub Pages SEO Skill v0.3 — Live Before / After Demo ===")
        print(f"BEFORE : Score {before['score']}/100 (Grade {before['grade']}) | "
              f"PASS={before['summary']['pass']} POLISH={before['summary']['warn']} BLOCKERS={before['summary']['fail']}")
        print(f"  BLOCKERS: {', '.join(failed_before)}")
        print(f"  POLISH  : {', '.join(warned_before)}")
        print("COMMAND: python scripts/gh_pages_seo.py --fix --gsc-token <TOKEN>")
        print(f"AFTER  : Score {after['score']}/100 (Grade {after['grade']}) | "
              f"PASS={after['summary']['pass']} POLISH={after['summary']['warn']} BLOCKERS={after['summary']['fail']}")
        print(f"DELTA  : +{after['score'] - before['score']} points ({before['grade']} -> {after['grade']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
