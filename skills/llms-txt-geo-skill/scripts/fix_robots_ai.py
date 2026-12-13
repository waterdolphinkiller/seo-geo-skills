#!/usr/bin/env python3
"""Deterministic robots.txt AI crawler policy updater (v0.2, 2026 business-model taxonomy).

Supports two evidence-based policies (with backward-compatible aliases):
- saas-oss (alias: allow-all): Explicitly allow AI search/citation crawlers AND
  documented model training crawlers so LLMs recall your product/docs even in
  non-search prompts. Sets `Content-Signal: ai-train=yes, search=yes, ai-input=yes`.
- publisher (alias: search-only): Allow AI search/citation crawlers and user
  fetchers so your site is cited in ChatGPT, Claude, and Perplexity, while opting
  out of model training crawlers & control tokens. Sets
  `Content-Signal: ai-train=no, search=yes, ai-input=yes`.

Preserves existing custom Disallow and Sitemap directives.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from html_extract import normalize_base_url

MARKER_START = "# --- BEGIN AI CRAWLER POLICY (llms-txt-geo-skill) ---"
MARKER_END = "# --- END AI CRAWLER POLICY (llms-txt-geo-skill) ---"

POLICY_ALIASES = {
    "saas-oss": "saas-oss",
    "allow-all": "saas-oss",
    "publisher": "publisher",
    "search-only": "publisher",
}

AI_SEARCH_BOTS = [
    "OAI-SearchBot",
    "Claude-SearchBot",
    "PerplexityBot",
    "Meta-WebIndexer",
    "DuckAssistBot",
    "Amzn-SearchBot",
    "MistralAI-Index",
]

AI_USER_FETCHERS = [
    "ChatGPT-User",
    "Claude-User",
    "Perplexity-User",
]

AI_TRAINING_BOTS = [
    "GPTBot",
    "ClaudeBot",
    "CCBot",
    "Bytespider",
    "Meta-ExternalAgent",
    "Google-Extended",
    "Applebot-Extended",
]


def _render_policy_block(canonical_policy: str) -> str:
    lines: List[str] = [MARKER_START]
    if canonical_policy == "publisher":
        lines.append("# Policy: publisher (Allow AI search citations; opt out of model training)")
        for bot in AI_SEARCH_BOTS + AI_USER_FETCHERS:
            lines.append(f"User-agent: {bot}")
            lines.append("Allow: /")
            lines.append("")
        lines.append("# Opt out of AI model training crawlers & training control tokens")
        for bot in AI_TRAINING_BOTS:
            lines.append(f"User-agent: {bot}")
            lines.append("Disallow: /")
            lines.append("")
        lines.append("Content-Signal: ai-train=no, search=yes, ai-input=yes")
    else:
        lines.append("# Policy: saas-oss (Allow AI search citations + model training for brand & docs recall)")
        for bot in AI_SEARCH_BOTS + AI_USER_FETCHERS + ["GPTBot", "ClaudeBot", "Google-Extended"]:
            lines.append(f"User-agent: {bot}")
            lines.append("Allow: /")
            lines.append("")
        lines.append("Content-Signal: ai-train=yes, search=yes, ai-input=yes")
    lines.append(MARKER_END)
    return "\n".join(lines)


def fix_robots_ai(
    site_root: Path,
    base_url: str,
    policy: str = "saas-oss",
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Create or update robots.txt with a 2026 business-model-aware AI crawler policy."""
    canonical = POLICY_ALIASES.get(policy)
    if not canonical:
        raise ValueError(
            f"Unsupported policy: {policy}. Use 'saas-oss' (or 'allow-all') or 'publisher' (or 'search-only')."
        )

    root = site_root.resolve()
    robots_path = root / "robots.txt"
    norm_base = normalize_base_url(base_url)

    if robots_path.is_file():
        existing = robots_path.read_text(encoding="utf-8", errors="ignore")
    else:
        existing = "User-agent: *\nAllow: /\n"

    pattern = re.compile(
        re.escape(MARKER_START) + r".*?" + re.escape(MARKER_END) + r"\n?",
        re.DOTALL,
    )
    cleaned = pattern.sub("", existing).rstrip()

    if not re.search(r"(?im)^user-agent:\s*\*\s*$", cleaned):
        cleaned = ("User-agent: *\nAllow: /\n\n" + cleaned).strip()

    block = _render_policy_block(canonical)
    updated = cleaned + "\n\n" + block + "\n"

    if norm_base and (root / "sitemap.xml").is_file():
        if not re.search(r"(?im)^sitemap:\s*", updated):
            updated += f"\nSitemap: {norm_base}/sitemap.xml\n"

    changed = updated != existing
    if changed and not dry_run:
        robots_path.write_text(updated, encoding="utf-8", newline="\n")

    return {
        "action": "fix_robots_ai",
        "policy": canonical,
        "dry_run": dry_run,
        "changed": changed,
        "path": str(robots_path.name),
    }
