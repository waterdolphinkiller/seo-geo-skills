# Static Site Generator (SSG) Persistence & Subpath Guide

Generated `llms.txt`, `llms-full.txt`, and `robots.txt` files placed only inside build output folders (`dist/`, `out/`, `build/`, `_site/`) are wiped on the next build unless persisted properly.

| Framework / Host | Persistent Static Folder | Build Output | Recommended Workflow |
| --- | --- | --- | --- |
| **GitHub Pages (plain HTML / docs/)** | Repo root or `docs/` | Same | Commit `llms.txt`, `robots.txt`, and `.nojekyll` directly. For project sites (`user.github.io/repo`), set `Base URL: https://user.github.io/repo/`. |
| **Vite / React / Vue** | `public/` | `dist/` | Run `llms_geo.py --root dist --generate` in `postbuild`, or copy generated files into `public/`. Watch out for SPA catch-all rewrites returning `index.html` for `/llms.txt`. |
| **Astro** | `public/` | `dist/` | Place `llms.txt` and `robots.txt` in `public/`, or run `llms_geo.py --root dist --generate` after `astro build`. |
| **Next.js (static export)** | `public/` | `out/` | Place static files in `public/` so `next build` exports them to `out/`. |
| **Hugo** | `static/` | `public/` | Place `llms.txt` and `robots.txt` in `static/`, or run `llms_geo.py --root public --generate` in CI. |
| **Docusaurus** | `static/` | `build/` | Place in `static/` or run `llms_geo.py --root build --generate` after `docusaurus build`. |
| **VitePress** | `docs/public/` | `docs/.vitepress/dist/` | Place in `docs/public/` so VitePress copies them unchanged. |
| **MkDocs** | `docs/` | `site/` | Place `llms.txt` in `docs/` or run `llms_geo.py --root site --generate` after `mkdocs build`. |
| **Jekyll** | Repo root | `_site/` | Keep `llms.txt` in repo root and verify `_config.yml` does not exclude `.txt` files. |
| **Eleventy (11ty)** | Project root | `_site/` | Add `eleventyConfig.addPassthroughCopy("llms.txt");` and `addPassthroughCopy("robots.txt");`. |

## Preventing the SPA 200-OK HTML Catch-All Trap

Single-page apps on Netlify, Vercel, Cloudflare Pages, or nginx often rewrite unknown paths to `/index.html` with HTTP 200. Always verify deployed `/llms.txt` with `--check-live` or:

```bash
curl -sIL -o /dev/null -w "code=%{http_code} type=%{content_type}\n" https://example.com/llms.txt
```

Expected: `code=200` and `type=text/plain` (or `text/markdown`), never `text/html`.
