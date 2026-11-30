import favicon from "./memocha-32.png";
import apple from "./memocha-180.png";
import icon192 from "./memocha-192.png";
import icon512 from "./memocha-512.png";

const ICONS = { favicon, apple, "192": icon192, "512": icon512 };

export function serveWebNotesIcon(kind: "favicon" | "apple" | "192" | "512"): Response {
  return new Response(ICONS[kind], {
    headers: {
      "Content-Type": "image/png",
      "Cache-Control": "public, max-age=3600",
      "X-Content-Type-Options": "nosniff",
      "Cross-Origin-Resource-Policy": "same-origin",
    },
  });
}

export function serveWebNotesManifest(): Response {
  const manifest = {
    name: "MemoCha — 付箋閲覧",
    short_name: "MemoCha",
    lang: "ja",
    id: "/notes",
    start_url: "/notes",
    scope: "/notes",
    display: "standalone",
    background_color: "#edf0f1",
    theme_color: "#202f38",
    icons: [
      { src: "/notes/icon-192.png?v=0.7.13", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/notes/icon-512.png?v=0.7.13", sizes: "512x512", type: "image/png", purpose: "any" },
    ],
  };
  return new Response(JSON.stringify(manifest), {
    headers: {
      "Content-Type": "application/manifest+json; charset=utf-8",
      "Cache-Control": "public, max-age=3600",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
