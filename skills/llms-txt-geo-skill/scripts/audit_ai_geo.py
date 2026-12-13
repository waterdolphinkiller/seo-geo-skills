#!/usr/bin/env python3
"""17-check Dual-Dimension llms.txt v2.1 & 2026 AI Crawler GEO Auditor (v0.2).

Python 3.8+ standard library only. Zero API keys required.
Bayesian two-dimension scoring:
- AI Search Citation Readiness (60%): robots.txt AI search bots, static HTML
  readability, multi-bot live WAF/403/SPA probe, citable structure & freshness,
  JSON-LD entity grounding, and explicit training/Content-Signal policy.
- Agentic & Docs Readiness (40%): llms.txt v2.1 compliance, UTF-8 no BOM,
  local link resolution, Base URL, no legacy ## Optional, token budget,
  <link rel="describedby">, .md/llms-full.txt companions, and .nojekyll.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote
from typing import Any, Dict, List, Optional, Tuple

from html_extract import (
    PageRecord,
    auto_detect_site_root,
    compute_token_efficiency,
    detect_framework,
    estimate_tokens,
    infer_base_url,
    normalize_base_url,
    recommend_crawler_policy,
    scan_site_pages,
)

CRITICAL_AI_SEARCH_BOTS = [
    "OAI-SearchBot",
    "Claude-SearchBot",
    "PerplexityBot",
    "Googlebot",
    "Meta-WebIndexer",
    "DuckAssistBot",
]

LIVE_PROBE_BOTS = [
    ("OAI-SearchBot", "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot"),
    ("Claude-SearchBot", "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; Claude-SearchBot/1.0; +https://claude.com/crawling"),
    ("PerplexityBot", "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot"),
    ("Googlebot", "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"),
]

TRAINING_BOTS_AND_TOKENS = [
    "GPTBot",
    "ClaudeBot",
    "CCBot",
    "Bytespider",
    "Meta-ExternalAgent",
    "Google-Extended",
    "Applebot-Extended",
]


def parse_robots_txt(raw: str) -> Dict[str, Any]:
    """Parse robots.txt groups, directives, sitemaps, and Content-Signal lines."""
    groups: Dict[str, List[Tuple[str, str]]] = {}
    current_agents: List[str] = []
    sitemaps: List[str] = []
    content_signals: List[str] = []

    for raw_line in raw.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = [x.strip() for x in line.split(":", 1)]
        kl = key.lower()
        if kl == "user-agent":
            agent = val.lower()
            if current_agents and groups.get(current_agents[-1]):
                current_agents = [agent]
            else:
                current_agents.append(agent)
            groups.setdefault(agent, [])
        elif kl in {"allow", "disallow"}:
            for ag in current_agents:
                groups.setdefault(ag, []).append((kl, val))
        elif kl == "sitemap":
            sitemaps.append(val)
        elif kl == "content-signal":
            content_signals.append(val)

    return {
        "groups": groups,
        "sitemaps": sitemaps,
        "content_signals": content_signals,
    }


def is_bot_blocked_at_root(parsed_robots: Dict[str, Any], bot_name: str) -> bool:
    """Return True if a bot is blocked from '/' under exact match or '*' fallback."""
    groups = parsed_robots["groups"]
    rules = groups.get(bot_name.lower())
    if rules is None:
        rules = groups.get("*", [])
    if not rules:
        return False

    best_len = -1
    blocked = False
    for directive, path in rules:
        if path == "":
            continue
        if path == "/" or path == "/*":
            plen = len(path)
            if plen > best_len or (plen == best_len and directive == "allow"):
                best_len = plen
                blocked = directive == "disallow"
    return blocked


def _probe_http(url: str, user_agent: str, accept: str = "*/*", timeout: int = 8) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": accept,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            ctype = resp.headers.get("Content-Type", "")
            csig = resp.headers.get("Content-Signal", "")
            link_hdr = resp.headers.get("Link", "")
            body_bytes = resp.read(4096)
            return {
                "ok": True,
                "status": status,
                "final_url": resp.geturl(),
                "content_type": ctype,
                "content_signal": csig,
                "link_header": link_hdr,
                "has_bom": body_bytes.startswith(b"\xef\xbb\xbf"),
                "body_head": body_bytes.decode("utf-8", errors="ignore")[:400],
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)}


def _check(
    check_id: str,
    dimension: str,
    tier: str,
    status: str,
    weight: int,
    message: str,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "id": check_id,
        "dimension": dimension,
        "tier": tier,
        "status": status,
        "weight": weight,
        "message": message,
        "details": details or {},
    }


def _dimension_score(checks: List[Dict[str, Any]], dimension: str) -> int:
    active = [c for c in checks if c["dimension"] == dimension and c["status"] != "SKIP"]
    total = sum(c["weight"] for c in active) or 1
    earned = 0.0
    for c in active:
        if c["status"] == "PASS":
            earned += c["weight"]
        elif c["status"] == "WARN":
            earned += c["weight"] * 0.5
    return int(round((earned / total) * 100))


def _grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _validate_llms_txt(
    llms_path: Path, site_root: Path, base_url: str
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {"exists": False, "bytes": 0, "tokens": 0, "ctx_128k_pct": 0.0, "link_count": 0}

    if not llms_path.is_file():
        checks.append(_check("LLMS_TXT_EXISTS", "agentic_docs", "BLOCKER", "FAIL", 24, "Missing llms.txt at site root. Run `--fix` to build a zero-API-key v2.1 file."))
        checks.append(_check("LLMS_TXT_NO_BOM", "agentic_docs", "BLOCKER", "SKIP", 8, "Skipped because llms.txt is missing."))
        checks.append(_check("LLMS_TXT_V21_STRUCTURE", "agentic_docs", "BLOCKER", "SKIP", 18, "Skipped because llms.txt is missing."))
        checks.append(_check("LLMS_TXT_LINKS_RESOLVE", "agentic_docs", "BLOCKER", "SKIP", 16, "Skipped because llms.txt is missing."))
        checks.append(_check("LLMS_TXT_BASE_URL", "agentic_docs", "POLISH", "SKIP", 6, "Skipped because llms.txt is missing."))
        checks.append(_check("LLMS_TXT_NO_LEGACY_OPTIONAL", "agentic_docs", "POLISH", "SKIP", 4, "Skipped because llms.txt is missing."))
        checks.append(_check("LLMS_TXT_CONTEXT_SIZE", "agentic_docs", "POLISH", "SKIP", 6, "Skipped because llms.txt is missing."))
        return checks, meta

    raw_bytes = llms_path.read_bytes()
    text = raw_bytes.decode("utf-8-sig", errors="ignore")
    tokens = estimate_tokens(text)
    meta["exists"] = True
    meta["bytes"] = len(raw_bytes)
    meta["tokens"] = tokens
    meta["ctx_128k_pct"] = round((tokens / 128000.0) * 100.0, 3)

    if len(raw_bytes.strip()) == 0:
        checks.append(_check("LLMS_TXT_EXISTS", "agentic_docs", "BLOCKER", "FAIL", 24, "llms.txt exists but is empty."))
        return checks, meta

    checks.append(_check("LLMS_TXT_EXISTS", "agentic_docs", "BLOCKER", "PASS", 24, f"Found llms.txt ({len(raw_bytes):,} bytes, ~{tokens:,} tokens)."))

    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        checks.append(_check("LLMS_TXT_NO_BOM", "agentic_docs", "BLOCKER", "FAIL", 8, "llms.txt starts with a UTF-8 BOM (EF BB BF). Re-save as plain UTF-8 so strict H1 parsers do not break."))
    else:
        checks.append(_check("LLMS_TXT_NO_BOM", "agentic_docs", "BLOCKER", "PASS", 8, "UTF-8 without BOM."))

    lines = text.splitlines()
    non_empty = [ln.strip() for ln in lines if ln.strip()]
    h1_lines = [ln for ln in non_empty if re.match(r"^#\s+\S+", ln)]
    h2_lines = [ln for ln in non_empty if re.match(r"^##\s+\S+", ln)]
    has_h1_first = bool(non_empty and re.match(r"^#\s+\S+", non_empty[0]))
    has_blockquote = any(ln.startswith("> ") for ln in non_empty[:10])
    link_matches = re.findall(r"^\s*[-*]\s+\[([^\]]+)\]\(([^)]+)\)", text, re.MULTILINE)
    meta["link_count"] = len(link_matches)

    issues: List[str] = []
    if not has_h1_first:
        issues.append("First non-empty line must be an H1 (# Project Name).")
    if len(h1_lines) > 1:
        issues.append(f"Found {len(h1_lines)} H1 headings; v2.1 reserves H1 for the single top title.")
    if not has_blockquote:
        issues.append("Missing top blockquote (> short factual summary).")
    if not h2_lines:
        issues.append("No H2 (## Section) file-list sections found.")
    if not link_matches:
        issues.append("No markdown file-list links (- [Title](url)) found.")

    if issues:
        checks.append(_check("LLMS_TXT_V21_STRUCTURE", "agentic_docs", "BLOCKER", "FAIL", 18, "llms.txt violates v2.1 format: " + " ".join(issues), {"issues": issues}))
    else:
        checks.append(_check("LLMS_TXT_V21_STRUCTURE", "agentic_docs", "BLOCKER", "PASS", 18, f"Valid llms.txt v2.1 structure ({len(h2_lines)} H2 sections, {len(link_matches)} links)."))

    base_url_match = re.search(r"^Base URL:\s*(https?://\S+)\s*$", text, re.MULTILINE)
    declared_base = normalize_base_url(base_url_match.group(1)) if base_url_match else normalize_base_url(base_url)
    if base_url_match:
        checks.append(_check("LLMS_TXT_BASE_URL", "agentic_docs", "POLISH", "PASS", 6, f"Declares v2.1 Base URL: {base_url_match.group(1)}"))
    else:
        checks.append(_check("LLMS_TXT_BASE_URL", "agentic_docs", "POLISH", "WARN", 6, "Missing v2.1 `Base URL: https://.../` header for token-saving relative links."))

    root = site_root.resolve()

    def local_file_exists(relative: str) -> bool:
        path = Path(relative)
        if path.anchor:
            return False
        try:
            target = (root / path).resolve()
            target.relative_to(root)
            return target.is_file()
        except (OSError, ValueError, RuntimeError):
            return False

    broken: List[str] = []
    checked_local = 0
    for _, href in link_matches:
        href_clean = href.strip().split("#", 1)[0].split("?", 1)[0]
        if not href_clean:
            continue
        if href_clean.startswith(("http://", "https://")):
            if declared_base and href_clean.startswith(declared_base):
                rel_candidate = href_clean[len(declared_base):].lstrip("/")
            else:
                continue
        else:
            rel_candidate = href_clean.lstrip("/")

        checked_local += 1
        # Decode after removing literal query/fragment delimiters, exactly once.
        relative = unquote(rel_candidate).rstrip("/")
        candidates = (
            (relative, relative + "/index.html", relative + ".html")
            if relative else ("index.html", "index.md")
        )
        if not any(local_file_exists(path) for path in candidates):
            broken.append(href)

    if broken:
        checks.append(_check("LLMS_TXT_LINKS_RESOLVE", "agentic_docs", "BLOCKER", "FAIL", 16, f"{len(broken)} of {checked_local} local links in llms.txt do not resolve on disk.", {"broken_links": broken[:15]}))
    else:
        checks.append(_check("LLMS_TXT_LINKS_RESOLVE", "agentic_docs", "BLOCKER", "PASS", 16, f"All {checked_local} checked local links resolve cleanly on disk."))

    if any(re.match(r"^##\s+optional\s*$", ln, re.IGNORECASE) for ln in h2_lines):
        checks.append(_check("LLMS_TXT_NO_LEGACY_OPTIONAL", "agentic_docs", "POLISH", "WARN", 4, "Uses legacy `## Optional` section (dropped in llmstxt.org v2.1, Nov 2026)."))
    else:
        checks.append(_check("LLMS_TXT_NO_LEGACY_OPTIONAL", "agentic_docs", "POLISH", "PASS", 4, "Uses descriptive H2 headings (no deprecated `## Optional`)."))

    kb = len(raw_bytes) / 1024.0
    if kb > 50:
        checks.append(_check("LLMS_TXT_CONTEXT_SIZE", "agentic_docs", "POLISH", "WARN", 6, f"llms.txt is {kb:.1f} KB (~{tokens:,} tokens, > 50 KB). Keep llms.txt concise and move full prose to llms-full.txt."))
    else:
        checks.append(_check("LLMS_TXT_CONTEXT_SIZE", "agentic_docs", "POLISH", "PASS", 6, f"Compact context footprint: {kb:.1f} KB (~{tokens:,} tokens, {meta['ctx_128k_pct']}% of 128K window)."))

    return checks, meta


def run_audit(
    site_root: Path,
    base_url: str = "",
    check_live: bool = False,
) -> Dict[str, Any]:
    """Run all 17 dual-dimension llms.txt v2.1 & 2026 AI crawler GEO checks."""
    root = site_root.resolve()
    framework, persistence_hint = detect_framework(root)
    inferred_url, url_source = infer_base_url(root)
    effective_base = normalize_base_url(base_url) if base_url else inferred_url

    pages: List[PageRecord] = scan_site_pages(root)
    token_efficiency = compute_token_efficiency(pages)
    rec_policy, rec_reason = recommend_crawler_policy(pages, framework)

    checks: List[Dict[str, Any]] = []

    # --- DIMENSION 1: AI SEARCH CITATION READINESS (60%) ---
    robots_path = root / "robots.txt"
    if not robots_path.is_file():
        checks.append(_check("ROBOTS_TXT_EXISTS", "ai_search", "BLOCKER", "FAIL", 14, "Missing robots.txt at site root. Run `--fix` to configure 2026 AI crawler rules."))
        checks.append(_check("AI_SEARCH_CRAWLERS_ALLOWED", "ai_search", "BLOCKER", "WARN", 24, "No robots.txt found; AI search crawlers default to allowed unless blocked by CDN/WAF."))
        checks.append(_check("AI_TRAINING_POLICY_EXPLICIT", "ai_search", "POLISH", "WARN", 10, f"No explicit AI training policy or Content-Signal. Recommended: `--policy {rec_policy}`."))
    else:
        raw_robots = robots_path.read_text(encoding="utf-8", errors="ignore")
        parsed_robots = parse_robots_txt(raw_robots)
        checks.append(_check("ROBOTS_TXT_EXISTS", "ai_search", "BLOCKER", "PASS", 14, "Found robots.txt."))

        blocked_search = [b for b in CRITICAL_AI_SEARCH_BOTS if is_bot_blocked_at_root(parsed_robots, b)]
        if blocked_search:
            checks.append(_check("AI_SEARCH_CRAWLERS_ALLOWED", "ai_search", "BLOCKER", "FAIL", 24, f"AI search/citation crawlers blocked in robots.txt: {', '.join(blocked_search)}. This removes your site from live AI answers.", {"blocked_search_bots": blocked_search}))
        else:
            checks.append(_check("AI_SEARCH_CRAWLERS_ALLOWED", "ai_search", "BLOCKER", "PASS", 24, "All critical AI search & citation crawlers (OAI-SearchBot, Claude-SearchBot, PerplexityBot, Googlebot) are allowed."))

        declared_agents = set(parsed_robots["groups"].keys())
        has_training_rules = any(b.lower() in declared_agents for b in TRAINING_BOTS_AND_TOKENS)
        has_content_signal = bool(parsed_robots["content_signals"])
        if has_training_rules and has_content_signal:
            checks.append(_check("AI_TRAINING_POLICY_EXPLICIT", "ai_search", "POLISH", "PASS", 10, f"Explicit AI policy & Content-Signal ({parsed_robots['content_signals'][0]}) declared."))
        elif has_training_rules or has_content_signal:
            checks.append(_check("AI_TRAINING_POLICY_EXPLICIT", "ai_search", "POLISH", "WARN", 10, "Partial AI policy in robots.txt. Declare both explicit training bot rules and a `Content-Signal:` directive."))
        else:
            checks.append(_check("AI_TRAINING_POLICY_EXPLICIT", "ai_search", "POLISH", "WARN", 10, f"No explicit AI training rules or Content-Signal. Recommended: `--policy {rec_policy}`."))

    html_pages = [p for p in pages if p.source_kind == "html" and not p.is_noindex]
    spa_shells = [p.rel_path for p in html_pages if p.is_spa_shell]
    if spa_shells:
        checks.append(_check("HTML_READABLE_NO_SPA_SHELL", "ai_search", "BLOCKER", "FAIL", 22, f"Detected {len(spa_shells)} empty JS SPA shell page(s) (< 25 readable words). AI fetchers frequently skip client JS.", {"spa_pages": spa_shells[:10]}))
    elif html_pages:
        avg_words = int(sum(p.word_count for p in html_pages) / max(len(html_pages), 1))
        checks.append(_check("HTML_READABLE_NO_SPA_SHELL", "ai_search", "BLOCKER", "PASS", 22, f"{len(html_pages)} HTML pages contain static readable content (avg {avg_words} words/page; {token_efficiency['compression_pct']}% HTML noise filtered)."))
    else:
        checks.append(_check("HTML_READABLE_NO_SPA_SHELL", "ai_search", "BLOCKER", "PASS", 22, f"Scanned {len(pages)} Markdown source document(s)."))

    # Citable structure & freshness check (First Principles)
    indexable = [p for p in pages if not p.is_noindex]
    if indexable:
        structured_pages = [p for p in indexable if (len(p.headings) >= 2 or p.has_table or p.has_faq_signal)]
        fresh_pages = [p for p in indexable if p.has_freshness_signal]
        if structured_pages and fresh_pages:
            checks.append(_check("CITABLE_STRUCTURE_CHECK", "ai_search", "POLISH", "PASS", 10, f"Strong citable structure ({len(structured_pages)}/{len(indexable)} pages with clear H2/H3/table/FAQ) and freshness signals ({len(fresh_pages)}/{len(indexable)})."))
        elif structured_pages:
            checks.append(_check("CITABLE_STRUCTURE_CHECK", "ai_search", "POLISH", "WARN", 10, f"Good heading/table structure ({len(structured_pages)}/{len(indexable)} pages), but missing `<time>` or `dateModified` freshness signals."))
        else:
            checks.append(_check("CITABLE_STRUCTURE_CHECK", "ai_search", "POLISH", "WARN", 10, "Pages lack clear H2/H3 hierarchy, comparison tables, FAQ blocks, or freshness dates that AI search engines quote."))
    else:
        checks.append(_check("CITABLE_STRUCTURE_CHECK", "ai_search", "POLISH", "SKIP", 10, "No indexable pages found."))

    if html_pages:
        ld_pages = [p for p in html_pages if p.has_json_ld]
        if ld_pages:
            sample_types = sorted({t for p in ld_pages for t in p.json_ld_types})
            checks.append(_check("STRUCTURED_DATA_JSON_LD", "ai_search", "POLISH", "PASS", 10, f"JSON-LD structured data present on {len(ld_pages)}/{len(html_pages)} pages ({', '.join(sample_types[:6])})."))
        else:
            checks.append(_check("STRUCTURED_DATA_JSON_LD", "ai_search", "POLISH", "WARN", 10, "No JSON-LD structured data found. Add Organization/WebSite/SoftwareApplication/FAQPage schema for entity grounding."))
    else:
        checks.append(_check("STRUCTURED_DATA_JSON_LD", "ai_search", "POLISH", "SKIP", 10, "No HTML pages scanned."))

    # Live multi-bot WAF + SPA trap + Markdown-for-Agents probe
    live_info: Dict[str, Any] = {}
    if check_live and effective_base:
        llms_url = f"{effective_base}/llms.txt"
        llms_probe = _probe_http(llms_url, LIVE_PROBE_BOTS[0][1], accept="text/markdown, text/plain, */*;q=0.5")
        bot_results: Dict[str, Dict[str, Any]] = {}
        waf_blocked_bots: List[str] = []
        for bot_name, ua in LIVE_PROBE_BOTS:
            res = _probe_http(effective_base + "/", ua, accept="text/markdown, text/html;q=0.9")
            bot_results[bot_name] = {
                "status": res.get("status", 0),
                "content_type": res.get("content_type", ""),
                "content_signal": res.get("content_signal", ""),
                "markdown_for_agents": "text/markdown" in res.get("content_type", "").lower(),
            }
            if res.get("status", 0) in {401, 403, 429, 503} or not res.get("ok"):
                waf_blocked_bots.append(f"{bot_name} (HTTP {res.get('status', 0)})")

        live_info = {"llms_txt": llms_probe, "bot_probes": bot_results}
        ctype = llms_probe.get("content_type", "").lower()
        head = llms_probe.get("body_head", "").lstrip().lower()
        is_html_trap = llms_probe.get("ok") and ("text/html" in ctype or head.startswith(("<!doctype html", "<html")))

        if waf_blocked_bots:
            checks.append(_check("LIVE_MULTI_BOT_WAF_PROBE", "ai_search", "BLOCKER", "FAIL", 10, f"Live WAF/CDN blocked AI search bot(s): {', '.join(waf_blocked_bots)}. Check Cloudflare Bot Fight Mode or firewall rules.", live_info))
        elif not llms_probe.get("ok"):
            checks.append(_check("LIVE_MULTI_BOT_WAF_PROBE", "ai_search", "BLOCKER", "FAIL", 10, f"Live /llms.txt failed (HTTP {llms_probe.get('status', 0)}) while AI search bots reached homepage.", live_info))
        elif is_html_trap:
            checks.append(_check("LIVE_MULTI_BOT_WAF_PROBE", "ai_search", "BLOCKER", "FAIL", 10, f"SPA catch-all trap: {llms_url} returned HTTP 200 with HTML (`{ctype}`) instead of plain text/markdown.", live_info))
        else:
            md_agents = any(v["markdown_for_agents"] for v in bot_results.values())
            extra = " + Cloudflare Markdown for Agents active" if md_agents else ""
            checks.append(_check("LIVE_MULTI_BOT_WAF_PROBE", "ai_search", "BLOCKER", "PASS", 10, f"All 4 AI search bots reached live site (HTTP 200) and /llms.txt served clean Markdown{extra}.", live_info))
    else:
        checks.append(_check("LIVE_MULTI_BOT_WAF_PROBE", "ai_search", "BLOCKER", "SKIP", 10, "Pass `--check-live` to test OAI-SearchBot/Claude-SearchBot/PerplexityBot/Googlebot against live WAF & SPA traps."))

    # --- DIMENSION 2: AGENTIC & DOCS READINESS (40%) ---
    llms_checks, llms_meta = _validate_llms_txt(root / "llms.txt", root, effective_base)
    checks.extend(llms_checks)

    if html_pages:
        with_desc = [p for p in html_pages if p.has_describedby]
        if len(with_desc) == len(html_pages):
            checks.append(_check("DISCOVERABILITY_DESCRIBEDBY", "agentic_docs", "POLISH", "PASS", 8, f"All {len(html_pages)} HTML pages include `<link rel=\"describedby\">` pointing to llms.txt."))
        else:
            checks.append(_check("DISCOVERABILITY_DESCRIBEDBY", "agentic_docs", "POLISH", "WARN", 8, f"{len(with_desc)}/{len(html_pages)} HTML pages include v2.1 `<link rel=\"describedby\">`. Run `--fix` to inject."))
    else:
        checks.append(_check("DISCOVERABILITY_DESCRIBEDBY", "agentic_docs", "POLISH", "SKIP", 8, "No HTML pages scanned."))

    has_full = (root / "llms-full.txt").is_file()
    full_tokens = estimate_tokens((root / "llms-full.txt").read_text(encoding="utf-8", errors="ignore")) if has_full else 0
    md_alt_count = len([p for p in html_pages if p.has_md_alternate])
    if has_full or md_alt_count > 0:
        checks.append(_check("MARKDOWN_COMPANIONS", "agentic_docs", "POLISH", "PASS", 6, f"Markdown companions ready (llms-full.txt: {has_full} [~{full_tokens:,} tokens], .md alternates: {md_alt_count})."))
    else:
        checks.append(_check("MARKDOWN_COMPANIONS", "agentic_docs", "POLISH", "WARN", 6, "No llms-full.txt or per-page .md companions detected. Pass `--full` or `--md-companions` for coding agents."))

    has_underscore = any(p.name.startswith("_") and p.is_dir() and p.name != "__pycache__" for p in root.iterdir())
    is_gh_pages = "github.io" in effective_base or (root / "CNAME").is_file() or (root.parent / "CNAME").is_file()
    if is_gh_pages or has_underscore:
        if (root / ".nojekyll").is_file() or (root.parent / ".nojekyll").is_file():
            checks.append(_check("NOJEKYLL_GITHUB_PAGES", "agentic_docs", "POLISH", "PASS", 4, "Found .nojekyll for clean GitHub Pages static serving."))
        else:
            checks.append(_check("NOJEKYLL_GITHUB_PAGES", "agentic_docs", "POLISH", "WARN", 4, "GitHub Pages site without .nojekyll; Jekyll may ignore underscore paths or alter plain files."))
    else:
        checks.append(_check("NOJEKYLL_GITHUB_PAGES", "agentic_docs", "POLISH", "SKIP", 4, "Not a GitHub Pages repository with underscore assets."))

    # Bayesian two-dimension weighted score (60% AI Search Citation + 40% Agentic & Docs)
    ai_search_score = _dimension_score(checks, "ai_search")
    agentic_docs_score = _dimension_score(checks, "agentic_docs")
    overall_score = int(round(ai_search_score * 0.60 + agentic_docs_score * 0.40))
    overall_grade = _grade(overall_score)

    summary = {
        "pass": sum(1 for c in checks if c["status"] == "PASS"),
        "warn": sum(1 for c in checks if c["status"] == "WARN"),
        "fail": sum(1 for c in checks if c["status"] == "FAIL"),
        "skip": sum(1 for c in checks if c["status"] == "SKIP"),
    }

    site_label = effective_base or root.name
    blind_test_prompt = (
        f"Read ONLY {site_label}/llms.txt (do not browse other pages yet). "
        f"In 3 bullet points, explain what this project does, who it is for, and which exact URL I should read first to get started."
    )

    return {
        "site_root": str(root),
        "base_url": effective_base,
        "base_url_source": url_source if not base_url else "cli",
        "framework": framework,
        "persistence_hint": persistence_hint,
        "recommended_policy": rec_policy,
        "recommended_policy_reason": rec_reason,
        "pages_scanned": len(pages),
        "token_efficiency": token_efficiency,
        "llms_txt": llms_meta,
        "llms_full_tokens": full_tokens,
        "score": overall_score,
        "grade": overall_grade,
        "scores": {
            "overall": overall_score,
            "grade": overall_grade,
            "ai_search": ai_search_score,
            "agentic_docs": agentic_docs_score,
        },
        "summary": summary,
        "checks": checks,
        "live": live_info,
        "blind_test_prompt": blind_test_prompt,
    }


def format_tiered_report(report: Dict[str, Any]) -> str:
    """Format audit result as a crisp Dual-Dimension BLOCKERS -> POLISH terminal dashboard."""
    s = report["scores"]
    te = report["token_efficiency"]
    lm = report["llms_txt"]

    lines: List[str] = [
        f"AI GEO Audit: {s['overall']}/100 (Grade {s['grade']})  |  AI Search: {s['ai_search']}/100 (60%)  |  Agentic Docs: {s['agentic_docs']}/100 (40%)",
        f"Site Root   : {report['site_root']}",
        f"Base URL    : {report['base_url'] or '(not detected - pass --base-url)'} [{report['base_url_source']}]",
        f"Framework   : {report['framework']} | Pages: {report['pages_scanned']} | Policy Rec: {report['recommended_policy']}",
        f"Token Noise : HTML ~{te['raw_html_tokens']:,} tok -> Clean MD ~{te['clean_markdown_tokens']:,} tok (Saved {te['compression_pct']}% | $0 API Cost)",
    ]
    if lm["exists"]:
        lines.append(
            f"Ctx Budget  : llms.txt ~{lm['tokens']:,} tok ({lm['ctx_128k_pct']}% of 128K window)"
            + (f" | llms-full.txt ~{report['llms_full_tokens']:,} tok" if report["llms_full_tokens"] else "")
        )
    lines.append("")

    blockers = [c for c in report["checks"] if c["tier"] == "BLOCKER" and c["status"] == "FAIL"]
    polish = [c for c in report["checks"] if c["status"] == "WARN"]
    passed = [c for c in report["checks"] if c["status"] == "PASS"]

    if blockers:
        lines.append(f"BLOCKERS ({len(blockers)} FAIL):")
        for c in blockers:
            lines.append(f"  [FAIL] [{c['dimension']}] {c['id']}: {c['message']}")
        lines.append("")
    else:
        lines.append("BLOCKERS: 0 failures.")
        lines.append("")

    if polish:
        lines.append(f"POLISH ({len(polish)} WARN):")
        for c in polish:
            lines.append(f"  [WARN] [{c['dimension']}] {c['id']}: {c['message']}")
        lines.append("")

    lines.append(f"PASSED ({len(passed)}): " + ", ".join(c["id"] for c in passed))
    lines.append(f"Persistence : {report['persistence_hint']}")
    lines.append(f"Blind-Test  : {report['blind_test_prompt']}")
    return "\n".join(lines)
