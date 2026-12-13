# SSG Source-Level Integration & Persistence Guide

Never rely solely on patching compiled output directories (`dist/`, `out/`, `_site/`), because the next build overwrites them. Wire canonical tags, JSON-LD, and `robots.txt` into your SSG source tree:

## Astro

- Set `site: 'https://yourdomain.com'` in `astro.config.mjs`.
- Keep `robots.txt` in `public/robots.txt`.
- Copy `assets/JsonLdHead.astro.txt` to `src/components/JsonLdHead.astro` and render it in your base layout `<head>`.

## Next.js (App Router)

- Set `metadataBase: new URL('https://yourdomain.com')` and `alternates: { canonical: './' }` in `app/layout.tsx`.
- Keep `robots.txt` in `public/robots.txt` (or export `app/robots.ts`).
- Copy `assets/jsonld-nextjs-helper.ts.txt` to `lib/jsonld.tsx` so JSON-LD safely escapes `</` as `<\/`.

## Vite / Vanilla HTML / GitHub Pages

- Put `robots.txt`, `sitemap.xml`, and `CNAME` inside `public/` (Vite) or repo root / `docs/` (plain GitHub Pages).
- Run `python scripts/schema_seo.py --ci --badge assets/seo-score.svg` in CI after build (or use `--fix --patch-build-output` only in post-build CI deploy jobs).

## Hugo / Jekyll / Docusaurus / Eleventy

- **Hugo**: Keep `robots.txt` in `static/robots.txt` and render `{{ .Permalink }}` as canonical in `layouts/partials/head.html`.
- **Jekyll**: Set `url` and `baseurl` in `_config.yml` and render `{{ page.url | replace:'index.html','' | absolute_url }}` in `_includes/head.html`.
- **Docusaurus**: Keep `robots.txt` in `static/robots.txt` and configure `url` + `trailingSlash` in `docusaurus.config.js`.
- **Eleventy**: Add `eleventyConfig.addPassthroughCopy("robots.txt")` in `.eleventy.js` and render canonical + JSON-LD in your base layout.
