import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  mkdtempSync,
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
const tag = "worker-" + randomUUID();

function aws(...args) {
  return execFileSync("aws", [...args, "--region", region, "--no-cli-pager"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  }).trim();
}

function docker(...args) {
  execFileSync("docker", args, { stdio: "inherit" });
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

function deploy() {
  if (Boolean(apiKey) === Boolean(secret))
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
  docker(
    "build",
    "--platform",
    "linux/amd64",
    ...(env.PIP_CA_FILE
      ? ["--secret", "id=pip_ca,src=" + env.PIP_CA_FILE]
      : []),
    "-t",
    tag,
    ".",
  );
  docker(
    "run",
    "--rm",
    "--network",
    "none",
    "--platform",
    "linux/amd64",
    "-v",
    process.cwd() + "/tests:/app/tests:ro",
    "--entrypoint",
    "python",
    tag,
    "-m",
    "unittest",
    "discover",
    "-s",
    "tests",
  );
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
  if (apiKey) storeKey(out.ManagedSecretArn);
  const registry = out.ImageRepository.split("/")[0];
  const image = out.ImageRepository + ":" + tag;
  execFileSync(
    "docker",
    ["login", "--username", "AWS", "--password-stdin", registry],
    {
      input: aws("ecr", "get-login-password"),
      stdio: ["pipe", "inherit", "inherit"],
    },
  );
  docker("tag", tag, image);
  docker("push", image);
  const task = JSON.parse(
    readFileSync("deploy/ecs-task-definition.json", "utf8"),
  );
  task.family = stack;
  task.executionRoleArn = out.ExecutionRoleArn;
  task.taskRoleArn = out.TaskRoleArn;
  const worker = task.containerDefinitions[0];
  worker.image = image;
  worker.secrets[0].valueFrom = secret || out.ManagedSecretArn;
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
    ECS_TASK_DEFINITION: arn,
    ECS_SUBNETS: out.SubnetId,
    ECS_SECURITY_GROUPS: out.SecurityGroupId,
    ECS_ASSIGN_PUBLIC_IP: "ENABLED",
    S3_BUCKET: out.Bucket,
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
  deploy();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
