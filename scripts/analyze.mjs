import { taskLogs } from "./task-logs.mjs";
import { withVisibility } from "./visibility.mjs";
import { videoMetadata } from "./duration.mjs";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { setTimeout as sleep } from "node:timers/promises";

const env = process.env;
function required(key) {
  const value = env[key]?.trim();
  if (!value) throw new Error(`Set ${key} in .env or your shell`);
  return value;
}

function aws(...args) {
  return execFileSync("aws", [...args, "--no-cli-pager"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  });
}

function ecs(action, ...args) {
  return JSON.parse(
    aws(
      "ecs",
      action,
      "--cluster",
      required("ECS_CLUSTER"),
      ...args,
      "--output",
      "json",
    ),
  );
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      "home-color": { type: "string" },
      "away-color": { type: "string" },
      "home-team": { type: "string" },
      "away-team": { type: "string" },
      "start-from": { type: "string", default: "00:00" },
      duration: { type: "string" },
      "job-id": { type: "string" },
      help: { type: "boolean" },
      "dry-run": { type: "boolean" },
    },
  });
  const usage =
    'pnpm analyze "<youtube-url>" [--home-color "White"] [--away-color "Navy"] [--home-team "Lions"] [--away-team "Bears"] [--start-from MM:SS] [--duration SECONDS] [--job-id ID] [--dry-run]';
  if (values.help) return console.log(usage);
  if (positionals.length !== 1) throw new Error(usage);
  const start = values["start-from"];
  if (!/^\d{2,}:[0-5]\d$/.test(start))
    throw new Error("--start-from must be MM:SS, for example 05:30");
  const [minutes, seconds] = start.split(":").map(Number);
  const offset = minutes * 60 + seconds;
  const url = new URL(positionals[0]);
  const id =
    url.hostname === "youtu.be"
      ? url.pathname.slice(1)
      : url.pathname === "/watch"
        ? url.searchParams.get("v")
        : url.pathname.match(/^\/(?:live|shorts|embed)\/([^/]+)/)?.[1];
  if (
    url.protocol !== "https:" ||
    !["youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"].includes(
      url.hostname,
    ) ||
    !/^[\w-]{11}$/.test(id ?? "")
  )
    throw new Error("Expected a public YouTube video URL");
  const youtube = "https://www.youtube.com/watch?v=" + id;
  const job = values["job-id"] ?? randomUUID();
  if (!/^[\w-][\w.-]{0,127}$/.test(job)) throw new Error("Invalid job ID");
  const network = {
    subnets: required("ECS_SUBNETS")
      .split(",")
      .map((s) => s.trim()),
    securityGroups: required("ECS_SECURITY_GROUPS")
      .split(",")
      .map((s) => s.trim()),
    assignPublicIp: env.ECS_ASSIGN_PUBLIC_IP || "DISABLED",
  };
  const params = {
    YOUTUBE_URL: youtube,
    GEMINI_MODEL: env.GEMINI_MODEL?.trim() || "gemini-3.8-flash",
    JOB_ID: job,
    S3_BUCKET: required("S3_BUCKET"),
    HOME_JERSEY_COLOR:
      values["home-color"]?.trim() || required("HOME_JERSEY_COLOR"),
    AWAY_JERSEY_COLOR:
      values["away-color"]?.trim() || required("AWAY_JERSEY_COLOR"),
    HOME_TEAM_NAME: values["home-team"]?.trim() || env.HOME_TEAM_NAME || "Home",
    AWAY_TEAM_NAME: values["away-team"]?.trim() || env.AWAY_TEAM_NAME || "Away",
    VIDEO_DURATION_SECONDS: values.duration ?? env.VIDEO_DURATION_SECONDS,
  };
  let visibility;
  if (!values["dry-run"] || params.VIDEO_DURATION_SECONDS === undefined) {
    console.log("Checking YouTube video...");
    const info = await videoMetadata(id, required("YOUTUBE_API_KEY"));
    visibility = info.visibility;
    const duration = info.duration;
    const total = Number(duration);
    const clock = [
      Math.floor(total / 3600),
      Math.floor(total / 60) % 60,
      total % 60,
    ]
      .map((n) => String(n).padStart(2, "0"))
      .join(":");
    console.log(
      `Video found · Visibility: ${visibility === "public" ? "Public" : "Unlisted"} · Duration:`,
      clock,
    );
    if (Number(params.VIDEO_DURATION_SECONDS) > total)
      throw new Error("Requested duration exceeds the YouTube video length.");
    params.VIDEO_DURATION_SECONDS ??= duration;
  } else {
    console.log("Offline preview. YouTube visibility was not checked.");
  }
  if (!/^[1-9]\d*$/.test(params.VIDEO_DURATION_SECONDS))
    throw new Error("Duration must be positive whole seconds");
  if (
    !Number.isSafeInteger(offset) ||
    offset >= Number(params.VIDEO_DURATION_SECONDS)
  )
    throw new Error("--start-from must be earlier than the end of the video");
  params.START_FROM_SECONDS = String(offset);
  for (const key of [
    "ROSTER_S3_KEY",
    "CHUNK_SECONDS",
    "OVERLAP_SECONDS",
    "VIDEO_FPS",
  ]) {
    if (env[key]) params[key] = env[key];
  }
  const environment = Object.entries(params).map(([name, value]) => ({
    name,
    value,
  }));
  const overrides = { containerOverrides: [{ name: "worker", environment }] };
  const definition = env.ECS_TASK_DEFINITION || "basketball-worker";
  const prefix = `s3://${params.S3_BUCKET}/jobs/${job}/output/`;
  console.log("Job", job, "→", prefix);
  if (values["dry-run"])
    return console.log(
      JSON.stringify(
        {
          cluster: required("ECS_CLUSTER"),
          definition,
          network,
          overrides,
        },
        null,
        2,
      ),
    );
  required("ECS_CLUSTER");
  if (
    visibility === "unlisted" &&
    !(env.YOUTUBE_CLIENT_ID && env.YOUTUBE_CLIENT_SECRET)
  )
    throw new Error(
      "YouTube video is unlisted. Configure owner OAuth and run pnpm youtube:auth. Fargate task was not launched.",
    );
  return withVisibility(
    { id, visibility, job, key: env.YOUTUBE_API_KEY },
    async () => {
      console.log("Analysis starts:", start);
      console.log("Ready to launch Fargate");
      const launch = ecs(
        "run-task",
        "--launch-type",
        "FARGATE",
        "--task-definition",
        definition,
        "--network-configuration",
        JSON.stringify({ awsvpcConfiguration: network }),
        "--overrides",
        JSON.stringify(overrides),
      );
      const arn = launch.tasks?.[0]?.taskArn;
      if (!arn)
        throw new Error(JSON.stringify(launch.failures ?? "Launch failed"));
      console.log("Task", arn);
      let last;
      for (let attempt = 0; ; attempt++) {
        const result = ecs("describe-tasks", "--tasks", arn);
        const task = result.tasks?.[0];
        if (!task && attempt >= 6)
          throw new Error(
            JSON.stringify(result.failures ?? "Task unavailable"),
          );
        if (task && task.lastStatus !== last) {
          last = task.lastStatus;
          console.log(last);
        }
        if (last === "STOPPED") {
          const worker = task.containers?.find((c) => c.name === "worker");
          if (worker?.exitCode !== 0) {
            if (env.ECS_LOG_GROUP) {
              try {
                taskLogs(arn);
              } catch {
                console.error(
                  "Could not read task logs. Check logs:GetLogEvents permission.",
                );
              }
            }
            console.error("Retrieve logs with pnpm task:logs", arn);
            const reason =
              worker?.reason || task.stoppedReason || "Worker failed";
            throw new Error(
              `Worker exit code ${worker?.exitCode ?? "unavailable"} — ${reason}`,
            );
          }
          break;
        }
        await sleep(15000);
      }
      const dir = "results/" + job;
      mkdirSync(dir, { recursive: true });
      for (const file of [
        "events.csv",
        "events.json",
        "player_box_score.csv",
        "team_box_score.csv",
        "summary_report.md",
        "job_manifest.json",
      ]) {
        aws("s3", "cp", prefix + file, dir + "/" + file, "--only-show-errors");
      }
      const manifest = JSON.parse(
        readFileSync(dir + "/job_manifest.json", "utf8"),
      );
      if (manifest.job_id !== job || manifest.status !== "success")
        throw new Error("Unexpected manifest");
      console.log("Results saved to", dir);
    },
  );
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
