# Handling GitHub Pages Redirects and Canonical URLs

GitHub Pages serves static files only. It does **not** support `.htaccess`, Nginx configs, or Netlify/Cloudflare `_redirects` files. Use the patterns below to avoid broken links and duplicate indexing.

## 1. Custom Domain vs `*.github.io` Duplicate Indexing

When you configure a custom domain in GitHub Repo -> Settings -> Pages (or commit a `CNAME` file):

- GitHub automatically issues an HTTP 301 redirect from `username.github.io/<repo>` to your custom domain **only while the custom domain is active and DNS is valid**.
- Even with GitHub's built-in redirect, stale links or misconfigured build templates often emit `<link rel="canonical" href="https://username.github.io/...">` or `sitemap.xml` URLs pointing to `.github.io`.
- Always set your site generator's `site` / `baseURL` to `https://<custom-domain>` and verify with `scripts/audit_gh_pages_seo.py`.

## 2. Redirecting Moved Pages on Pure GitHub Pages (No Custom 301s)

When you rename `/old-page.html` to `/new-page/`, create a static redirect stub at the old path using `scripts/fix_gh_pages_seo.py`:

```bash
python3 scripts/fix_gh_pages_seo.py --root ./docs --redirect old-page.html=https://example.com/new-page/
```

The stub combines three signals Google understands:

1. `<meta name="robots" content="noindex">` so the stub itself drops out of search results.
2. `<link rel="canonical" href="https://example.com/new-page/">` to consolidate ranking signals to the destination URL.
3. `<meta http-equiv="refresh" content="0; url=...">` plus `window.location.replace(...)` for instant user redirection.

If you use Jekyll, you can alternatively enable the GitHub Pages-supported `jekyll-redirect-from` plugin in `_config.yml`.

## 3. Trailing-Slash & `index.html` Normalization

On GitHub Pages:

- `about/index.html` is served at `/about/` (and `/about` redirects to `/about/`).
- Linking inconsistently to `/about`, `/about/`, and `/about/index.html` wastes crawl budget and can cause canonical mismatches.
- **Rule**: Always point internal `<a href>`, `<link rel="canonical">`, and `sitemap.xml` `<loc>` entries to `/about/` (never `/about/index.html`).

## 4. When You Need True Server-Side HTTP 301 Redirects

If you are migrating an established domain with dozens of legacy URL patterns (e.g., `/blog/:year/:slug` -> `/posts/:slug`) and need true HTTP 301 status codes:

1. Proxy your custom domain's DNS through **Cloudflare** (Free tier).
2. Configure **Rules -> Redirect Rules** (Single Redirects or Bulk Redirects) at the edge with status `301`.
3. Keep GitHub Pages as the origin, and ensure Cloudflare SSL/TLS mode is set to **Full (strict)** once GitHub's Let's Encrypt certificate is active.
