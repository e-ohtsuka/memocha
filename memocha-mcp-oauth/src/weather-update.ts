import { stableMemoId } from "./cloud-create";
import { readSyncedNote } from "./sync-api";
import { JMA_FORECAST_URL, renderHiroshimaForecast, WEATHER_PREFIX } from "./weather-forecast";

// Wrangler の triggers.crons とそろえる。JST 7:00 / 12:00 / 18:00 / 23:00。
export const WEATHER_CRON = "0 3,9,14,22 * * *";
export const WEATHER_FIRST_RUN_CRON = "* * * * *";
const MATCH_TITLE = `title GLOB '${WEATHER_PREFIX}*'`;
const NEW_COLOR = "#BBDEFB";
const FORECAST_TIMEOUT_MS = 8_000;
const ALERT_TIMEOUT_MS = 5_000;
const FETCH_ATTEMPTS = 3;
const MAX_FORECAST_BYTES = 64 * 1024;

type WeatherBindings = {
  DB: D1Database;
  MEMOCHA_WEATHER_ADOPT?: string;
  MEMOCHA_WEATHER_ALERT_URL?: string;
};
type Note = { id: string; title: string; body: string; color: string; pin_level: number; revision: number; deleted_at: string | null };
type Lease = { note_id: string | null; content_hash: string | null };
type Stage = "lock" | "select" | "fetch" | "validation" | "write" | "verify" | "release" | "notify";
type RowUsage = { d1RowsRead: number; d1RowsWritten: number };

function countRows(usage: RowUsage, result: D1Result) {
  usage.d1RowsRead += result.meta.rows_read ?? 0;
  usage.d1RowsWritten += result.meta.rows_written ?? 0;
}

class WeatherFailure extends Error {
  constructor(readonly stage: Stage, readonly reason: string, readonly retry = false) {
    super(`weather ${stage}: ${reason}`);
  }
}

function log(event: "success" | "error" | "retry" | "skipped", slot: number, details: object) {
  const entry = { job: "hiroshima_weather", event, slot: new Date(slot).toISOString(), ...details };
  if (event === "error") console.error(entry);
  else if (event === "retry") console.warn(entry);
  else console.info(entry);
}

async function forecastBody(response: Response): Promise<unknown> {
  const reader = response.body?.getReader();
  if (!reader) throw new WeatherFailure("validation", "empty_body");
  const bytes = new Uint8Array(MAX_FORECAST_BYTES);
  let length = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (length + value.byteLength > bytes.length) throw new WeatherFailure("validation", "body_too_large");
      bytes.set(value, length);
      length += value.byteLength;
    }
  } catch (error) {
    void reader.cancel().catch(() => {});
    throw error;
  }
  try {
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false });
    return JSON.parse(decoder.decode(bytes.subarray(0, length)));
  } catch {
    throw new WeatherFailure("validation", "invalid_json");
  }
}

async function fetchForecast(slot: number): Promise<unknown> {
  for (let attempt = 1; ; attempt++) {
    const signal = AbortSignal.timeout(FORECAST_TIMEOUT_MS);
    try {
      const response = await fetch(JMA_FORECAST_URL, {
        headers: { accept: "application/json" }, redirect: "manual", signal,
      });
      if (!response.ok) {
        void response.body?.cancel().catch(() => {});
        const status = response.status;
        throw new WeatherFailure("fetch", `http_${status}`, status === 408 || status === 429 || status >= 500);
      }
      return await forecastBody(response);
    } catch (error) {
      const failure = signal.aborted ? new WeatherFailure("fetch", "timeout", true) :
        error instanceof WeatherFailure ? error : new WeatherFailure("fetch", "network_error", true);
      if (!failure.retry || attempt >= FETCH_ATTEMPTS) throw failure;
      log("retry", slot, { stage: failure.stage, reason: failure.reason, attempt });
      await new Promise(resolve => setTimeout(resolve, 300 * 2 ** (attempt - 1)));
    }
  }
}

async function fingerprint(title: string, body: string): Promise<string> {
  const bytes = new TextEncoder().encode(JSON.stringify([title, body]));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, byte => byte.toString(16).padStart(2, "0")).join("");
}

async function findCandidate(db: D1Database, usage: RowUsage): Promise<Note | undefined> {
  const result = await db.prepare(
    `SELECT id,title,body,color,pin_level,revision,deleted_at FROM synced_notes
      WHERE ${MATCH_TITLE} AND deleted_at IS NOT 'PURGED' ORDER BY deleted_at IS NOT NULL LIMIT 2`,
  ).all<Note>();
  countRows(usage, result);
  const [target, second] = result.results;
  // 現役を優先する。現役同士、または復元候補同士が複数なら人が整理するまで保留する。
  if (second && (target.deleted_at !== null || second.deleted_at === null)) {
    throw new WeatherFailure("select", "duplicate_candidates");
  }
  return target;
}

async function selectTarget(env: WeatherBindings, lease: Lease, usage: RowUsage): Promise<Note | undefined> {
  const target = await findCandidate(env.DB, usage);
  if (lease.note_id && target?.id !== lease.note_id) {
    const result = await env.DB.prepare("SELECT deleted_at FROM synced_notes WHERE id=?")
      .bind(lease.note_id).all<Pick<Note, "deleted_at">>();
    countRows(usage, result);
    const [previous] = result.results;
    if (previous && previous.deleted_at !== "PURGED") throw new WeatherFailure("select", "managed_note_changed");
  }
  if (!target) return;
  if (lease.note_id === target.id && lease.content_hash === await fingerprint(target.title, target.body)) return target;
  // 初回引き継ぎや手動編集後の再開は、管理者が確認した内容の revision に限って許可する。
  if (env.MEMOCHA_WEATHER_ADOPT === `${target.id}:${target.revision}`) return target;
  throw new WeatherFailure("select", lease.note_id === target.id ? "manual_edit" : "adoption_required");
}

async function saveForecast(db: D1Database, token: string, slot: number, lease: Lease,
                            target: Note | undefined, forecast: ReturnType<typeof renderHiroshimaForecast>, usage: RowUsage) {
  // 完全削除後は墓標を残し、前のIDから決まる別IDで再作成する。
  const id = target?.id ?? await stableMemoId(`memocha:weather:hiroshima:${lease.note_id ?? "initial"}`);
  const revision = (target?.revision ?? 0) + 1;
  const color = target?.color ?? NEW_COLOR;
  const pin = target?.pin_level ?? 0;
  const hash = await fingerprint(forecast.title, forecast.body);
  const guard = `EXISTS (SELECT 1 FROM weather_update_state WHERE id=1 AND lease_token=? AND lease_until>unixepoch())
    AND NOT EXISTS (SELECT 1 FROM synced_notes AS candidate
      WHERE ${MATCH_TITLE} AND candidate.id<>? AND candidate.deleted_at IS NOT 'PURGED'
      AND (candidate.deleted_at IS NULL OR ?))`;
  const write = target
    ? db.prepare(`UPDATE synced_notes SET title=?,body=?,revision=revision+1,updated_at=CURRENT_TIMESTAMP,deleted_at=NULL
        WHERE id=? AND revision=? AND deleted_at IS ? AND ${guard}`)
      .bind(forecast.title, forecast.body, id, target.revision, target.deleted_at, token, id, Number(target.deleted_at !== null))
    : db.prepare(`INSERT OR IGNORE INTO synced_notes (id,title,body,color,revision,updated_at)
        SELECT ?,?,?,?,1,CURRENT_TIMESTAMP WHERE ${guard}`)
      .bind(id, forecast.title, forecast.body, color, token, id, 1);

  // D1 のバッチはトランザクション。直前の書き込みが成功した場合だけ管理情報を進める。
  const [written, marked] = await db.batch([write, db.prepare(`UPDATE weather_update_state
    SET note_id=?,content_hash=?,last_slot=? WHERE id=1 AND lease_token=? AND changes()=1`)
    .bind(id, hash, slot, token)]);
  countRows(usage, written);
  countRows(usage, marked);
  if (written.meta.changes !== 1) {
    await findCandidate(db, usage); // 実行途中で増えた重複も、原因を分けて記録する。
    throw new WeatherFailure("write", "revision_or_candidate_conflict");
  }
  if (marked.meta.changes !== 1) throw new WeatherFailure("write", "management_state_not_saved");
  return { id, revision, color, pin };
}

async function notifyFailure(url: string | undefined, slot: number, failure: WeatherFailure) {
  if (!url) return;
  try {
    const endpoint = new URL(url);
    if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password) throw new Error();
    const content = `MemoCha 広島市の週間天気更新エラー [${failure.stage}/${failure.reason}] ${new Date(slot).toISOString()}`;
    const response = await fetch(endpoint, {
      method: "POST", redirect: "manual", signal: AbortSignal.timeout(ALERT_TIMEOUT_MS),
      headers: { "content-type": "application/json" }, body: JSON.stringify({ content }),
    });
    void response.body?.cancel().catch(() => {});
    if (!response.ok) throw new Error();
  } catch {
    // URL、付箋の内容、通知先の応答はログに残さない。
    log("error", slot, { stage: "notify", reason: "webhook_failed" });
  }
}

export async function updateHiroshimaWeather(env: WeatherBindings, slot: number, firstRun = false): Promise<void> {
  const db = env.DB;
  const token = crypto.randomUUID();
  const usage: RowUsage = { d1RowsRead: 0, d1RowsWritten: 0 };
  let locked = false;
  let stage: Stage = "lock";
  let failure: WeatherFailure | undefined;
  let outcome: object | undefined;
  try {
    // 異常終了しても2分で排他を解除する。書き込み条件でもトークンと有効期限を検証する。
    // 初回移行用 Cron は結果にかかわらず一度だけ実行する。定期更新は別の時刻から通常どおり動作する。
    const lock = await db.prepare(`INSERT INTO weather_update_state (id,lease_token,lease_until,last_slot)
      VALUES (1,?,unixepoch()+120,?) ON CONFLICT(id) DO UPDATE SET
      lease_token=excluded.lease_token,lease_until=excluded.lease_until,
      last_slot=MAX(last_slot,excluded.last_slot)
      WHERE lease_until<=unixepoch() AND last_slot<? AND (excluded.last_slot=-1 OR last_slot=-1)
      RETURNING note_id,content_hash`)
      .bind(token, firstRun ? slot : -1, slot).all<Lease>();
    countRows(usage, lock);
    const [lease] = lock.results;
    if (!lease) {
      log("skipped", slot, { stage, reason: "locked_or_already_completed" });
      return;
    }
    locked = true;
    stage = "select";
    const target = await selectTarget(env, lease, usage);
    stage = "fetch";
    const data = await fetchForecast(slot);
    stage = "validation";
    let forecast: ReturnType<typeof renderHiroshimaForecast>;
    try {
      forecast = renderHiroshimaForecast(data, Date.now());
    } catch (error) {
      // 予報の検証コードは固定の理由だけを返す。
      const reason = error instanceof Error && /^[a-z_]+$/.test(error.message) ? error.message : "invalid_forecast";
      throw new WeatherFailure(stage, reason);
    }
    stage = "write";
    const expected = await saveForecast(db, token, slot, lease, target, forecast, usage);
    stage = "verify";
    const verified = await readSyncedNote(db, expected.id);
    countRows(usage, verified);
    const [item] = verified.results;
    if (!item) throw new WeatherFailure(stage, "note_not_found_after_write");
    if (item.id !== expected.id || item.revision !== expected.revision || item.title !== forecast.title ||
        item.body !== forecast.body || item.color !== expected.color || item.pin_level !== expected.pin) {
      throw new WeatherFailure(stage, "readback_mismatch");
    }
    outcome = { operation: target ? (target.deleted_at === null ? "update" : "restore") : "create" };
  } catch (error) {
    failure = error instanceof WeatherFailure ? error : new WeatherFailure(stage, "unexpected_error");
    log("error", slot, { stage: failure.stage, reason: failure.reason });
  } finally {
    if (locked) {
      try {
        const released = await db.prepare("UPDATE weather_update_state SET lease_token=NULL,lease_until=0 WHERE id=1 AND lease_token=?")
          .bind(token).run();
        countRows(usage, released);
      } catch {
        const releaseFailure = new WeatherFailure("release", "unexpected_error");
        log("error", slot, { stage: releaseFailure.stage, reason: releaseFailure.reason });
        failure ??= releaseFailure;
      }
    }
  }
  if (failure) {
    await notifyFailure(env.MEMOCHA_WEATHER_ALERT_URL, slot, failure);
    // Cron の実行履歴にも失敗を残す。
    throw failure;
  }
  if (outcome) log("success", slot, { ...outcome, ...usage, firstRun });
}
