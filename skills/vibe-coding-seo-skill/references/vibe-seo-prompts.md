# Copy-Paste Vibe Coding SEO Fix Prompts

Use these prompts when fixing a project directly inside **Lovable**, **Bolt.new**, **v0**, or **Cursor** chat. Each prompt explicitly locks visual design so the AI builder does not alter your layout or styling.

## Prompt 1: Complete Technical SEO Foundation (Lovable & Bolt.new)

```text
Do NOT change any visual design, layout, colors, or copy styling.

Apply these technical SEO fixes for production domain https://YOURDOMAIN.COM:
1. Routing: Ensure react-router-dom uses BrowserRouter (not HashRouter). Replace any clickable <div> or <button> that calls navigate() for page navigation with real <Link to="..."> or <a href="..."> elements.
2. Per-route metadata: Create a reusable <SeoHead title description path noindex /> component that updates document.title, meta description, link[rel="canonical"], og:title, og:description, og:url, and meta[name="robots"] on every route. Render it with unique values on every page.
3. Soft 404 fix: On the catch-all NotFound ("*") page, render <SeoHead title="Page Not Found" description="This page does not exist." noindex={true} />.
4. Crawler files in public/:
   - Create public/robots.txt allowing all search and AI crawlers (Googlebot, GPTBot, OAI-SearchBot, PerplexityBot, ClaudeBot) with Sitemap: https://YOURDOMAIN.COM/sitemap.xml.
   - Create public/sitemap.xml listing all public static routes with absolute https://YOURDOMAIN.COM URLs (exclude /login, /admin, /dashboard, and *).
   - Create public/_redirects containing: /* /index.html 200
5. index.html: Replace any boilerplate title or placeholder og:image, add a canonical link to https://YOURDOMAIN.COM/, Open Graph + Twitter Card tags, and a WebSite JSON-LD script.
```

## Prompt 2: Fix Empty SPA Shell on Exported Vite Sites (Cursor / Windsurf)

```text
This Vite + React SPA is hosted outside Lovable/Bolt, so crawlers and social preview bots receive an empty <div id="root"></div>.

Add a build-time static prerendering step without changing the UI or migrating away from Vite:
1. Create scripts/prerender.mjs using Playwright (or Puppeteer) that starts a local static server for dist/, visits every public route listed in public/sitemap.xml, waits for networkidle and non-empty #root, and writes the rendered HTML to dist/<route>/index.html.
2. Wire "postbuild": "node scripts/prerender.mjs" in package.json.
3. Verify that dist/index.html and dist/<subroute>/index.html contain the rendered <h1> and page-specific <title> in raw HTML.
```

## Prompt 3: Fix Next.js App Router SEO (v0 / Cursor)

```text
Do NOT change the visual UI. Fix Next.js App Router SEO for https://YOURDOMAIN.COM:
1. In app/layout.tsx, set metadataBase: new URL("https://YOURDOMAIN.COM"), a real default title template ("%s | BrandName"), description, openGraph, and twitter metadata.
2. Keep page.tsx files as Server Components wherever possible; move interactive hooks into child "use client" components so primary headings and copy render on the server.
3. Add unique export const metadata (with alternates.canonical) to every public route.
4. Add app/robots.ts and app/sitemap.ts returning all public routes on https://YOURDOMAIN.COM.
```

## Prompt 4: Post-Redesign SEO Regression Guard

```text
Audit index.html and all page components to verify that our recent UI changes did not reset <title>, meta description, canonical URLs, JSON-LD schema, or remove the single semantic <h1> per page. Fix any regressions without changing the new visual design.
```
