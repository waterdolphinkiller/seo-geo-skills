#!/usr/bin/env python3
"""Offline JSON-LD Schema.org and 2026 Google Rich Results validator (v2.0).

Zero external dependencies (Python 3.8+ stdlib only).
Validates:
- JSON syntax, trailing commas, unescaped </script>
- @context and @type rules aligned with 2026 Google Rich Results
- Explicit 2026 deprecation notices for HowTo and FAQPage SERP dropdowns
- Required & recommended fields including ProfilePage and Person
- ISO-8601 dates + dateModified >= datePublished
- ISO-4217 3-letter priceCurrency on Offer objects
- @graph internal @id reference closure (no dangling @id anchors)
- FAQPage visible-content parity (ignoring hidden / aria-hidden="true" nodes)
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ISO_DATE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
ISO_4217_RE = re.compile(r"^[A-Z]{3}$")

VALID_CONTEXTS = {
    "https://schema.org",
    "https://schema.org/",
    "http://schema.org",
    "http://schema.org/",
}

# 2026 Google Rich Results deprecation registry
DEPRECATED_GOOGLE_RICH_RESULTS: Dict[str, str] = {
    "HowTo": "Google deprecated HowTo rich results in 2023. Retained only as general semantic metadata.",
    "FAQPage": "Google removed FAQ rich result dropdowns across all sites in May 2026; keep FAQPage for AI search (GEO/AEO) clarity only, never for Google SERP dropdowns.",
    "CourseInfo": "Google retired Course Info rich results in June 2025.",
    "ClaimReview": "Google retired ClaimReview rich results in June 2025.",
    "PracticeProblem": "Google retired PracticeProblem rich results in January 2026.",
}

TYPE_RULES: Dict[str, Dict[str, List[str]]] = {
    "WebSite": {
        "required": ["name", "url"],
        "recommended": ["description", "publisher"],
    },
    "WebPage": {
        "required": ["name", "url"],
        "recommended": ["description", "isPartOf"],
    },
    "Organization": {
        "required": ["name", "url"],
        "recommended": ["logo", "sameAs"],
    },
    "Person": {
        "required": ["name"],
        "recommended": ["url", "sameAs", "jobTitle"],
    },
    "ProfilePage": {
        "required": ["mainEntity"],
        "recommended": ["dateCreated", "dateModified", "url"],
    },
    "Article": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "dateModified", "publisher", "mainEntityOfPage"],
    },
    "BlogPosting": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "dateModified", "publisher", "mainEntityOfPage"],
    },
    "NewsArticle": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "dateModified", "publisher", "mainEntityOfPage"],
    },
    "FAQPage": {
        "required": ["mainEntity"],
        "recommended": ["name", "url"],
    },
    "SoftwareApplication": {
        "required": ["name", "applicationCategory", "offers"],
        "recommended": ["operatingSystem", "url", "description", "softwareVersion"],
    },
    "WebApplication": {
        "required": ["name", "applicationCategory", "offers"],
        "recommended": ["operatingSystem", "url", "description", "browserRequirements"],
    },
    "Product": {
        "required": ["name", "offers"],
        "recommended": ["image", "description", "brand", "sku"],
    },
    "BreadcrumbList": {
        "required": ["itemListElement"],
        "recommended": [],
    },
    "HowTo": {
        "required": ["name", "step"],
        "recommended": ["description", "totalTime", "image"],
    },
}

URL_FIELDS = {"url", "@id", "sameAs", "item"}
DATE_FIELDS = {"datePublished", "dateModified", "dateCreated", "uploadDate", "startDate", "endDate"}


class _JsonLdHtmlExtractor(HTMLParser):
    """Extract raw JSON-LD script blocks and truly visible body text (excluding hidden nodes)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[Dict[str, Any]] = []
        self._in_jsonld = False
        self._buf: List[str] = []
        self._block_line = 0
        self._hidden_stack: List[bool] = []
        self._visible_chunks: List[str] = []

    def _is_hidden_tag(self, tag: str, amap: Dict[str, str]) -> bool:
        if tag in ("script", "style", "noscript", "template", "head"):
            return True
        if "hidden" in amap:
            return True
        if amap.get("aria-hidden", "").lower() == "true":
            return True
        style = re.sub(r"\s+", "", amap.get("style", "").lower())
        if "display:none" in style or "visibility:hidden" in style:
            return True
        return False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        amap = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "script":
            script_type = amap.get("type", "").split(";")[0].strip().lower()
            if script_type == "application/ld+json":
                self._in_jsonld = True
                self._buf = []
                self._block_line = self.getpos()[0]
        is_void = t in ("meta", "link", "br", "hr", "img", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr")
        if not is_void:
            parent_hidden = self._hidden_stack[-1] if self._hidden_stack else False
            self._hidden_stack.append(parent_hidden or self._is_hidden_tag(t, amap))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script" and self._in_jsonld:
            self.blocks.append({"line": self._block_line, "raw": "".join(self._buf).strip()})
            self._in_jsonld = False
            self._buf = []
        if self._hidden_stack:
            self._hidden_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._buf.append(data)
        else:
            currently_hidden = self._hidden_stack[-1] if self._hidden_stack else False
            if not currently_hidden:
                cleaned = data.strip()
                if cleaned:
                    self._visible_chunks.append(cleaned)

    @property
    def visible_text(self) -> str:
        return " ".join(self._visible_chunks)


def extract_jsonld_from_html(html: str) -> Tuple[List[Dict[str, Any]], str]:
    """Return (list of {line, raw} JSON-LD blocks, visible body text excluding hidden nodes)."""
    parser = _JsonLdHtmlExtractor()
    parser.feed(html)
    parser.close()
    return parser.blocks, parser.visible_text


def _is_valid_context(ctx: Any) -> bool:
    if isinstance(ctx, str):
        return ctx.strip() in VALID_CONTEXTS
    if isinstance(ctx, list):
        return any(_is_valid_context(item) for item in ctx)
    if isinstance(ctx, dict):
        vocab = ctx.get("@vocab", "")
        return isinstance(vocab, str) and vocab.strip() in VALID_CONTEXTS
    return False


def _is_absolute_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _normalize_types(type_val: Any) -> List[str]:
    if isinstance(type_val, str):
        return [type_val]
    if isinstance(type_val, list):
        return [t for t in type_val if isinstance(t, str)]
    return []


def _flatten_entities(data: Any) -> List[Dict[str, Any]]:
    entities: List[Dict[str, Any]] = []
    if isinstance(data, list):
        for item in data:
            entities.extend(_flatten_entities(item))
    elif isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            for node in data["@graph"]:
                if isinstance(node, dict):
                    entities.append(node)
        else:
            entities.append(data)
    return entities


def _collect_id_refs(obj: Any, refs: Set[str]) -> None:
    """Collect stub references of shape {'@id': '...'} (no @type) inside an entity."""
    if isinstance(obj, dict):
        if set(obj.keys()) == {"@id"} and isinstance(obj["@id"], str):
            refs.add(obj["@id"].strip())
            return
        for k, v in obj.items():
            if k != "@id":
                _collect_id_refs(v, refs)
    elif isinstance(obj, list):
        for item in obj:
            _collect_id_refs(item, refs)


def _validate_offers(offers: Any, parent_type: str, errors: List[str], warnings: List[str]) -> None:
    offer_list = offers if isinstance(offers, list) else [offers]
    for idx, off in enumerate(offer_list, start=1):
        if not isinstance(off, dict):
            errors.append(f"{parent_type}.offers[{idx}] must be an Offer object.")
            continue
        if "price" not in off and "lowPrice" not in off:
            errors.append(f"{parent_type}.offers[{idx}] is missing 'price'.")
        currency = off.get("priceCurrency")
        if not currency:
            errors.append(f"{parent_type}.offers[{idx}] is missing 'priceCurrency' (ISO-4217 e.g. USD).")
        elif not isinstance(currency, str) or not ISO_4217_RE.match(currency.strip()):
            errors.append(
                f"{parent_type}.offers[{idx}].priceCurrency '{currency}' is not a valid 3-letter ISO-4217 code."
            )
        if parent_type == "Product" and not off.get("availability"):
            warnings.append(f"Product.offers[{idx}] is missing recommended 'availability' (e.g. https://schema.org/InStock).")


def _validate_faq_entity(
    entity: Dict[str, Any],
    visible_text_lower: Optional[str],
    errors: List[str],
    warnings: List[str],
) -> None:
    main_entity = entity.get("mainEntity")
    if isinstance(main_entity, dict):
        main_entity = [main_entity]
    if not isinstance(main_entity, list) or not main_entity:
        errors.append("FAQPage.mainEntity must be a non-empty array of Question items.")
        return
    for idx, q in enumerate(main_entity, start=1):
        if not isinstance(q, dict):
            errors.append(f"FAQPage.mainEntity[{idx}] must be an object.")
            continue
        if "Question" not in _normalize_types(q.get("@type")):
            errors.append(f"FAQPage.mainEntity[{idx}] is missing @type: 'Question'.")
        q_name = str(q.get("name", "")).strip()
        if not q_name:
            errors.append(f"FAQPage.mainEntity[{idx}] is missing non-empty 'name'.")
        ans = q.get("acceptedAnswer")
        if not isinstance(ans, dict):
            errors.append(f"FAQPage.mainEntity[{idx}] is missing 'acceptedAnswer' object.")
            continue
        if "Answer" not in _normalize_types(ans.get("@type")):
            errors.append(f"FAQPage.mainEntity[{idx}].acceptedAnswer is missing @type: 'Answer'.")
        a_text = str(ans.get("text", "")).strip()
        if not a_text:
            errors.append(f"FAQPage.mainEntity[{idx}].acceptedAnswer is missing non-empty 'text'.")
        if visible_text_lower is not None and q_name:
            probe = re.sub(r"\s+", " ", q_name.lower()).strip("?.!？。 ")
            if len(probe) >= 8 and probe[:20] not in visible_text_lower:
                warnings.append(
                    f"FAQPage question #{idx} ('{q_name[:36]}...') was not found in visible HTML text "
                    "(hidden/aria-hidden nodes are excluded)."
                )


def _validate_breadcrumb_entity(entity: Dict[str, Any], errors: List[str], warnings: List[str]) -> None:
    items = entity.get("itemListElement")
    if not isinstance(items, list) or not items:
        errors.append("BreadcrumbList.itemListElement must be a non-empty array.")
        return
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            errors.append(f"BreadcrumbList.itemListElement[{idx}] must be an object.")
            continue
        if "position" not in item:
            errors.append(f"BreadcrumbList.itemListElement[{idx}] is missing 'position'.")
        if not str(item.get("name", "")).strip():
            errors.append(f"BreadcrumbList.itemListElement[{idx}] is missing 'name'.")
        item_url = item.get("item")
        if idx < len(items) and not item_url:
            warnings.append(f"BreadcrumbList.itemListElement[{idx}] should include an absolute 'item' URL.")
        elif isinstance(item_url, str) and item_url and not _is_absolute_url(item_url):
            errors.append(f"BreadcrumbList.itemListElement[{idx}].item must be an absolute URL: '{item_url}'.")


def _validate_entity_fields(
    entity: Dict[str, Any],
    visible_text_lower: Optional[str],
    errors: List[str],
    warnings: List[str],
    notices: List[str],
    expected_canonical: Optional[str] = None,
) -> List[str]:
    types = _normalize_types(entity.get("@type"))
    if not types:
        errors.append("JSON-LD entity is missing '@type'.")
        return []

    for t in types:
        if t in DEPRECATED_GOOGLE_RICH_RESULTS:
            notices.append(f"[2026-INFO] {t}: {DEPRECATED_GOOGLE_RICH_RESULTS[t]}")

        rule = TYPE_RULES.get(t)
        if rule:
            for req in rule["required"]:
                val = entity.get(req)
                if val is None or val == "" or val == []:
                    errors.append(f"{t} is missing required property '{req}'.")
            for rec in rule["recommended"]:
                val = entity.get(rec)
                if val is None or val == "" or val == []:
                    warnings.append(f"{t} is missing recommended property '{rec}'.")

        if t == "FAQPage":
            _validate_faq_entity(entity, visible_text_lower, errors, warnings)
        elif t == "BreadcrumbList":
            _validate_breadcrumb_entity(entity, errors, warnings)
        elif t in ("Product", "SoftwareApplication", "WebApplication") and entity.get("offers") is not None:
            _validate_offers(entity["offers"], t, errors, warnings)
        elif t in ("Article", "BlogPosting", "NewsArticle"):
            headline = entity.get("headline")
            if isinstance(headline, str) and len(headline) > 110:
                warnings.append(f"{t}.headline is {len(headline)} chars (Google recommends <= 110 chars).")
            if expected_canonical:
                meop = entity.get("mainEntityOfPage")
                meop_id = meop.get("@id", "") if isinstance(meop, dict) else (meop if isinstance(meop, str) else "")
                if meop_id and meop_id != expected_canonical:
                    warnings.append(
                        f"{t}.mainEntityOfPage ('{meop_id}') does not match page canonical ('{expected_canonical}')."
                    )

    # Validate URL and Date formats + dateModified >= datePublished
    pub_day = ""
    mod_day = ""
    for key, val in entity.items():
        if key in URL_FIELDS:
            vals = val if isinstance(val, list) else [val]
            for v in vals:
                if isinstance(v, str) and v.strip():
                    if not _is_absolute_url(v):
                        errors.append(f"{types[0]}.{key} must be an absolute http(s) URL (got '{v}').")
                    elif v.strip().startswith("http://"):
                        warnings.append(f"{types[0]}.{key} uses http:// instead of https:// ('{v}').")
        elif key in DATE_FIELDS and isinstance(val, str) and val.strip():
            m = ISO_DATE_RE.match(val.strip())
            if not m:
                errors.append(f"{types[0]}.{key} is not valid ISO-8601 date format (got '{val}').")
            else:
                if key == "datePublished":
                    pub_day = m.group(1)
                elif key == "dateModified":
                    mod_day = m.group(1)

    if pub_day and mod_day and mod_day < pub_day:
        errors.append(f"{types[0]}.dateModified ('{mod_day}') is earlier than datePublished ('{pub_day}').")

    return types


def validate_jsonld_block(
    raw_json: str,
    visible_text: Optional[str] = None,
    line: int = 0,
    expected_canonical: Optional[str] = None,
    is_home: bool = False,
) -> Dict[str, Any]:
    """Validate a single JSON-LD script block including @graph @id closure."""
    errors: List[str] = []
    warnings: List[str] = []
    notices: List[str] = []
    types_found: List[str] = []

    if not raw_json.strip():
        return {
            "line": line,
            "valid_json": False,
            "types": [],
            "errors": ["Empty <script type='application/ld+json'> block."],
            "warnings": [],
            "notices": [],
            "dangling_ids": [],
        }

    if "</script" in raw_json.lower():
        errors.append("JSON-LD contains unescaped '</script' sequence which breaks HTML parsing.")

    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return {
            "line": line,
            "valid_json": False,
            "types": [],
            "errors": [f"Invalid JSON syntax at line {exc.lineno}, col {exc.colno}: {exc.msg}"],
            "warnings": [],
            "notices": [],
            "dangling_ids": [],
        }

    top_items = parsed if isinstance(parsed, list) else [parsed]
    for item in top_items:
        if not isinstance(item, dict):
            errors.append("Top-level JSON-LD value must be an object or array of objects.")
            continue
        ctx = item.get("@context")
        if not ctx:
            errors.append("Missing '@context' (expected 'https://schema.org').")
        elif not _is_valid_context(ctx):
            errors.append(f"Invalid '@context': {ctx!r} (expected 'https://schema.org').")
        elif isinstance(ctx, str) and ctx.strip().startswith("http://"):
            warnings.append("'@context' uses 'http://schema.org'; prefer 'https://schema.org'.")

    visible_lower = re.sub(r"\s+", " ", visible_text.lower()) if visible_text is not None else None
    entities = _flatten_entities(parsed)
    if not entities:
        errors.append("JSON-LD contains no Schema.org entities.")

    defined_ids: Set[str] = set()
    referenced_ids: Set[str] = set()
    for entity in entities:
        if isinstance(entity.get("@id"), str) and entity["@id"].strip():
            defined_ids.add(entity["@id"].strip())
        _collect_id_refs(entity, referenced_ids)
        types_found.extend(
            _validate_entity_fields(
                entity,
                visible_lower,
                errors,
                warnings,
                notices,
                expected_canonical=expected_canonical,
            )
        )

    # Check @graph @id closure: on homepage all internal #fragment refs must resolve;
    # on inner pages allow external site-wide /#website and /#organization anchors.
    dangling_ids: List[str] = []
    for ref in sorted(referenced_ids):
        if ref in defined_ids:
            continue
        if not is_home and (ref.endswith("/#website") or ref.endswith("/#organization")):
            continue
        dangling_ids.append(ref)
        warnings.append(f"Dangling @id reference '{ref}' has no matching entity definition in @graph.")

    return {
        "line": line,
        "valid_json": True,
        "types": types_found,
        "entity_count": len(entities),
        "errors": errors,
        "warnings": warnings,
        "notices": notices,
        "dangling_ids": dangling_ids,
    }


def validate_html_jsonld(
    html: str,
    page_label: str = "",
    expected_canonical: Optional[str] = None,
    is_home: bool = False,
) -> Dict[str, Any]:
    """Extract and validate all JSON-LD blocks in an HTML document."""
    blocks, visible_text = extract_jsonld_from_html(html)
    results = [
        validate_jsonld_block(
            b["raw"],
            visible_text=visible_text,
            line=b["line"],
            expected_canonical=expected_canonical,
            is_home=is_home,
        )
        for b in blocks
    ]
    all_types: List[str] = []
    all_errors: List[str] = []
    all_warnings: List[str] = []
    all_notices: List[str] = []
    all_dangling: List[str] = []
    for r in results:
        all_types.extend(r["types"])
        all_errors.extend(r["errors"])
        all_warnings.extend(r["warnings"])
        all_notices.extend(r["notices"])
        all_dangling.extend(r["dangling_ids"])

    return {
        "page": page_label,
        "block_count": len(blocks),
        "types": sorted(set(all_types)),
        "valid_json_all": all(r["valid_json"] for r in results) if results else False,
        "errors": all_errors,
        "warnings": all_warnings,
        "notices": sorted(set(all_notices)),
        "dangling_ids": sorted(set(all_dangling)),
        "blocks": results,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python schema_validator.py <file.html|file.json>")
        sys.exit(1)
    path = sys.argv[1]
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    out = validate_jsonld_block(content) if path.lower().endswith(".json") else validate_html_jsonld(content, page_label=path)
    print(json.dumps(out, indent=2, ensure_ascii=False))
