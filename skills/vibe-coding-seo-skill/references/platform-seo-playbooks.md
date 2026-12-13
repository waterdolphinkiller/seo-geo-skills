# Platform-Specific Vibe Coding SEO Playbooks

Use this guide to choose the right rendering and deployment architecture based on the platform detected by `vibe_seo.py`.

## 1. Lovable

Lovable projects fall into two distinct stacks:

### Stack A: New Lovable Projects (TanStack Start SSR)

- **How to identify**: Project uses `@tanstack/react-start` or `app/routes/` with server loaders. `curl -s https://yourdomain.com` returns real `<h1>` and body copy directly in the HTML response.
- **What you still need to fix**:
  - Bind a custom domain (never stay on `.lovable.app` or branded workspace subdomains).
  - Add unique per-route `head()` metadata (title, description, canonical, OG tags).
  - Generate `/sitemap.xml`, `/robots.txt`, and `/llms.txt`.
  - Add JSON-LD structured data (`SoftwareApplication`, `Organization`, `FAQPage`).
  - Check Core Web Vitals separately with PageSpeed Insights (Lovable's built-in SEO review does not replace Lighthouse performance testing).

### Stack B: Legacy Lovable Projects (Vite + React + React Router SPA)

- **How to identify**: Project has `index.html` with `<div id="root"></div>`, `vite.config.ts`, and `src/App.tsx` using `react-router-dom`.
- **Hosted on Lovable**: Lovable runs an automatic crawler prerender service for verified bots on Lovable-hosted domains. Confirm with `python scripts/vibe_seo.py --check-live https://yourdomain.com` and Google Search Console URL Inspection ("View tested page").
- **Exported to GitHub / Vercel / Netlify / Cloudflare Pages**: Lovable's prerender service stops working the moment you host outside Lovable. Pick one of three paths:
  1. **Build-time static prerendering (fastest, zero migration)**: Wire `assets/prerender-vite.mjs.txt` into `package.json` `postbuild` so every route in `sitemap.xml` emits a real `dist/<route>/index.html`.
  2. **Edge prerendering**: Use Netlify Prerender or a Cloudflare Worker + Prerender.io for sites with hundreds of dynamic database routes.
  3. **SSR migration**: Move marketing/blog pages to Next.js, Astro, or TanStack Start if you publish programmatic SEO pages daily.

## 2. Bolt.new

Default Bolt.new projects ship as client-side Vite + React SPAs with placeholder titles (`Vite + React + TS`) and no sitemap.

- **Step 1 (Routing)**: Confirm `BrowserRouter` (never `HashRouter`) and real `<Link>` / `<a href>` tags. Add `public/_redirects` (`/* /index.html 200`) for Netlify/Cloudflare or `vercel.json` rewrites for Vercel.
- **Step 2 (Rendering)**:
  - On Bolt hosting: check whether your plan includes SEO Boost / prerendering, and verify with `--check-live` (do not assume it is active).
  - On Netlify/Vercel/Cloudflare: add `assets/prerender-vite.mjs.txt` in `postbuild` for static marketing routes, or enable Netlify Prerender.
  - Note: If using Next.js App Router on Bolt, verify that no automated prerender toggle injects an accidental `noindex` header.
- **Step 3 (Soft 404s)**: Render `<SeoHead noindex={true} title="Page Not Found" />` inside your `*` catch-all `NotFound` component.

## 3. v0 (Vercel / Next.js)

v0 generates Next.js App Router components, which support SSR natively, but vibe-coded v0 apps still hit four common traps:

- Putting `"use client"` at the top of `app/page.tsx` and fetching primary marketing copy inside `useEffect`. Keep `page.tsx` as a Server Component and push interactivity down to leaf client components.
- Leaving `metadata` as `"Create Next App"` or `"v0 App"` in `app/layout.tsx` without per-page `export const metadata` or `generateMetadata()`.
- Missing `app/sitemap.ts` and `app/robots.ts` (Next.js App Router native metadata routes).
- Leaving `metadataBase` unset in `app/layout.tsx`, which breaks relative `og:image` URLs.

## 4. Replit & Cursor / Windsurf SPAs

- Bind a custom domain (avoid `.replit.app` or `.vercel.app` for production indexing).
- Run `python scripts/vibe_seo.py --base-url https://yourdomain.com --fix` after major AI refactors, since AI coding agents often overwrite `index.html` during layout edits.
- Verify that auth/dashboard routes (`/dashboard`, `/settings`, `/login`) are excluded from `sitemap.xml` and set `noindex` on private or 404 views.
