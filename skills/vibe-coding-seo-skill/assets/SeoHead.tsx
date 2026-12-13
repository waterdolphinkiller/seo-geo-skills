import { useEffect } from "react";

export interface SeoHeadProps {
  title: string;
  description: string;
  path?: string;
  siteUrl?: string;
  ogImage?: string;
  noindex?: boolean;
  jsonLd?: Record<string, unknown>;
}

const DEFAULT_SITE_URL = "https://example.com";

function upsertMeta(attr: "name" | "property", key: string, content: string) {
  let el = document.head.querySelector(`meta[${attr}="${key}"]`) as HTMLMetaElement | null;
  if (!el) {
    el = document.createElement("meta");
    el.setAttribute(attr, key);
    document.head.appendChild(el);
  }
  el.setAttribute("content", content);
}

function upsertLink(rel: string, href: string) {
  let el = document.head.querySelector(`link[rel="${rel}"]`) as HTMLLinkElement | null;
  if (!el) {
    el = document.createElement("link");
    el.setAttribute("rel", rel);
    document.head.appendChild(el);
  }
  el.setAttribute("href", href);
}

/**
 * Zero-dependency per-route SEO head manager for React / Vite SPAs (Lovable, Bolt.new, Cursor).
 * Works cleanly with build-time prerendering and eliminates duplicate titles and Soft 404s.
 */
export function SeoHead({
  title,
  description,
  path = "/",
  siteUrl = DEFAULT_SITE_URL,
  ogImage,
  noindex = false,
  jsonLd,
}: SeoHeadProps) {
  useEffect(() => {
    const cleanBase = siteUrl.replace(/\/+$/, "");
    const cleanPath = path.startsWith("/") ? path : `/${path}`;
    const canonicalUrl = cleanPath === "/" ? `${cleanBase}/` : `${cleanBase}${cleanPath}`;

    document.title = title;
    upsertMeta("name", "description", description);
    upsertMeta("name", "robots", noindex ? "noindex, nofollow" : "index, follow");
    upsertLink("canonical", canonicalUrl);

    upsertMeta("property", "og:title", title);
    upsertMeta("property", "og:description", description);
    upsertMeta("property", "og:url", canonicalUrl);
    upsertMeta("property", "og:type", "website");
    if (ogImage) {
      upsertMeta("property", "og:image", ogImage);
    }

    upsertMeta("name", "twitter:card", "summary_large_image");
    upsertMeta("name", "twitter:title", title);
    upsertMeta("name", "twitter:description", description);

    const scriptId = "vibe-seo-route-jsonld";
    const existingScript = document.getElementById(scriptId);
    if (jsonLd) {
      const script = existingScript || document.createElement("script");
      script.id = scriptId;
      script.setAttribute("type", "application/ld+json");
      script.textContent = JSON.stringify(jsonLd);
      if (!existingScript) {
        document.head.appendChild(script);
      }
    } else if (existingScript) {
      existingScript.remove();
    }
  }, [title, description, path, siteUrl, ogImage, noindex, jsonLd]);

  return null;
}
