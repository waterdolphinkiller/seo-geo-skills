# seo-geo-skills — Local-First SEO & AI GEO Agent Skills Suite

Zero-API-key, zero-dependency Python 3.8+ **Agent Skills** covering the full static-site & vibe-coding indexing lifecycle — from React/Vite SPA source code to GitHub Pages hosting, closed JSON-LD `@graph`, `llms.txt` v2.1, and Google Search Console forensics.

![seo-geo-skills Suite Banner](assets/og.png)

### 1. Install All 5 Skills at Once (`npx skills` / Claude Code Marketplace)

Install globally for **Claude Code**, **Cursor**, **Codex**, **Gemini CLI**, **Windsurf**, and **Antigravity**:

```bash
npx skills add waterdolphinkiller/seo-geo-skills --all -g
```

Or add as a **Claude Code Plugin Marketplace**:

```text
/plugin marketplace add waterdolphinkiller/seo-geo-skills
/plugin install seo-geo-suite@waterdolphinkiller-seo-geo
```

### 2. 5-Step SEO & AI GEO Lifecycle Matrix

Prefer a single skill or the zero-install interactive browser workbenches? Pick the exact lifecycle stage below:

| Step | Lifecycle Layer | Standalone Repo & Docs | Live Browser Workbench | Install Single Skill |
| :--- | :--- | :--- | :--- | :--- |
| **01** | **Code & SPA Layer** (Lovable / Bolt / v0 / Vite) | [vibe-coding-seo-skill](https://github.com/waterdolphinkiller/vibe-coding-seo-skill) | [Open X-Ray Tool](https://waterdolphinkiller.github.io/vibe-coding-seo-skill/) | `npx skills add waterdolphinkiller/vibe-coding-seo-skill` |
| **02** | **Hosting Layer** (GitHub Pages / `.nojekyll` / `/repo/`) | [github-pages-seo-skill](https://github.com/waterdolphinkiller/github-pages-seo-skill) | [Open CLI Builder](https://waterdolphinkiller.github.io/github-pages-seo-skill/) | `npx skills add waterdolphinkiller/github-pages-seo-skill` |
| **03** | **Schema & Canonical Layer** (JSON-LD `@graph` / `robots.txt`) | [json-ld-schema-skill](https://github.com/waterdolphinkiller/json-ld-schema-skill) | [Open CanonLD Studio](https://waterdolphinkiller.github.io/json-ld-schema-skill/) | `npx skills add waterdolphinkiller/json-ld-schema-skill` |
| **04** | **AI Discovery Layer** (`llms.txt` v2.1 / GEO / WAF) | [llms-txt-geo-skill](https://github.com/waterdolphinkiller/llms-txt-geo-skill) | [Open GEO Workbench](https://waterdolphinkiller.github.io/llms-txt-geo-skill/) | `npx skills add waterdolphinkiller/llms-txt-geo-skill` |
| **05** | **Search Console & CI Gate** (GSC `Table.csv` / BOM / `action.yml`) | [gsc-indexing-fix-skill](https://github.com/waterdolphinkiller/gsc-indexing-fix-skill) | [Open GSC Doctor](https://waterdolphinkiller.github.io/gsc-indexing-fix-skill/) | `npx skills add waterdolphinkiller/gsc-indexing-fix-skill` |

## Why This Hub Exists

- **Lightweight Skill Installs**: This hub mirrors only the runtime skill payloads (`SKILL.md`, `scripts/`, `references/`, `assets/`) into `skills/` without cloning five static `docs/` sites or test fixtures.
- **Independent Live Workbenches**: Each standalone repository hosts its own interactive zero-backend browser tool on `waterdolphinkiller.github.io/<repo>/`.
- **GitHub Actions CI Gate**: Use `uses: waterdolphinkiller/gsc-indexing-fix-skill@v2` in your CI workflows for SARIF 2.1.0 & indexing regression checks.

## More Local-First Open-Source Tools

Built by **[waterdolphinkiller](https://github.com/waterdolphinkiller)** — explore the full local-first developer toolkit (including `slimepulse`, `ai-context-workbench`, and `canarycat`) at **[waterdolphinkiller.github.io](https://waterdolphinkiller.github.io/)**.

## License

MIT — see [LICENSE](LICENSE).
