---
name: llms-txt-geo-skill
description: Zero-API-key local llms.txt v2.1 generator, llms-full.txt and .md companion builder, and 2026 dual-dimension AI crawler GEO auditor for GitHub Pages and static site generators (Hugo, Astro, Vite, Next.js, Docusaurus, VitePress, MkDocs, Jekyll, Eleventy). Use when the user asks for a free llms.txt generator, a local replacement for the deprecated Firecrawl llmstxt-generator, generating llms.txt or llms-full.txt without API keys, static site generator SEO/GEO, auditing AI crawlers in robots.txt (OAI-SearchBot, Claude-SearchBot, PerplexityBot, GPTBot, ClaudeBot, Google-Extended, Content-Signal), testing live WAF/CDN blocks on AI bots, passing Chrome Lighthouse Agentic Browsing checks, or diagnosing why ChatGPT, Claude, or Perplexity cannot cite a static site.
---
# llms-txt-geo-skill

Generate spec-compliant `llms.txt` v2.1 files locally with zero API keys and run a 17-check dual-dimension AI GEO audit (**AI Search Citation Readiness 60%** + **Agentic & Docs Readiness 40%**) for GitHub Pages and static site generators. Replaces deprecated API-key-gated generators (such as Firecrawl's `llmstxt-generator`) with a zero-dependency Python 3.8+ stdlib workflow.

## When to Use

- The user wants a free, local, zero-API-key `llms.txt`, `llms-full.txt`, or per-page `.md` generator for GitHub Pages or an SSG (Hugo, Astro, Next.js, Vite, VitePress, Docusaurus, MkDocs, Jekyll, Eleventy).
- The user wants to audit or fix GEO/AEO visibility so ChatGPT Search, Claude Search, Perplexity, Google AI Overviews, and coding agents can accurately crawl and cite their site.
- The user needs business-model-aware 2026 `robots.txt` AI crawler rules (`saas-oss` vs `publisher`), `Content-Signal` directives, or live multi-bot WAF/403 and SPA catch-all diagnostics.
- The user wants to pass Chrome Lighthouse 13.3+ Agentic Browsing checks or generate an `AI GEO Score` SVG badge for their repository README.

## Cross-Platform Python Invocation

- On **Windows (PowerShell / CMD)**, run `python` (or `py -3`).
- On **macOS / Linux**, run `python3`.
- All bundled scripts use Python 3.8+ standard library only (zero `pip install`, zero API keys) and force UTF-8 stdout automatically.

## Workflow

### Step 1: Run the Dual-Dimension Audit

Run the unified CLI in JSON mode to auto-detect the static root, canonical base URL, SSG framework, recommended crawler policy (`saas-oss` vs `publisher`), HTML-to-Markdown token compression ratio, and all 17 checks:

```bash
python scripts/llms_geo.py --json
```

Pass `--root <dir>` or `--base-url https://example.com` only to override auto-detection. Add `--check-live` to probe live deployed pages with `OAI-SearchBot`, `Claude-SearchBot`, `PerplexityBot`, and `Googlebot` (plus `Accept: text/markdown`) to catch WAF 403 silent blocks and SPA 200 HTML catch-all traps.

### Step 2: Triage Dual-Dimension Findings (BLOCKERS First)

Present both scores clearly so users do not mistake `llms.txt` alone for AI search ranking:

- **AI Search Citation Readiness (60%)**: `ROBOTS_TXT_EXISTS`, `AI_SEARCH_CRAWLERS_ALLOWED`, `HTML_READABLE_NO_SPA_SHELL`, `LIVE_MULTI_BOT_WAF_PROBE`, `CITABLE_STRUCTURE_CHECK`, `STRUCTURED_DATA_JSON_LD`, `AI_TRAINING_POLICY_EXPLICIT`.
- **Agentic & Docs Readiness (40%)**: `LLMS_TXT_EXISTS`, `LLMS_TXT_NO_BOM`, `LLMS_TXT_V21_STRUCTURE`, `LLMS_TXT_LINKS_RESOLVE`, `LLMS_TXT_BASE_URL`, `LLMS_TXT_NO_LEGACY_OPTIONAL`, `LLMS_TXT_CONTEXT_SIZE`, `DISCOVERABILITY_DESCRIBEDBY`, `MARKDOWN_COMPANIONS`, `NOJEKYLL_GITHUB_PAGES`.

### Step 3: Preview and Apply One-Command Fix (Zero API Key)

Confirm the crawler policy matches the site's business model (`saas-oss` allows search + training for brand recall; `publisher` allows search citations while opting out of training), preview with `--dry-run`, then apply:

```bash
python scripts/llms_geo.py --fix --dry-run
python scripts/llms_geo.py --fix
```

Targeted options when requested:

- `--policy saas-oss` or `--policy publisher`: Override the auto-recommended `robots.txt` and `Content-Signal` policy.
- `--full` and `--md-companions`: Also build `llms-full.txt` and per-page `.md` companions with `<link rel="alternate" type="text/markdown">`.
- `--badge assets/geo-score.svg`: Generate a flat vector `AI GEO Score` SVG badge for `README.md`.
- `--demo`: Run an instant self-contained Before -> After showcase.

### Step 4: Optional Two-Step Semantic Refinement ($0 API Cost)

When auto-extracted page descriptions are generic or missing, export compact page skeletons (H1/H2/H3, code languages, token counts) and rewrite the blockquote summary and link descriptions directly in `llms.txt` using your own reasoning (zero external API keys):

```bash
python scripts/llms_geo.py --skeleton-json
```

Re-run `python scripts/llms_geo.py` afterward to verify 0 BLOCKERS and share the generated `blind_test_prompt` so the user can blind-test `llms.txt` in a fresh agent session.

### Step 5: Wire SSG Persistence and Consult References

- Share `persistence_hint` and consult `references/ssg-persistence-guide.md` so the next build preserves `llms.txt` and `robots.txt` (`public/` for Astro/Vite/Next.js, `static/` for Hugo/Docusaurus).
- Consult `references/llms-txt-v2.1-spec-guide.md` for v2.1 rules and Chrome Lighthouse 13.3+ details, `references/ai-crawlers-2026-matrix.md` for the 4-tier bot matrix, and `assets/geo-ci-gate.yml` for GitHub Actions CI gating.

## Gotchas

- Never claim `llms.txt` alone improves Google Search or AI Overviews rankings; Googlebot, static HTML readability, citable structure, and WAF/robots access drive AI search citations.
- Never apply `publisher` training blocks blindly to open-source tools or SaaS docs unless the user asks to opt out of training; blocking `GPTBot`/`ClaudeBot` reduces non-search model recall.
- Always watch for UTF-8 BOM (`EF BB BF`) and SPA catch-all routes returning HTTP 200 with `text/html` for `/llms.txt`; verify live endpoints with `--check-live`.
- Never emit the deprecated v1 `## Optional` section; llmstxt.org v2.1 dropped it in favor of descriptive H2 headings.
