---
name: vibe-coding-seo-skill
description: Audit and auto-fix SEO and AI search visibility (GEO/AEO) issues in vibe-coded web apps built with Lovable, Bolt.new, v0, Replit, Cursor, or Windsurf. Diagnoses and fixes empty React/Vite SPA shells, boilerplate titles, HashRouter and non-crawlable onClick navigation, temporary platform subdomains (.lovable.app, .bolt.host), missing per-route metadata, soft 404 traps, missing sitemap.xml, robots.txt, and llms.txt, and live crawler rendering gaps. Use when the user asks about vibe coding SEO, Lovable SEO, Bolt.new SEO, why a Lovable or Bolt SPA site is not indexed on Google, prerendering vs SSR, or needs copy-paste Lovable/Bolt SEO fix prompts.
---
# Vibe Coding SEO Skill

Audit and auto-fix the 18 technical SEO, SPA rendering, and AI-crawler discoverability traps common in vibe-coded apps (Lovable, Bolt.new, v0, Replit, Cursor, Windsurf). Combines a zero-dependency local + live crawler audit CLI, deterministic source-file auto-fixes, drop-in React SEO components, and copy-paste prompts that fix indexing without breaking UI design.

## Workflow

1. Run `python scripts/vibe_seo.py --json` to auto-detect platform, routes, canonical base URL, and all 18 checks.
2. Triage `BLOCKER` checks before `POLISH` checks.
3. Preview deterministic fixes with `python scripts/vibe_seo.py --base-url https://example.com --fix --dry-run`, then apply with `--fix`.
4. Fix architecture traps using `assets/SeoHead.tsx`, `assets/prerender-vite.mjs`, `references/platform-seo-playbooks.md`, and `references/vibe-seo-prompts.md`.
5. Verify live crawler HTML with `python scripts/vibe_seo.py --check-live https://example.com`.
