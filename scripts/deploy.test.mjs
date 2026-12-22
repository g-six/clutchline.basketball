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
  for (const path of [
    "src",
    "tests",
    "Dockerfile",
    ".dockerignore",
    "requirements.txt",
  ]) {
    cpSync(path, cwd + "/" + path, { recursive: true });
  }
  writeFileSync(cwd + "/.env", "exclude-me");
  writeFileSync(cwd + "/src/local.env", "exclude-me");
  const env = {
    PATH: cwd + ":" + process.env.PATH,
    AWS_DEFAULT_REGION: "us-east-1",
    GEMINI_SECRET_ARN:
      "arn:aws:secretsmanager:us-east-1:123456789012:secret:test",
  };
  const outputs = {
    ManagedSecretArn: env.GEMINI_SECRET_ARN + "-managed",
    BuildProject: "project",
    GpuDefinition: "gpu:1",
    GpuQueueArn: "queue",
    ClusterName: "cluster",
    SubnetId: "subnet-1",
    SecurityGroupId: "sg-1",
    Bucket: "results",
    SiteBucketName: "stats",
    SiteURL: "https://example.org",
    LogGroup: "logs",
    ExecutionRoleArn: "execution",
    TaskRoleArn: "task",
    ImageRepository: "example.test/repo",
  };
  const data = Object.entries(outputs).map(([OutputKey, OutputValue]) => ({
    OutputKey,
    OutputValue,
  }));
  writeFileSync(cwd + "/docker", "#!/bin/sh\nexit 99\n", {
    mode: 0o755,
  });
  writeFileSync(
    cwd + "/aws",
    `#!/bin/sh
[ -z "$GEMINI_API_KEY" ] || exit 10
case "$*" in *test-private-key*) exit 11 ;; esac
echo "$@" >> commands
case "$2" in
cp) tar -tzf "$3" > archive; echo "$4" > location ;;
start-build)
  [ "$4" = project ] || exit 14
  echo "$6" > override
  echo project:build ;;
batch-get-builds)
  [ "$4" = project:build ] || exit 15
  if [ -f fail ]; then
    echo '{"buildStatus":"FAILED","logs":{"deepLink":"log-url"}}'
  else
    echo '{"buildStatus":"SUCCEEDED","currentPhase":"COMPLETED"}'
  fi ;;

put-secret-value)
  [ "$4" = '${outputs.ManagedSecretArn}' ] || exit 12
  path=$(printf '%s' "$6" | cut -c 8-)
  [ "$(cat "$path")" = test-private-key ] || exit 13
  printf '%s' "$path" > key-path
  ;;
describe-instance-type-offerings)
  if [ -f unavailable ]; then echo '[]'
  elif [ -f alternatives ]; then
    echo '[["g6.xlarge","us-east-1c"],["g5.xlarge","us-east-1b"],["g5.xlarge","us-east-1c"],["g6.xlarge","us-east-1b"],["g6.xlarge","us-east-1d"]]'
  else echo '[["g6.xlarge","us-east-1c"]]'
  fi ;;
get-caller-identity) echo 123456789012 ;;
describe-secret|deploy) echo ok ;;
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
  const tag = worker.image.split(":")[1];
  assert.match(worker.image, /^example[.]test[/]repo:worker-/);
  assert.equal(
    readFileSync(cwd + "/override", "utf8").trim(),
    "name=IMAGE_TAG,value=" + tag + ",type=PLAINTEXT",
  );
  assert.equal(
    readFileSync(cwd + "/location", "utf8").trim(),
    "s3://results/builds/" + tag + ".tar.gz",
  );
  const archive = readFileSync(cwd + "/archive", "utf8")
    .trim()
    .split("\n");
  for (const f of [
    "Dockerfile",
    ".dockerignore",
    "requirements.txt",
    "src/main.py",
    "tests/test_worker.py",
    "deploy/build.sh",
  ])
    assert.ok(archive.includes(f));
  assert.ok(
    !archive.some((f) => f.includes(".env") || f.includes("__pycache__")),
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
  writeFileSync(cwd + "/fail", "");
  writeFileSync(cwd + "/commands", "");
  assert.throws(deploy, /CodeBuild FAILED: log-url/);
  assert.doesNotMatch(
    readFileSync(cwd + "/commands", "utf8"),
    /register-task-definition|put-secret-value/,
  );
  delete direct.GEMINI_API_KEY;
  assert.throws(deploy, /Set exactly one/);
  rmSync(cwd + "/fail");
  direct.ENABLE_QWEN_SPOT = "true";
  writeFileSync(cwd + "/commands", "");
  writeFileSync(cwd + "/unavailable", "");
  assert.throws(deploy, /No matching Qwen GPU/);
  assert.doesNotMatch(readFileSync(cwd + "/commands", "utf8"), /cloudformation deploy/);
  rmSync(cwd + "/unavailable");
  deploy();
  const gpu = JSON.parse(readFileSync(cwd + "/task.json", "utf8")).containerDefinitions[0];
  assert.deepEqual(gpu.secrets, []);
  assert.ok(gpu.environment.some(e => e.name === "GPU_DEFINITION" && e.value === "gpu:1"));
  assert.match(readFileSync(cwd + "/commands", "utf8"), /GpuTag=worker-.*GpuType=g6\.xlarge GpuCapacity=SPOT GpuZone=us-east-1c/);
  assert.match(readFileSync(cwd + "/archive", "utf8"), /deploy\/Gpu.Dockerfile/);
  writeFileSync(cwd + "/commands", "");
  writeFileSync(cwd + "/alternatives", "");
  deploy();
  const diversified = readFileSync(cwd + "/commands", "utf8");
  assert.match(diversified, /GpuType=g5\.xlarge,g6\.xlarge GpuCapacity=SPOT/);
  assert.match(diversified, /GpuZone=us-east-1b GpuCidr=10\.72\.17\.0\/24/);
  assert.match(diversified, /GpuZoneSecondary=us-east-1c GpuCidrSecondary=10\.72\.50\.0\/24/);
  assert.match(diversified, /GpuZoneTertiary= --/);
  direct.GPU_INSTANCE_TYPE = "g6.xlarge";
  writeFileSync(cwd + "/commands", "");
  deploy();
  assert.match(
    readFileSync(cwd + "/commands", "utf8"),
    /GpuZoneTertiary=us-east-1d GpuCidrTertiary=10\.72\.83\.0\/24/,
  );
  direct.GPU_ON_DEMAND = "true";
  direct.GPU_ZONE = "us-east-1d";
  writeFileSync(cwd + "/commands", "");
  deploy();
  assert.match(
    readFileSync(cwd + "/commands", "utf8"),
    /GpuType=g6\.xlarge GpuCapacity=EC2 GpuZone=us-east-1d .*GpuZoneSecondary= GpuZoneTertiary=/,
  );
});

test("Oregon GPU selection excludes Local Zones and unsupported devices", async () => {
  const { offerings } = await import("./gpu-regions.mjs");
  const choices = offerings("us-west-2", () => JSON.stringify([
    ["g6.xlarge", "us-west-2b"],
    ["g4dn.xlarge", "us-west-2a"],
    ["g5.xlarge", "us-west-2-lax-1a"],
    ["g5.xlarge", "us-west-2c"],
  ]));
  assert.deepEqual(choices, [
    { type: "g5.xlarge", zone: "us-west-2c" },
    { type: "g6.xlarge", zone: "us-west-2b" },
  ]);
});
