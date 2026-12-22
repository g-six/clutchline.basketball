import { auth, youtube } from "@googleapis/youtube";
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync, renameSync } from "node:fs";
import { pathToFileURL } from "node:url";

const tokenFile = ".youtube-token.json";

function client(redirect) {
  const { YOUTUBE_CLIENT_ID: id, YOUTUBE_CLIENT_SECRET: secret } = process.env;
  if (!id || !secret)
    throw new Error(
      "Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env using a Desktop OAuth client.",
    );
  return new auth.OAuth2(id, secret, redirect);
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
      timer = setTimeout(() => reject(new Error("Timed out")), 300000);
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
        else reject(new Error("Authorization declined"));
      });
    });
    const { tokens } = await oauth.getToken({ code, codeVerifier });
    if (!tokens.refresh_token) throw new Error("No refresh token");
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
  authorize().catch(() => {
    console.error(
      "YouTube authorization failed. Check the Desktop client credentials, consent screen test users and channel access, then retry.",
    );
    process.exitCode = 1;
  });
}
