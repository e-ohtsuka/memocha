/** MemoCha v0.7.7: owner-authorized direct cloud creation.
 * Windows imports the SAME note ID from /v1/sync/snapshot later.
 * This does not use pending_notes, which would otherwise delay web visibility.
 */
import { getSyncedNote, putSyncedNote } from './sync-api';

export type NewNote = { key: string; title: string; body: string; color?: string };
const UUID_NAMESPACE = '86c2766f658d4a9f893a10c0965903e4';

/** Python uuid.uuid5(BRIDGE_ID_NAMESPACE, key).hex compatible. */
export async function stableMemoId(key: string): Promise<string> {
  const namespace = new Uint8Array(UUID_NAMESPACE.match(/.{2}/g)!.map(hex => parseInt(hex, 16)));
  const input = new TextEncoder().encode(key);
  const bytes = new Uint8Array(namespace.length + input.length);
  bytes.set(namespace);
  bytes.set(input, namespace.length);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-1', bytes));
  const id = digest.slice(0, 16);
  id[6] = (id[6] & 0x0f) | 0x50;
  id[8] = (id[8] & 0x3f) | 0x80;
  return Array.from(id, n => n.toString(16).padStart(2, '0')).join('');
}

export type CloudCreation =
  | { status: 'created' | 'already_exists'; id: string; revision: number }
  | { status: 'conflict' | 'invalid' | 'error'; detail: string };

export async function createCloudNote(db: D1Database, note: NewNote): Promise<CloudCreation> {
  const key = note.key.trim();
  const title = note.title.trim();
  const body = note.body.trim();
  const color = (note.color ?? '#FFF6D8').toUpperCase();
  if (!key || key.length > 160 || !title || title.length > 100 || !body || body.length > 16000 ||
      [key, title, body].some(v => v.includes('\0')) || !/^#[0-9A-F]{6}$/.test(color)) {
    return { status: 'invalid', detail: 'タイトル・本文・キー・色の形式が不正です。' };
  }
  const id = await stableMemoId(key);
  const result = await putSyncedNote(db, id, { expected_revision: 0, title, body, color });
  if (result.status === 200) {
    const item = await result.json() as { revision: number };
    return { status: 'created', id, revision: item.revision };
  }
  if (result.status !== 409) return { status: 'error', detail: `クラウド登録失敗 HTTP ${result.status}` };
  // Idempotent retries must not overwrite a user-edited or trashed note.
  const previous = await getSyncedNote(db, id);
  if (previous.status === 200) {
    const { item } = await previous.json() as { item: {
      title: string; body: string; color: string; revision: number;
    } };
    if (item.title === title && item.body === body && item.color.toUpperCase() === color) {
      return { status: 'already_exists', id, revision: item.revision };
    }
  }
  return { status: 'conflict', detail: '同じ識別キーの付箋があります。既存付箋は上書きしていません。編集には更新番号付きの編集ツールを使用してください。' };
}
