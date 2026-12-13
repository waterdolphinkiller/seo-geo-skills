---
name: gsc-indexing-fix-skill
description: Zero-OAuth Google Search Console indexing error diagnostic and auto-fix engine. Use when the user asks how to fix "Discovered - currently not indexed", "Crawled - currently not indexed", "Sitemap couldn't fetch", "Submitted sitemap couldn't fetch", "Sitemap could not be read", "Duplicate without user-selected canonical", "Soft 404", "Excluded by noindex", "Blocked by robots.txt", or wants to triage an exported GSC Table.csv/Pages.csv and automatically repair sitemap.xml, robots.txt, canonical tags, and orphan-page internal links.
---
# GSC Indexing Fix Skill

Diagnose and deterministically repair Google Search Console (GSC) indexing and sitemap errors without OAuth, API keys, or third-party dependencies. Separates genuine technical fetch blockers from GSC crawl-queue deferral, distinguishes "Discovered - currently not indexed" from "Crawled - currently not indexed", triages exported GSC `Table.csv` / `Pages.csv` files (including CJK percent-encoded URLs and European semicolon CSVs), and safely repairs `sitemap.xml`, `robots.txt`, canonical tags, and orphan-page discovery deadlocks.

## When to Use

- The user sees "Sitemap couldn't fetch", "Submitted sitemap couldn't fetch", or "Sitemap could not be read" in Google Search Console.
- The user wants to fix "Discovered - currently not indexed" or "Crawled - currently not indexed" in Google Search Console.
- The user exports a `Table.csv` or `Pages.csv` from GSC Page Indexing and wants root-cause grouping and prioritized fixes.
- The user hits "Duplicate without user-selected canonical", "Google chose different canonical", "Soft 404", "Page with redirect", "Excluded by 'noindex' tag", "Blocked by robots.txt", or "Sitemap contains URLs blocked by robots.txt".

## Cross-Platform Python Invocation

- On Windows (PowerShell / CMD), use `python` (or `py -3`).
- On macOS / Linux, use `python3`.
- All scripts use Python 3.8+ standard library only (zero `pip install` required) and auto-configure UTF-8 stdout.

## Workflow

### Step 1: Identify the Entry Mode

Pick the fastest diagnostic entry point based on what the user provided:

1. **Live or local "Sitemap couldn't fetch" check (15-point forensic doctor with `<sitemapindex>` recursion)**:

```bash
python scripts/gsc_fix.py --sitemap https://example.com/sitemap.xml --json
```

2. **Full local repo audit for a specific GSC error**:

```bash
python scripts/gsc_fix.py --root ./docs --error discovered-not-indexed --json
```

3. **Zero-OAuth GSC CSV export triage (`Table.csv` / `Pages.csv`)**:

```bash
python scripts/gsc_fix.py --root ./docs --gsc-csv ./Table.csv --error discovered-not-indexed --json
```

Run `python scripts/gsc_fix.py --list-errors` to inspect all 12 supported GSC error slugs.

### Step 2: Separate Technical Blockers From Crawl-Queue Deferral

Report findings clearly using the tool's classification:

- **For `Sitemap couldn't fetch`**:
  - `REAL_FETCH_BLOCKER`: Fix all `FAIL` items first (UTF-8 BOM, `text/html` SPA catch-all, RFC 9309 `robots.txt` block, invalid XML/namespace, broken child sitemaps, mixed `http`/`https` or `www`/apex hosts, or >50 MB / >50,000 URLs).
  - `LIKELY_GSC_DEFERRED`: The sitemap XML is clean. Instruct the user to run GSC URL Inspection -> "Test Live URL" on the sitemap URL, submit `sitemap.xml?v=1` to bypass cached GSC fetch state, verify `Sitemap:` in `robots.txt`, and wait 48-72 hours.
- **For `Discovered - currently not indexed` vs `Crawled - currently not indexed`**:
  - `Discovered` means Google has NOT crawled the page yet. Prioritize `ORPHAN_PAGES` (0 internal inlinks), `SITEMAP_COVERAGE`, `SITEMAP_POLLUTION`, and `ROBOTS_TXT` before touching page copy.
  - `Crawled` means Google read the page and held it back. Prioritize `JS_SHELL_PAGES`, `SOFT_404_PAGES`, `HTML_SIZE_2MB` (>2 MB Googlebot cutoff), `THIN_CONTENT` (<250 words), and `NEAR_DUPLICATES` (>=75% text overlap).

### Step 3: Preview and Apply Idempotent Auto-Fixes

Always preview changes with `--dry-run` before writing files:

```bash
python scripts/gsc_fix.py --root ./docs --fix --dry-run
python scripts/gsc_fix.py --root ./docs --fix --generate-html-sitemap
```

Use `--share-card` to output a compact Markdown diagnostic card ready for community troubleshooting.

### Step 4: Respect SSG Build-Directory Protection

- `gsc_fix.py --fix` refuses to silently overwrite ephemeral build output directories (`dist/`, `out/`, `_site/`, `build/`) because the next framework build would erase those fixes.
- Share the reported `persistence_hint` so the user places permanent fixes in `public/`, `static/`, or a `postbuild` script. Pass `--force-build-dir` only if the user explicitly wants to patch a build output folder.

### Step 5: Consult the 12-Error Reference Matrix

Read `references/gsc-error-matrix.md` whenever you need to explain whether an exclusion status (such as `Alternate page with proper canonical tag` or external `Not found (404)`) should be fixed or safely ignored.

## Gotchas

- Never inject a global homepage `<link rel="canonical">` into an un-prerendered client-side SPA `index.html`; `gsc_fix.py` automatically skips canonical injection on detected `JS_SHELL_PAGES`.
- Never fabricate mass identical `<lastmod>` timestamps from CI build `mtime`; `gsc_fix.py` reads genuine `git log` dates per file and omits `<lastmod>` when no Git history exists.
- Never include `404.html`, `noindex` pages, redirect stubs, or Google verification HTML files (`googleXXXXXXXX.html`) in `sitemap.xml`.
- Remind the user to switch the GSC Page Indexing dropdown from **All known pages** to **All submitted pages** before exporting `Table.csv` so triage focuses on canonical sitemap URLs first.

## v2.2.0 Additions
- `--gsc-csv <path>` accepts `.zip` GSC exports directly and warns on aggregate `Reason/Pages` summary CSVs.
- `--check-live-urls` probes sitemap URLs in parallel for `X-Robots-Tag: noindex`, redirect chains, and non-200 status codes.
- `--output {text,json,github,sarif}` + `--fail-on {none,blocker,warning}` + `action.yml` for GitHub Actions CI.
- Audits duplicate `<link rel="canonical">` tags (deduplicating all extras on `--fix`), `hreflang` self-ref/reciprocity, render JS/CSS blocked by `robots.txt` or >2 MB, and shards >50,000 URLs into `sitemap-1.xml` + `<sitemapindex>`.
