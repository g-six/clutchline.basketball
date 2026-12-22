import { videoMetadata } from "./duration.mjs";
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
  const output = execFileSync(
    process.execPath,
    [
      "--import",
      resolve("scripts/fixtures/youtube.mjs"),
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
        YOUTUBE_API_KEY: "test",
        ECS_CLUSTER: "demo",
        ECS_SUBNETS: "subnet-test",
        ECS_SECURITY_GROUPS: "sg-test",
        S3_BUCKET: "example",
        HOME_TEAM_NAME: "Old name",
        GEMINI_MODEL: "custom-video-model",
        HOME_JERSEY_COLOR: "Yellow",
        GEMINI_API_KEY: "do-not-send",
      },
    },
  );
  assert.match(output.toString(), /Visibility: Public · Duration: 01:30:51/);
  assert.match(output.toString(), /Analysis starts: 01:05/);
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
    GEMINI_MODEL: "custom-video-model",
  });
  assert.equal(readdirSync(dir + "/results/demo").length, 8);
});

test("YouTube metadata lookup converts ISO duration to seconds", async () => {
  const api = {
    videos: {
      list: async (params) => {
        assert.deepEqual(params, {
          id: ["abcdefghijk"],
          part: ["status", "contentDetails"],
          key: "test",
        });
        return {
          data: {
            items: [
              {
                status: { privacyStatus: "public" },
                contentDetails: { duration: "PT1H05M30S" },
              },
            ],
          },
        };
      },
    },
  };
  assert.deepEqual(await videoMetadata("abcdefghijk", "test", api), {
    visibility: "public",
    duration: "3930",
  });
  api.videos.list = async () => ({ data: { items: [] } });
  await assert.rejects(
    videoMetadata("abcdefghijk", "test", api),
    /not found or inaccessible/,
  );
  api.videos.list = async () => {
    throw new Error("sensitive");
  };
  await assert.rejects(
    videoMetadata("abcdefghijk", "test", api),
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
    YOUTUBE_API_KEY: "test",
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
          "--import",
          resolve("scripts/fixtures/youtube.mjs"),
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

test("dotenv controls video settings and overrides the default Gemini model", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/game-config-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const preview = (settings, args = []) => {
    writeFileSync(cwd + "/.env", settings);
    const result = execFileSync(
      process.execPath,
      [
        "--env-file=.env",
        resolve("scripts/analyze.mjs"),
        "https://youtu.be/abcdefghijk",
        "--duration",
        "5451",
        ...args,
        "--home-color",
        "white",
        "--away-color",
        "green",
        "--dry-run",
      ],
      {
        cwd,
        encoding: "utf8",
        env: {
          ECS_CLUSTER: "demo",
          ECS_SUBNETS: "subnet",
          ECS_SECURITY_GROUPS: "sg",
          S3_BUCKET: "demo",
        },
      },
    );
    const body = JSON.parse(result.slice(result.indexOf("{")));
    return Object.fromEntries(
      body.overrides.containerOverrides[0].environment.map(
        ({ name, value }) => [name, value],
      ),
    );
  };
  const economy = preview(
    "VIDEO_FPS=4\nINPUT_USD_PER_MILLION=1\nOUTPUT_USD_PER_MILLION=2\nJOB_BUDGET_USD=3",
    ["--economy"],
  );
  assert.equal(economy.GEMINI_THINKING_LEVEL, "LOW");
  assert.equal(economy.GEMINI_MEDIA_RESOLUTION, "MEDIUM");
  assert.equal(economy.VIDEO_FPS, "2");
  assert.equal(economy.JOB_BUDGET_USD, "3");
  assert.equal(economy.OVERLAP_SECONDS, "10");
  assert.equal(economy.CHUNK_SECONDS, "300");
  assert.equal(preview("").GEMINI_MODEL, "gemini-3.8-flash");
  assert.equal(preview("GEMINI_MODEL=").GEMINI_MODEL, "gemini-3.8-flash");
  const params = preview(
    "GEMINI_MODEL=other-model\nVIDEO_FPS=4.0\nCHUNK_SECONDS=180\nOVERLAP_SECONDS=15",
  );
  assert.equal(params.GEMINI_MODEL, "other-model");
  assert.equal(params.VIDEO_FPS, "4.0");
  assert.equal(params.CHUNK_SECONDS, "180");
  assert.equal(params.OVERLAP_SECONDS, "15");
});

test("a manual duration cannot bypass the visibility check or launch AWS", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/visibility-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  writeFileSync(cwd + "/aws", "#!/bin/sh\ntouch aws-called\nexit 1\n", {
    mode: 0o755,
  });
  for (const visibility of ["unlisted", "private"]) {
    assert.throws(
      () =>
        execFileSync(
          process.execPath,
          [
            "--import",
            resolve("scripts/fixtures/youtube.mjs"),
            resolve("scripts/analyze.mjs"),
            "https://youtu.be/abcdefghijk",
            "--duration",
            "300",
            "--home-color",
            "white",
            "--away-color",
            "red",
          ],
          {
            cwd,
            env: {
              PATH: cwd + ":" + process.env.PATH,
              TEST_VISIBILITY: visibility,
              YOUTUBE_API_KEY: "test",
              ECS_CLUSTER: "demo",
              ECS_SUBNETS: "subnet",
              ECS_SECURITY_GROUPS: "sg",
              S3_BUCKET: "demo",
            },
            stdio: "pipe",
            encoding: "utf8",
          },
        ),
      (error) =>
        error.status === 1 &&
        error.stderr.includes("video is " + visibility) &&
        error.stderr.includes("Fargate task was not launched"),
    );
  }
  assert.ok(!readdirSync(cwd).includes("aws-called"));
});

test("follow streams the selected task until completion without launching ECS", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/follow-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const id = "a".repeat(32);
  const page = JSON.stringify({
    events: [{ message: '{"message":"complete"}' }],
    nextForwardToken: "f/1",
  });
  writeFileSync(
    cwd + "/aws",
    `#!/bin/sh
echo "$@" > args
echo '${page}'`,
    { mode: 0o755 },
  );
  const output = execFileSync(
    process.execPath,
    [resolve("scripts/task-logs.mjs"), id, "--follow"],
    {
      cwd,
      env: { PATH: cwd + ":" + process.env.PATH, ECS_LOG_GROUP: "demo" },
      encoding: "utf8",
      timeout: 10000,
    },
  );
  assert.match(output, /complete/);
  const args = readFileSync(cwd + "/args", "utf8");
  assert.ok(args.includes("logs get-log-events"));
  assert.ok(args.includes("--log-stream-name worker/worker/" + id));
  assert.ok(args.includes("--start-from-head"));
});
