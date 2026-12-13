#!/usr/bin/env python3
"""Free local robots.txt generator and auditor for static sites (v2.0).

Zero external dependencies (Python 3.8+ stdlib only).
Supports presets: standard, saas-oss, publisher, staging.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SITEMAP_RE = re.compile(r"^\s*Sitemap:\s*(\S+)", re.IGNORECASE | re.MULTILINE)


def generate_robots_txt(
    base_url: str,
    preset: str = "standard",
    disallow_paths: Optional[List[str]] = None,
    sitemap_path: str = "/sitemap.xml",
) -> str:
    base = base_url.rstrip("/")
    sitemap_url = (
        sitemap_path
        if sitemap_path.startswith(("http://", "https://"))
        else f"{base}/{sitemap_path.lstrip('/')}"
    )
    extra_disallows = disallow_paths or []

    if preset == "staging":
        return "# Staging / Preview environment: block all crawlers\nUser-agent: *\nDisallow: /\n"

    lines: List[str] = [
        f"# robots.txt generated for {base} (preset: {preset})",
        "User-agent: *",
        "Allow: /",
    ]
    for p in extra_disallows:
        lines.append(f"Disallow: {p}")

    if preset == "saas-oss":
        lines.extend(
            [
                "",
                "# Allow AI search & citation bots for brand/docs visibility",
                "User-agent: OAI-SearchBot",
                "Allow: /",
                "",
                "User-agent: Claude-SearchBot",
                "Allow: /",
                "",
                "User-agent: PerplexityBot",
                "Allow: /",
            ]
        )
    elif preset == "publisher":
        lines.extend(
            [
                "",
                "# Allow AI search citation bots",
                "User-agent: OAI-SearchBot",
                "Allow: /",
                "",
                "User-agent: Claude-SearchBot",
                "Allow: /",
                "",
                "User-agent: PerplexityBot",
                "Allow: /",
                "",
                "# Opt out of AI model training scrapers",
                "User-agent: GPTBot",
                "Disallow: /",
                "",
                "User-agent: ClaudeBot",
                "Disallow: /",
                "",
                "User-agent: Google-Extended",
                "Disallow: /",
            ]
        )

    lines.extend(["", f"Sitemap: {sitemap_url}", ""])
    return "\n".join(lines)


def audit_robots_txt(robots_path: Path, base_url: str = "") -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    if not robots_path.exists():
        return {
            "exists": False,
            "path": str(robots_path),
            "sitemaps": [],
            "blocks_all": False,
            "issues": [{"code": "ROBOTS_MISSING", "severity": "BLOCKER", "message": "robots.txt not found at site root."}],
        }

    raw_bytes = robots_path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")

    if has_bom:
        issues.append(
            {"code": "ROBOTS_UTF8_BOM", "severity": "WARNING", "message": "robots.txt starts with a UTF-8 BOM."}
        )

    blocks_all = False
    in_wildcard = False
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        lower = stripped.lower()
        if lower.startswith("user-agent:"):
            in_wildcard = stripped.split(":", 1)[1].strip() == "*"
        elif in_wildcard and lower.startswith("disallow:"):
            if stripped.split(":", 1)[1].strip() == "/":
                blocks_all = True

    if blocks_all:
        issues.append(
            {
                "code": "ROBOTS_DISALLOW_ALL",
                "severity": "BLOCKER",
                "message": "robots.txt contains 'User-agent: *' + 'Disallow: /' which blocks all search engines.",
            }
        )

    sitemaps = [m.group(1).strip() for m in SITEMAP_RE.finditer(text)]
    if not sitemaps:
        issues.append(
            {"code": "ROBOTS_NO_SITEMAP", "severity": "WARNING", "message": "robots.txt is missing a Sitemap directive."}
        )
    else:
        for sm in sitemaps:
            if not sm.startswith(("http://", "https://")):
                issues.append(
                    {"code": "ROBOTS_RELATIVE_SITEMAP", "severity": "BLOCKER", "message": f"Sitemap must be an absolute URL (got '{sm}')."}
                )
            elif base_url and not sm.startswith(base_url.rstrip("/")):
                issues.append(
                    {"code": "ROBOTS_SITEMAP_HOST_MISMATCH", "severity": "WARNING", "message": f"Sitemap URL '{sm}' does not match base URL '{base_url}'."}
                )

    return {"exists": True, "path": str(robots_path), "sitemaps": sitemaps, "blocks_all": blocks_all, "issues": issues}
