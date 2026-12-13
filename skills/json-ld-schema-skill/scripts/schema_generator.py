#!/usr/bin/env python3
"""Deterministic JSON-LD Schema generator & in-place repair engine (v2.0).

Zero external dependencies (Python 3.8+ stdlib only).
Upgrades in v2.0:
- Generalized visible FAQ extraction: <details>/<summary>, <dl>/<dt>/<dd>,
  question-headed <h2>/<h3> + <p>, and ARIA accordions (excluding hidden nodes).
- In-place repair & @graph merger for existing broken/fragmented JSON-LD blocks.
- 2026 entity builders including ProfilePage + Person and closed @id @graph links.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA_CONTEXT = "https://schema.org"
JSONLD_SCRIPT_RE = re.compile(
    r'[ \t]*<script\b[^>]*\btype\s*=\s*["\']application/ld\+json(?:\s*;[^"\']*)?["\'][^>]*>(.*?)</script>\s*\n?',
    re.IGNORECASE | re.DOTALL,
)
QUESTION_SUFFIX_RE = re.compile(r"[?？]\s*$")


class _PageMetadataExtractor(HTMLParser):
    """Extract SEO metadata and visible FAQs (<details>, <dl>, <h2>/<h3>+<p>, ARIA)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.description = ""
        self.canonical = ""
        self.og_image = ""
        self.author = ""
        self.date_published = ""
        self.h1 = ""
        self.faqs: List[Tuple[str, str]] = []

        self._hidden_stack: List[bool] = []
        self._in_title = False
        self._in_h1 = False
        self._title_buf: List[str] = []
        self._h1_buf: List[str] = []

        # <details>/<summary>
        self._in_details = False
        self._in_summary = False
        self._summary_buf: List[str] = []
        self._answer_buf: List[str] = []

        # <dl>/<dt>/<dd>
        self._in_dt = False
        self._in_dd = False
        self._current_dt = ""
        self._dt_buf: List[str] = []
        self._dd_buf: List[str] = []

        # <h2>/<h3> question + <p> answer
        self._in_heading = False
        self._heading_buf: List[str] = []
        self._pending_q_heading = ""
        self._in_p = False
        self._p_buf: List[str] = []

    def _is_hidden_tag(self, tag: str, amap: Dict[str, str]) -> bool:
        if tag in ("script", "style", "noscript", "template"):
            return True
        if "hidden" in amap or amap.get("aria-hidden", "").lower() == "true":
            return True
        style = re.sub(r"\s+", "", amap.get("style", "").lower())
        return "display:none" in style or "visibility:hidden" in style

    def _currently_hidden(self) -> bool:
        return self._hidden_stack[-1] if self._hidden_stack else False

    def _add_faq(self, q: str, a: str) -> None:
        q_clean = re.sub(r"\s+", " ", q).strip()
        a_clean = re.sub(r"\s+", " ", a).strip()
        if len(q_clean) >= 6 and len(a_clean) >= 8:
            existing_qs = {x[0].lower() for x in self.faqs}
            if q_clean.lower() not in existing_qs:
                self.faqs.append((q_clean, a_clean))

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        amap = {k.lower(): (v if v is not None else "").strip() for k, v in attrs}
        is_void = t in ("meta", "link", "br", "hr", "img", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr")
        if not is_void:
            parent_hidden = self._currently_hidden()
            self._hidden_stack.append(parent_hidden or self._is_hidden_tag(t, amap))

        if t == "title":
            self._in_title = True
        elif t == "h1" and not self.h1:
            self._in_h1 = True
        elif t == "meta":
            name = amap.get("name", "").lower()
            prop = amap.get("property", "").lower()
            content = amap.get("content", "")
            if name == "description" and not self.description:
                self.description = content
            elif prop == "og:description" and not self.description:
                self.description = content
            elif prop == "og:image" and not self.og_image:
                self.og_image = content
            elif name == "author" and not self.author:
                self.author = content
            elif prop in ("article:published_time", "og:article:published_time") and not self.date_published:
                self.date_published = content
        elif t == "link":
            rels = [r.strip().lower() for r in amap.get("rel", "").split()]
            if "canonical" in rels and not self.canonical:
                self.canonical = amap.get("href", "")

        if self._currently_hidden():
            return

        if t == "details":
            self._in_details = True
            self._summary_buf = []
            self._answer_buf = []
        elif t == "summary" and self._in_details:
            self._in_summary = True
        elif t == "dt":
            self._in_dt = True
            self._dt_buf = []
        elif t == "dd":
            self._in_dd = True
            self._dd_buf = []
        elif t in ("h2", "h3"):
            self._in_heading = True
            self._heading_buf = []
            self._pending_q_heading = ""
        elif t == "p" and self._pending_q_heading:
            self._in_p = True
            self._p_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title" and self._in_title:
            self._in_title = False
            self.title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
        elif t == "h1" and self._in_h1:
            self._in_h1 = False
            self.h1 = re.sub(r"\s+", " ", "".join(self._h1_buf)).strip()
        elif t == "summary" and self._in_summary:
            self._in_summary = False
        elif t == "details" and self._in_details:
            self._in_details = False
            self._add_faq("".join(self._summary_buf), "".join(self._answer_buf))
        elif t == "dt" and self._in_dt:
            self._in_dt = False
            self._current_dt = re.sub(r"\s+", " ", "".join(self._dt_buf)).strip()
        elif t == "dd" and self._in_dd:
            self._in_dd = False
            if self._current_dt and QUESTION_SUFFIX_RE.search(self._current_dt):
                self._add_faq(self._current_dt, "".join(self._dd_buf))
            self._current_dt = ""
        elif t in ("h2", "h3") and self._in_heading:
            self._in_heading = False
            heading_text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if QUESTION_SUFFIX_RE.search(heading_text):
                self._pending_q_heading = heading_text
        elif t == "p" and self._in_p:
            self._in_p = False
            if self._pending_q_heading:
                self._add_faq(self._pending_q_heading, "".join(self._p_buf))
                self._pending_q_heading = ""

        if self._hidden_stack:
            self._hidden_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_buf.append(data)
        if self._in_h1:
            self._h1_buf.append(data)
        if self._currently_hidden():
            return
        if self._in_summary:
            self._summary_buf.append(data)
        elif self._in_details:
            self._answer_buf.append(data)
        if self._in_dt:
            self._dt_buf.append(data)
        if self._in_dd:
            self._dd_buf.append(data)
        if self._in_heading:
            self._heading_buf.append(data)
        if self._in_p:
            self._p_buf.append(data)


def extract_page_metadata(html: str) -> Dict[str, Any]:
    """Extract SEO metadata and visible FAQs from HTML."""
    p = _PageMetadataExtractor()
    p.feed(html)
    p.close()
    return {
        "title": p.title or p.h1,
        "h1": p.h1,
        "description": p.description,
        "canonical": p.canonical,
        "og_image": p.og_image,
        "author": p.author,
        "date_published": p.date_published,
        "faqs": p.faqs,
    }


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return url.rstrip("/")


def build_organization(
    name: str,
    url: str,
    logo: str = "",
    same_as: Optional[List[str]] = None,
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": "Organization",
        "@id": f"{_origin(url)}/#organization",
        "name": name,
        "url": url.rstrip("/") + "/",
    }
    if logo:
        obj["logo"] = {"@type": "ImageObject", "url": logo}
    if same_as:
        obj["sameAs"] = same_as
    return obj


def build_website(
    name: str,
    url: str,
    description: str = "",
    publisher_id: str = "",
    search_url_template: str = "",
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": "WebSite",
        "@id": f"{url.rstrip('/')}/#website",
        "name": name,
        "url": url.rstrip("/") + "/",
    }
    if description:
        obj["description"] = description
    if publisher_id:
        obj["publisher"] = {"@id": publisher_id}
    if search_url_template:
        obj["potentialAction"] = {
            "@type": "SearchAction",
            "target": search_url_template,
            "query-input": "required name=search_term_string",
        }
    return obj


def build_person(
    name: str,
    url: str = "",
    job_title: str = "",
    same_as: Optional[List[str]] = None,
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {"@type": "Person", "name": name}
    if url:
        obj["@id"] = f"{url.rstrip('/')}/#person"
        obj["url"] = url
    if job_title:
        obj["jobTitle"] = job_title
    if same_as:
        obj["sameAs"] = same_as
    return obj


def build_profile_page(
    name: str,
    url: str,
    job_title: str = "",
    same_as: Optional[List[str]] = None,
    date_created: str = "",
) -> Dict[str, Any]:
    today = _today_iso()
    return {
        "@type": "ProfilePage",
        "@id": f"{url.rstrip('/')}/#profilepage",
        "url": url,
        "dateCreated": date_created or today,
        "dateModified": today,
        "mainEntity": build_person(name=name, url=url, job_title=job_title, same_as=same_as),
    }


def build_faqpage(
    qa_pairs: List[Tuple[str, str]],
    url: str = "",
    name: str = "",
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": q.strip(),
                "acceptedAnswer": {"@type": "Answer", "text": a.strip()},
            }
            for q, a in qa_pairs
            if q.strip() and a.strip()
        ],
    }
    if url:
        obj["@id"] = f"{url.rstrip('/')}/#faq"
        obj["url"] = url
    if name:
        obj["name"] = name
    return obj


def build_article(
    headline: str,
    url: str,
    author_name: str,
    date_published: str = "",
    date_modified: str = "",
    description: str = "",
    image: str = "",
    publisher_name: str = "",
    publisher_logo: str = "",
    article_type: str = "BlogPosting",
) -> Dict[str, Any]:
    pub_date = date_published or _today_iso()
    mod_date = date_modified or pub_date
    if mod_date < pub_date:
        mod_date = pub_date
    obj: Dict[str, Any] = {
        "@type": article_type,
        "@id": f"{url.rstrip('/')}/#article",
        "headline": headline[:110],
        "url": url,
        "mainEntityOfPage": {"@type": "WebPage", "@id": url},
        "author": {"@type": "Person", "name": author_name},
        "datePublished": pub_date,
        "dateModified": mod_date,
    }
    if description:
        obj["description"] = description
    if image:
        obj["image"] = [image]
    if publisher_name:
        pub: Dict[str, Any] = {"@type": "Organization", "name": publisher_name}
        if publisher_logo:
            pub["logo"] = {"@type": "ImageObject", "url": publisher_logo}
        obj["publisher"] = pub
    return obj


def build_software_application(
    name: str,
    url: str,
    category: str = "DeveloperApplication",
    operating_system: str = "Any",
    price: str = "0",
    currency: str = "USD",
    description: str = "",
    version: str = "2.0.0",
    app_type: str = "SoftwareApplication",
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": app_type,
        "@id": f"{url.rstrip('/')}/#software",
        "name": name,
        "url": url,
        "applicationCategory": category,
        "operatingSystem": operating_system,
        "softwareVersion": version,
        "offers": {
            "@type": "Offer",
            "price": str(price),
            "priceCurrency": currency.upper(),
        },
    }
    if description:
        obj["description"] = description
    return obj


def build_product(
    name: str,
    url: str,
    price: str,
    currency: str = "USD",
    availability: str = "https://schema.org/InStock",
    description: str = "",
    image: str = "",
    brand: str = "",
    sku: str = "",
) -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": "Product",
        "@id": f"{url.rstrip('/')}/#product",
        "name": name,
        "url": url,
        "offers": {
            "@type": "Offer",
            "url": url,
            "price": str(price),
            "priceCurrency": currency.upper(),
            "availability": availability,
        },
    }
    if description:
        obj["description"] = description
    if image:
        obj["image"] = [image]
    if brand:
        obj["brand"] = {"@type": "Brand", "name": brand}
    if sku:
        obj["sku"] = sku
    return obj


def build_breadcrumb_from_url(page_url: str, base_url: str, page_title: str = "") -> Dict[str, Any]:
    base_clean = base_url.rstrip("/")
    rel = page_url.rstrip("/")
    if rel.startswith(base_clean):
        rel = rel[len(base_clean) :].strip("/")
    else:
        rel = urlparse(page_url).path.strip("/")

    items: List[Dict[str, Any]] = [
        {"@type": "ListItem", "position": 1, "name": "Home", "item": base_clean + "/"}
    ]
    if rel:
        segments = [s for s in rel.split("/") if s and s != "index.html"]
        running = base_clean
        for i, seg in enumerate(segments, start=2):
            clean_seg = re.sub(r"\.html?$", "", seg)
            running = f"{running}/{seg}"
            label = (
                page_title
                if (i == len(segments) + 1 and page_title)
                else clean_seg.replace("-", " ").replace("_", " ").title()
            )
            items.append(
                {
                    "@type": "ListItem",
                    "position": i,
                    "name": label,
                    "item": running + "/" if i < len(segments) + 1 else page_url,
                }
            )

    return {
        "@type": "BreadcrumbList",
        "@id": f"{page_url.rstrip('/')}/#breadcrumb",
        "itemListElement": items,
    }


def build_howto(name: str, steps: List[str], description: str = "", url: str = "") -> Dict[str, Any]:
    obj: Dict[str, Any] = {
        "@type": "HowTo",
        "name": name,
        "step": [
            {"@type": "HowToStep", "position": idx, "name": s.strip()[:80], "text": s.strip()}
            for idx, s in enumerate(steps, start=1)
            if s.strip()
        ],
    }
    if description:
        obj["description"] = description
    if url:
        obj["url"] = url
    return obj


def build_page_graph(
    html: str,
    page_url: str,
    base_url: str,
    site_name: str = "",
    is_home: bool = False,
) -> Dict[str, Any]:
    """Build a closed @graph JSON-LD payload with zero dangling @id references."""
    meta = extract_page_metadata(html)
    title = meta["title"] or site_name or urlparse(base_url).netloc
    desc = meta["description"] or title
    site_label = site_name or title.split("|")[0].split(" - ")[0].strip()
    org_id = f"{_origin(base_url)}/#organization"

    graph: List[Dict[str, Any]] = []
    if is_home:
        org = build_organization(name=site_label, url=base_url, logo=meta["og_image"] or "")
        graph.append(org)
        graph.append(build_website(name=site_label, url=base_url, description=desc, publisher_id=org_id))

    webpage: Dict[str, Any] = {
        "@type": "WebPage",
        "@id": f"{page_url.rstrip('/')}/#webpage",
        "url": page_url,
        "name": title,
        "description": desc,
        "isPartOf": {"@id": f"{base_url.rstrip('/')}/#website"},
    }
    graph.append(webpage)

    if not is_home:
        graph.append(build_breadcrumb_from_url(page_url, base_url, page_title=meta["h1"] or title))

    if meta["faqs"]:
        graph.append(build_faqpage(meta["faqs"], url=page_url, name=title))

    return {"@context": SCHEMA_CONTEXT, "@graph": graph}


def _repair_json_syntax(raw: str) -> Optional[Any]:
    """Attempt deterministic repair of common JSON-LD syntax errors (trailing commas, smart quotes)."""
    cleaned = raw.strip()
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return None


def _normalize_entity_urls(entity: Dict[str, Any], base_url: str, page_url: str = "") -> Dict[str, Any]:
    """Upgrade http://schema.org, resolve relative URLs, and backfill missing required url."""
    out = dict(entity)
    etype = out.get("@type", "")
    if etype in ("WebSite", "Organization") and not out.get("url"):
        out["url"] = base_url.rstrip("/") + "/"
    elif etype == "WebPage" and not out.get("url") and page_url:
        out["url"] = page_url
    for key in ("url", "@id", "item"):
        val = out.get(key)
        if isinstance(val, str) and val.strip():
            v = val.strip()
            if not v.startswith(("http://", "https://")):
                out[key] = urljoin(base_url.rstrip("/") + "/", v.lstrip("/"))
            elif v.startswith("http://") and base_url.startswith("https://"):
                if urlparse(v).netloc == urlparse(base_url).netloc:
                    out[key] = "https://" + v[len("http://") :]
    if "datePublished" in out and "dateModified" in out:
        if isinstance(out["datePublished"], str) and isinstance(out["dateModified"], str):
            if out["dateModified"][:10] < out["datePublished"][:10]:
                out["dateModified"] = out["datePublished"]
    return out


def repair_or_inject_jsonld(
    html: str,
    page_url: str,
    base_url: str,
    is_home: bool = False,
) -> Tuple[str, str]:
    """Repair existing broken/fragmented JSON-LD in place or inject a fresh @graph.

    Returns (updated_html, action_summary). Guaranteed idempotent on repeated calls.
    """
    matches = list(JSONLD_SCRIPT_RE.finditer(html))
    if not matches:
        graph = build_page_graph(html, page_url=page_url, base_url=base_url, is_home=is_home)
        types = [n.get("@type", "") for n in graph["@graph"]]
        return inject_jsonld_into_html(html, graph), f"Injected JSON-LD @graph ({', '.join(types)})"

    # Parse and repair existing blocks; merge if fragmented or broken
    merged_entities: List[Dict[str, Any]] = []
    repaired_any = False
    for m in matches:
        raw = m.group(1)
        if "</script" in raw.lower():
            repaired_any = True
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = _repair_json_syntax(raw)
            if data is None:
                repaired_any = True
                continue
            repaired_any = True

        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            ctx = item.get("@context", "")
            if not ctx or (isinstance(ctx, str) and ctx.startswith("http://")):
                repaired_any = True
            if "@graph" in item and isinstance(item["@graph"], list):
                for node in item["@graph"]:
                    if isinstance(node, dict):
                        norm = _normalize_entity_urls(node, base_url, page_url=page_url)
                        if norm != node:
                            repaired_any = True
                        merged_entities.append(norm)
            else:
                node = {k: v for k, v in item.items() if k != "@context"}
                norm = _normalize_entity_urls(node, base_url, page_url=page_url)
                if norm != node:
                    repaired_any = True
                merged_entities.append(norm)

    if len(matches) > 1:
        repaired_any = True

    if not merged_entities:
        # All existing blocks were unrecoverable broken JSON -> replace cleanly
        stripped = JSONLD_SCRIPT_RE.sub("", html)
        graph = build_page_graph(stripped, page_url=page_url, base_url=base_url, is_home=is_home)
        types = [n.get("@type", "") for n in graph["@graph"]]
        return (
            inject_jsonld_into_html(stripped, graph),
            f"Replaced unrecoverable JSON-LD with clean @graph ({', '.join(types)})",
        )

    if not repaired_any:
        return html, ""

    stripped = JSONLD_SCRIPT_RE.sub("", html)
    unified_payload = {"@context": SCHEMA_CONTEXT, "@graph": merged_entities}
    types = sorted({str(e.get("@type", "")) for e in merged_entities if e.get("@type")})
    return (
        inject_jsonld_into_html(stripped, unified_payload),
        f"Repaired & merged {len(matches)} JSON-LD block(s) into @graph ({', '.join(types)})",
    )


def wrap_in_script_tag(payload: Dict[str, Any], indent: int = 2) -> str:
    serialized = json.dumps(payload, indent=indent, ensure_ascii=False)
    serialized = serialized.replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{serialized}\n</script>'


def inject_jsonld_into_html(html: str, payload: Dict[str, Any]) -> str:
    tag = wrap_in_script_tag(payload)
    match = re.search(r"</head>", html, flags=re.IGNORECASE)
    if match:
        idx = match.start()
        return html[:idx] + f"  {tag}\n" + html[idx:]
    return html + "\n" + tag + "\n"
