import { env } from "cloudflare:workers";
import type { AuthRequest, OAuthHelpers } from "@cloudflare/workers-oauth-provider";
import { Hono } from "hono";
import { authorized, deleteSyncedNote, getSyncedNote, getSyncedNotes, getSyncSnapshot, putSyncedNote } from "./sync-api";
import { Octokit } from "octokit";
import { showWebNotes, startWebNotesLogin, logoutWebNotes, finishWebNotesLogin, isWebNotesCallback, serveWebNotesAutoRefresh, showWebTrash, handleWebTrashAction } from "./web-notes";
import { serveWebNotesIcon, serveWebNotesManifest } from "./web-brand";
import { fetchUpstreamAuthToken, getUpstreamAuthorizeUrl, type Props } from "./utils";
import {
	addApprovedClient,
	bindStateToSession,
	createOAuthState,
	generateCSRFProtection,
	isClientApproved,
	OAuthError,
	renderApprovalDialog,
	validateCSRFToken,
	validateOAuthState,
} from "./workers-oauth-utils";

const app = new Hono<{ Bindings: Env & { OAUTH_PROVIDER: OAuthHelpers } }>();

// Public static branding only: no D1/KV access and no session content.
app.get("/notes/favicon.png", () => serveWebNotesIcon("favicon"));
app.get("/notes/apple-touch-icon.png", () => serveWebNotesIcon("apple"));
app.get("/notes/icon-192.png", () => serveWebNotesIcon("192"));
app.get("/notes/icon-512.png", () => serveWebNotesIcon("512"));
app.get("/notes/manifest.webmanifest", () => serveWebNotesManifest());

// Browser-only MemoCha view and note actions. Never expose the Windows sync token.
app.get("/notes/auto-refresh.js", () => serveWebNotesAutoRefresh());
app.get("/notes", (c) => showWebNotes(c.req.raw, c.env));
app.get("/notes/trash", (c) => showWebTrash(c.req.raw, c.env));
app.post("/notes/action/trash", (c) => handleWebTrashAction(c.req.raw, c.env, "trash"));
app.post("/notes/action/restore", (c) => handleWebTrashAction(c.req.raw, c.env, "restore"));
app.post("/notes/action/pin", (c) => handleWebTrashAction(c.req.raw, c.env, "pin"));
app.get("/notes/login", (c) => startWebNotesLogin(c.req.raw, c.env));
app.post("/notes/logout", (c) => logoutWebNotes(c.req.raw, c.env));

// Sync API is protected with a separate high-entropy Worker secret.
// OAuth/MCP credentials are never accepted as a substitute for this token.
app.use("/v1/sync/*", async (c, next) => {
    if (!authorized(c.req.raw, c.env.MEMOCHA_SYNC_TOKEN)) {
        return c.json({ error: "unauthorized" }, 401, { "Cache-Control": "no-store" });
    }
    await next();
});
// Authenticated Windows client only. Do not expose trash or purge rows to the MCP list tool.
app.get("/v1/sync/snapshot", async (c) => {
    try { return await getSyncSnapshot(c.env.DB, c.req.query("after") || ""); }
    catch { return c.json({ error: "database_error" }, 500); }
});
app.get("/v1/sync/notes", async (c) => {
    try { return await getSyncedNotes(c.env.DB); }
    catch { return c.json({ error: "database_error" }, 500); }
});
app.get("/v1/sync/notes/:id", async (c) => {
    try { return await getSyncedNote(c.env.DB, c.req.param("id")); }
    catch { return c.json({ error: "database_error" }, 500); }
});
app.put("/v1/sync/notes/:id", async (c) => {
    const size = Number(c.req.header("content-length") || 0);
    if (size > 70000) return c.json({ error: "payload_too_large" }, 413);
    try {
        const raw = await c.req.raw.text();
        if (raw.length > 70000) return c.json({ error: "payload_too_large" }, 413);
        return await putSyncedNote(c.env.DB, c.req.param("id"), JSON.parse(raw));
    } catch (err) {
        if (err instanceof SyntaxError) return c.json({ error: "invalid_json" }, 400);
        return c.json({ error: "database_error" }, 500);
    }
});

app.delete("/v1/sync/notes/:id", async (c) => {
    const size = Number(c.req.header("content-length") || 0);
    if (size > 10240) return c.json({ error: "payload_too_large" }, 413);
    try {
        const raw = await c.req.raw.text();
        if (raw.length > 10240) return c.json({ error: "payload_too_large" }, 413);
        return await deleteSyncedNote(c.env.DB, c.req.param("id"), JSON.parse(raw));
    } catch (err) {
        if (err instanceof SyntaxError) return c.json({ error: "invalid_json" }, 400);
        return c.json({ error: "database_error" }, 500);
    }
});

app.get("/authorize", async (c) => {
	const oauthReqInfo = await c.env.OAUTH_PROVIDER.parseAuthRequest(c.req.raw);
	const { clientId } = oauthReqInfo;
	if (!clientId) {
		return c.text("Invalid request", 400);
	}

	// Check if client is already approved
	if (await isClientApproved(c.req.raw, clientId, env.COOKIE_ENCRYPTION_KEY)) {
		// Skip approval dialog but still create secure state and bind to session
		const { stateToken } = await createOAuthState(oauthReqInfo, c.env.OAUTH_KV);
		const { setCookie: sessionBindingCookie } = await bindStateToSession(stateToken);
		return redirectToGithub(c.req.raw, stateToken, { "Set-Cookie": sessionBindingCookie });
	}

	// Generate CSRF protection for the approval form
	const { token: csrfToken, setCookie } = generateCSRFProtection();

	return renderApprovalDialog(c.req.raw, {
		client: await c.env.OAUTH_PROVIDER.lookupClient(clientId),
		csrfToken,
		server: {
			description: "MemoChaの付箋をMCPクライアントから操作するための接続許可です。",
			logo: new URL("/notes/icon-192.png?v=0.7.13", c.req.url).href,
			name: "MemoCha",
		},
		setCookie,
		state: { oauthReqInfo },
	});
});

app.post("/authorize", async (c) => {
	try {
		// Read form data once
		const formData = await c.req.raw.formData();

		// Validate CSRF token
		validateCSRFToken(formData, c.req.raw);

		// Extract state from form data
		const encodedState = formData.get("state");
		if (!encodedState || typeof encodedState !== "string") {
			return c.text("Missing state in form data", 400);
		}

		let state: { oauthReqInfo?: AuthRequest };
		try {
			state = JSON.parse(atob(encodedState));
		} catch (_e) {
			return c.text("Invalid state data", 400);
		}

		if (!state.oauthReqInfo || !state.oauthReqInfo.clientId) {
			return c.text("Invalid request", 400);
		}

		// Add client to approved list
		const approvedClientCookie = await addApprovedClient(
			c.req.raw,
			state.oauthReqInfo.clientId,
			c.env.COOKIE_ENCRYPTION_KEY,
		);

		// Create OAuth state and bind it to this user's session
		const { stateToken } = await createOAuthState(state.oauthReqInfo, c.env.OAUTH_KV);
		const { setCookie: sessionBindingCookie } = await bindStateToSession(stateToken);

		// Set both cookies: approved client list + session binding
		const headers = new Headers();
		headers.append("Set-Cookie", approvedClientCookie);
		headers.append("Set-Cookie", sessionBindingCookie);

		return redirectToGithub(c.req.raw, stateToken, Object.fromEntries(headers));
	} catch (error: any) {
		console.error("POST /authorize error:", error);
		if (error instanceof OAuthError) {
			return error.toResponse();
		}
		// Unexpected non-OAuth error
		return c.text(`Internal server error: ${error.message}`, 500);
	}
});

async function redirectToGithub(
	request: Request,
	stateToken: string,
	headers: Record<string, string> = {},
) {
	return new Response(null, {
		headers: {
			...headers,
			location: getUpstreamAuthorizeUrl({
				client_id: env.GITHUB_CLIENT_ID,
				redirect_uri: new URL("/callback", request.url).href,
				scope: "read:user",
				state: stateToken,
				upstream_url: "https://github.com/login/oauth/authorize",
			}),
		},
		status: 302,
	});
}

/**
 * OAuth Callback Endpoint
 *
 * This route handles the callback from GitHub after user authentication.
 * It exchanges the temporary code for an access token, then stores some
 * user metadata & the auth token as part of the 'props' on the token passed
 * down to the client. It ends by redirecting the client back to _its_ callback URL
 *
 * SECURITY: This endpoint validates that the state parameter from GitHub
 * matches both:
 * 1. A valid state token in KV (proves it was created by our server)
 * 2. The __Host-CONSENTED_STATE cookie (proves THIS browser consented to it)
 *
 * This prevents CSRF attacks where an attacker's state token is injected
 * into a victim's OAuth flow.
 */
app.get("/callback", async (c) => {
  // Reuse the existing GitHub OAuth App callback without changing MCP sign-in.
  // Browser sessions have a separate, one-time, browser-bound state.
  if (isWebNotesCallback(c.req.raw)) return finishWebNotesLogin(c.req.raw, c.env);
	// Validate OAuth state with session binding
	// This checks both KV storage AND the session cookie
	let oauthReqInfo: AuthRequest;
	let clearSessionCookie: string;

	try {
		const result = await validateOAuthState(c.req.raw, c.env.OAUTH_KV);
		oauthReqInfo = result.oauthReqInfo;
		clearSessionCookie = result.clearCookie;
	} catch (error: any) {
		if (error instanceof OAuthError) {
			return error.toResponse();
		}
		// Unexpected non-OAuth error
		return c.text("Internal server error", 500);
	}

	if (!oauthReqInfo.clientId) {
		return c.text("Invalid OAuth request data", 400);
	}

	// Exchange the code for an access token
	const [accessToken, errResponse] = await fetchUpstreamAuthToken({
		client_id: c.env.GITHUB_CLIENT_ID,
		client_secret: c.env.GITHUB_CLIENT_SECRET,
		code: c.req.query("code"),
		redirect_uri: new URL("/callback", c.req.url).href,
		upstream_url: "https://github.com/login/oauth/access_token",
	});
	if (errResponse) return errResponse;

	// Fetch the user info from GitHub
	const user = await new Octokit({ auth: accessToken }).rest.users.getAuthenticated();
	const { login, name, email } = user.data;

	// Return back to the MCP client a new token
	const { redirectTo } = await c.env.OAUTH_PROVIDER.completeAuthorization({
		metadata: {
			label: name,
		},
		// This will be available through getMcpAuthContext() in MCP handlers.
		props: {
			accessToken,
			email,
			login,
			name,
		} as Props,
		request: oauthReqInfo,
		scope: oauthReqInfo.scope,
		userId: login,
	});

	// Clear the session binding cookie (one-time use) by creating response with headers
	const headers = new Headers({ Location: redirectTo });
	if (clearSessionCookie) {
		headers.set("Set-Cookie", clearSessionCookie);
	}

	return new Response(null, {
		status: 302,
		headers,
	});
});

export { app as GitHubHandler };
