# Static Site Multi-Signal Canonical, Sitemap, hreflang & Pagination Traps

In Google's canonicalization engine, `<link rel="canonical">` is only a hint. The final canonical URL is voted on by `<link rel="canonical">`, `sitemap.xml` `<loc>`, HTTP `Link` headers, server 301/308 redirects, `hreflang`, and internal links.

## The 8 Most Common Static-Site Traps

1. **Relative Canonical URLs (`href="/about"`)**: Always use absolute `https://` URLs.
2. **GitHub Pages `.github.io/repo/` vs Custom Domain Drift**: Ensure `CNAME`, canonicals, `og:url`, and `sitemap.xml` all use the exact custom domain.
3. **`/index.html` and Trailing-Slash Drift**: Align trailing slashes between HTML canonicals, `sitemap.xml`, and hosting 301 rules so canonicals never point to a 301 redirect source.
4. **Duplicate `<link rel="canonical">` Tags**: When two canonicals appear on one page, Google may ignore both.
5. **HTTP `Link: <...>; rel="canonical"` vs HTML Canonical Conflict**: Run `--check-live <url>` to verify CDN/proxy headers match HTML.
6. **`noindex` + Non-Self Canonical**: Never mix `noindex` with a canonical pointing elsewhere; pick canonical consolidation or a 301 redirect.
7. **Pagination Collapse (`/page/2/` -> `/page/1/`)**: Every paginated archive page must self-canonicalize; pointing `/page/2/` to `/page/1/` deindexes deeper content.
8. **`hreflang` Missing Self-Reference or Non-HTTPS URLs**: Every page in a multilingual cluster must include an absolute `https://` `hreflang` entry pointing to its own canonical URL.
