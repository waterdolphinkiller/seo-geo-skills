#!/usr/bin/env python3
"""Zero-API-key llms.txt v2.1, llms-full.txt, .md companion, and skeleton exporter (v0.2).

Implements the llmstxt.org v2.1 specification (November 2026) with:
- UTF-8 without BOM
- H1 site/project title & factual blockquote summary
- Optional standalone `Base URL: https://.../` line
- Descriptive H2 sections (no deprecated `## Optional` magic section)
- Optional `llms-full.txt`, per-page `.md` companions, and `<link rel="describedby">` injection
- Semantic skeleton export (`export_site_skeleton`) for zero-API-key host-Agent refinement
- Context-window budget & token compression reporting
"""

from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse

from html_extract import (
    PageRecord,
    compute_token_efficiency,
    estimate_tokens,
    normalize_base_url,
    scan_site_pages,
)

SECTION_PRIORITY = [
    "Core Pages",
    "Documentation",
    "Guides",
    "Tutorials",
    "API Reference",
    "Reference",
    "Tools",
    "Products",
    "Examples",
    "Blog & Articles",
    "Company & Info",
]


def _pick_site_title(pages: List[PageRecord], site_root: Path, base_url: str) -> str:
    for p in pages:
        if p.url_path == "":
            raw = p.h1 or p.title
            if raw:
                return raw.split("|")[0].split(" - ")[0].strip()
    if base_url:
        parsed = urlparse(base_url)
        seg = parsed.path.strip("/").split("/")[-1] if parsed.path.strip("/") else parsed.netloc
        return seg.replace("-", " ").replace("_", " ").title()
    return site_root.name.replace("-", " ").replace("_", " ").title()


def _pick_site_summary(pages: List[PageRecord], site_title: str) -> str:
    for p in pages:
        if p.url_path == "" and p.description:
            return p.description
    for p in pages:
        if p.description:
            return p.description
    return f"Official website and documentation index for {site_title}."


def _md_companion_rel_path(page: PageRecord) -> str:
    if page.source_kind == "markdown":
        return page.rel_path
    if page.rel_path == "index.html":
        return "index.md"
    if page.rel_path.endswith("/index.html"):
        return page.rel_path[:-11] + "/index.md"
    return str(Path(page.rel_path).with_suffix(".md").as_posix())


def export_site_skeleton(site_root: Path, base_url: str) -> Dict[str, Any]:
    """Export compact semantic skeleton per page so the host AI agent can write ultra-dense v2.1 descriptions at $0 API cost."""
    root = site_root.resolve()
    pages = scan_site_pages(root)
    norm_base = normalize_base_url(base_url)
    indexable = [p for p in pages if not p.is_noindex]
    return {
        "site_title_guess": _pick_site_title(indexable, root, norm_base),
        "base_url": norm_base,
        "token_efficiency": compute_token_efficiency(indexable),
        "pages": [
            {
                "url_path": p.url_path or "index.html",
                "section": p.section,
                "title": p.title,
                "h1": p.h1,
                "current_description": p.description,
                "h2_h3_headings": p.headings,
                "code_languages": p.code_languages,
                "word_count": p.word_count,
                "clean_tokens": p.clean_tokens,
            }
            for p in indexable[:80]
        ],
    }


def build_llms_txt_v21(
    pages: List[PageRecord],
    site_root: Path,
    base_url: str,
    site_title: Optional[str] = None,
    site_summary: Optional[str] = None,
    use_md_links: bool = False,
    max_links: int = 80,
) -> str:
    """Render a strict llmstxt.org v2.1 compliant llms.txt string."""
    norm_base = normalize_base_url(base_url)
    title = (site_title or _pick_site_title(pages, site_root, norm_base)).strip()
    summary = (site_summary or _pick_site_summary(pages, title)).strip()
    summary = re.sub(r"\s+", " ", summary)

    indexable = [p for p in pages if not p.is_noindex][:max_links]

    grouped: Dict[str, List[PageRecord]] = OrderedDict()
    for sec in SECTION_PRIORITY:
        grouped[sec] = []
    for p in indexable:
        grouped.setdefault(p.section, []).append(p)

    lines: List[str] = [
        f"# {title}",
        "",
        f"> {summary}",
        "",
    ]
    if norm_base:
        lines.append(f"Base URL: {norm_base}/")
        lines.append("")

    for sec_name, sec_pages in grouped.items():
        if not sec_pages:
            continue
        lines.append(f"## {sec_name}")
        lines.append("")
        for p in sec_pages:
            if use_md_links:
                target = _md_companion_rel_path(p)
            else:
                target = p.url_path if p.url_path else "index.html"
            target = quote(target, safe="/")
            link_title = p.title.replace("[", "(").replace("]", ")")
            desc = re.sub(r"\s+", " ", p.description).strip()
            if desc:
                lines.append(f"- [{link_title}]({target}): {desc}")
            else:
                lines.append(f"- [{link_title}]({target})")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_llms_full_txt(
    pages: List[PageRecord],
    site_root: Path,
    base_url: str,
    site_title: Optional[str] = None,
    site_summary: Optional[str] = None,
    max_chars_per_page: int = 12000,
) -> str:
    """Render concatenated Markdown companion file llms-full.txt."""
    norm_base = normalize_base_url(base_url)
    title = (site_title or _pick_site_title(pages, site_root, norm_base)).strip()
    summary = (site_summary or _pick_site_summary(pages, title)).strip()
    indexable = [p for p in pages if not p.is_noindex]

    chunks: List[str] = [
        f"# {title}",
        "",
        f"> {summary}",
        "",
    ]
    if norm_base:
        chunks.append(f"Base URL: {norm_base}/")
        chunks.append("")

    for p in indexable:
        path = quote(p.url_path if norm_base else p.rel_path, safe="/")
        url = f"{norm_base}/{path}".rstrip("/") if norm_base else path
        body = p.markdown_body.strip()
        if len(body) > max_chars_per_page:
            body = body[:max_chars_per_page].rstrip() + "\n\n[Truncated for context efficiency]"
        chunks.append(f"## {p.title}")
        chunks.append("")
        chunks.append(f"Source: {url}")
        chunks.append("")
        if body:
            chunks.append(body)
            chunks.append("")

    return "\n".join(chunks).rstrip() + "\n"


def generate_llms_files(
    site_root: Path,
    base_url: str,
    site_title: Optional[str] = None,
    site_summary: Optional[str] = None,
    include_full: bool = False,
    include_md_companions: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate llms.txt (v2.1) and optional llms-full.txt / .md companions locally."""
    root = site_root.resolve()
    pages = scan_site_pages(root)
    efficiency = compute_token_efficiency(pages)
    llms_content = build_llms_txt_v21(
        pages=pages,
        site_root=root,
        base_url=base_url,
        site_title=site_title,
        site_summary=site_summary,
        use_md_links=include_md_companions,
    )

    written: List[str] = []
    llms_path = root / "llms.txt"
    if not dry_run:
        llms_path.write_text(llms_content, encoding="utf-8", newline="\n")
    written.append(llms_path.name)

    llms_tokens = estimate_tokens(llms_content)
    full_bytes = 0
    full_tokens = 0
    if include_full:
        full_content = build_llms_full_txt(
            pages=pages,
            site_root=root,
            base_url=base_url,
            site_title=site_title,
            site_summary=site_summary,
        )
        full_path = root / "llms-full.txt"
        full_bytes = len(full_content.encode("utf-8"))
        full_tokens = estimate_tokens(full_content)
        if not dry_run:
            full_path.write_text(full_content, encoding="utf-8", newline="\n")
        written.append(full_path.name)

    md_count = 0
    if include_md_companions:
        for p in pages:
            if p.is_noindex or p.source_kind == "markdown":
                continue
            md_rel = _md_companion_rel_path(p)
            md_path = root / md_rel
            md_text = f"# {p.title}\n\n"
            if p.description:
                md_text += f"> {p.description}\n\n"
            md_text += (p.markdown_body or "").strip() + "\n"
            if not dry_run:
                md_path.parent.mkdir(parents=True, exist_ok=True)
                md_path.write_text(md_text, encoding="utf-8", newline="\n")
            md_count += 1

    return {
        "action": "generate_llms_txt",
        "dry_run": dry_run,
        "pages_indexed": len([p for p in pages if not p.is_noindex]),
        "llms_txt_bytes": len(llms_content.encode("utf-8")),
        "llms_txt_tokens": llms_tokens,
        "llms_txt_ctx_128k_pct": round((llms_tokens / 128000.0) * 100.0, 3),
        "llms_full_bytes": full_bytes,
        "llms_full_tokens": full_tokens,
        "md_companions_written": md_count,
        "token_efficiency": efficiency,
        "files": written,
    }


def inject_discoverability_links(
    site_root: Path,
    base_url: str,
    include_md_alternate: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Inject v2.1 link relations (<link rel='describedby'> and optional markdown alternate) into HTML <head>."""
    root = site_root.resolve()
    norm_base = normalize_base_url(base_url)
    parsed = urlparse(norm_base) if norm_base else None
    subpath = parsed.path.rstrip("/") if parsed and parsed.path not in ("", "/") else ""
    llms_href = f"{subpath}/llms.txt"

    pages = scan_site_pages(root)
    modified: List[str] = []

    for p in pages:
        if p.source_kind != "html" or p.is_noindex:
            continue
        html_path = root / p.rel_path
        raw = html_path.read_text(encoding="utf-8", errors="ignore")
        if "</head>" not in raw.lower():
            continue

        tags_to_add: List[str] = []
        if not p.has_describedby:
            tags_to_add.append(f'  <link rel="describedby" href="{llms_href}" type="text/markdown">')
        if include_md_alternate and not p.has_md_alternate:
            md_rel = _md_companion_rel_path(p)
            md_href = f"{subpath}/{quote(md_rel, safe='/')}"
            tags_to_add.append(f'  <link rel="alternate" type="text/markdown" href="{md_href}">')

        if not tags_to_add:
            continue

        injection = "\n".join(tags_to_add) + "\n</head>"
        updated = re.sub(r"</head>", injection, raw, count=1, flags=re.IGNORECASE)
        if updated != raw:
            if not dry_run:
                html_path.write_text(updated, encoding="utf-8", newline="\n")
            modified.append(p.rel_path)

    return {
        "action": "inject_discoverability_links",
        "dry_run": dry_run,
        "llms_href": llms_href,
        "files_modified": len(modified),
        "sample_files": modified[:10],
    }
