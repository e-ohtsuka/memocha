import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { Miniflare, convertV4MiniflareOptions } from "miniflare";

const project = fileURLToPath(new URL("../", import.meta.url));
const prefix = "広島市｜週間天気";
const id = "a".repeat(32);
const secondId = "b".repeat(32);
const alertUrl = "https://alerts.example.test/private-test-path";
const dayMs = 86_400_000;
const epoch = Date.parse("2028-12-29T12:00:00+09:00");
const testToken = "x".repeat(40);
let mf;
let db;
let forecast;
let cron;

async function bundle(contents, options = {}) {
  const result = await build({
    stdin: { contents, resolveDir: project }, bundle: true, format: "esm", write: false,
    logLevel: "silent", ...options,
  });
  return result.outputFiles[0].text;
}

before(async () => {
  const js = await bundle('export * from "./src/weather-update"; export * from "./src/weather-forecast"; export * from "./src/sync-api";');
  forecast = await import(`data:text/javascript;base64,${Buffer.from(js).toString("base64")}`);
  cron = forecast.WEATHER_CRON;
  const script = await bundle('export { default, MyMCP } from "./src/index";', {
    platform: "node", conditions: ["workerd", "worker"], external: ["cloudflare:*"], loader: { ".png": "binary" },
  });
  mf = new Miniflare(convertV4MiniflareOptions({ workers: [{
    modules: true, script, name: "memocha-test", compatibilityDate: "2026-11-01", compatibilityFlags: ["nodejs_compat"],
    bindings: {
      MCP_RESOURCE: "https://localhost/mcp", MEMOCHA_SYNC_TOKEN: testToken, MEMOCHA_WEATHER_ENABLED: "true",
    },
    durableObjects: { MCP_OBJECT: { className: "MyMCP", useSQLite: true } },
    kvNamespaces: ["OAUTH_KV"], d1Databases: ["DB"], outboundService: "jma-fixture",
  }, {
    name: "jma-fixture", modules: true, compatibilityDate: "2026-11-01",
    bindings: { URL: forecast.JMA_FORECAST_URL, PAYLOAD: data(Date.now()) },
    script: `export default { fetch(request, env) {
      return request.url === env.URL ? Response.json(env.PAYLOAD) : new Response(null, { status: 404 });
    } };`,
  }] }));
  db = await mf.getD1Database("DB");
  for (const name of ["0001_synced_notes.sql", "0002_pin_level.sql", "0003_weather_update.sql"]) {
    const sql = (await readFile(new URL(`../migrations/${name}`, import.meta.url), "utf8"))
      .replace(/^--.*$/gm, "");
    await db.batch(sql.split(";").map(statement => statement.trim()).filter(Boolean).map(statement => db.prepare(statement)));
  }
});

after(async () => { await mf?.dispose(); });
beforeEach(async () => {
  await db.batch([db.prepare("DELETE FROM synced_notes"), db.prepare("DELETE FROM weather_update_state")]);
});

// 11時発表の配列構造を再現する。日時と数値はすべてテスト用。
function data(at = epoch) {
  const today = new Date(at + 9 * 3_600_000).toISOString().slice(0, 10);
  const time = (offset, hour) => {
    const date = new Date(Date.parse(today) + offset * dayMs).toISOString().slice(0, 10);
    return `${date}T${String(hour).padStart(2, "0")}:00:00+09:00`;
  };
  const issue = at >= Date.parse(time(0, 11)) ? time(0, 11) : time(0, 0);
  const series = (timeDefines, code, values) => ({ timeDefines, areas: [
    { area: { code: "99999" }, ...values }, { area: { code }, ...values },
  ] });
  const dates = Array.from({ length: 7 }, (_, i) => time(i + 1, 0));
  return [
    { reportDatetime: issue, timeSeries: [
      series([issue, time(1, 0), time(2, 0)], "340010", {
        weatherCodes: ["214", "100", "200"], weathers: ["くもり　のち　雨", "晴れ", "くもり"],
      }),
      series([time(0, 12), time(0, 18), ...[0, 6, 12, 18].map(hour => time(1, hour))], "340010", {
        pops: ["20", "40", "0", "20", "50", "10"],
      }),
      series([time(0, 9), time(0, 0), time(1, 0), time(1, 9)], "67437", { temps: ["12", "12", "-7", "15"] }),
    ] },
    { reportDatetime: issue, timeSeries: [
      series(dates, "340010", { weatherCodes: ["100", "200", "202", "400", "201", "306", "100"],
        pops: ["", "25", "30", "40", "0", "100", "10"] }),
      series(dates, "67437", { tempsMax: ["", "8", "10", "2", "11", "15", "17"],
        tempsMin: ["", "-3", "-2", "-10", "3", "7", "10"] }),
    ] },
  ];
}

function mockIO(t, fetch) {
  t.mock.method(globalThis, "fetch", async (url, init) => {
    // ミニフレア内部のローカル通信は差し替えない。
    if (url === forecast.JMA_FORECAST_URL || String(url) === alertUrl) return fetch(url, init);
    throw new Error("unexpected outbound request");
  });
  t.mock.method(Date, "now", () => epoch);
  for (const level of ["info", "warn", "error"]) t.mock.method(console, level, () => {});
}

const run = (slot = epoch, extra = {}) => forecast.updateHiroshimaWeather({ DB: db, ...extra }, slot);
const rows = async () => (await db.prepare("SELECT * FROM synced_notes ORDER BY id").all()).results;
async function seed(noteId = id, title = `${prefix} 旧タイトル`) {
  const response = await forecast.putSyncedNote(db, noteId, {
    expected_revision: 0, title, body: "変更前", color: "#123456", pin_level: 2,
  });
  assert.equal(response.status, 200);
}

test("初回の既存付箋更新、翌回の自動更新、背景色・ピン・別付箋の維持、正常時の通知なし", async t => {
  await seed();
  await seed(secondId, "別の付箋");
  const calls = [];
  mockIO(t, url => { calls.push(url); return Response.json(data()); });
  await run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1`, MEMOCHA_WEATHER_ALERT_URL: alertUrl });
  const [updated, other] = await rows();
  assert.equal(updated.id, id);
  assert.equal(updated.revision, 2);
  assert.equal(updated.color, "#123456");
  assert.equal(updated.pin_level, 2);
  assert.equal(updated.title, `${prefix} 2028/12/29〜2029/01/04`);
  assert.match(updated.body, /12\/29\(金\)  ☁    12\/不明℃  \|  40% \| 曇り のち 雨/);
  assert.equal(other.body, "変更前");
  assert.equal(other.revision, 1);
  const [success] = console.info.mock.calls[0].arguments;
  assert.equal(success.event, "success");
  assert.ok(success.d1RowsRead > 0);
  assert.ok(success.d1RowsWritten > 0);
  await run(epoch + 1);
  assert.equal((await rows())[0].revision, 3);
  assert.deepEqual(calls, [forecast.JMA_FORECAST_URL, forecast.JMA_FORECAST_URL]);
});

test("取得失敗のリトライ上限、既存データ保護、異常時だけ Webhook 通知", async t => {
  await seed();
  const original = await rows();
  let fetches = 0;
  const notifications = [];
  mockIO(t, (url, init) => {
    if (String(url) === alertUrl) {
      assert.equal(init.method, "POST");
      assert.equal(init.redirect, "manual");
      notifications.push(JSON.parse(init.body));
      return new Response(null, { status: 204 });
    }
    fetches++;
    return new Response(null, { status: 503 });
  });
  await assert.rejects(run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1`, MEMOCHA_WEATHER_ALERT_URL: alertUrl }), /fetch: http_503/);
  assert.equal(fetches, 3);
  assert.equal(notifications.length, 1);
  assert.match(notifications[0].content, /fetch\/http_503/);
  assert.deepEqual(await rows(), original);
});

test("レスポンス本文の通信タイムアウトで3回とも中断し、付箋を維持する", async t => {
  await seed();
  const original = await rows();
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  const configured = t.mock.method(AbortSignal, "timeout", ms => timeout(ms === 8_000 ? 5 : ms));
  let aborts = 0;
  mockIO(t, (_url, { signal }) => new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode("["));
      signal.addEventListener("abort", () => { aborts++; controller.error(signal.reason); }, { once: true });
    },
  })));
  await assert.rejects(run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1` }), /fetch: timeout/);
  assert.equal(aborts, 3);
  assert.deepEqual(configured.mock.calls.map(call => call.arguments[0]), [8_000, 8_000, 8_000]);
  assert.deepEqual(await rows(), original);
});

test("revision 競合と手動更新を保護し、古い引き継ぎ設定では上書きしない", async t => {
  await seed();
  mockIO(t, async () => {
    const result = await forecast.putSyncedNote(db, id, {
      expected_revision: 1, title: `${prefix} 手動`, body: "手動編集", color: "#AABBCC",
    });
    assert.equal(result.status, 200);
    return Response.json(data());
  });
  await assert.rejects(run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1` }), /write: revision_or_candidate_conflict/);
  await assert.rejects(run(epoch + 1, { MEMOCHA_WEATHER_ADOPT: `${id}:1` }), /select: adoption_required/);
  assert.equal((await rows())[0].body, "手動編集");
  assert.equal((await rows())[0].revision, 2);
});

test("管理後のタイトル・本文の手動編集を保持し、色やピンだけの編集は取り込める", async t => {
  mockIO(t, () => Response.json(data()));
  await run();
  const [created] = await rows();
  await db.prepare("UPDATE synced_notes SET color='#FF0000',pin_level=2,revision=revision+1 WHERE id=?").bind(created.id).run();
  await run(epoch + 1);
  const [updated] = await rows();
  assert.equal(updated.color, "#FF0000");
  assert.equal(updated.pin_level, 2);
  await db.prepare("UPDATE synced_notes SET body='編集済み',revision=revision+1 WHERE id=?").bind(created.id).run();
  await assert.rejects(run(epoch + 2), /select: manual_edit/);
  await db.prepare("UPDATE synced_notes SET title='改名',revision=revision+1 WHERE id=?").bind(created.id).run();
  await assert.rejects(run(epoch + 3), /select: managed_note_changed/);
  assert.equal((await rows()).length, 1);
  assert.equal((await rows())[0].body, "編集済み");
});

test("ごみ箱から同じIDで復元し、完全削除後は墓標を残して新規作成する", async t => {
  await seed();
  mockIO(t, () => Response.json(data()));
  await run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1` });
  assert.equal((await forecast.deleteSyncedNote(db, id, { expected_revision: 2, purge: false })).status, 200);
  await run(epoch + 1);
  const [restored] = await rows();
  assert.equal(restored.deleted_at, null);
  assert.equal(restored.revision, 4);
  assert.equal(restored.color, "#123456");
  assert.equal(restored.pin_level, 2);
  assert.equal((await forecast.deleteSyncedNote(db, id, { expected_revision: 4, purge: true })).status, 200);
  await run(epoch + 2);
  await run(epoch + 2);
  const result = await rows();
  assert.equal(result.length, 2);
  const active = result.find(note => note.deleted_at === null);
  assert.notEqual(active.id, id);
  assert.equal(active.color, "#BBDEFB");
  assert.equal(active.revision, 1);
  assert.equal(result.find(note => note.id === id).deleted_at, "PURGED");
});

test("複数の現役または削除済み候補を検出し、選択を保留する", async t => {
  await seed();
  await seed(secondId);
  mockIO(t, () => assert.fail("重複時は予報を取得しない"));
  await assert.rejects(run(), /select: duplicate_candidates/);
  await forecast.deleteSyncedNote(db, id, { expected_revision: 1, purge: false });
  await forecast.deleteSyncedNote(db, secondId, { expected_revision: 1, purge: false });
  await assert.rejects(run(), /select: duplicate_candidates/);
  assert.equal((await rows()).length, 2);
});

test("取得中の新規候補を検出し、新規作成や上書きを行わない", async t => {
  mockIO(t, async () => { await seed(); return Response.json(data()); });
  await assert.rejects(run(), /write: revision_or_candidate_conflict/);
  assert.equal((await rows()).length, 1);
  assert.equal((await rows())[0].body, "変更前");
});

test("JST の日付と曜日、月・年またぎ、並び、書式を検証する", () => {
  assert.deepEqual(cron.split(" ")[1].split(",").map(time => (Number(time) + 9) % 24).sort((a, b) => a - b), [7, 12, 18, 23]);
  for (const [at, start, end, first, last] of [
    [epoch, "2028/12/29", "2029/01/04", "12/29(金)", "01/04(木)"],
    [Date.parse("2028-02-28T15:30:00Z"), "2028/02/29", "2028/03/06", "02/29(火)", "03/06(月)"],
  ]) {
    const { title, body } = forecast.renderHiroshimaForecast(data(at), at);
    assert.equal(title, `${prefix} ${start}〜${end}`);
    const lines = body.split("\n");
    assert.equal(lines[0], "気温：最高/最低　降水：降水確率");
    assert.ok(lines[2].startsWith(first));
    assert.ok(lines[8].startsWith(last));
    assert.equal(lines.filter(line => /^\d\d\/\d\d\(/.test(line)).length, 7);
    assert.match(lines[10], /^注意：/);
    assert.match(lines[12], /出典：気象庁（MemoChaで表示用に集約） https:\/\/www\.jma\.go\.jp/);
    assert.match(lines[13], /最終確認日時：\d{4}-\d\d-\d\d \d\d:\d\d JST/);
  }
});

test("欠損・異常値を不明にし、時間帯が不足した降水確率を集計しない", () => {
  const input = data();
  input[0].timeSeries[1].areas[1].pops[1] = "";
  const weather = input[1].timeSeries[0].areas[1];
  weather.weatherCodes[3] = "999";
  weather.pops[3] = "101";
  input[1].timeSeries[1].areas[1].tempsMax[3] = "";
  const { body } = forecast.renderHiroshimaForecast(input, epoch);
  const lines = body.split("\n");
  assert.match(lines[2], /12\/不明℃  \| 不明/);
  assert.match(lines[3], /15\/  -7℃  \|  50%/);
  assert.match(lines[6], /\?  不明\/ -10℃  \| 不明 \| 不明/);
});

test("夕方発表で当日の気温がなく、週間が広島県単位のときの表示", () => {
  const input = data();
  input[0].reportDatetime = "2028-12-29T17:00:00+09:00";
  const eveningTemps = input[0].timeSeries[2];
  eveningTemps.timeDefines = eveningTemps.timeDefines.slice(2);
  for (const area of eveningTemps.areas) area.temps = area.temps.slice(2);
  input[1].timeSeries[0].areas[1].area.code = "340000";
  const lines = forecast.renderHiroshimaForecast(input, epoch + 11 * 3_600_000).body.split("\n");
  assert.match(lines[2], /不明\/不明℃  \|  40%/);
  assert.match(lines[3], /15\/  -7℃  \|  50%/);
  assert.match(lines[5], /曇り一時雨$/);
  assert.match(lines[10], /広島県南部（一部は広島県）/);
});

test("不正JSONと古い発表日時、異常に少ない日数では上書きしない", async t => {
  await seed();
  const beforeRun = await rows();
  const stale = data();
  stale[1].reportDatetime = "2028-12-25T11:00:00+09:00";
  const incomplete = data();
  incomplete[1].timeSeries[0].areas[1].weatherCodes = [];
  const replies = [new Response("not JSON"), Response.json(stale), Response.json(incomplete)];
  mockIO(t, () => replies.shift());
  for (const reason of ["invalid_json", "stale_or_future_report", "insufficient_weather_coverage"]) {
    await assert.rejects(run(epoch, { MEMOCHA_WEATHER_ADOPT: `${id}:1` }), { message: `weather validation: ${reason}` });
  }
  assert.deepEqual(await rows(), beforeRun);
});

test("更新後の再取得で不一致を検出し、成功扱いしない", async t => {
  mockIO(t, () => Response.json(data()));
  const changed = {
    prepare: sql => db.prepare(sql),
    async batch(statements) {
      const result = await db.batch(statements);
      await db.prepare("UPDATE synced_notes SET body='保存直後の編集',revision=revision+1").run();
      return result;
    },
  };
  await assert.rejects(run(epoch, { DB: changed }), /verify: readback_mismatch/);
  assert.equal((await rows())[0].body, "保存直後の編集");
  assert.equal(console.info.mock.calls.length, 0);
});

test("同時実行と同一・古い時刻の再実行で天気付箋を重複作成しない", async t => {
  const pending = Promise.withResolvers();
  const entered = Promise.withResolvers();
  let fetches = 0;
  mockIO(t, async () => { fetches++; entered.resolve(); await pending.promise; return Response.json(data()); });
  const first = run();
  await entered.promise;
  try {
    await run(epoch + 1);
  } finally {
    pending.resolve();
  }
  await first;
  await run();
  await run(epoch - 1);
  assert.equal(fetches, 1);
  assert.equal((await rows()).length, 1);
  assert.equal((await rows())[0].revision, 1);
});

test("期限が切れた古い実行は付箋を変更できず、次の実行で回復する", async t => {
  let fetches = 0;
  mockIO(t, async () => {
    if (++fetches === 1) await db.prepare("UPDATE weather_update_state SET lease_until=0").run();
    return Response.json(data());
  });
  await assert.rejects(run(), /write: revision_or_candidate_conflict/);
  assert.deepEqual(await rows(), []);
  await run(epoch + 1);
  assert.equal((await rows()).length, 1);
});

test("移行用の初回実行が一度だけ更新し、定期更新への切り替えが可能", async t => {
  let fetches = 0;
  mockIO(t, () => { fetches++; return Response.json(data()); });
  await forecast.updateHiroshimaWeather({ DB: db }, epoch, true);
  await forecast.updateHiroshimaWeather({ DB: db }, epoch + 1, true);
  assert.equal(fetches, 1);
  assert.equal((await rows())[0].revision, 1);
  await run(epoch + 2);
  assert.equal(fetches, 2);
  assert.equal((await rows())[0].revision, 2);
});

test("移行用の初回実行が失敗した場合も次の分に自動で繰り返さない", async t => {
  let fetches = 0;
  mockIO(t, () => { fetches++; return new Response(null, { status: 404 }); });
  await assert.rejects(forecast.updateHiroshimaWeather({ DB: db }, epoch, true), /fetch: http_404/);
  await forecast.updateHiroshimaWeather({ DB: db }, epoch + 1, true);
  assert.equal(fetches, 1);
  assert.deepEqual(await rows(), []);
});

test("実際の Worker の scheduled、OAuth メタデータ、Web 認証と Windows 同期の回帰を検証する", async () => {
  assert.equal((await mf.dispatchFetch("http://localhost/v1/sync/notes")).status, 401);
  const discovery = await mf.dispatchFetch("http://localhost/.well-known/oauth-authorization-server");
  assert.equal(discovery.status, 200);
  assert.match((await discovery.json()).token_endpoint, /\/token$/);
  const web = await mf.dispatchFetch("https://localhost/notes");
  assert.equal(web.status, 200);
  assert.match(await web.text(), /GitHub/);

  const headers = { authorization: `Bearer ${testToken}`, "content-type": "application/json" };
  const url = `http://localhost/v1/sync/notes/${secondId}`;
  const put = await mf.dispatchFetch(url, { headers, method: "PUT", body: JSON.stringify({
    expected_revision: 0, title: "通常の付箋", body: "本文", color: "#123456", pin_level: 2,
  }) });
  assert.equal(put.status, 200);

  const worker = await mf.getWorker();
  for (const trigger of ["0 0 * * *", forecast.WEATHER_FIRST_RUN_CRON, cron]) {
    const result = await worker.scheduled({ cron: trigger, scheduledTime: new Date() });
    assert.equal(result.outcome, "ok", JSON.stringify(result));
    assert.equal((await rows()).length, trigger === cron ? 2 : 1);
  }

  const snapshot = await mf.dispatchFetch("http://localhost/v1/sync/snapshot", { headers });
  const { items } = await snapshot.json();
  assert.equal(items.length, 2);
  assert.equal(items.find(item => item.id === secondId).pin_level, 2);
  assert.equal(items.find(item => item.title.startsWith(prefix)).color, "#BBDEFB");
  const deletion = await mf.dispatchFetch(url, { headers, method: "DELETE", body: JSON.stringify({ expected_revision: 1, purge: false }) });
  assert.equal(deletion.status, 200);
  assert.equal((await mf.dispatchFetch(url, { headers })).status, 404);
});
