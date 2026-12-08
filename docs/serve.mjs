// Host the built docs: `npm run serve` (builds first) or `node serve.mjs`.
//
// Serves .vitepress/dist with clean URLs, and forwards /api (HTTP and the
// run-log WebSocket) to QSTUDIO_API_URL, so the interactive pages work against
// a real API exactly as with `npm run dev`. No dependencies beyond Node.
//
//   HOST=0.0.0.0 PORT=4173 QSTUDIO_API_URL=http://localhost:8000 node serve.mjs

import { createReadStream, statSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".vitepress/dist/", import.meta.url));
const api = new URL(process.env.QSTUDIO_API_URL ?? "http://localhost:8000");
const apiBase = api.pathname.replace(/\/$/, "");
const host = process.env.HOST ?? "0.0.0.0";
const port = Number(process.env.PORT ?? 4173);

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".woff2": "font/woff2",
  ".txt": "text/plain; charset=utf-8",
};

function file(path) {
  try {
    const st = statSync(path);
    return st.isFile() ? path : null;
  } catch {
    return null;
  }
}

/** /guide/tour -> guide/tour.html, /playground/ -> playground/index.html. */
function resolve(urlPath) {
  const clean = normalize(decodeURIComponent(urlPath)).replace(/^(\.\.[/\\])+/, "");
  const base = join(root, clean);
  if (!base.startsWith(root.replace(/\/$/, ""))) return null;
  return file(base) ?? file(`${base}.html`) ?? file(join(base, "index.html"));
}

function upstreamPath(url) {
  return apiBase + url.replace(/^\/api/, "");
}

const server = http.createServer((req, res) => {
  const url = req.url ?? "/";
  if (url === "/api" || url.startsWith("/api/")) {
    const proxied = http.request(
      { host: api.hostname, port: api.port || 80, method: req.method, path: upstreamPath(url), headers: { ...req.headers, host: api.host } },
      (up) => {
        res.writeHead(up.statusCode ?? 502, up.headers);
        up.pipe(res);
      },
    );
    proxied.on("error", (e) => {
      res.writeHead(502, { "content-type": "application/json" });
      res.end(JSON.stringify({ detail: `docs proxy: no API at ${api.origin} (${e.code ?? e.message})` }));
    });
    req.pipe(proxied);
    return;
  }
  const path = resolve(url.split("?")[0]) ?? file(join(root, "404.html"));
  const status = path?.endsWith("404.html") && !url.includes("404") ? 404 : 200;
  if (!path) {
    res.writeHead(404).end("not found");
    return;
  }
  res.writeHead(status, {
    "content-type": TYPES[extname(path)] ?? "application/octet-stream",
    "cache-control": url.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache",
  });
  createReadStream(path).pipe(res);
});

// The run log is a WebSocket: pass the upgrade through as raw bytes.
server.on("upgrade", (req, socket, head) => {
  if (!req.url?.startsWith("/api/")) {
    socket.destroy();
    return;
  }
  const up = net.connect(Number(api.port || 80), api.hostname, () => {
    const lines = [`${req.method} ${upstreamPath(req.url)} HTTP/1.1`];
    for (const [k, v] of Object.entries(req.headers)) lines.push(`${k}: ${k === "host" ? api.host : v}`);
    up.write(`${lines.join("\r\n")}\r\n\r\n`);
    if (head?.length) up.write(head);
    up.pipe(socket);
    socket.pipe(up);
  });
  up.on("error", () => socket.destroy());
  socket.on("error", () => up.destroy());
});

server.listen(port, host, () => {
  console.log(`Qaulium Studio docs on http://${host === "0.0.0.0" ? "localhost" : host}:${port}  (/api -> ${api.origin}${apiBase})`);
});
