// Wrangler の実設定とローカル状態を、Git 管理外の同じ保管先から解決する。
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const ts = require("typescript");

const project = __dirname;
const repository = path.dirname(project);
const operation = process.argv[2];
const production = operation === "deploy" || operation === "validate-production";
const environment = production ? "production" : "development";
const root = process.env.MEMOCHA_SECRETS_DIR || path.resolve(repository, "..", "memocha-secrets");
const envDir = path.join(root, "cloudflare", environment);
const source = path.join(envDir, "wrangler.jsonc");
let temporary;

function fail(message) {
    const error = new Error(message);
    error.userFacing = true;
    throw error;
}

try {
    if (!path.isAbsolute(root) || !fs.existsSync(source)) {
        fail(`${environment}/wrangler.jsonc がありません。MEMOCHA_SECRETS_DIR に専用フォルダの絶対パスを指定してください。`);
    }
    // ジャンクションとリポジトリ内の設定を拒否する。外部パスの変更は環境変数で行う。
    for (const file of [root, path.dirname(envDir), envDir, source]) {
        if (fs.lstatSync(file).isSymbolicLink() || fs.realpathSync(file).toLowerCase() !== path.resolve(file).toLowerCase()) {
            fail("設定パスにシンボリックリンクまたはジャンクションがあります。");
        }
    }
    const relative = path.relative(repository, root);
    if (!relative || (!relative.startsWith(".."+path.sep) && relative !== ".." && !path.isAbsolute(relative))) {
        fail("専用フォルダはリポジトリの外に配置してください。");
    }
    const parsed = ts.parseConfigFileTextToJson(source, fs.readFileSync(source, "utf8"));
    if (parsed.error || !parsed.config || typeof parsed.config !== "object" || Array.isArray(parsed.config)) {
        fail("外部 Wrangler 設定を読み込めません。JSONC の構文を確認してください。");
    }
    const config = parsed.config;
    // 外部へ移動したことで src とマイグレーションの相対基準が変わらないようにする。
    config.main = path.join(project, "src", "index.ts");
    delete config.$schema;
    for (const db of config.d1_databases || []) {
        db.migrations_dir = path.join(project, "migrations");
    }
    if (Object.keys(config.vars || {}).some(key => /secret|token|password|encryption_key/i.test(key) ||
        ["MEMOCHA_WEATHER_ALERT_URL", "MEMOCHA_WEATHER_ADOPT"].includes(key))) {
        fail("秘密値は Wrangler の vars から外し、開発用 .dev.vars または Cloudflare Secrets で管理してください。");
    }
    if (operation === "validate-production" || operation === "validate-development") {
        if (!Array.isArray(config.d1_databases) || !config.d1_databases.length || !Array.isArray(config.kv_namespaces) || !config.kv_namespaces.length) {
            fail("D1 または KV のバインディングがありません。");
        }
        console.log(`PASS ${environment} Worker 設定`);
    } else if (operation === "dev" || operation === "deploy" || operation === "types") {
        // .dev.vars を選べるよう元の設定と同じ保護済みディレクトリに生成し、終了時に削除する。
        const candidate = path.join(envDir, `.memocha-wrangler-${process.pid}.jsonc`);
        fs.writeFileSync(candidate, JSON.stringify(config), { flag: "wx", mode: 0o600 });
        temporary = candidate;
        const wrangler = path.join(project, "node_modules", "wrangler", "bin", "wrangler.js");
        const args = [wrangler, operation, "--config", temporary];
        // モバイル画面は HTTPS の同一オリジンを要求するため、開発時もループバックの HTTPS を使う。
        if (operation === "dev") {
            args.push("--local", "--ip", "127.0.0.1", "--local-protocol", "https",
                "--persist-to", path.join(envDir, "state"));
        }
        const result = spawnSync(process.execPath, args, {
            cwd: project,
            env: {
                ...process.env,
                CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV: "false",
                WRANGLER_LOG_PATH: path.join(envDir, "wrangler.log"),
            },
            stdio: "inherit",
        });
        if (result.error) fail("Wrangler を起動できません。npm ci と設定先を確認してください。");
        process.exitCode = result.status ?? 1;
    } else {
        fail("Worker の操作名が無効です。");
    }
} catch (error) {
    console.error("FAIL " + (error.userFacing ? error.message : "Worker 設定または起動の検証に失敗しました。"));
    process.exitCode = 1;
} finally {
    if (temporary) {
        try { fs.unlinkSync(temporary); } catch (error) {
            if (error.code !== "ENOENT") {
                console.error("FAIL 外部の一時 Wrangler 設定を片付けられませんでした。");
                process.exitCode = 1;
            }
        }
    }
}
