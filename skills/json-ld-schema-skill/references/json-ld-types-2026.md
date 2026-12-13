# JSON-LD Schema.org & 2026 Google Rich Results Field Matrix

Static sites (GitHub Pages, Astro, Next.js, Vite, Hugo, Jekyll) lack WordPress plugins like Yoast or RankMath. Use a connected `@graph` with closed `@id` anchors so search engines and AI retrieval systems link `Organization`, `WebSite`, `WebPage`, `ProfilePage`/`Person`, and `BreadcrumbList` cleanly.

## 2026 Google Rich Results Reality (No Cargo-Culting)

- **FAQPage**: Google removed visual FAQ rich result dropdowns across all domains in May 2026. Retain `FAQPage` strictly for AI search (ChatGPT Search, Perplexity, Google AI Overviews) semantic clarity, and keep all Q&A text visible in non-hidden HTML.
- **HowTo**: Retired by Google in 2023; keep only as optional semantic metadata.
- **CourseInfo / ClaimReview / PracticeProblem**: Retired in 2025-2026.
- **High-Leverage 2026 Types**: `Organization` + `sameAs`, `ProfilePage` + `Person` (E-E-A-T author disambiguation), `Article` / `BlogPosting`, `SoftwareApplication` / `WebApplication`, `Product`, and `BreadcrumbList`.

## Core Validation Rules

- `"@context": "https://schema.org"` (prefer HTTPS).
- Escape `</` as `<\/` inside `<script type="application/ld+json">`.
- Use absolute `https://` URLs for `url`, `@id`, `item`, and `image`.
- Use ISO-8601 dates (`YYYY-MM-DD`) and enforce `dateModified >= datePublished`.
- Use valid 3-letter ISO-4217 currency codes (`USD`, `EUR`, `MYR`) on `Offer.priceCurrency`.
- Close every internal `{"@id": "..."}` reference inside `@graph` so no entity points to a dangling anchor.
