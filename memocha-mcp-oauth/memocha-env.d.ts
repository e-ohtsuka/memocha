/** Portable bindings for the GitHub sample. Run `npm run cf-typegen` after local setup if needed. */
declare module "*.png" {
  const image: ArrayBuffer;
  export default image;
}

interface MemoChaBindings {
  OAUTH_KV: KVNamespace;
  DB: D1Database;
  ALLOWED_GITHUB_LOGIN: string;
  MCP_RESOURCE: string;
  GITHUB_CLIENT_ID: string;
  GITHUB_CLIENT_SECRET: string;
  COOKIE_ENCRYPTION_KEY: string;
  MEMOCHA_SYNC_TOKEN: string;
  MEMOCHA_WEATHER_ENABLED?: string;
  MEMOCHA_WEATHER_FIRST_RUN?: string;
  MEMOCHA_WEATHER_ADOPT?: string;
  MEMOCHA_WEATHER_ALERT_URL?: string;
  MCP_OBJECT: DurableObjectNamespace<import("./src/index").MyMCP>;
}
interface Env extends MemoChaBindings {}
declare namespace Cloudflare {
  interface Env extends MemoChaBindings {}
}
