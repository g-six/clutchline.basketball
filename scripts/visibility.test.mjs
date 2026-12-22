import test from "node:test";
import assert from "node:assert/strict";
import {
  mkdtempSync,
  readFileSync,
  writeFileSync,
  rmSync,
  readdirSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { withVisibility } from "./visibility.mjs";
import { randomBytes } from "node:crypto";

for (const mode of [
  "success",
  "failed",
  "launch-failed",
  "dry-run",
  "public",
  "private",
]) {
  test("video lifecycle: " + mode, (t) => {
    const cwd = mkdtempSync(tmpdir() + "/video-");
    t.after(() => rmSync(cwd, { recursive: true, force: true }));
    writeFileSync(cwd + "/operations", "");
    writeFileSync(
      cwd + "/aws",
      `#!/bin/sh
case "$2" in
run-task)
  echo launch >> operations
  if [ "$MODE" = launch-failed ]; then echo '{"failures":[{"reason":"test"}]}'; else echo '{"tasks":[{"taskArn":"task"}]}'; fi ;;
describe-tasks)
  echo stopped >> operations
  echo '{"tasks":[{"lastStatus":"STOPPED","containers":[{"name":"worker","exitCode":${mode === "failed" ? 1 : 0}}]}]}' ;;
cp)
  echo download >> operations
  echo '{"job_id":"demo","status":"success"}' > "$4" ;;
*) exit 1 ;;
esac`,
      { mode: 0o755 },
    );
    const result = spawnSync(
      process.execPath,
      [
        "--import",
        resolve("scripts/fixtures/youtube.mjs"),
        resolve("scripts/analyze.mjs"),
        "https://youtu.be/abcdefghijk",
        "--job-id",
        "demo",
        ...(mode === "dry-run" ? ["--dry-run"] : []),
      ],
      {
        cwd,
        encoding: "utf8",
        env: {
          PATH: cwd + ":" + process.env.PATH,
          MODE: mode,
          TEST_VISIBILITY: ["public", "private"].includes(mode)
            ? mode
            : "unlisted",
          YOUTUBE_CLIENT_ID: "test",
          YOUTUBE_CLIENT_SECRET: "test",
          YOUTUBE_REFRESH_TOKEN: "fake",
          YOUTUBE_API_KEY: "test",
          ECS_CLUSTER: "demo",
          ECS_SUBNETS: "subnet",
          ECS_SECURITY_GROUPS: "sg",
          HOME_JERSEY_COLOR: "white",
          AWAY_JERSEY_COLOR: "blue",
          S3_BUCKET: "demo",
        },
      },
    );
    const operations = readFileSync(cwd + "/operations", "utf8")
      .trim()
      .split("\n")
      .filter(Boolean);
    const done = ["launch", "stopped", ...Array(6).fill("download")];
    const expected = {
      success: ["public", ...done, "unlisted"],
      public: done,
      failed: ["public", "launch", "stopped", "unlisted"],
      "launch-failed": ["public", "launch", "unlisted"],
      private: [],
      "dry-run": [],
    };
    assert.equal(
      result.status,
      ["failed", "launch-failed", "private"].includes(mode) ? 1 : 0,
      result.stderr,
    );
    assert.deepEqual(operations, expected[mode]);
    assert.ok(!readdirSync(cwd).some((x) => x.startsWith(".youtube-restore-")));
  });
}

test("retries cleanup and preserves editable status fields", async (t) => {
  const id = randomBytes(8).toString("base64url");
  t.after(() => rmSync(".youtube-restore-" + id + ".json", { force: true }));
  let visibility = "unlisted";
  let retries = 0;
  const api = {
    videos: {
      list: async () => ({
        data: {
          items: [
            {
              status: {
                privacyStatus: visibility,
                license: "youtube",
                embeddable: false,
                uploadStatus: "processed",
              },
            },
          ],
        },
      }),
      update: async ({ requestBody }) => {
        const status = requestBody.status;
        assert.deepEqual(status, {
          privacyStatus: status.privacyStatus,
          license: "youtube",
          embeddable: false,
        });
        if (status.privacyStatus === "unlisted" && retries++ === 0)
          throw new Error("temporary");
        visibility = status.privacyStatus;
        return { data: requestBody };
      },
    },
  };
  await withVisibility(
    { id, visibility, job: "demo", key: "test" },
    async () => {
      assert.equal(visibility, "public");
      await assert.rejects(
        withVisibility({ id, visibility }, async () => {}),
        /pending job/,
      );
    },
    { api, reader: api, wait: async () => {} },
  );
  assert.equal(visibility, "unlisted");
  assert.equal(retries, 2);
});

test("manual recovery restores only a previously marked video", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/restore-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const id = "abcdefghijk";
  const restore = () =>
    spawnSync(
      process.execPath,
      [
        "--import",
        resolve("scripts/fixtures/youtube.mjs"),
        resolve("scripts/visibility.mjs"),
        id,
      ],
      {
        cwd,
        env: {
          TEST_VISIBILITY: "public",
          YOUTUBE_CLIENT_ID: "test",
          YOUTUBE_CLIENT_SECRET: "test",
          YOUTUBE_REFRESH_TOKEN: "test",
        },
        encoding: "utf8",
      },
    );
  assert.equal(restore().status, 1);
  writeFileSync(
    cwd + "/.youtube-restore-" + id + ".json",
    JSON.stringify({ id, job: "demo" }),
  );
  assert.equal(restore().status, 0);
  assert.equal(readFileSync(cwd + "/operations", "utf8"), "unlisted\n");
  assert.equal(restore().status, 1);
});
