import { offerings } from "./gpu-regions.mjs";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  mkdtempSync,
  readdirSync,
  rmSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from "node:fs";

const env = process.env;
const region = env.AWS_REGION || env.AWS_DEFAULT_REGION;
const stack = env.STACK_NAME || "clutchline-basketball";
const secret = env.GEMINI_SECRET_ARN?.trim() || "";
const apiKey = env.GEMINI_API_KEY?.trim();
delete env.GEMINI_API_KEY;
delete env.YOUTUBE_API_KEY;
const gpu = env.ENABLE_QWEN_SPOT === "true";
const tag = "worker-" + randomUUID();

function aws(...args) {
  return execFileSync("aws", [...args, "--region", region, "--no-cli-pager"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  }).trim();
}

async function buildImage(out) {
  const files = [
    "Dockerfile",
    ".dockerignore",
    "requirements.txt",
    "deploy/build.sh",
    "deploy/Gpu.Dockerfile",
  ];
  for (const dir of ["src", "tests"]) {
    for (const file of readdirSync(dir, { withFileTypes: true })) {
      if (file.isFile() && file.name.endsWith(".py"))
        files.push(dir + "/" + file.name);
    }
  }
  const dir = mkdtempSync(join(tmpdir(), "worker-build-"));
  const source = join(dir, "source.tar.gz");
  try {
    execFileSync("tar", ["-czf", source, ...files], {
      env: { ...env, COPYFILE_DISABLE: "1" },
    });
    aws(
      "s3",
      "cp",
      source,
      `s3://${out.Bucket}/builds/${tag}.tar.gz`,
      "--only-show-errors",
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
  const id = aws(
    "codebuild",
    "start-build",
    "--project-name",
    out.BuildProject,
    "--environment-variables-override",
    `name=IMAGE_TAG,value=${tag},type=PLAINTEXT`,
    "--query",
    "build.id",
    "--output",
    "text",
  );
  console.log("CodeBuild", id);
  let phase;
  for (;;) {
    const build = JSON.parse(
      aws(
        "codebuild",
        "batch-get-builds",
        "--ids",
        id,
        "--query",
        "builds[0]",
        "--output",
        "json",
      ),
    );
    if (!build) throw new Error("CodeBuild did not return build " + id);
    if (build.currentPhase !== phase) {
      phase = build.currentPhase;
      console.log("Build phase", phase);
    }
    if (build.buildStatus === "SUCCEEDED")
      return out.ImageRepository + ":" + tag;
    if (build.buildStatus !== "IN_PROGRESS")
      throw new Error(
        `CodeBuild ${build.buildStatus}: ${build.logs?.deepLink || id}`,
      );
    await sleep(10000);
  }
}

function storeKey(arn) {
  if (!arn) throw new Error("Missing stack-managed secret ARN");
  // AWS CLI file input keeps the key out of command arguments and stack parameters.
  const dir = mkdtempSync(join(tmpdir(), "clutchline-"));
  const path = join(dir, "key");
  try {
    writeFileSync(path, apiKey, { mode: 0o600, flag: "wx" });
    aws(
      "secretsmanager",
      "put-secret-value",
      "--secret-id",
      arn,
      "--secret-string",
      "file://" + path,
      "--query",
      "ARN",
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

async function deploy() {
  if ((apiKey && secret) || (!gpu && !apiKey && !secret))
    throw new Error(
      "Set exactly one of GEMINI_API_KEY or GEMINI_SECRET_ARN in .env or your shell.",
    );
  if (!region || !/^[a-zA-Z][a-zA-Z0-9-]{0,127}$/.test(stack))
    throw new Error("Check AWS_DEFAULT_REGION and STACK_NAME.");
  const account = aws(
    "sts",
    "get-caller-identity",
    "--query",
    "Account",
    "--output",
    "text",
  );
  if (secret) {
    if (
      !secret.startsWith(`arn:aws:secretsmanager:${region}:${account}:secret:`)
    )
      throw new Error(
        "The secret ARN must match the active AWS account and region.",
      );
    aws(
      "secretsmanager",
      "describe-secret",
      "--secret-id",
      secret,
      "--query",
      "ARN",
    );
  }
  console.log("Deploying", stack, "in", account, region);
  const parameters = [];
  if (gpu) {
    const choices = offerings(region, aws).filter(
      ({ type, zone }) =>
        (!env.GPU_INSTANCE_TYPE || env.GPU_INSTANCE_TYPE === type) &&
        (!env.GPU_ZONE || env.GPU_ZONE === zone),
    );
    if (!choices.length) throw new Error(
      `No matching Qwen GPU in ${region}. Check GPU_INSTANCE_TYPE and GPU_ZONE with pnpm gpu:regions ${region}.`,
    );
    const zones = [...new Set(choices.map(({ zone }) => zone))].slice(0, 3);
    const types = [...new Set(choices
      .filter(({ zone }) => zones.includes(zone))
      .map(({ type }) => type))];
    const onDemand = env.GPU_ON_DEMAND === "true";
    console.log(onDemand ? "GPU On-Demand" : "GPU Spot", types.join(", "), zones.join(", "));
    parameters.push(
      "GpuType=" + types.join(","),
      "GpuCapacity=" + (onDemand ? "EC2" : "SPOT"),
    );
    for (const [index, suffix] of ["", "Secondary", "Tertiary"].entries()) {
      const zone = zones[index];
      parameters.push("GpuZone" + suffix + "=" + (zone ?? ""));
      if (zone) {
        // A different CIDR lets CloudFormation replace a subnet before deleting it.
        const zoneIndex = zone.charCodeAt(zone.length - 1) - "a".charCodeAt(0);
        const subnet = 16 + index * 32 + zoneIndex;
        parameters.push(`GpuCidr${suffix}=10.72.${subnet}.0/24`);
      }
    }
  }
  console.log("Applying CloudFormation stack...");
  console.log(
    aws(
      "cloudformation",
      "deploy",
      "--stack-name",
      stack,
      "--template-file",
      "deploy/stack.yaml",
      "--capabilities",
      "CAPABILITY_IAM",
      "--parameter-overrides",
      "GeminiSecretArn=" + secret,
      "GpuTag=" + (gpu ? tag : ""),
      ...parameters,
      "--no-fail-on-empty-changeset",
    ),
  );
  const outputs = JSON.parse(
    aws(
      "cloudformation",
      "describe-stacks",
      "--stack-name",
      stack,
      "--query",
      "Stacks[0].Outputs",
      "--output",
      "json",
    ),
  );
  const out = Object.fromEntries(
    outputs.map((o) => [o.OutputKey, o.OutputValue]),
  );
  const image = await buildImage(out);
  if (apiKey) storeKey(out.ManagedSecretArn);
  const task = JSON.parse(
    readFileSync("deploy/ecs-task-definition.json", "utf8"),
  );
  task.family = stack;
  task.executionRoleArn = out.ExecutionRoleArn;
  task.taskRoleArn = out.TaskRoleArn;
  const worker = task.containerDefinitions[0];
  worker.image = image;
  worker.environment = [
    { name: "SITE_BUCKET", value: out.SiteBucketName },
    { name: "SITE_URL", value: out.SiteURL },
  ];
  if (gpu) {
    if (!out.GpuQueueArn || !out.GpuDefinition) throw new Error("Missing Batch outputs");
    worker.environment.push(
      { name: "GPU_QUEUE", value: out.GpuQueueArn },
      { name: "GPU_DEFINITION", value: out.GpuDefinition },
      { name: "GPU_STACK", value: stack },
    );
  }
  if (secret || apiKey) worker.secrets[0].valueFrom = secret || out.ManagedSecretArn;
  else worker.secrets = [];
  worker.logConfiguration.options["awslogs-region"] = region;
  worker.logConfiguration.options["awslogs-group"] = out.LogGroup;
  const arn = aws(
    "ecs",
    "register-task-definition",
    "--cli-input-json",
    JSON.stringify(task),
    "--query",
    "taskDefinition.taskDefinitionArn",
    "--output",
    "text",
  );
  const settings = {
    AWS_DEFAULT_REGION: region,
    ECS_CLUSTER: out.ClusterName,
    GPU_DEPLOYED: String(gpu),
    GEMINI_DEPLOYED: String(!!(apiKey || secret)),
    ECS_TASK_DEFINITION: arn,
    ECS_SUBNETS: out.SubnetId,
    ECS_SECURITY_GROUPS: out.SecurityGroupId,
    ECS_ASSIGN_PUBLIC_IP: "ENABLED",
    S3_BUCKET: out.Bucket,
    SITE_BUCKET: out.SiteBucketName,
    SITE_URL: out.SiteURL,
    ECS_LOG_GROUP: out.LogGroup,
  };
  const temporary = ".env.aws." + tag;
  writeFileSync(
    temporary,
    Object.entries(settings)
      .map(([k, v]) => k + "=" + v + "\n")
      .join(""),
    { mode: 0o600 },
  );
  renameSync(temporary, ".env.aws");
  console.log("Ready", arn, "\nLauncher settings saved in .env.aws");
}

try {
  await deploy();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
