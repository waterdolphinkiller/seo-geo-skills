#!/usr/bin/env python3
"""
badge_svg.py - Generate crisp, self-hosted flat SVG badges with zero external
img.shields.io dependencies.
"""

from __future__ import annotations

import os
from xml.sax.saxutils import escape


def render_badge(label: str, value: str, color: str = "#1F6F50") -> str:
    lw = max(46, len(label) * 7 + 16)
    vw = max(48, len(value) * 7 + 16)
    tw = lw + vw
    lx = lw / 2
    vx = lw + vw / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{tw}" height="22" role="img" '
        f'aria-label="{escape(label)}: {escape(value)}">\n'
        f'  <rect width="{tw}" height="22" rx="4" fill="#23252A"/>\n'
        f'  <rect x="{lw}" width="{vw}" height="22" rx="4" fill="{color}"/>\n'
        f'  <rect x="{lw}" width="4" height="22" fill="{color}"/>\n'
        f'  <g fill="#FFFFFF" text-anchor="middle" font-family="ui-sans-serif, system-ui, -apple-system, sans-serif" font-size="11" font-weight="600">\n'
        f'    <text x="{lx:.1f}" y="15">{escape(label)}</text>\n'
        f'    <text x="{vx:.1f}" y="15">{escape(value)}</text>\n'
        f'  </g>\n'
        f'</svg>\n'
    )


def generate_default_badges(assets_dir: str) -> None:
    os.makedirs(assets_dir, exist_ok=True)
    specs = [
        ("badge-zero-deps.svg", "dependencies", "zero (stdlib)", "#1F6F50"),
        ("badge-python.svg", "python", "3.8+", "#2C5282"),
        ("badge-tests.svg", "tests", "25/25 passing", "#1F6F50"),
        ("badge-oauth.svg", "GSC OAuth", "not required", "#9C4221"),
    ]
    for fname, label, value, color in specs:
        with open(os.path.join(assets_dir, fname), "w", encoding="utf-8", newline="\n") as f:
            f.write(render_badge(label, value, color))


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    generate_default_badges(os.path.join(root, "assets"))
    print("Generated self-hosted SVG badges in assets/.")
