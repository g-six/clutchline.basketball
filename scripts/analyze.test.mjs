import { videoDuration } from "./duration.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import {
  mkdtempSync,
  writeFileSync,
  readFileSync,
  readdirSync,
  rmSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { execFileSync } from "node:child_process";

test("passes team and color overrides, waits and retrieves the game", (t) => {
  const dir = mkdtempSync(tmpdir() + "/game-");
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  writeFileSync(
    dir + "/aws",
    `#!/bin/sh
case "$2" in
run-task)
  while [ "$1" != "--overrides" ]; do shift; done
  printf '%s' "$2" > launch.json
  echo '{"tasks":[{"taskArn":"example"}]}' ;;
describe-tasks)
  echo '{"tasks":[{"lastStatus":"STOPPED","containers":[{"name":"worker","exitCode":0}]}]}' ;;
cp) echo '{"job_id":"demo","status":"success"}' > "$4" ;;
*) exit 1 ;;
esac`,
    { mode: 0o755 },
  );
  execFileSync(
    process.execPath,
    [
      resolve("scripts/analyze.mjs"),
      "https://youtu.be/abcdefghijk",
      "--home-color",
      "White and red",
      "--away-color",
      "Blue",
      "--home-team",
      "Red Lions",
      "--away-team",
      "Bears",
      "--duration",
      "124",
      "--start-from",
      "01:05",
      "--job-id",
      "demo",
    ],
    {
      cwd: dir,
      env: {
        PATH: dir + ":" + process.env.PATH,
        ECS_CLUSTER: "demo",
        ECS_SUBNETS: "subnet-test",
        ECS_SECURITY_GROUPS: "sg-test",
        S3_BUCKET: "example",
        HOME_TEAM_NAME: "Old name",
        HOME_JERSEY_COLOR: "Yellow",
        GEMINI_API_KEY: "do-not-send",
      },
    },
  );
  const overrides = JSON.parse(readFileSync(dir + "/launch.json", "utf8"));
  const params = Object.fromEntries(
    overrides.containerOverrides[0].environment.map((e) => [e.name, e.value]),
  );
  assert.deepEqual(params, {
    YOUTUBE_URL: "https://www.youtube.com/watch?v=abcdefghijk",
    JOB_ID: "demo",
    S3_BUCKET: "example",
    HOME_TEAM_NAME: "Red Lions",
    AWAY_TEAM_NAME: "Bears",
    HOME_JERSEY_COLOR: "White and red",
    AWAY_JERSEY_COLOR: "Blue",
    START_FROM_SECONDS: "65",
    VIDEO_DURATION_SECONDS: "124",
  });
  assert.equal(readdirSync(dir + "/results/demo").length, 6);
});

test("YouTube metadata lookup converts ISO duration to seconds", async () => {
  const api = {
    videos: {
      list: async (params) => {
        assert.deepEqual(params, {
          id: ["abcdefghijk"],
          part: ["contentDetails"],
          key: "test",
        });
        return {
          data: { items: [{ contentDetails: { duration: "PT1H05M30S" } }] },
        };
      },
    },
  };
  assert.equal(await videoDuration("abcdefghijk", "test", api), "3930");
  api.videos.list = async () => ({ data: { items: [] } });
  await assert.rejects(videoDuration("abcdefghijk", "test", api), /No usable/);
  api.videos.list = async () => {
    throw new Error("sensitive");
  };
  await assert.rejects(
    videoDuration("abcdefghijk", "test", api),
    (e) => !e.message.includes("sensitive"),
  );
});

test("failed task prints the worker exit code and reads only its own log stream", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/logs-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const id = "a".repeat(32);
  const arn = "arn:aws:ecs:ap-southeast-1:123456789012:task/demo/" + id;
  writeFileSync(
    cwd + "/aws",
    `#!/bin/sh
case "$2" in
run-task) echo '{"tasks":[{"taskArn":"${arn}"}]}' ;;
describe-tasks) echo '{"tasks":[{"lastStatus":"STOPPED","stoppedReason":"Essential container in task exited","containers":[{"name":"worker","exitCode":137}]}]}' ;;
get-log-events) echo "$@" > args; echo '{"events":[{"message":"worker diagnostic"}]}' ;;
*) exit 2 ;;
esac`,
    { mode: 0o755 },
  );
  const env = {
    PATH: cwd + ":" + process.env.PATH,
    ECS_CLUSTER: "demo",
    ECS_LOG_GROUP: "demo-logs",
    ECS_SUBNETS: "subnet",
    ECS_SECURITY_GROUPS: "sg",
    S3_BUCKET: "demo",
    HOME_JERSEY_COLOR: "red",
    AWAY_JERSEY_COLOR: "blue",
  };
  assert.throws(
    () =>
      execFileSync(
        process.execPath,
        [
          resolve("scripts/analyze.mjs"),
          "https://youtu.be/abcdefghijk",
          "--duration",
          "300",
        ],
        { cwd, env, stdio: "pipe", encoding: "utf8" },
      ),
    (error) =>
      error.status === 1 &&
      /Worker exit code 137/.test(error.stderr) &&
      /worker diagnostic/.test(error.stderr),
  );
  const args = readFileSync(cwd + "/args", "utf8");
  assert.ok(args.includes("--log-stream-name worker/worker/" + id));
  assert.ok(args.includes("--region ap-southeast-1"));
});
