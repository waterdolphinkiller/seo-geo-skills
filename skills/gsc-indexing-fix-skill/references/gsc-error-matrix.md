# Google Search Console Indexing Error Triage Matrix (2026)

Use this reference to separate real technical blockers from expected exclusions or Googlebot crawl-queue deferral.

## 1. The Critical Split: Discovered vs Crawled

| Status | Has Googlebot Fetched the Page? | Root Cause Domain | What to Do First |
| --- | --- | --- | --- |
| **Discovered - currently not indexed** | **No** (no Last Crawled date) | Crawl discovery, internal linking, host load, crawl budget waste, or WAF/firewall | Fix orphan pages (add internal links from indexed hub pages), remove junk/redirect URLs from `sitemap.xml`, check Crawl Stats for 5xx/403, then request indexing once. Do NOT rewrite content first. |
| **Crawled - currently not indexed** | **Yes** (Google read it and deferred) | Content depth, near-duplication, empty JS-shell rendering, or Soft 404 | Inspect word count (<250 words), Jaccard near-duplicates (>=75% overlap), and raw HTML text. Consolidate, deepen unique value, or noindex weak pages. |

## 2. Sitemap Couldn't Fetch: Real Blocker vs Deferred

Run `python scripts/gsc_fix.py --sitemap <path-or-url>` to classify into two buckets:

### Bucket A: `REAL_FETCH_BLOCKER` (Fix Immediately)

- **UTF-8 BOM (`EF BB BF`)** or leading blank lines before `<?xml version="1.0"?>`.
- **HTML masquerading as XML** (`Content-Type: text/html` caused by SPA catch-all rewrites or Cloudflare Bot Fight Mode).
- **`robots.txt` blocking `/sitemap.xml`** or containing a staging `Disallow: /`.
- **Malformed XML / unescaped `&`** in `<loc>` URLs, or missing/wrong `xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"`.
- **Mixed host/scheme** (`http://` vs `https://`, `www` vs apex) or URLs outside the GSC property scope (`Sitemap URL not allowed`).
- **Size/count overflow** (>50 MB uncompressed or >50,000 URLs without a `<sitemapindex>`).

### Bucket B: `LIKELY_GSC_DEFERRED` (File Is Valid 200 OK XML)

When a sitemap returns HTTP 200 with valid UTF-8 XML and zero `robots.txt` blocks, Google confirmed (Search Off the Record Ep. 114, Oct 2026) that "Couldn't fetch" often reflects **low crawl demand** on new domains or a **cached GSC fetcher state**:

1. Run **URL Inspection -> Test Live URL** on the sitemap URL in GSC to verify Googlebot receives HTTP 200.
2. Submit a cache-busting query variant (`sitemap.xml?v=1`) in GSC Sitemaps to bypass stuck fetch state.
3. Ensure `Sitemap: https://<your-domain>/sitemap.xml` is declared in `robots.txt`.
4. Ensure the homepage is indexed and links cleanly to top hub pages, then wait 48-72 hours.

## 3. Full 12-Error Triage Guide

| Error Slug (`--error`) | GSC Label | Fix Needed? | Primary Action |
| --- | --- | --- | --- |
| `sitemap-couldnt-fetch` | Sitemap couldn't fetch | Check verdict | Run `--sitemap` doctor; fix BOM/XML/WAF or use `?v=1` resubmit |
| `discovered-not-indexed` | Discovered - currently not indexed | Yes (for key pages) | Rescue orphan pages, clean sitemap, link from indexed hubs |
| `crawled-not-indexed` | Crawled - currently not indexed | Yes (for key pages) | Fix empty JS shells, expand thin pages, merge near-duplicates |
| `duplicate-no-canonical` | Duplicate without user-selected canonical | Yes | Inject self-referencing https:// canonical tags (`--fix`) |
| `google-chose-different-canonical` | Duplicate, Google chose different canonical | Yes | Align canonical tag, sitemap `<loc>`, internal links, and 301s |
| `alternate-canonical` | Alternate page with proper canonical tag | Usually NO | Confirm canonical target is correct; ignore expected variants |
| `page-with-redirect` | Page with redirect | Only if in sitemap | Remove redirected URLs from sitemap and update internal links |
| `excluded-noindex` | Excluded by 'noindex' tag | Only if accidental | Remove staging `noindex` on target pages; strip intentional ones from sitemap |
| `blocked-robots` | Blocked by robots.txt | Only if accidental | Remove blocking `Disallow` rules in `robots.txt` |
| `soft-404` | Soft 404 | Yes | Return real HTTP 404 or replace placeholder text with real content |
| `not-found-404` | Not found (404) | Only self-caused | Remove 404s from sitemap and fix broken internal links; ignore external junk |
| `sitemap-blocked-robots` | Sitemap contains URLs blocked by robots.txt | Yes | Resolve conflict between `robots.txt` and `sitemap.xml` |
