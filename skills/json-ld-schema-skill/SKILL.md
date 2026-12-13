---
name: json-ld-schema-skill
description: Zero-dependency JSON-LD Schema generator and validator, multi-signal Canonical and Sitemap Tag Checker, and free robots.txt generator for static sites (GitHub Pages, Astro, Next.js, Vite, Hugo, Jekyll, Docusaurus, Eleventy). Use when the user asks for a JSON-LD schema generator for SEO, FAQPage JSON-LD schema generator, canonical tag checker online or locally, free robots.txt generator, validating 2026 Schema.org or Google Rich Results structured data, checking sitemap vs canonical alignment, or fixing missing/duplicate/relative canonicals on static sites without WordPress plugins.
---
# json-ld-schema-skill (v2.0)

Generate, repair, and validate 2026 Schema.org JSON-LD (`WebSite`, `WebPage`, `Organization`, `Person`, `ProfilePage`, `Article`, `BlogPosting`, `FAQPage`, `SoftwareApplication`, `Product`, `BreadcrumbList`), run multi-signal Canonical + Sitemap + `hreflang` + redirect-chain audits, and generate SSG-aware `robots.txt` files and SVG score badges with zero external dependencies (Python 3.8+ stdlib only).

## When to Use

- The user wants a free JSON-LD schema generator for SEO, a `FAQPage` JSON-LD generator (for AI search / GEO clarity), or `ProfilePage`/`Person` E-E-A-T markup for a static site.
- The user wants a local or live canonical tag checker to catch missing, duplicate, relative, non-HTTPS, `/index.html`, `.github.io/repo/` drift, pagination collapse (`/page/2/` -> `/page/1/`), `sitemap.xml` host/slash splits, `hreflang` mismatches, or HTTP `Link` header vs HTML canonical conflicts.
- The user wants a free `robots.txt` generator (`standard`, `saas-oss`, `publisher`, `staging`) or a GitHub Actions CI gate with automated PR scorecards and self-hosted SVG badges.

## Cross-Platform Python Invocation

- On **Windows (PowerShell / CMD)**, run `python` (or `py -3`).
- On **macOS / Linux**, run `python3`.
- All scripts use Python 3.8+ standard library only (zero `pip install`, zero API keys) and force UTF-8 stdout automatically.

## Workflow

### Step 1: Run the Two-Tier 19-Check Audit

Run the unified CLI with zero flags (or `--json` for the actionable patch contract) to auto-detect the SSG, static root, canonical base URL, `sitemap.xml`, and all 19 checks:

```bash
python scripts/schema_seo.py --json
```

The audit enforces a **two-tier Gate + Score model**:

- **Indexing Gate (`PASS` vs `INDEXING_BLOCKED`)**: Fatal blockers (`Disallow: /`, `noindex` + conflicting canonical, duplicate/relative canonical, pagination collapse, sitemap host split, or broken JSON-LD syntax) immediately trigger `INDEXING_BLOCKED` and cap the overall score at `<= 40`.
- **Weighted Score**: JSON-LD Schema (`45%`), Multi-Signal Canonical/Sitemap/hreflang (`40%`), Robots.txt Hygiene (`15%`).

### Step 2: Apply Source-Safe Fixes (Idempotent)

Preview with `--dry-run` before applying:

```bash
python scripts/schema_seo.py --base-url https://example.com --fix --dry-run
python scripts/schema_seo.py --base-url https://example.com --fix
```

- **SSG Source Persistence Guard**: For Astro, Next.js, Vite, Hugo, Jekyll, Docusaurus, and Eleventy projects where HTML lives in an ephemeral build folder (`dist/`, `out/`, `_site/`), `--fix` persists `robots.txt` into `public/` or `static/` and refuses to silently overwrite ephemeral build HTML unless `--patch-build-output` is explicitly passed.
- **In-Place JSON-LD Repair**: Repairs trailing commas, unescaped `</script>`, `http://schema.org`, relative URLs, and fragmented `<script>` blocks into a unified `@graph`, and auto-extracts visible FAQs from `<details>/<summary>`, `<dl>/<dt>/<dd>`, and question-headed `<h2>/<h3> + <p>` (excluding hidden/aria-hidden nodes).

### Step 3: Standalone Generators, Live Probes, and CI Badges

- **Generate JSON-LD**: `python scripts/schema_seo.py --generate-schema faq --url https://example.com/faq/ --qa "Is it free?|Yes, 100% local and free."` (supports `faq`, `article`, `blogposting`, `software`, `webapp`, `product`, `organization`, `website`, `profile`, `person`, `breadcrumb`, `howto`; add `--raw-json` for raw JSON).
- **Live Canonical + Redirect Chain + JSON-LD Audit**: `python scripts/schema_seo.py --check-live https://example.com/`.
- **Free robots.txt Generator**: `python scripts/schema_seo.py --generate-robots --base-url https://example.com --robots-preset saas-oss`.
- **CI Gate + SVG Badge**: `python scripts/schema_seo.py --ci --badge assets/seo-score.svg`.

### Step 4: Consult References and Drop-In Assets

- `references/json-ld-types-2026.md`: 2026 Schema.org field matrix, Google Rich Results deprecation timeline, and `@graph` `@id` closure rules.
- `references/canonical-traps-static-sites.md`: Static-site canonical, sitemap, `hreflang`, and pagination traps.
- `references/ssg-integration-guide.md`: Source-level persistence for Astro, Next.js, Vite, Hugo, Jekyll, Docusaurus, and Eleventy.
- `assets/JsonLdHead.astro.txt`, `assets/jsonld-nextjs-helper.ts.txt`, and `assets/schema-ci-gate.yml`: Drop-in components and automated PR scorecard CI gate.

## Gotchas

- Google removed visual FAQ rich result dropdowns across all sites in May 2026 and retired `HowTo` in 2023; use `FAQPage` strictly for AI search (GEO/AEO) clarity and always keep Q&A text visible in non-hidden HTML.
- Always escape `</` as `<\/` inside `<script type="application/ld+json">` so embedded strings never break HTML parsing.
- Never allow paginated pages (`/page/2/`) to canonicalize back to `/page/1/` or root; every paginated page must self-canonicalize.
- Never silently patch `dist/` on an SSG repo and call it done; wire canonical and JSON-LD into the source layout so the next build preserves every fix.
