import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import test from "node:test";
import { authFailure } from "./youtube-auth.mjs";

test("authorization reports only the missing setting", () => {
  const result = spawnSync(process.execPath, ["scripts/youtube-auth.mjs"], {
    env: {
      ...process.env,
      YOUTUBE_CLIENT_ID: " ",
      YOUTUBE_CLIENT_SECRET: "hidden-value",
    },
    encoding: "utf8",
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /Missing YOUTUBE_CLIENT_ID\./);
  assert.doesNotMatch(result.stderr, /hidden-value|YOUTUBE_CLIENT_SECRET/);
});

test("OAuth errors only display allowlisted diagnostics", () => {
  const failure = (error) =>
    authFailure({
      response: { data: { error, error_description: "hidden-value" } },
    });
  assert.match(failure("invalid_client"), /same Desktop app/);
  assert.match(failure("access_denied"), /test users/);
  assert.doesNotMatch(failure("hidden-value"), /hidden-value/);
});
