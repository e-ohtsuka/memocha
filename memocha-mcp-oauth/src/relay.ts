/** Enqueue a MemoCha note for the existing REST receiver. This Worker has no REST endpoints. */
type Note = { key: string; title: string; body: string; color?: string };
type QueueEnv = { DB: D1Database };
const headers = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };
function reply(status: number, body: object): Response {
  return new Response(JSON.stringify(body), { status, headers });
}
export async function enqueueNote(env: QueueEnv, note: Note): Promise<Response> {
  const key = note.key.trim();
  const title = note.title.trim();
  const body = note.body.trim();
  if (!key || key.length > 160 || !title || title.length > 100 || !body || body.length > 16000 ||
      [key, title, body].some(v => v.includes("\0")) ||
      (note.color !== undefined && !/^#[0-9A-Fa-f]{6}$/.test(note.color))) {
    return reply(400, { error: "invalid_note" });
  }
  const count = await env.DB.prepare("SELECT COUNT(*) AS count FROM pending_notes").first<{count: number}>();
  if (Number(count?.count ?? 0) >= 1000) return reply(429, { error: "queue_full" });
  const id = crypto.randomUUID();
  await env.DB.prepare("INSERT INTO pending_notes (id, external_key, title, body, color) VALUES (?, ?, ?, ?, ?)")
    .bind(id, key, title, body, note.color ?? null).run();
  return reply(202, { status: "queued", id });
}
