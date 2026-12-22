import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import {
  mkdtempSync,
  readFileSync,
  writeFileSync,
  rmSync,
  readdirSync,
} from "node:fs";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
import { mediaInput } from "./media.mjs";

for (const local of [true, false]) {
  test(
    "MP4 launcher stages " +
      (local ? "local bytes" : "only a signed URL") +
      " and runs 8 vCPU Fargate",
    (t) => {
      const cwd = mkdtempSync(tmpdir() + "/media-");
      t.after(() => rmSync(cwd, { recursive: true, force: true }));
      writeFileSync(cwd + "/game.mp4", "test bytes");
      writeFileSync(
        cwd + "/aws",
        `#!/bin/sh
case "$2" in
cp)
 case "$4" in
 */request.json) cat > request.json ;;
 */source.mp4) cp "$3" source.mp4 ;;
 *) echo '{"job_id":"test","status":"success"}' > "$4" ;;
 esac ;;
run-task) while [ "$1" != "--overrides" ]; do shift; done
 printf '%s' "$2" > overrides.json
 echo '{"tasks":[{"taskArn":"test"}]}' ;;
describe-tasks) echo '{"tasks":[{"lastStatus":"STOPPED","containers":[{"name":"worker","exitCode":0}]}]}' ;;
*) exit 1 ;;
esac`,
        { mode: 0o755 },
      );
      const url = "https://example.org/video.mp4?sig=sensitive";
      const args = [
        "--import",
        resolve("scripts/fixtures/youtube.mjs"),
        resolve("scripts/analyze.mjs"),
        ...(!local
          ? ["--youtube-replay", "https://youtu.be/abcdefghijk?t=42"]
          : []),
        ...(local ? ["--video-file", "game.mp4"] : ["--video-url", url]),
        "--job-id",
        "test",
        "--start-from",
        "00:38",
      ];
      const env = {
        PATH: cwd + ":" + process.env.PATH,
        YOUTUBE_AUTO_UPLOAD: local ? "false" : "true",
        TEST_VISIBILITY: "unlisted",
        YOUTUBE_API_KEY: "fake-key",
        AWS_DEFAULT_REGION: "us-east-1",
        ECS_CLUSTER: "demo",
        ECS_SUBNETS: "subnet",
        ECS_SECURITY_GROUPS: "sg",
        S3_BUCKET: "demo",
        HOME_JERSEY_COLOR: "red",
        AWAY_JERSEY_COLOR: "blue",
      };
      const dry = execFileSync(process.execPath, [...args, "--dry-run"], {
        cwd,
        env,
        encoding: "utf8",
      });
      assert.doesNotMatch(dry, /sensitive/);
      assert.ok(!readdirSync(cwd).includes("request.json"));
      const output = execFileSync(process.execPath, args, {
        cwd,
        env,
        encoding: "utf8",
      });
      const overrides = readFileSync(cwd + "/overrides.json", "utf8");
      assert.doesNotMatch(output + overrides, /sensitive|YOUTUBE_URL|game.mp4/);
      const request = JSON.parse(readFileSync(cwd + "/request.json", "utf8"));
      if (local)
        assert.equal(readFileSync(cwd + "/source.mp4", "utf8"), "test bytes");
      else {
        assert.equal(request.url, url);
        assert.deepEqual(request.replay, {
          id: "abcdefghijk",
          duration: 5451,
          privacy: "unlisted",
        });
        assert.ok(!readdirSync(cwd).includes("operations"));
      }
      assert.equal(request.upload, false);
      const task = JSON.parse(overrides);
      assert.equal(task.cpu, "8192");
      assert.equal(task.memory, "32768");
      assert.equal(task.ephemeralStorage.sizeInGiB, 50);
      assert.equal(readdirSync(cwd + "/results/test").length, 10);
    },
  );
}
test("YouTube defaults to unlisted and rejects unexpected visibility", () => {
  const config = {
    "video-url": "https://example.com/game.mp4",
    "youtube-title": "Game",
  };
  assert.equal(mediaInput(config, {}, {}).privacy, "unlisted");
  assert.throws(() =>
    mediaInput({ ...config, "youtube-privacy": "unknown" }, {}, {}),
  );
  assert.throws(() =>
    mediaInput(
      { ...config, "video-url": "http://example.com/game.mp4" },
      {},
      {},
    ),
  );
});
