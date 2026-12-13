#!/usr/bin/env python3
"""Zero-dependency SVG badge generator for AI GEO Score (v0.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict


def _score_color(score: int) -> str:
    if score >= 90:
        return "#16a34a"
    if score >= 80:
        return "#2563eb"
    if score >= 70:
        return "#ca8a04"
    return "#dc2626"


def render_geo_badge_svg(score: int, grade: str, label: str = "AI GEO Score") -> str:
    """Render a crisp flat vector SVG badge suitable for GitHub READMEs."""
    value = f"{score}/100 ({grade})"
    left_w = max(86, len(label) * 7 + 16)
    right_w = max(86, len(value) * 7 + 16)
    total_w = left_w + right_w
    color = _score_color(score)
    left_x = left_w / 2.0
    right_x = left_w + right_w / 2.0

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="20" role="img" '
        f'aria-label="{label}: {value}">'
        f'<title>{label}: {value}</title>'
        f'<linearGradient id="s" x2="0" y2="100%">'
        f'<stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        f'<stop offset="1" stop-opacity=".1"/>'
        f'</linearGradient>'
        f'<clipPath id="r"><rect width="{total_w}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)">'
        f'<rect width="{left_w}" height="20" fill="#1f2937"/>'
        f'<rect x="{left_w}" width="{right_w}" height="20" fill="{color}"/>'
        f'<rect width="{total_w}" height="20" fill="url(#s)"/>'
        f'</g>'
        f'<g fill="#fff" text-anchor="middle" '
        f'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
        f'<text x="{left_x:.1f}" y="15" fill="#010101" fill-opacity=".3">{label}</text>'
        f'<text x="{left_x:.1f}" y="14">{label}</text>'
        f'<text x="{right_x:.1f}" y="15" fill="#010101" fill-opacity=".3">{value}</text>'
        f'<text x="{right_x:.1f}" y="14">{value}</text>'
        f'</g>'
        f'</svg>\n'
    )


def write_geo_badge(output_path: Path, score: int, grade: str, dry_run: bool = False) -> Dict[str, Any]:
    svg = render_geo_badge_svg(score=score, grade=grade)
    if not dry_run:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(svg, encoding="utf-8", newline="\n")
    return {
        "action": "write_geo_badge",
        "dry_run": dry_run,
        "path": str(output_path),
        "score": score,
        "grade": grade,
    }
