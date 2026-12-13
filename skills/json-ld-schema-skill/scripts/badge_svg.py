#!/usr/bin/env python3
"""Zero-dependency flat vector SVG badge generator for README.md (no external shields.io)."""

from __future__ import annotations

import html
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def render_seo_badge_svg(score: int, indexing_gate: str = "PASS", label: str = "Schema & Canonical") -> str:
    """Render a crisp, self-hosted flat SVG badge."""
    if indexing_gate == "INDEXING_BLOCKED":
        value_text = f"BLOCKED ({score}/100)"
        color = "#dc2626"
    elif score >= 90:
        value_text = f"{score}/100"
        color = "#10b981"
    elif score >= 70:
        value_text = f"{score}/100"
        color = "#f59e0b"
    else:
        value_text = f"{score}/100"
        color = "#ef4444"

    lbl_w = max(96, len(label) * 7 + 18)
    val_w = max(66, len(value_text) * 7 + 18)
    total_w = lbl_w + val_w
    lbl_x = lbl_w / 2
    val_x = lbl_w + val_w / 2

    safe_lbl = html.escape(label)
    safe_val = html.escape(value_text)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="24" role="img" aria-label="{safe_lbl}: {safe_val}">
  <title>{safe_lbl}: {safe_val}</title>
  <rect width="{total_w}" height="24" rx="4" fill="#18181b"/>
  <rect x="{lbl_w}" width="{val_w}" height="24" rx="4" fill="{color}"/>
  <rect x="{lbl_w}" width="6" height="24" fill="{color}"/>
  <g fill="#f4f4f5" text-anchor="middle" font-family="ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif" font-size="11" font-weight="600">
    <text x="{lbl_x:.1f}" y="16">{safe_lbl}</text>
    <text x="{val_x:.1f}" y="16" fill="#09090b">{safe_val}</text>
  </g>
</svg>
"""


def write_badge_svg(output_path: Path, score: int, indexing_gate: str = "PASS") -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_seo_badge_svg(score, indexing_gate=indexing_gate), encoding="utf-8")
    return output_path
