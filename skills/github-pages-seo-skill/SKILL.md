---
name: github-pages-seo-skill
description: Audit and auto-fix GitHub Pages SEO issues, Google Search Console indexing failures, missing sitemaps, robots.txt errors, .github.io vs custom domain duplicate indexing, /repo/ subpath canonical and asset 404 traps, broken internal links, thin content, orphan pages, and static redirect workarounds. Use when the user asks about GitHub Pages SEO, why a GitHub Pages site is not indexed by Google, setting up Google Search Console, generating a sitemap.xml or robots.txt, fixing canonical URLs, or debugging .nojekyll and 301 redirect limitations on GitHub Pages.
---

# GitHub Pages SEO Skill

Audit and auto-fix the 20 technical, link, and content-indexing traps specific to GitHub Pages static hosting: missing `sitemap.xml` and `robots.txt`, `.github.io` vs custom domain duplicate indexing, `/repo/` subpath canonical and asset 404 mismatches, broken internal links, lack of server-side 301 redirects, `.nojekyll` asset 404s, thin JS-shell content, orphan subpages, and Google Search Console (GSC) indexing blockers.

## When to Use

- The user's GitHub Pages site is not showing up on Google or shows "Discovered - currently not indexed", "Crawled - currently not indexed", or "Duplicate without user-selected canonical" in Google Search Console.
- The user wants to audit or optimize SEO for a GitHub Pages repository (plain HTML, Jekyll, Hugo, Vite, Astro, React, or Next.js static export).
- The user needs to generate `sitemap.xml`, `robots.txt`, `.nojekyll`, canonical tags, Google Search Console verification tags, or static redirect stubs.
- The user is deploying to a project subpath (`https://<user>.github.io/<repo>`) or migrating to a custom domain and needs to prevent duplicate indexing or `/assets/` 404s.

## Cross-Platform Python Invocation

- On **Windows (PowerShell / CMD)**, use `python` (or `py -3`).
- On **macOS / Linux**, use `python3`.
- All bundled scripts use Python 3.8+ standard library only (zero `pip install` needed) and force UTF-8 stdout automatically.

## Workflow

### Step 1: Run the Zero-Argument Unified Audit

Run the unified CLI in JSON mode to auto-detect the published directory (`docs/`, `dist/`, `_site/`, `out/`, `public/`, or `.`), canonical base URL (`CNAME` or `git remote`), and static site framework (`vite`, `astro`, `nextjs`, `hugo`, `jekyll`, or `static-html`):

```bash
python scripts/gh_pages_seo.py --json
```

Pass `--root <site-dir>` or `--base-url https://example.com` only if auto-detection needs an override. Add `--check-live` to probe live deployed headers and `sitemap.xml`.

### Step 2: Prioritize BLOCKERS Over POLISH

Present findings in two tiers:

- **BLOCKERS (`FAIL`)**: Issues that stop Google from indexing or rendering the site (`NOINDEX_CHECK`, `ROBOTS_TXT`, `NOJEKYLL_CHECK`, `CANONICAL_TAGS`, `SITEMAP_EXISTS_VALID`, `BROKEN_INTERNAL_LINKS`, `SUBPATH_ASSET_PATHS`, empty JS-shell `THIN_CONTENT_CHECK`).
- **POLISH (`WARN`)**: Secondary optimizations (`GSC_VERIFICATION`, `SOCIAL_META`, `STRUCTURED_DATA`, `INTERNAL_LINK_ORPHANS`).

### Step 3: Preview and Apply Deterministic Auto-Fixes

Preview changes with `--dry-run`, then apply fixes and automatically re-audit:

```bash
python scripts/gh_pages_seo.py --fix --dry-run
python scripts/gh_pages_seo.py --fix
```

Additional options:

- `--gsc-token <token>`: Injects `<meta name="google-site-verification" content="<token>">` into `index.html`.
- `--redirect old/page.html=https://example.com/new/page/`: Creates a static redirect stub with `noindex`, canonical tag, meta refresh, and JS `location.replace` fallback.

### Step 4: Address Framework Persistence and Content Issues

- If the audit reports `vite`, `astro`, `nextjs`, `hugo`, or `jekyll`, remind the user that running a fresh build overwrites `dist/` / `out/` / `public/` / `_site/` and share the exact `persistence_hint` (such as placing `.nojekyll` and `robots.txt` in `public/` or wiring `gh_pages_seo.py --fix` into a `postbuild` script).
- If `BROKEN_INTERNAL_LINKS`, `SUBPATH_ASSET_PATHS`, `THIN_CONTENT_CHECK`, or `INTERNAL_LINK_ORPHANS` remain flagged, fix the affected HTML templates or framework `base` config and re-run `python scripts/gh_pages_seo.py` to verify 0 BLOCKERS.

### Step 5: Consult Deep Troubleshooting References When Needed

- Read `references/gsc-indexing-troubleshooting.md` for diagnosing specific Google Search Console exclusion reasons.
- Read `references/redirect-and-canonical-guide.md` for URL redirects, trailing-slash normalization, or Cloudflare edge 301 rules.
- Copy `assets/deploy-pages.yml` when setting up GitHub Actions deployment with an automated SEO gate (uses `actions/upload-pages-artifact@v4`).

## Gotchas

- Never put `https://` or a trailing slash inside `CNAME`. GitHub Pages expects a bare hostname (for example `docs.example.com`).
- Never include `404.html`, redirect stubs, or Google verification files (`googleXXXXXXXX.html`) in `sitemap.xml`.
- GitHub Pages does not support `.htaccess`, `_redirects`, or custom server-side 301 rules. Combine a static redirect stub (`assets/redirect-template.html`) with `<link rel="canonical">` for moved URLs, or front a custom domain with Cloudflare Redirect Rules for true HTTP 301s.
- Always check `SUBPATH_ASSET_PATHS` on `username.github.io/<repo>` project sites: root-absolute `/assets/app.js` will 404 unless prefixed with `/<repo>/`.
