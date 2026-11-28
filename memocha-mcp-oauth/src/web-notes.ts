/**
 * MemoCha v0.7.12 mobile web styling; trash, restore and pin protocols unchanged.
 * Browser sign-in is separate from MCP OAuth and from the Windows sync token.
 * GitHub sign-in uses the existing OAuth App's /callback endpoint.
 * No GitHub access token or D1 credential is ever exposed to the browser.
 */
import { fetchUpstreamAuthToken, getUpstreamAuthorizeUrl } from "./utils";

export type WebNotesEnv = {
  OAUTH_KV: KVNamespace;
  DB: D1Database;
  GITHUB_CLIENT_ID: string;
  GITHUB_CLIENT_SECRET: string;
  ALLOWED_GITHUB_LOGIN: string;
  MCP_RESOURCE: string;
};

type NoteRow = {
  id: string;
  title: string;
  body: string;
  color: string;
  updated_at: string;
  revision: number;
  pin_level: number;
};

const FLOW_PREFIX = "memocha_web.";
const FLOW_KEY = "memocha:web:flow:";
const SESSION_KEY = "memocha:web:session:";
const FLOW_COOKIE = "__Host-memocha_web_flow";
const SESSION_COOKIE = "__Host-memocha_web_session";
const FLOW_SECONDS = 600;
const SESSION_SECONDS = 12 * 60 * 60;
const PAGE_SIZE = 30;

const BASE_HEADERS: Record<string, string> = {
  "Cache-Control": "no-store, max-age=0",
  "Pragma": "no-cache",
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; img-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "X-Robots-Tag": "noindex, nofollow",
  "Cross-Origin-Resource-Policy": "same-origin",
};

function newHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(BASE_HEADERS);
  if (extra) new Headers(extra).forEach((value, name) => headers.set(name, value));
  return headers;
}
function html(body: string, status = 200, extra?: HeadersInit): Response {
  const headers = newHeaders(extra);
  headers.set("Content-Type", "text/html; charset=utf-8");
  return new Response(body, { status, headers });
}
function redirect(url: string, cookies: string[] = []): Response {
  const headers = newHeaders({ Location: url });
  for (const cookie of cookies) headers.append("Set-Cookie", cookie);
  return new Response(null, { status: 303, headers });
}
function secureCookie(name: string, value: string, seconds: number): string {
  return `${name}=${value}; Max-Age=${seconds}; Path=/; HttpOnly; Secure; SameSite=Lax`;
}
function readCookie(request: Request, name: string): string | null {
  const cookieLine = request.headers.get("Cookie") || "";
  for (const part of cookieLine.split(";")) {
    const segment = part.trim();
    if (segment.startsWith(name + "=")) return segment.slice(name.length + 1);
  }
  return null;
}
function randomHex(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
}
async function sha256(value: string): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}
async function webSession(request: Request, env: WebNotesEnv): Promise<string | null> {
  if (!validHost(request, env)) return null;
  const token = readCookie(request, SESSION_COOKIE);
  if (!env.ALLOWED_GITHUB_LOGIN?.trim() || !token || !/^[a-f0-9]{64}$/.test(token)) return null;
  const record = await env.OAUTH_KV.get(SESSION_KEY + await sha256(token), "json") as {login?:string}|null;
  return record?.login?.trim().toLowerCase() === env.ALLOWED_GITHUB_LOGIN.trim().toLowerCase() ? token : null;
}
async function csrfFor(session: string): Promise<string> {
  return sha256("MemoCha-v079-web-action:" + session);
}
function safeReturn(value: string | File | null, fallback = "/notes"): string {
  if (typeof value !== "string" || value.length > 250 || !/^\/notes(?:\/trash)?(?:\?(?:page=\d+|q=[^&]*|&|page=\d+)*)?$/.test(value)) return fallback;
  return value;
}
function equalHex(a: string, b: string): boolean {
  if (!/^[0-9a-f]{64}$/.test(a) || !/^[0-9a-f]{64}$/.test(b)) return false;
  let diff = 0;
  for (let i = 0; i < 64; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}
function workerOrigin(env: WebNotesEnv): string {
  const origin = new URL(env.MCP_RESOURCE).origin;
  if (!origin.startsWith("https://")) throw new Error("HTTPS origin required");
  return origin;
}
function validHost(request: Request, env: WebNotesEnv): boolean {
  try { return new URL(request.url).origin === workerOrigin(env); }
  catch { return false; }
}
function safeEscape(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, ch => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch] || ch));
}
function safeColor(input: unknown): string {
  return typeof input === "string" && /^#[0-9a-fA-F]{6}$/.test(input) ? input : "#FFF6D8";
}
/** Minimum text contrast for custom dark and pastel note backgrounds. */
function noteInk(input: unknown): string {
  const color = safeColor(input);
  const channels = [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16) / 255);
  const [r, g, b] = channels.map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return r * 0.2126 + g * 0.7152 + b * 0.0722 < 0.179 ? "#FFFFFF" : "#1d2b33";
}
function formatJst(sqliteUtc: string): string {
  if (!/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(sqliteUtc)) return safeEscape(sqliteUtc);
  const d = new Date(sqliteUtc.replace(" ", "T") + "Z");
  if (!Number.isFinite(d.getTime())) return safeEscape(sqliteUtc);
  return new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(d);
}
/** Timestamp of the actual successful web request (NOT the PC sync timestamp). */
function nowJst(): string {
  return new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(new Date());
}

/** Keep long notes compact without discarding any text or using browser JS. */
function renderNoteBody(body: string): string {
  const glyphs = Array.from(body);
  if (glyphs.length <= 220) return `<div class="note-body">${safeEscape(body)}</div>`;
  const preview = glyphs.slice(0, 145).join("").trimEnd() + "…";
  return `<details class="expand"><summary><span class="preview">${safeEscape(preview)}</span><span class="show-more"></span></summary><div class="note-body full">${safeEscape(body)}</div></details>`;
}

function layout(title: string, content: string): string {
  return `<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light"><meta name="theme-color" content="#202f38"><title>${safeEscape(title)} | MemoCha</title>
<link rel="icon" type="image/png" sizes="32x32" href="/notes/favicon.png">
<link rel="apple-touch-icon" sizes="180x180" href="/notes/apple-touch-icon.png">
<link rel="manifest" href="/notes/manifest.webmanifest">
<style>
/* MemoCha v0.7.12 — restrained editorial interface; note colors are preserved. */
:root{font-family:-apple-system,BlinkMacSystemFont,"Hiragino Kaku Gothic ProN","Yu Gothic","Meiryo",sans-serif;color:#1d2b33;background:#edf0f1;-webkit-font-smoothing:antialiased}
*{box-sizing:border-box}
body{margin:0;min-height:100vh}
a{color:#254d61}
a:focus-visible,button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid #2785b0;outline-offset:3px}
.shell{width:min(960px,100%);margin:0 auto;padding:0 18px 36px}
.head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 -18px 18px;padding:20px 21px 18px;background:#202f38;color:#f5f7f7;border-bottom:3px solid #af9270}
.brand{display:flex;align-items:center;gap:11px;min-width:0}
.brand-mark{display:grid;place-items:center;flex:none;width:34px;height:34px;border:0;background:transparent;border-radius:7px;overflow:hidden}
.brand-mark img{display:block;width:100%;height:100%;object-fit:cover}
h1{font-size:clamp(1.35rem,3.8vw,1.7rem);font-weight:700;line-height:1.25;letter-spacing:.015em;margin:0}
.small{font-size:.76rem;color:#b8c6cb;line-height:1.4;letter-spacing:.045em;margin-top:3px}
.card{background:#f9faf9;border:1px solid #d9dedf;border-radius:8px;padding:21px;box-shadow:0 2px 10px rgba(24,37,43,.03)}
.intro{max-width:590px;margin:32px auto 0}.intro p{line-height:1.8}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:9px 15px;border:1px solid #293f4b;border-radius:6px;background:#293f4b;color:#fff;text-decoration:none;font-size:.9rem;font-weight:600;white-space:nowrap;cursor:pointer;transition:background .14s,border-color .14s}
.btn:hover{background:#355361}.btn.secondary{background:#f3f5f5;border-color:#cdd4d7;color:#293f4b}.btn.secondary:hover{background:#e4e9eb}
.logout{margin:0}.logout .btn.secondary{background:#314651;border-color:#576b75;color:#eff3f3;font-size:.8rem;min-height:36px}.logout .btn.secondary:hover{background:#3c5560}
.controls{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px}
.search{display:flex;flex:1;min-width:190px;gap:7px}.search input{flex:1;min-width:0;padding:9px 12px;border-radius:6px;border:1px solid #c8d1d5;background:#fff;color:#24333b;font:inherit;font-size:.92rem}
.sync-info{display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px;font-size:.78rem;color:#5b6870}
.sync-info span{padding:5px 8px;border:1px solid #d8dfe1;background:#f6f7f7;border-radius:5px}.sync-info small{font-size:.76rem;color:#66767d;line-height:1.5}
.notes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:13px}
.note{position:relative;min-width:0;border:1px solid rgba(34,48,55,.13);border-radius:7px;padding:16px 18px 13px;box-shadow:0 2px 9px rgba(24,37,43,.035);color:var(--note-ink,#1e2b33)}
.note-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:9px;margin-bottom:10px}
.note-heading h2{flex:1;min-width:0;font-size:1.02rem;font-weight:700;letter-spacing:.005em;line-height:1.52;margin:0;overflow-wrap:anywhere}
.note-body{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7;font-size:.955rem;letter-spacing:.01em}
.pin-action{display:block;flex:0 0 auto;margin:-6px -7px 0 0}
.pin-action button{display:grid;place-items:center;width:39px;height:39px;padding:8px;border:0;border-radius:5px;background:transparent;cursor:pointer}
.pin-action svg{display:block;width:22px;height:22px;filter:none}
.pin-action button:hover,.pin-action button:focus-visible{background:rgba(255,255,255,.6)}
.note footer{font-size:.76rem;line-height:1.5;opacity:.8;margin-top:17px;padding-top:10px;border-top:1px solid currentColor;border-color:rgba(43,55,60,.13)}
.expand summary{list-style:none;cursor:pointer}.expand summary::-webkit-details-marker{display:none}.expand summary::marker{content:""}
.expand .preview{display:block;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7;font-size:.955rem}
.expand .show-more{display:inline-block;color:var(--note-ink,#245268);text-decoration:underline;text-underline-offset:3px;margin-top:8px;font-size:.82rem;font-weight:700}
.expand .show-more::after{content:"全文を表示"}.expand[open] .preview{display:none}.expand[open] .show-more{margin-top:0;margin-bottom:10px}.expand[open] .show-more::after{content:"閉じる"}
.pages{display:flex;align-items:center;gap:12px;justify-content:center;margin-top:17px}
.pages a{padding:8px 13px;background:#e0e6e8;color:#293f4b;border-radius:5px;text-decoration:none}
.muted{color:#65727a;font-size:.86rem;line-height:1.65}.empty{text-align:center;padding:36px 15px}
.sitefoot{margin-top:20px;padding:14px 2px;border-top:1px solid #d3dbdd}
.bottom-tools{margin-top:18px;padding-top:16px;border-top:1px solid #d3dbdd}.bottom-tools .sync-info{margin:12px 0 0}
.auto-state{font-size:.77rem;color:#50646f;margin-left:auto;font-weight:600}
.note-action{margin-top:7px}.confirm-delete summary{cursor:pointer;color:var(--note-ink,#5c4a42);font-weight:650}.confirm-delete p{font-size:.84rem}
.danger{color:#922f36!important;background:#fff4f1!important;border-color:#e6baba!important}
.trash-actions{display:flex;align-items:center;gap:8px;margin-top:10px}.trash-actions form{margin:0}
@media(max-width:520px){
.shell{padding:0 12px 30px}
.head{margin:0 -12px 14px;padding:16px 17px 14px;gap:8px}
.brand-mark{width:30px;height:30px;font-size:1.2rem}.brand{gap:9px}
h1{font-size:1.4rem}.brand .small{font-size:.72rem}
.logout .btn{padding:7px 11px;min-height:35px;font-size:.78rem}
.notes{grid-template-columns:1fr;gap:11px}.note{padding:14px 15px 12px}
.note-heading{margin-bottom:8px}.note-heading h2{font-size:1.03rem}
.note-body,.expand .preview{font-size:.96rem;line-height:1.7}
.pin-action{margin:-6px -7px 0 0}.pin-action button{width:37px;height:37px}.pin-action svg{width:21px;height:21px}
.note footer{margin-top:13px}
.controls{gap:7px;margin-bottom:8px}.search{min-width:0;width:100%;gap:6px}.search input{padding:10px;font-size:.91rem}
.controls .btn{padding:8px 11px;font-size:.83rem;min-height:39px}
.sync-info{font-size:.73rem;gap:5px}.sync-info span{padding:5px 8px}.sync-info small{flex-basis:100%}
.sitefoot{font-size:.78rem}
}
@media(prefers-reduced-motion:reduce){.btn{transition:none}}
</style></head><body><main class="shell">${content}</main></body></html>`;
}
function loginPage(message = ""): Response {
  return html(layout("ログイン", `<header class="head"><div class="brand"><span class="brand-mark" aria-hidden="true"><img src="/notes/icon-192.png" alt="" width="38" height="38"></span><h1>MemoCha</h1></div><span class="small">スマホ版</span></header>
<section class="card intro"><h2>付箋を確認・整理</h2><p>GitHubで本人確認すると、クラウドへ同期された付箋をブラウザで閲覧できます。</p>
${message ? `<p role="alert">${safeEscape(message)}</p>` : ""}
<p><a class="btn" href="/notes/login">GitHubでログイン</a></p>
<p class="muted">付箋の確認・ピン切替・ゴミ箱への移動と復元ができます。本文編集はPC版やChatGPTから行えます。ログインは12時間で期限切れとなります。</p></section>`));
}

export async function showWebNotes(request: Request, env: WebNotesEnv): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", { status: 404 });
  const session = await webSession(request, env);
  if (!session) return loginPage("ログインしてください。");

  const url = new URL(request.url);
  const q = (url.searchParams.get("q") || "").trim().slice(0, 80);
  const rawPage = Number(url.searchParams.get("page") || "1");
  const page = Number.isSafeInteger(rawPage) ? Math.max(1, Math.min(rawPage, 200)) : 1;
  const args: (string | number)[] = [];
  let where = "deleted_at IS NULL";
  if (q) {
    where += " AND (title LIKE ? ESCAPE '!' OR body LIKE ? ESCAPE '!')";
    const term = `%${q.replace(/[!%_]/g, char => "!" + char)}%`;
    args.push(term, term);
  }
  const sql = `SELECT id,title,body,color,pin_level,updated_at,revision FROM synced_notes WHERE ${where} ORDER BY pin_level DESC,updated_at DESC,id LIMIT ? OFFSET ?`;
  args.push(PAGE_SIZE + 1, (page - 1) * PAGE_SIZE);
  let rows: NoteRow[];
  try {
    const result = await env.DB.prepare(sql).bind(...args).all<NoteRow>();
    rows = result.results || [];
  } catch {
    return html(layout("取得エラー", `<header class="head"><h1>MemoCha</h1></header><section class="card"><h2>付箋を読み込めませんでした</h2><p>通信状態を確認して再読み込みしてください。</p><a class="btn" href="/notes">戻る</a></section>`), 503);
  }
  // The newest cloud note update is different from the last successful PC sync.
  // An additional, parameter-free query keeps this value independent of search/page.
  let lastCloudUpdate: string | null = null;
  try {
    const row = await env.DB.prepare(
      "SELECT MAX(updated_at) AS latest_update FROM synced_notes WHERE deleted_at IS NULL"
    ).first<{ latest_update: string | null }>();
    if (row && typeof row.latest_update === "string") lastCloudUpdate = row.latest_update;
  } catch {
    // Metadata is optional; do not hide notes if the status query fails.
  }
  const checkedAt = nowJst();
  const hasNext = rows.length > PAGE_SIZE;
  const visibleRows = rows.slice(0, PAGE_SIZE);
  const query = (targetPage: number) => `/notes?page=${targetPage}${q ? `&q=${encodeURIComponent(q)}` : ""}`;
  const csrf = await csrfFor(session);
  const cards = visibleRows.map(n => `<article data-note-id="${safeEscape(n.id)}" class="note" style="background-color:${safeColor(n.color)};--note-ink:${noteInk(n.color)}">
<div class="note-heading"><h2>${safeEscape(n.title)}</h2><form class="pin-action" method="post" action="/notes/action/pin" aria-label="ピン状態変更">
<input type="hidden" name="csrf" value="${csrf}"><input type="hidden" name="id" value="${safeEscape(n.id)}"><input type="hidden" name="revision" value="${n.revision}"><input type="hidden" name="return" value="${safeEscape(request.url.replace(new URL(request.url).origin, ''))}">
<button type="submit" title="${["OFF","ON","TOP"][n.pin_level]}：押すと次の状態へ" aria-label="ピン ${["OFF","ON","TOP"][n.pin_level]}（切り替え）"><svg viewBox="0 0 80 80" aria-hidden="true"><path d="M46 8 Q51 4 56 11 L71 26 Q77 32 72 36 Q68 40 62 38 L53 47 L49 64 Q47 71 41 64 L31 54 L11 74 Q6 79 4 71 Q3 68 5 66 L25 47 L14 37 Q10 32 16 28 L34 24 Z" stroke="#737A80" stroke-width="5.5" stroke-linejoin="round" stroke-linecap="round" fill="${["#FFFFFF","#2F85E8","#EB454B"][n.pin_level]}"/></svg></button></form></div>${renderNoteBody(n.body)}
<footer>更新：${formatJst(n.updated_at)}（日本時間）
<form class="note-action" method="post" action="/notes/action/trash">
<input type="hidden" name="csrf" value="${csrf}"><input type="hidden" name="id" value="${safeEscape(n.id)}"><input type="hidden" name="revision" value="${n.revision}"><input type="hidden" name="return" value="${safeEscape(request.url.replace(new URL(request.url).origin, ''))}">
<details class="confirm-delete"><summary>削除…</summary><p>この付箋をゴミ箱へ移動しますか？</p><button class="btn secondary danger" type="submit">ゴミ箱へ移動</button></details></form></footer></article>`).join("\n");
  const pager = `<nav class="pages" aria-label="ページ移動">${page > 1 ? `<a href="${safeEscape(query(page-1))}">前へ</a>` : ""}<span class="muted">${page}ページ</span>${hasNext ? `<a href="${safeEscape(query(page+1))}">次へ</a>` : ""}</nav>`;
  const cloudTime = lastCloudUpdate ? `${formatJst(lastCloudUpdate)}（日本時間）` : "データなし・未取得";
  const status = `<div class="sync-info" role="status" aria-label="クラウドの確認状況">
<span id="checked-at">クラウド確認：${safeEscape(checkedAt)}（日本時間）</span>
<span id="cloud-updated">付箋の最終更新：${safeEscape(cloudTime)}</span>
<small>※ PCの最終同期成功時刻ではありません。PCで未同期の変更があれば内容が異なる場合があります。</small></div>`;
  const body = `<header class="head"><div class="brand"><span class="brand-mark" aria-hidden="true"><img src="/notes/icon-192.png" alt="" width="38" height="38"></span><div><h1>MemoCha</h1><div class="small">クラウドの付箋</div></div></div>
<form class="logout" method="post" action="/notes/logout"><button class="btn secondary" type="submit">ログアウト</button></form></header>
<div id="notes-content" data-notes-view="true">${cards ? `<section class="notes" aria-label="付箋一覧">${cards}</section>` : `<section class="card empty"><h2>付箋がありません</h2><p class="muted">同期済みの付箋がないか、検索条件に一致しません。</p></section>`}</div>
<div id="notes-pager">${pager}</div>
<div class="bottom-tools"><div class="controls"><a class="btn secondary" href="/notes/trash">ゴミ箱</a><form class="search" method="get" action="/notes"><input type="search" name="q" maxlength="80" value="${safeEscape(q)}" aria-label="付箋を検索" placeholder="タイトル・本文を検索"><button class="btn" type="submit">検索</button></form><a class="btn secondary" href="${safeEscape(query(page))}">更新</a><span id="auto-state" class="auto-state" role="status" aria-live="polite">自動更新(15sec.)</span></div>
${status}</div><footer class="sitefoot muted">削除した付箋はゴミ箱から復元できます。長い付箋は「全文を表示」で開けます。</footer><script defer src="/notes/auto-refresh.js?v=0712"></script>`;
  return html(layout("付箋一覧", body));
}

/** Browser-only trash and restore; server-side sessions, CSRF and revision checks. */
export async function showWebTrash(request: Request, env: WebNotesEnv): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", {status:404});
  const session = await webSession(request, env);
  if (!session) return redirect("/notes");
  let rows: (NoteRow & {deleted_at:string})[];
  try {
    const result = await env.DB.prepare(
      "SELECT id,title,body,color,updated_at,deleted_at,revision FROM synced_notes WHERE deleted_at IS NOT NULL AND deleted_at != 'PURGED' ORDER BY deleted_at DESC,id LIMIT 101"
    ).all<NoteRow & {deleted_at:string}>();
    rows = result.results || [];
  } catch { return html(layout("取得エラー", "<p>ゴミ箱を読み込めません。再度お試しください。</p>"),503); }
  const csrf = await csrfFor(session);
  const cards = rows.slice(0,100).map(n => `<article class="note" style="background-color:${safeColor(n.color)};--note-ink:${noteInk(n.color)}">
<h2>${safeEscape(n.title) || '（無題）'}</h2>${renderNoteBody(n.body)}
<footer>削除：${formatJst(n.deleted_at)}（日本時間）<div class="trash-actions"><form method="post" action="/notes/action/restore">
<input type="hidden" name="csrf" value="${csrf}"><input type="hidden" name="id" value="${safeEscape(n.id)}"><input type="hidden" name="revision" value="${n.revision}"><input type="hidden" name="return" value="/notes/trash">
<button class="btn" type="submit">復元</button></form></div></footer></article>`).join('\n');
  const body = `<header class="head"><div class="brand"><h1>MemoCha ゴミ箱</h1></div><a class="btn secondary" href="/notes">付箋一覧へ</a></header>
${cards ? `<section class="notes">${cards}</section>` : `<section class="card empty"><h2>ゴミ箱は空です</h2></section>`}
<footer class="sitefoot muted">ゴミ箱には最大100件を表示します。完全削除はPC版で行えます。</footer>`;
  return html(layout("ゴミ箱", body));
}

export async function handleWebTrashAction(request: Request, env: WebNotesEnv, action: "trash" | "restore" | "pin"): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", {status:404});
  const session = await webSession(request, env);
  if (!session) return html(layout("認証エラー", "<p>ログインし直してください。<a href='/notes'>戻る</a></p>"), 401);
  // Reject cross-origin POST even when cookie is present; CSRF token is session-bound.
  const origin = request.headers.get("Origin");
  const fetchSite = request.headers.get("Sec-Fetch-Site");
  // Some installed PWAs can send Origin: null (an opaque origin).
  // This alone is not proof of a cross-site request: require the existing
  // session-bound CSRF token below, and reject explicit cross-site requests.
  // Never reflect the raw Origin header (which may contain private details).
  const originKind = !origin ? "absent" : origin === workerOrigin(env) ? "same" : origin === "null" ? "opaque" : "other";
  const fetchKind = !fetchSite ? "absent" : ["same-origin", "same-site", "none", "cross-site"].includes(fetchSite) ? fetchSite : "other";
  if (originKind === "other" || !["absent", "same-origin", "same-site", "none"].includes(fetchKind)) {
    return html(layout("操作エラー", `<p>この操作は許可されていません。</p><p>診断コード: v079r2 / origin=${originKind} / fetch=${fetchKind}</p>`), 403);
  }
  const contentType = request.headers.get("content-type") || "";
  const size = Number(request.headers.get("content-length") || 0);
  if (!contentType.startsWith("application/x-www-form-urlencoded") || size > 4096) return new Response("Invalid form", {status:400});
  const raw = await request.text();
  if (raw.length > 4096) return new Response("Invalid form", {status:400});
  const form = new URLSearchParams(raw);
  const id = form.get("id") || "";
  const revisionStr = form.get("revision") || "";
  const revision = Number(revisionStr);
  const csrf = form.get("csrf") || "";
  if (!/^[a-fA-F0-9]{32}$/.test(id) || !/^[1-9]\d{0,14}$/.test(revisionStr) || !Number.isSafeInteger(revision) ||
      !equalHex(csrf, await csrfFor(session))) return html(layout("操作エラー", "<p>無効な操作です。</p>"),400);
  const back = safeReturn(form.get("return"), action === "restore" ? "/notes/trash" : "/notes");
  try {
    let changes = 0;
    if (action === "pin") {
      const result = await env.DB.prepare(
        "UPDATE synced_notes SET pin_level=(pin_level+1)%3, revision=revision+1,updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=? AND deleted_at IS NULL"
      ).bind(id, revision).run();
      changes = result.meta.changes;
    } else if (action === "trash") {
      const result = await env.DB.prepare("UPDATE synced_notes SET deleted_at=CURRENT_TIMESTAMP,revision=revision+1,updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=? AND deleted_at IS NULL").bind(id, revision).run();
      changes = result.meta.changes;
    } else {
      const result = await env.DB.prepare("UPDATE synced_notes SET deleted_at=NULL,revision=revision+1,updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=? AND deleted_at IS NOT NULL AND deleted_at!='PURGED'").bind(id,revision).run();
      changes = result.meta.changes;
    }
    if (changes !== 1) return html(layout("更新競合", `<section class="card"><h2>ほかの端末で変更されています</h2><p>最新の状態を確認してから操作してください。</p><a class="btn" href="${safeEscape(back)}">戻る</a></section>`),409);
    return redirect(back);
  } catch { return html(layout("保存エラー", "<p>サーバーに保存できませんでした。再度お試しください。</p>"),503); }
}

export async function startWebNotesLogin(request: Request, env: WebNotesEnv): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", { status: 404 });
  if (!env.ALLOWED_GITHUB_LOGIN?.trim() || !env.GITHUB_CLIENT_ID?.trim()) return html(layout("設定エラー", "<p>ログイン設定がありません。</p>"), 503);
  const state = FLOW_PREFIX + randomHex();
  const flowBinding = randomHex();
  await env.OAUTH_KV.put(FLOW_KEY + state, await sha256(flowBinding), { expirationTtl: FLOW_SECONDS });
  const githubUrl = getUpstreamAuthorizeUrl({
    client_id: env.GITHUB_CLIENT_ID,
    redirect_uri: workerOrigin(env) + "/callback",
    scope: "read:user",
    state,
    upstream_url: "https://github.com/login/oauth/authorize",
  });
  return redirect(githubUrl, [secureCookie(FLOW_COOKIE, flowBinding, FLOW_SECONDS)]);
}

export function isWebNotesCallback(request: Request): boolean {
  return (new URL(request.url).searchParams.get("state") || "").startsWith(FLOW_PREFIX);
}

export async function finishWebNotesLogin(request: Request, env: WebNotesEnv): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", { status: 404 });
  const query = new URL(request.url).searchParams;
  const state = query.get("state") || "";
  const flow = readCookie(request, FLOW_COOKIE) || "";
  const clearFlow = secureCookie(FLOW_COOKIE, "", 0);
  if (!new RegExp(`^memocha_web\\.[a-f0-9]{64}$`).test(state) || !/^[0-9a-f]{64}$/.test(flow)) {
    return html(layout("認証エラー", "<p>無効なログイン操作です。<a href=\"/notes\">戻る</a></p>"), 400, { "Set-Cookie": clearFlow });
  }
  const savedHash = await env.OAUTH_KV.get(FLOW_KEY + state);
  if (!savedHash || !equalHex(savedHash, await sha256(flow))) {
    return html(layout("認証エラー", "<p>ログインの有効期限が切れました。<a href=\"/notes\">やり直す</a></p>"), 400, { "Set-Cookie": clearFlow });
  }
  await env.OAUTH_KV.delete(FLOW_KEY + state);
  if (query.has("error")) return redirect("/notes", [clearFlow]);
  // Diagnostic stage only. Never write tokens, cookies, authorization codes,
  // GitHub responses, or request URLs to the Worker logs.
  let authStage = "github-token-exchange";
  try {
    const [token, error] = await fetchUpstreamAuthToken({
      client_id: env.GITHUB_CLIENT_ID,
      client_secret: env.GITHUB_CLIENT_SECRET,
      code: query.get("code") || undefined,
      redirect_uri: workerOrigin(env) + "/callback",
      upstream_url: "https://github.com/login/oauth/access_token",
    });
    if (error || !token) return html(layout("認証エラー", "<p>GitHub認証を完了できませんでした。</p>"), 401, { "Set-Cookie": clearFlow });
    authStage = "github-user-fetch";
    const userResp = await fetch("https://api.github.com/user", {
      headers: { "Authorization": `Bearer ${token}`, "Accept": "application/vnd.github+json", "User-Agent": "MemoCha-Web" },
      redirect: "manual", // Cloudflare Workers does not support redirect: "error".
    });
    if (!userResp.ok) return html(layout("認証エラー", "<p>GitHubの本人確認に失敗しました。</p>"), 401, { "Set-Cookie": clearFlow });
    authStage = "github-user-parse";
    const profile = await userResp.json() as { login?: unknown };
    const actualLogin = typeof profile.login === "string" ? profile.login.trim().toLowerCase() : "";
    const owner = env.ALLOWED_GITHUB_LOGIN?.trim().toLowerCase();
    if (!owner || actualLogin !== owner) {
      return html(layout("アクセス拒否", "<p>このMemoChaの閲覧権限がありません。</p>"), 403, { "Set-Cookie": clearFlow });
    }
    const sessionToken = randomHex();
    authStage = "session-write";
    await env.OAUTH_KV.put(SESSION_KEY + await sha256(sessionToken), JSON.stringify({ login: actualLogin }), { expirationTtl: SESSION_SECONDS });
    return redirect("/notes", [clearFlow, secureCookie(SESSION_COOKIE, sessionToken, SESSION_SECONDS)]);
  } catch (error) {
    // The browser receives the same generic message; logs contain only a stage
    // and error class, avoiding exposure of secrets and OAuth credentials.
    const errorType = error instanceof Error ? error.name : "unknown";
    console.error(`[MemoCha Web OAuth] callback failure: stage=${authStage}, type=${errorType}`);
    return html(layout("認証エラー", "<p>接続エラーが発生しました。後ほどやり直してください。</p>"), 503, { "Set-Cookie": clearFlow });
  }
}

export async function logoutWebNotes(request: Request, env: WebNotesEnv): Promise<Response> {
  if (!validHost(request, env)) return new Response("Not found", { status: 404 });
  const origin = request.headers.get("Origin");
  // Browser forms from this application are same-origin. Refuse cross-site submissions.
  if (origin && origin !== workerOrigin(env)) return html(layout("アクセス拒否", "<p>無効な操作です。</p>"), 403);
  const session = readCookie(request, SESSION_COOKIE);
  if (session && /^[a-f0-9]{64}$/.test(session)) {
    await env.OAUTH_KV.delete(SESSION_KEY + await sha256(session));
  }
  return redirect("/notes", [secureCookie(SESSION_COOKIE, "", 0)]);
}

/** Independent script asset; data stays inside session-authenticated /notes HTML. */
export function serveWebNotesAutoRefresh(): Response {
  const script = `(() => {
  'use strict';
  const content = document.getElementById('notes-content');
  const state = document.getElementById('auto-state');
  if (!content || !state) return;
  let working = false;
  async function refresh() {
    if (working || document.hidden || !navigator.onLine) return;
    working = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(location.pathname + location.search, {
        credentials: 'same-origin', cache: 'no-store', redirect: 'follow',
        signal: controller.signal, headers: { 'Accept': 'text/html' }
      });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = doc.getElementById('notes-content');
      if (!next || next.dataset.notesView !== 'true') {
        state.textContent = '再ログインが必要です';
        return;
      }
      // Preserve open long-note expansions and avoid disturbing scroll position.
      const opened = new Set(Array.from(content.querySelectorAll('.note')).filter(
        n => n.querySelector('details[open]')).map(n => n.getAttribute('data-note-id')));
      content.replaceChildren(...Array.from(next.childNodes).map(n => document.importNode(n, true)));
      for (const note of content.querySelectorAll('.note')) {
        if (opened.has(note.getAttribute('data-note-id'))) {
          const details = note.querySelector('details');
          if (details) details.open = true;
        }
      }
      for (const id of ['notes-pager', 'checked-at', 'cloud-updated']) {
        const current = document.getElementById(id);
        const updated = doc.getElementById(id);
        if (current && updated) current.replaceChildren(...Array.from(updated.childNodes).map(n => document.importNode(n, true)));
      }
      state.textContent = '自動確認：成功';
    } catch {
      state.textContent = '通信できません（次回再試行）';
    } finally {
      clearTimeout(timeout);
      working = false;
    }
  }
  setInterval(refresh, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
  window.addEventListener('online', () => { void refresh(); });
})();`;
  return new Response(script, { headers: {
    'Content-Type': 'text/javascript; charset=utf-8',
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'none'",
  } });
}
