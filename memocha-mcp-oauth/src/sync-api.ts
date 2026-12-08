/** Owner-only HTTPS API for syncing MemoCha notes. Not an OAuth endpoint. */
export type SyncBindings = { DB: D1Database; MEMOCHA_SYNC_TOKEN?: string };
const HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };
const json = (code: number, value: object) => new Response(JSON.stringify(value), { status: code, headers: HEADERS });

export function authorized(request: Request, secret?: string): boolean {
  // No configured secret -> deny everything (fail closed).
  if (!secret || secret.length < 32 || secret.length > 512) return false;
  const given = request.headers.get("authorization") || "";
  const expected = `Bearer ${secret}`;
  if (given.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= given.charCodeAt(i) ^ expected.charCodeAt(i);
  return diff === 0;
}

export async function getSyncedNotes(db: D1Database, limit = 100): Promise<Response> {
  const safeLimit = Math.max(1, Math.min(limit, 200));
  const rows = await db.prepare(
    "SELECT id,title,body,color,pin_level,revision,updated_at FROM synced_notes WHERE deleted_at IS NULL ORDER BY updated_at DESC,id LIMIT ?"
  ).bind(safeLimit).all();
  return json(200, { items: rows.results });
}

export function readSyncedNote(db: D1Database, id: string) {
  return db.prepare(
    "SELECT id,title,body,color,pin_level,revision,updated_at FROM synced_notes WHERE id=? AND deleted_at IS NULL"
  ).bind(id).all<{ id: string; title: string; body: string; color: string; pin_level: number; revision: number; updated_at: string }>();
}

export async function getSyncedNote(db: D1Database, id: string): Promise<Response> {
  const { results: [row] } = await readSyncedNote(db, id);
  return row ? json(200, { item: row }) : json(404, { error: "not_found" });
}

export async function putSyncedNote(db: D1Database, id: string, input: unknown): Promise<Response> {
  if (!/^[a-fA-F0-9]{32}$/.test(id)) return json(400, { error: "invalid_id" });
  if (!input || typeof input !== "object" || Array.isArray(input)) return json(400, { error: "invalid_payload" });
  const value = input as Record<string, unknown>;
  const { title, body, color, pin_level, expected_revision: expected, restore = false } = value;
  const hasPin = pin_level !== undefined;
  if (hasPin && (!Number.isInteger(pin_level) || ![0,1,2].includes(pin_level as number))) return json(400, {error:"invalid_pin"});
  if (typeof title !== "string" || title.length > 100 || title.includes("\0") ||
      typeof body !== "string" || body.length > 16000 || body.includes("\0") ||
      typeof color !== "string" || !/^#[\da-fA-F]{6}$/.test(color) ||
      !Number.isSafeInteger(expected) || (expected as number) < 0 || typeof restore !== "boolean") {
    return json(400, { error: "invalid_payload" });
  }
  const rev = expected as number;
  if (rev === 0) {
    const result = await db.prepare(
      "INSERT OR IGNORE INTO synced_notes (id,title,body,color,pin_level,revision,updated_at) VALUES (?,?,?,?,?,1,CURRENT_TIMESTAMP)"
    ).bind(id, title, body, color, hasPin ? pin_level : 0).run();
    if (result.meta.changes === 1) return json(200, { id, revision: 1 });
    return json(409, { error: "revision_conflict" });
  }
  const result = await db.prepare(
    "UPDATE synced_notes SET title=?, body=?, color=?, pin_level=COALESCE(?,pin_level), revision=revision+1, updated_at=CURRENT_TIMESTAMP, deleted_at=NULL " +
    "WHERE id=? AND revision=? AND " +
    (restore ? "deleted_at IS NOT NULL AND deleted_at != 'PURGED'" : "deleted_at IS NULL")
  ).bind(title, body, color, hasPin ? pin_level : null, id, rev).run();
  if (result.meta.changes !== 1) return json(409, { error: "revision_conflict" });
  return json(200, { id, revision: rev + 1 });
}

/** A deleted note remains as a tombstone so old revisions cannot resurrect it.
 * Soft delete retains content for restoration; purge wipes content from D1.
 * A permanent tombstone uses deleted_at='PURGED' to avoid schema migrations.
 */
export async function deleteSyncedNote(db: D1Database, id: string, input: unknown): Promise<Response> {
  if (!/^[a-fA-F0-9]{32}$/.test(id)) return json(400, { error: "invalid_id" });
  if (!input || typeof input !== "object" || Array.isArray(input)) return json(400, { error: "invalid_payload" });
  const { expected_revision, purge } = input as Record<string, unknown>;
  if (!Number.isSafeInteger(expected_revision) || (expected_revision as number) < 1 || typeof purge !== "boolean")
    return json(400, { error: "invalid_payload" });
  const revision = expected_revision as number;
  const statement = purge
    ? "UPDATE synced_notes SET title='', body='', color='#FFF6D8', deleted_at='PURGED', " +
      "revision=revision+1, updated_at=CURRENT_TIMESTAMP " +
      "WHERE id=? AND revision=? AND (deleted_at IS NULL OR deleted_at != 'PURGED')"
    : "UPDATE synced_notes SET deleted_at=CURRENT_TIMESTAMP, revision=revision+1, updated_at=CURRENT_TIMESTAMP " +
      "WHERE id=? AND revision=? AND deleted_at IS NULL";
  const result = await db.prepare(statement).bind(id, revision).run();
  if (result.meta.changes !== 1) return json(409, { error: "revision_conflict" });
  return json(200, { id, revision: revision + 1, status: purge ? "purged" : "trashed" });
}


/** Internal Windows sync snapshot. Includes tombstones to prevent resurrection.
 * Stable id-based pagination; every mutation still uses optimistic revision checks.
 */
export async function getSyncSnapshot(db: D1Database, after = ""): Promise<Response> {
  if (after && !/^[a-fA-F0-9]{32}$/.test(after)) return json(400, { error: "invalid_cursor" });
  const rows = await db.prepare(
    "SELECT id,title,body,color,pin_level,revision,updated_at,deleted_at FROM synced_notes " +
    "WHERE id > ? ORDER BY id LIMIT 101"
  ).bind(after).all();
  const result = rows.results || [];
  const items = result.slice(0, 100);
  return json(200, {
    items,
    next_cursor: result.length > 100 ? String(items[items.length - 1].id) : null,
  });
}
