# 2026 AI Crawlers Matrix & robots.txt Policy Guide

Decide allow/block rules by **crawler job**, not vendor name. Blocking AI search crawlers removes your site from live AI citations; blocking training crawlers is an independent business decision.

## 1. AI Search & Citation Crawlers (Allow for GEO Visibility)

| User-agent Token | Operator | Role | robots.txt Notes |
| --- | --- | --- | --- |
| `OAI-SearchBot` | OpenAI | Surfaces links & citations in ChatGPT Search (not training) | Honored (~24h propagation) |
| `Claude-SearchBot` | Anthropic | Indexes pages for Claude Search citations | Honored + supports Crawl-delay |
| `PerplexityBot` | Perplexity | Surfaces cited links in Perplexity answers | Honored (up to 24h) |
| `Googlebot` | Google | Classic Search, AI Overviews, and AI Mode | Only crawl gate for AI Overviews |
| `Meta-WebIndexer` | Meta AI | Indexes pages for Meta AI cited answers | Documented opt-out |
| `DuckAssistBot` | DuckDuckGo | Real-time AI-assisted cited answers | Honored (~72h to stop) |
| `Amzn-SearchBot` | Amazon | Alexa & Amazon search answers | Honored |
| `MistralAI-Index` | Mistral | Mistral search index | Documented token |

## 2. User-Triggered Live Fetchers (May Bypass robots.txt)

| User-agent Token | Operator | Role |
| --- | --- | --- |
| `ChatGPT-User` | OpenAI | Fetches a URL live when a user asks ChatGPT about it |
| `Claude-User` | Anthropic | Fetches a URL live on user request |
| `Perplexity-User` | Perplexity | Fetches a URL live on user request |

## 3. Model Training Crawlers (Policy Choice - Separate from Citations)

| User-agent Token | Operator | Role |
| --- | --- | --- |
| `GPTBot` | OpenAI | Model pre-training & post-training data |
| `ClaudeBot` | Anthropic | Model training data |
| `CCBot` | Common Crawl | Open web training archive |
| `Meta-ExternalAgent` | Meta | Model training data |
| `Amazonbot` | Amazon | Training & general crawl |
| `Bytespider` | ByteDance | Unverified scraper (no IP verification docs) |
| `MistralAI-Training` | Mistral | Model training data |

## 4. Control Tokens (Not Actual Crawlers)

- `Google-Extended`: Controls Gemini training/grounding usage of pages Googlebot already crawled. Does **not** block Google Search or AI Overviews.
- `Applebot-Extended`: Controls Apple Intelligence training. Does **not** block Siri or Spotlight search.

## Cloudflare `Content-Signal` & WAF Gotchas

- **Content-Signal (2026)**: Declare machine-readable usage preferences in `robots.txt` or HTTP headers:
  - Search & agent input allowed, no training: `Content-Signal: ai-train=no, search=yes, ai-input=yes`
  - All allowed: `Content-Signal: ai-train=yes, search=yes, ai-input=yes`
- **Cloudflare "Markdown for Agents"**: When enabled on a custom domain, Cloudflare serves clean Markdown automatically on `Accept: text/markdown` requests and attaches `Content-Signal` headers.
- **WAF / Bot Fight Mode trap**: Even if `robots.txt` allows `OAI-SearchBot` or `PerplexityBot`, an aggressive CDN/WAF challenge returning HTTP 403 silently kills AI citations. Whitelist verified vendor IP lists if using strict bot blocking.
