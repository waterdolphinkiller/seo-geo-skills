#!/usr/bin/env node
/**
 * Minimal post-build static prerenderer for exported Vite + React SPAs (Lovable, Bolt.new, Cursor).
 *
 * Usage:
 *   1. npm i -D playwright
 *   2. Copy this file to scripts/prerender.mjs
 *   3. Add to package.json scripts: "postbuild": "node scripts/prerender.mjs"
 */

import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { chromium } from "playwright";

const DIST_DIR = path.resolve("dist");
const SITEMAP_PATH = path.join(DIST_DIR, "sitemap.xml");
const PORT = 4179;

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".webp": "image/webp",
  ".json": "application/json",
  ".xml": "application/xml",
  ".txt": "text/plain",
  ".woff2": "font/woff2",
};

function getRoutesFromSitemap() {
  if (!fs.existsSync(SITEMAP_PATH)) {
    return ["/"];
  }
  const xml = fs.readFileSync(SITEMAP_PATH, "utf-8");
  const matches = [...xml.matchAll(/<loc>(.*?)<\/loc>/g)];
  const routes = new Set(["/"]);
  for (const m of matches) {
    try {
      const url = new URL(m[1].trim());
      routes.add(url.pathname || "/");
    } catch {
      // Ignore malformed URLs
    }
  }
  return [...routes];
}

function startStaticServer() {
  const indexHtml = fs.readFileSync(path.join(DIST_DIR, "index.html"));
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const reqPath = (req.url || "/").split("?")[0];
      let filePath = path.join(DIST_DIR, reqPath === "/" ? "index.html" : reqPath);
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(DIST_DIR, "index.html");
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" });
      res.end(filePath.endsWith("index.html") ? indexHtml : fs.readFileSync(filePath));
    });
    server.listen(PORT, "127.0.0.1", () => resolve(server));
  });
}

async function run() {
  const routes = getRoutesFromSitemap();
  const server = await startStaticServer();
  const browser = await chromium.launch();
  const page = await browser.newPage();

  try {
    for (const route of routes) {
      const targetUrl = `http://127.0.0.1:${PORT}${route}`;
      await page.goto(targetUrl, { waitUntil: "networkidle" });
      await page.waitForFunction(() => {
        const root = document.querySelector("#root, #app");
        return root && root.innerHTML.trim().length > 0;
      }, { timeout: 10000 });

      const html = await page.content();
      const outPath =
        route === "/"
          ? path.join(DIST_DIR, "index.html")
          : path.join(DIST_DIR, route.replace(/^\/+/, ""), "index.html");

      fs.mkdirSync(path.dirname(outPath), { recursive: true });
      fs.writeFileSync(outPath, html, "utf-8");
      console.log(`[prerender] wrote ${path.relative(process.cwd(), outPath)}`);
    }
  } finally {
    await browser.close();
    server.close();
  }
}

run().catch((err) => {
  console.error("[prerender] failed:", err);
  process.exit(1);
});
