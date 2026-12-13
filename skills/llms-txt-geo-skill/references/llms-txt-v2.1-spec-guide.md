# llms.txt v2.1 Specification & 2026 Reality Guide

Reference based on `llmstxt.org` v2.1 (updated November 2026) and Chrome Lighthouse 13.3+ Agentic Browsing (May 2026).

## Exact v2.1 Section Order

Place `llms.txt` at the site root (`/llms.txt`) or any subpath (`/docs/llms.txt`, or `/<repo>/llms.txt` on GitHub Pages project sites). When multiple files apply, agents use the most specific subpath file.

1. **Encoding**: Plain UTF-8 **without BOM** (`EF BB BF` breaks strict H1 parsers).
2. **H1 Title (Required)**: `# Project or Site Name` (only one H1 in the file).
3. **Blockquote Summary**: `> 1-2 factual sentences defining what the site is and who it serves.` Avoid marketing slogans; models often quote this verbatim.
4. **Optional `Base URL:` Line (Added in v2.1, Nov 2026)**: Standalone line `Base URL: https://example.com/docs/` in the top section. Parsers append a trailing `/` if missing. Relative links in file lists resolve against `Base URL:` (or fetch URL if omitted), saving tokens while remaining valid offline or from raw GitHub mirrors. External links stay absolute.
5. **Optional Preamble Blocks**: Paragraphs, lists, code blocks, or `###` H3+ subheadings (H1 and H2 are reserved).
6. **H2 File-List Sections**: `## Section Name`, optional 1-sentence summary paragraph, followed by `- [Page Title](url): Concise description`.

## What Changed in v2 (Aug 2026) and v2.1 (Nov 2026)

- **`## Optional` dropped**: Older 2024-2025 generators emitted a special `## Optional` section. v2.1 dropped this convention; use ordinary descriptive H2 headings instead.
- **Standard link relations (v2)**: Pages can advertise their Markdown companion and covering `llms.txt` via HTML `<link>` tags or HTTP `Link:` headers:
  - `<link rel="describedby" href="/llms.txt" type="text/markdown">`
  - `<link rel="alternate" type="text/markdown" href="/page.md">`
- **`llms-full.txt` vs `llms.txt`**: `llms.txt` is the spec-compliant curated index (keep under 20-50 KB). `llms-full.txt` is an informal community convention holding concatenated Markdown for coding agents and RAG.

## Honest 2026 Adoption Evidence

- **Where `llms.txt` genuinely helps**: Coding agents (Cursor, Claude Code, Windsurf, MCP servers), developer documentation platforms, on-demand AI assistants, and **Chrome Lighthouse 13.3+ Agentic Browsing** audits (which flag 5xx errors or SPA HTML catch-all 200 responses on `/llms.txt`).
- **What `llms.txt` does NOT replace**: Google Search and AI Overviews do not require `llms.txt` (Googlebot + static/SSR HTML + structured data govern Google AI Overviews). ChatGPT Search, Claude Search, and Perplexity primarily rely on **AI search crawler access (`OAI-SearchBot`, `Claude-SearchBot`, `PerplexityBot`)** and clean static HTML. Always pair `llms.txt` with a clean `robots.txt` and readable HTML.
