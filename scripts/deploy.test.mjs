import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import {
  mkdtempSync,
  writeFileSync,
  readFileSync,
  rmSync,
  cpSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

test("deployment produces a runnable configuration for the registered revision", (t) => {
  const cwd = mkdtempSync(tmpdir() + "/deployment-");
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  cpSync("deploy", cwd + "/deploy", { recursive: true });
  const env = {
    PATH: cwd + ":" + process.env.PATH,
    AWS_DEFAULT_REGION: "us-east-1",
    GEMINI_SECRET_ARN:
      "arn:aws:secretsmanager:us-east-1:123456789012:secret:test",
  };
  const outputs = {
    ManagedSecretArn: env.GEMINI_SECRET_ARN + "-managed",
    ClusterName: "cluster",
    SubnetId: "subnet-1",
    SecurityGroupId: "sg-1",
    Bucket: "results",
    LogGroup: "logs",
    ExecutionRoleArn: "execution",
    TaskRoleArn: "task",
    ImageRepository: "example.test/repo",
  };
  const data = Object.entries(outputs).map(([OutputKey, OutputValue]) => ({
    OutputKey,
    OutputValue,
  }));
  writeFileSync(cwd + "/docker", '#!/bin/sh\necho "$@" >> commands\n', {
    mode: 0o755,
  });
  writeFileSync(
    cwd + "/aws",
    `#!/bin/sh
[ -z "$GEMINI_API_KEY" ] || exit 10
case "$*" in *test-private-key*) exit 11 ;; esac
case "$2" in
put-secret-value)
  [ "$4" = '${outputs.ManagedSecretArn}' ] || exit 12
  path=$(printf '%s' "$6" | cut -c 8-)
  [ "$(cat "$path")" = test-private-key ] || exit 13
  printf '%s' "$path" > key-path
  ;;
get-caller-identity) echo 123456789012 ;;
describe-secret|deploy|get-login-password) echo ok ;;
describe-stacks) echo '${JSON.stringify(data)}' ;;
register-task-definition) printf '%s' "$4" > task.json; echo worker:42 ;;
*) exit 1 ;;
esac`,
    { mode: 0o755 },
  );
  execFileSync(process.execPath, [resolve("scripts/deploy.mjs")], { cwd, env });
  const task = JSON.parse(readFileSync(cwd + "/task.json", "utf8"));
  const worker = task.containerDefinitions[0];
  assert.equal(worker.secrets[0].valueFrom, env.GEMINI_SECRET_ARN);
  assert.equal(task.taskRoleArn, "task");
  assert.equal(task.executionRoleArn, "execution");
  assert.ok(
    readFileSync(cwd + "/commands", "utf8").includes("push " + worker.image),
  );
  const preview = execFileSync(
    process.execPath,
    [
      "--env-file=.env.aws",
      resolve("scripts/analyze.mjs"),
      "https://youtu.be/abcdefghijk",
      "--home-color",
      "White",
      "--away-color",
      "Blue",
      "--start-from",
      "05:30",
      "--duration",
      "600",
      "--dry-run",
    ],
    { cwd, env, encoding: "utf8" },
  );
  const request = JSON.parse(preview.slice(preview.indexOf("{")));
  assert.equal(request.definition, "worker:42");
  assert.equal(request.network.assignPublicIp, "ENABLED");
  assert.deepEqual(request.network.subnets, ["subnet-1"]);
  assert.match(preview, /START_FROM_SECONDS"[^}]*"330"/);
  assert.ok(!preview.includes(env.GEMINI_SECRET_ARN));
  const direct = { ...env, GEMINI_API_KEY: "test-private-key" };
  const deploy = () =>
    execFileSync(process.execPath, [resolve("scripts/deploy.mjs")], {
      cwd,
      env: direct,
      encoding: "utf8",
      stdio: "pipe",
    });
  assert.throws(deploy, /Set exactly one/);
  delete direct.GEMINI_SECRET_ARN;
  const log = deploy();
  const registered = readFileSync(cwd + "/task.json", "utf8");
  assert.equal(
    JSON.parse(registered).containerDefinitions[0].secrets[0].valueFrom,
    outputs.ManagedSecretArn,
  );
  for (const output of [
    registered,
    log,
    readFileSync(cwd + "/.env.aws", "utf8"),
    readFileSync(cwd + "/commands", "utf8"),
  ]) {
    assert.ok(!output.includes(direct.GEMINI_API_KEY));
  }
  const path = readFileSync(cwd + "/key-path", "utf8");
  assert.throws(() => readFileSync(path), { code: "ENOENT" });
  delete direct.GEMINI_API_KEY;
  assert.throws(deploy, /Set exactly one/);
});
