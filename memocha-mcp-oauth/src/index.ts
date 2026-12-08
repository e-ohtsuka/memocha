/**
 * MemoCha GitHub OAuth-backed MCP server.
 * Based on Cloudflare's official remote-mcp-github-oauth starter.
 * Separate Worker: existing REST endpoints remain on the original Worker.
 * Important: GitHub allowlist MUST be set before any write tool appears.
 */
import OAuthProvider from "@cloudflare/workers-oauth-provider";
import { env } from "cloudflare:workers";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { McpAgent } from "agents/mcp";
import { z } from "zod";
import { GitHubHandler } from "./github-handler";
import { createCloudNote } from "./cloud-create";
import { getSyncedNotes, getSyncedNote, putSyncedNote } from "./sync-api";
import { updateHiroshimaWeather, WEATHER_CRON, WEATHER_FIRST_RUN_CRON } from "./weather-update";

// Cloudflare starter includes the D1/secret/DO/KV types through `wrangler types`.
// A GitHub login identifies the user. It is NOT a GitHub personal access token.
type Props = { login: string; name?: string; email?: string; accessToken?: string };

export class MyMCP extends McpAgent<Env, Record<string, never>, Props> {
  server = new McpServer({ name: "MemoCha", version: "0.7.12" });

  async init() {
    this.server.tool(
      "memocha_connection_status",
      "MemoCha連携の診断です。付箋の本文にはアクセスしません。",
      {},
      async () => ({
        content: [{ type: "text", text: "MemoCha MCP接続成功（OAuth）" }],
      }),
    );

    // No owner configured = fail closed; other authenticated GitHub users cannot write.
    const allowed = this.env.ALLOWED_GITHUB_LOGIN?.trim().toLowerCase();
    const current = this.props?.login?.trim().toLowerCase();
    if (!allowed || !current || current !== allowed) return;

    // These tools access synchronized cloud copies, not the Windows pending queue.
    this.server.tool(
      "memocha_list_synced_notes",
      "同期済みの付箋一覧をクラウドから取得します。PC側の同期設定がOFFの場合は最新とは限りません。",
      {},
      async () => {
        try {
          const result = await getSyncedNotes(this.env.DB, 100);
          if (result.status !== 200) throw new Error("database error");
          const data = await result.json() as { items: Array<{id:string;title:string;revision:number;updated_at:string}> };
          return { content: [{ type: "text", text: JSON.stringify(data.items.map(
            item => ({id:item.id,title:item.title,revision:item.revision,updated_at:item.updated_at})
          ), null, 2) }] };
        } catch {
          return { isError: true, content: [{ type: "text", text: "同期一覧を取得できませんでした。" }] };
        }
      },
    );
    this.server.tool(
      "memocha_get_synced_note",
      "同期済みの付箋本文と更新番号を取得します。編集前に最新版を確認してください。",
      { id: z.string().regex(/^[a-fA-F0-9]{32}$/) },
      async ({id}) => {
        try {
          const result = await getSyncedNote(this.env.DB, id);
          if (result.status !== 200) return {isError:true, content:[{type:"text",text:"付箋が見つかりません。"}]};
          return {content:[{type:"text",text:await result.text()}]};
        } catch {
          return {isError:true,content:[{type:"text",text:"付箋を取得できませんでした。"}]};
        }
      },
    );
    this.server.tool(
      "memocha_update_synced_note",
      "クラウド上の同期済み付箋を更新します。更新番号が一致しない場合は拒否されます。PCの受信同期が有効な場合、Windows版への反映を試みます。",
      {
        id: z.string().regex(/^[a-fA-F0-9]{32}$/),
        expected_revision: z.number().int().min(1),
        title: z.string().max(100),
        body: z.string().max(16000),
        color: z.string().regex(/^#[0-9a-fA-F]{6}$/),
      },
      async ({id, expected_revision, title, body, color}) => {
        try {
          const result = await putSyncedNote(this.env.DB, id, { expected_revision, title, body, color });
          if (result.status === 409) return { isError:true, content:[{type:"text",text:"更新競合です。最新版を再取得してください。"}] };
          if (result.status !== 200) return {isError:true,content:[{type:"text",text:`更新失敗 HTTP ${result.status}`}]};
          return {content:[{type:"text",text:`クラウド更新成功（Windows側の反映は同期状況によります）: ${await result.text()}`}]};
        } catch { return {isError:true,content:[{type:"text",text:"同期付箋の更新に失敗しました。"}]}; }
      },
    );

    this.server.tool(
      "memocha_upsert_note",
      "MemoChaに新しい付箋を作成します。PCが停止中でもCloudflareとWeb閲覧ページに直接保存します。同じkeyへの再送は重複作成せず、既存の編集は更新番号付きの別ツールを使います。",
      {
        key: z.string().min(1).max(160).describe("新規付箋の安定した識別キー。別の付箋には異なるキーを指定"),
        title: z.string().min(1).max(100).describe("付箋タイトル"),
        body: z.string().min(1).max(16000).describe("付箋本文"),
        color: z.string().regex(/^#[0-9a-fA-F]{6}$/).optional().describe("任意の背景色 #RRGGBB"),
      },
      async ({ key, title, body, color }) => {
        // Execute-time authorization also protects against stale client tool lists.
        if (!this.env.ALLOWED_GITHUB_LOGIN ||
            this.props?.login?.trim().toLowerCase() !== this.env.ALLOWED_GITHUB_LOGIN.trim().toLowerCase()) {
          return { isError: true, content: [{ type: "text", text: "権限がありません。" }] };
        }
        try {
          const result = await createCloudNote(this.env.DB, { key, title, body, ...(color ? { color } : {}) });
          if (!('id' in result)) {
            return { isError: true, content: [{ type: "text", text: result.detail }] };
          }
          const label = result.status === 'created' ? '新規作成成功' : '既存の付箋と同じ内容のため作成済み';
          return {
            content: [{ type: "text", text: `${label}。クラウドとWeb閲覧ページに保存しました。ID: ${result.id}、更新番号: ${result.revision}。Windows版への反映は、PC側の受信同期が有効で起動している場合に行われます。Web版は自動更新されますが、必要に応じて再読み込みしてください。` }],
          };
        } catch {
          return { isError: true, content: [{ type: "text", text: "クラウド登録処理でエラーが発生しました。" }] };
        }
      },
    );
  }
}

const oauth = new OAuthProvider({
  apiHandler: MyMCP.serve("/mcp"),
  apiRoute: "/mcp",
  authorizeEndpoint: "/authorize",
  clientRegistrationEndpoint: "/register",
  defaultHandler: GitHubHandler as any,
  tokenEndpoint: "/token",
  resourceMetadata: {
    // Respect this deployment’s own Worker origin (never a developer-specific URL).
    resource: env.MCP_RESOURCE,
    authorization_servers: [new URL(env.MCP_RESOURCE).origin],
  },
});

export default {
  fetch: oauth.fetch.bind(oauth),
  async scheduled(controller, bindings) {
    // 定期処理は Worker 内部の D1 バインディングを使用する。HTTP 側は従来どおり OAuth が処理する。
    if (bindings.MEMOCHA_WEATHER_ENABLED !== "true") return;
    const firstRun = bindings.MEMOCHA_WEATHER_FIRST_RUN === "true";
    if (controller.cron !== (firstRun ? WEATHER_FIRST_RUN_CRON : WEATHER_CRON)) return;
    if (firstRun) controller.noRetry();
    await updateHiroshimaWeather(bindings, controller.scheduledTime, firstRun);
  },
} satisfies ExportedHandler<Env>;
