# GitHub Pages Not Indexed by Google: GSC Troubleshooting Guide

Use this reference when a GitHub Pages site is live in the browser but missing from Google Search or stuck in Google Search Console (GSC).

## 1. Verify Ownership Correctly in Google Search Console

Choose the verification method that matches your hosting setup:

- **Custom domain (`example.com`)**: Use a **Domain property** verified via DNS `TXT` record. This covers both `https://` and `http://`, apex and `www`, and lets you catch stray subdomain issues in one view.
- **Default `username.github.io` or `username.github.io/repo/`**: Use a **URL prefix property** (`https://username.github.io/repo/`) and verify with the HTML meta tag:

```bash
python3 scripts/fix_gh_pages_seo.py --root ./docs --gsc-token YOUR_TOKEN
```

Push the change, wait for the GitHub Pages deployment to turn green, and click **Verify** in GSC.

## 2. Submit `sitemap.xml` (Not Just the Homepage)

GitHub Pages does not generate `sitemap.xml` automatically for static HTML, Vite, Astro, React, or Next.js builds.

1. Generate `sitemap.xml` and `robots.txt` using `scripts/fix_gh_pages_seo.py --all`.
2. Deploy and confirm `https://<your-domain>/sitemap.xml` returns HTTP `200` with `application/xml` or `text/xml`.
3. In Google Search Console -> **Sitemaps**, submit `sitemap.xml` (or `<repo>/sitemap.xml` for project sites).

## 3. Diagnose Common GSC Exclusion Statuses

### "Duplicate without user-selected canonical"
- **Root cause on GitHub Pages**: Both `https://username.github.io/repo/` and `https://customdomain.com/` (or `/page` and `/page/index.html`) were crawled without matching `<link rel="canonical">` tags.
- **Fix**:
  1. Ensure `CNAME` contains only the bare custom domain (`customdomain.com`).
  2. Enable **Enforce HTTPS** under GitHub Repo -> Settings -> Pages.
  3. Run `python3 scripts/fix_gh_pages_seo.py --root <dir> --base-url https://customdomain.com --canonical --rewrite-github-io-canonical --sitemap --robots`.

### "Discovered - currently not indexed"
- **Root cause on GitHub Pages**: Google found the URL (via sitemap or link) but skipped crawling it due to thin content, zero internal links, or low site authority on a brand-new `.github.io` subdomain.
- **Fix**:
  1. Confirm the page has unique `<title>`, `<meta name="description">`, one `<h1>`, and substantive text (not an empty client-side JS shell).
  2. Add at least 2 internal links pointing to the page from `index.html` or related docs.
  3. Link to your GitHub Pages site from your GitHub repository **About -> Website** field and `README.md`.
  4. Use GSC **URL Inspection -> Test Live URL -> Request Indexing** on priority pages.

### "Crawled - currently not indexed" (SPA / Vite / React / Next.js)
- **Root cause on GitHub Pages**: Missing `.nojekyll` caused `_next/` or `_assets/` JS/CSS bundles to return 404, so Googlebot rendered a blank page.
- **Fix**: Create `.nojekyll` at the published root (`scripts/fix_gh_pages_seo.py --nojekyll`), redeploy, and inspect the rendered screenshot in GSC **Test Live URL**.

### "Submitted URL marked 'noindex'" or Soft 404
- **Root cause on GitHub Pages**: Either a staging `<meta name="robots" content="noindex">` was left in production, or `404.html` was accidentally included in `sitemap.xml`.
- **Fix**: Run `scripts/audit_gh_pages_seo.py` to locate any `noindex` tags or dead sitemap URLs, remove them, and regenerate `sitemap.xml`.
