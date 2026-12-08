# クラウド・スマホ・ChatGPT連携（上級者向け）

> **重要**：この機能は各利用者が所有するCloudflare環境にデプロイする方式です。ソースを取得しただけでは動作しません。認証・公開範囲・D1バックアップを理解できる方向けの設定手順です。現在の公開用テンプレートは新しい環境での動作確認が未完了なので、本番データを入れる前にテスト付箋で検証してください。

## 全体像

Windows版はローカル保存のまま利用できます。クラウド連携を有効にすると、Windowsからの同期、スマホPWAでの表示、ChatGPTのMCPツールからのメモ作成が利用できます。

- Cloudflare Workers：HTTPS APIとWeb画面、MCPサーバー
- Cloudflare D1：同期済み付箋（`synced_notes`）
- Cloudflare Workers KV：OAuthとWebセッション状態
- GitHub OAuth App：ユーザー本人の認証
- 独立した同期キー：WindowsアプリとWorker間の送受信

このガイドの設定値は構成例です。実際の接続先、付箋ID、定期実行の設定や運用手順は、各自の非公開環境で管理してください。

### 週間天気の自動更新（任意の構成例）

クラウド同期の応用例として、Worker が気象庁の予報を取得し、週間天気の付箋を定期更新する実装があります。広島市は収録した構成例の対象地域です。現在の実装では取得先と地域がコードで固定されているため、別の地域を使うには予報データの地域コードと表示内容の変更が必要です。

公開用テンプレートでは自動更新が無効です。Windowsでの付箋利用や標準のクラウド同期に天気更新の設定は不要です。有効化する場合は、ご自身のテスト環境で地域データと更新対象を確認してください。

## Workerの型チェック

型チェックはリポジトリに含まれる型定義を使います。Node.jsとnpmを用意し、リポジトリのルートで次を実行します。Cloudflareの設定ファイルや認証情報は不要です。

```powershell
cd memocha-mcp-oauth
npm ci
npm run type-check
```

## 1. デプロイの準備

Cloudflare・GitHubのアカウントを用意します。依存パッケージが未導入の場合は、上記の `npm ci` を実行してください。以下のコマンドは `memocha-mcp-oauth` フォルダ内で実行します。

ソースの `wrangler.example.jsonc` は公開用のひな形です。開発リポジトリの外に専用フォルダを作成し、実設定を配置してください。既定の参照先は、開発リポジトリの隣の `memocha-secrets` です。

```powershell
$env:MEMOCHA_SECRETS_DIR = (Resolve-Path ..\..\memocha-secrets).Path
$workerConfig = Join-Path $env:MEMOCHA_SECRETS_DIR 'cloudflare\production\wrangler.jsonc'
```

新規の場合は専用ディレクトリを作り、ひな形から設定を作成します。開発用は `cloudflare/development/wrangler.jsonc` を使い、専用の OAuth・D1・KV を用意します。開発用の秘密が必要な場合は開発設定の隣の `.dev.vars` に置きます。 `npm run dev` はループバックの HTTPS で起動するので、開発時の `MCP_RESOURCE` は `https://127.0.0.1:8787/mcp` を指定します。 `npm run check:production` と `npm run check:development` は起動せずに設定を検査します。

## 2. D1とKVを作成する

次のコマンドは例です。作成時に表示される各IDを自分の `wrangler.jsonc` に設定してください。

```powershell
npx wrangler login
npx wrangler d1 create memocha-db
npx wrangler kv namespace create OAUTH_KV
```

`database_id` と KVの `id` をそれぞれ置き換えます。`name` は他アプリと衝突しないWorker名に変更してください。

`vars.ALLOWED_GITHUB_LOGIN` は**ご自身のGitHubログイン名**、`vars.MCP_RESOURCE` は**ご自身のWorkerの `/mcp` URL**へ置き換えます。

```json
{
  "vars": {
    "ALLOWED_GITHUB_LOGIN": "your-github-login",
    "MCP_RESOURCE": "https://your-worker.your-subdomain.workers.dev/mcp"
  }
}
```

これは設定値の抜粋です。実際にはひな形にある`durable_objects`、`kv_namespaces`、`d1_databases`なども必要です。

## 3. D1の初期スキーマ

**新規の空のDBだけ**に次を順に実行します。

```powershell
npx wrangler d1 execute memocha-db --config "$workerConfig" --remote --file=./migrations/0001_synced_notes.sql
npx wrangler d1 execute memocha-db --config "$workerConfig" --remote --file=./migrations/0002_pin_level.sql
```

`0002`は一度だけです。既存のデータベースへ再実行すると列の重複エラーになります。既存DBを使う場合は事前にD1をバックアップし、`PRAGMA table_info(synced_notes);` で列の有無を確認してください。`0001`はこの公開用に整理した新規作成向けSQLであり、実運用の古いDBからの移行には使用しません。

## 4. GitHub OAuth Appとシークレット

GitHubの設定画面でOAuth Appを作ります。

- Homepage URL：`https://your-worker.your-subdomain.workers.dev`
- Authorization callback URL：`https://your-worker.your-subdomain.workers.dev/callback`

CloudflareのWorkerに次の4つを**Secret**として保存します。**値はソースコード、README、チャット、GitHubへ貼り付けないでください。**

```powershell
npx wrangler secret put GITHUB_CLIENT_ID --config "$workerConfig"
npx wrangler secret put GITHUB_CLIENT_SECRET --config "$workerConfig"
npx wrangler secret put COOKIE_ENCRYPTION_KEY --config "$workerConfig"
npx wrangler secret put MEMOCHA_SYNC_TOKEN --config "$workerConfig"
```

`GITHUB_CLIENT_ID` は一般に公開識別子ですが、運用設定の一部としてSecretへ統一しています。`GITHUB_CLIENT_SECRET`、`COOKIE_ENCRYPTION_KEY`、`MEMOCHA_SYNC_TOKEN` は推測されない値を設定してください。少なくとも同期用トークンは32文字以上必要です。GitHub OAuthの設定はPCとMCPのアクセス先を取り違えないよう注意してください。

## 5. デプロイ

型チェックが通り、ご自身のCloudflare環境の準備ができたらデプロイします。

```powershell
npm run deploy
```

必要なら `npm run cf-typegen` で開発設定から型定義を生成できます。生成ファイルは公開対象から除外します。

デプロイ後、`https://ご自身のWorkerのURL/notes` へアクセスし、GitHubでログインできるかテストします。**OAuthログインできても、Windows側の同期設定が正しいとは限りません。**

## 6. Windowsアプリ側で同期を設定

`MemoCha.exe` または `.\scripts\memocha-python.ps1 start_memocha.py --production` で通常使用モードを起動します。管理画面 → 設定 → クラウド・連携 → データ同期から、Workerの接続先URLと同期専用キーを設定します。Windows側の送信・受信同期を有効にした後、テスト用付箋を作って送受信を確認してください。

## 7. ChatGPTへ接続

ChatGPTの対応するMCP接続設定から、自分のWorkerの`/mcp`を登録してGitHub OAuthで認証します。アクセス権は `ALLOWED_GITHUB_LOGIN` によって制限されます。ChatGPT側の接続UIは変更される場合があるため、手順は利用環境の案内に従ってください。

現行ソースで確認できるMCPツール：

| ツール | 説明 |
|---|---|
| `memocha_connection_status` | 接続確認 |
| `memocha_upsert_note` | クラウドへ新しい付箋を作成 |
| `memocha_list_synced_notes` | 同期済み付箋の一覧 |
| `memocha_get_synced_note` | 指定した付箋の本文と更新番号 |
| `memocha_update_synced_note` | 更新番号を検証して編集 |

※「チェックボックスをタップで切り替える」「Markdownリンクをリッチ表示する」などの機能はまだありません。

## よくある問題

| 状況 | 確認事項 |
|---|---|
| Web版にログインできない | OAuth callback URL、Workerの公開URL、GitHubログイン許可名 |
| 401 / 403 | 認証セッション、所有者のログイン、同期トークン、送信元の条件 |
| PCから付箋が届かない | Windows側の受信同期、Worker URL、同期キー、未同期キュー |
| D1のクエリエラー | `synced_notes` と `pin_level` の有無、結び付いたDB |
| 旧Workerと衝突する | `name`、D1/KV bindings、移行対象の取り違え |

[READMEに戻る](../README.md)
