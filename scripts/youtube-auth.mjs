import { auth, youtube } from "@googleapis/youtube";
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync, renameSync } from "node:fs";
import { pathToFileURL } from "node:url";

const tokenFile = ".youtube-token.json";

class SetupError extends Error {}

function client(redirect) {
  const keys = ["YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"];
  const missing = keys.filter((key) => !process.env[key]?.trim());
  if (missing.length)
    throw new SetupError(
      "Missing " +
        missing.join(" and ") +
        ". Set uncommented values in the project root .env using a Desktop OAuth client. Check for empty shell overrides.",
    );
  return new auth.OAuth2(
    process.env.YOUTUBE_CLIENT_ID.trim(),
    process.env.YOUTUBE_CLIENT_SECRET.trim(),
    redirect,
  );
}

export function authFailure(error) {
  if (error instanceof SetupError) return error.message;
  const code = error.response?.data?.error ?? error.code;
  switch (code) {
    case "invalid_client":
      return "Google rejected the OAuth client. Check that the ID and secret belong to the same Desktop app.";
    case "invalid_grant":
      return "The authorization code expired or was rejected. Run pnpm youtube:auth again and open the new link.";
    case "redirect_uri_mismatch":
      return "Google rejected the local callback. Use a Desktop app OAuth client.";
    case "access_denied":
      return "Google denied access. Check the OAuth test users and grant access with the channel owner account.";
    case "EACCES":
    case "EPERM":
      return "Permission denied. Check loopback access and write access to the project folder.";
    case "ENOTFOUND":
    case "ETIMEDOUT":
    case "ECONNRESET":
      return "Cannot reach Google. Check your network and proxy settings.";
    default:
      return "YouTube authorization failed. Check the Desktop client credentials, consent screen test users and channel access, then retry.";
  }
}

export function ownerClient() {
  const oauth = client();
  let token = process.env.YOUTUBE_REFRESH_TOKEN;
  if (!token) {
    try {
      token = JSON.parse(readFileSync(tokenFile, "utf8")).refresh_token;
    } catch {
      throw new Error(
        "Run pnpm youtube:auth to authorize the owning YouTube channel.",
      );
    }
  }
  if (!token) throw new Error("Missing refresh token. Run pnpm youtube:auth.");
  oauth.setCredentials({ refresh_token: token });
  return oauth;
}

export function ownerApi() {
  return youtube({ version: "v3", auth: ownerClient() });
}

async function authorize() {
  const state = randomUUID();
  const server = createServer();
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  let timer;
  try {
    const redirect = "http://127.0.0.1:" + server.address().port + "/";
    const oauth = client(redirect);
    const { codeVerifier, codeChallenge } =
      await oauth.generateCodeVerifierAsync();
    const url = oauth.generateAuthUrl({
      access_type: "offline",
      prompt: "consent",
      state,
      scope: [
        "https://www.googleapis.com/auth/youtube.force-ssl",
        "https://www.googleapis.com/auth/youtube.upload",
      ],
      code_challenge: codeChallenge,
      code_challenge_method: "S256",
    });
    console.log(
      "Open this URL on this computer and select the channel that owns your games:\n" +
        url,
    );
    const code = await new Promise((resolve, reject) => {
      timer = setTimeout(
        () =>
          reject(
            new SetupError(
              "Authorization timed out. Run pnpm youtube:auth again and open the new link on the same computer within five minutes.",
            ),
          ),
        300000,
      );
      server.on("request", (req, res) => {
        const callback = new URL(req.url, redirect);
        if (
          callback.pathname !== "/" ||
          callback.searchParams.get("state") !== state
        ) {
          res.writeHead(400).end("Invalid authorization callback.");
          return;
        }
        res
          .writeHead(200, {
            "Content-Type": "text/plain",
            "Cache-Control": "no-store",
          })
          .end("Return to your terminal to check authorization.");
        const code = callback.searchParams.get("code");
        if (code) resolve(code);
        else reject({ code: callback.searchParams.get("error") });
      });
    });
    const { tokens } = await oauth.getToken({ code, codeVerifier });
    if (!tokens.refresh_token)
      throw new SetupError(
        "Google returned no refresh token. Retry pnpm youtube:auth and grant offline access.",
      );
    const temporary = tokenFile + "." + randomUUID();
    writeFileSync(
      temporary,
      JSON.stringify({ refresh_token: tokens.refresh_token }),
      { mode: 0o600, flag: "wx" },
    );
    renameSync(temporary, tokenFile);
    console.log("Saved YouTube authorization locally in " + tokenFile);
  } finally {
    clearTimeout(timer);
    server.close();
  }
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  authorize().catch((error) => {
    console.error(authFailure(error));
    process.exitCode = 1;
  });
}
