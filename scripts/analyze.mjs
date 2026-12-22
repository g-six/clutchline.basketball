import { progressMonitor } from "./progress.mjs";
import { mediaInput, stageMedia } from "./media.mjs";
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
      "home-hex": { type: "string" },
      "away-hex": { type: "string" },
      "away-color": { type: "string" },
      "home-team": { type: "string" },
      "away-team": { type: "string" },
      "start-from": { type: "string", default: "00:00" },
      "video-url": { type: "string" },
      "video-file": { type: "string" },
      "youtube-replay": { type: "string" },
      "youtube-title": { type: "string" },
      "youtube-privacy": { type: "string" },
      "court-calibration": { type: "string" },
      duration: { type: "string" },
      "job-id": { type: "string" },
      help: { type: "boolean" },
      "dry-run": { type: "boolean" },
      qwen: { type: "boolean" },
      "gemini-fallback": { type: "boolean" },
      economy: { type: "boolean" },
    },
  });
  const usage =
    'pnpm analyze (<youtube-url> | --video-url HTTPS_URL | --video-file FILE) [--youtube-replay URL] [--youtube-title TITLE] [--youtube-privacy unlisted|private|public] [--court-calibration FILE] [--home-color "White"] [--away-color "Navy"] [--home-hex "#FFFFFF"] [--away-hex "#007850"] [--home-team "Lions"] [--away-team "Bears"] [--start-from MM:SS] [--duration SECONDS] [--job-id ID] [--economy | --qwen [--gemini-fallback]] [--dry-run]';
  if (values.help) return console.log(usage);
  const mp4 = positionals.length === 0;
  if (
    positionals.length > 1 ||
    (!mp4 &&
      [
        "video-url",
        "video-file",
        "youtube-replay",
        "youtube-title",
        "youtube-privacy",
        "court-calibration",
      ].some((k) => values[k] !== undefined))
  )
    throw new Error(usage);
  if (
    mp4 &&
    !values["video-url"] &&
    !values["video-file"] &&
    !env.VIDEO_SOURCE_URL
  )
    throw new Error(usage);
  const fallback = !!values["gemini-fallback"];
  if (values.qwen && (!mp4 || values.economy))
    throw new Error("--qwen requires MP4 input and cannot use --economy");
  if (fallback && !values.qwen) throw new Error("--gemini-fallback requires --qwen");
  if (!values["dry-run"]) {
    if (values.qwen && env.GPU_DEPLOYED !== "true")
      throw new Error("Set ENABLE_QWEN_SPOT=true and run pnpm run deploy:aws first.");
    if ((!values.qwen || fallback) && env.GEMINI_DEPLOYED === "false")
      throw new Error("This deployment requires --qwen without Gemini fallback.");
  }
  const start = values["start-from"];
  if (!/^\d{2,}:[0-5]\d$/.test(start))
    throw new Error("--start-from must be MM:SS, for example 05:30");
  const [minutes, seconds] = start.split(":").map(Number);
  const offset = minutes * 60 + seconds;
  let id;
  const replay = values["youtube-replay"];
  if (!mp4 || replay !== undefined) {
    const url = new URL(replay ?? positionals[0]);
    id =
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
  }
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
    ...(!mp4 && { YOUTUBE_URL: "https://www.youtube.com/watch?v=" + id }),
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
  for (const side of ["HOME", "AWAY"]) {
    const key = side + "_HEX";
    const hex = values[side.toLowerCase() + "-hex"] ?? env[key];
    if (!hex) continue;
    if (!/^#[a-fA-F0-9]{6}$/.test(hex)) throw new Error("Invalid " + key);
    params[key] = hex;
  }
  const media = mp4 ? mediaInput(values, env, params) : null;
  if (media) params.MEDIA_REQUEST_ID = media.id;
  let visibility;
  if (media) {
    if (replay !== undefined) {
      console.log(
        "Using existing YouTube replay. No upload or visibility changes.",
      );
      if (!values["dry-run"]) {
        const info = await videoMetadata(id, required("YOUTUBE_API_KEY"));
        media.replay = {
          id,
          duration: Number(info.duration),
          privacy: info.visibility,
        };
      }
    }
    console.log("FFprobe will check video length in Fargate.");
  } else if (
    !values["dry-run"] ||
    params.VIDEO_DURATION_SECONDS === undefined
  ) {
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
  if (
    params.VIDEO_DURATION_SECONDS !== undefined &&
    !/^[1-9]\d*$/.test(params.VIDEO_DURATION_SECONDS)
  )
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
    "PUBLISH_SITE",
    "GEMINI_MEDIA_RESOLUTION",
    "GEMINI_THINKING_LEVEL",
    "INPUT_USD_PER_MILLION",
    "OUTPUT_USD_PER_MILLION",
    "JOB_BUDGET_USD",
  ]) {
    if (env[key]) params[key] = env[key];
  }
  if (values.qwen) {
    Object.assign(params, {
      ANALYSIS_ENGINE: "qwen",
      GEMINI_FALLBACK: String(fallback),
      VIDEO_FPS: "2",
      CHUNK_SECONDS: "20",
      OVERLAP_SECONDS: "2",
    });
    console.log("Qwen GPU Spot · Gemini fallback", fallback ? "enabled" : "disabled");
  }
  if (values.economy) {
    Object.assign(params, {
      VIDEO_FPS: "2",
      CHUNK_SECONDS: "300",
      OVERLAP_SECONDS: "10",
      GEMINI_MEDIA_RESOLUTION: "MEDIUM",
      GEMINI_THINKING_LEVEL: "LOW",
    });
  }
  if (
    params.JOB_BUDGET_USD ||
    params.INPUT_USD_PER_MILLION ||
    params.OUTPUT_USD_PER_MILLION
  ) {
    for (const key of [
      "INPUT_USD_PER_MILLION",
      "OUTPUT_USD_PER_MILLION",
      "JOB_BUDGET_USD",
    ]) {
      if (key === "JOB_BUDGET_USD" && !params[key]) continue;
      if (!Number.isFinite(Number(params[key])) || Number(params[key]) <= 0)
        throw new Error("Set a positive " + key + " for cost reporting.");
    }
  }
  const environment = Object.entries(params)
    .filter(([, value]) => value !== undefined)
    .map(([name, value]) => ({
      name,
      value,
    }));
  const overrides = {
    ...(mp4 && {
      cpu: values.qwen ? "2048" : "8192",
      memory: values.qwen ? "8192" : "32768",
      ephemeralStorage: { sizeInGiB: 50 },
    }),
    containerOverrides: [{ name: "worker", environment }],
  };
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
  const launchJob = async (accepted = () => {}) => {
    console.log("Analysis starts:", start);
    console.log("Ready to launch Fargate");
    const launch = ecs(
      "run-task",
      ...(mp4 ? ["--platform-version", "1.4.0"] : []),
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
    accepted();
    console.log("Task", arn);
    const monitor = progressMonitor(arn);
    if (!env.ECS_LOG_GROUP)
      console.log(
        "Set ECS_LOG_GROUP to see worker progress. Showing ECS status only.",
      );
    for (let attempt = 0; ; attempt++) {
      const result = ecs("describe-tasks", "--tasks", arn);
      const task = result.tasks?.[0];
      if (!task && attempt >= 6)
        throw new Error(JSON.stringify(result.failures ?? "Task unavailable"));
      if (task) monitor(task.lastStatus);
      if (task?.lastStatus === "STOPPED") {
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
    console.log("Downloading results from S3");
    const dir = "results/" + job;
    mkdirSync(dir, { recursive: true });
    for (const file of [
      "events.csv",
      "events.json",
      "player_box_score.csv",
      "unknown_events.csv",
      "game_report.html",
      "team_box_score.csv",
      "summary_report.md",
      ...(mp4 ? ["shot_chart.csv", "unresolved_shot_locations.csv"] : []),
      "job_manifest.json",
    ]) {
      aws("s3", "cp", prefix + file, dir + "/" + file, "--only-show-errors");
    }
    const manifest = JSON.parse(
      readFileSync(dir + "/job_manifest.json", "utf8"),
    );
    if (manifest.job_id !== job || manifest.status !== "success")
      throw new Error("Unexpected manifest");
    if (manifest.attempt_token_usage)
      console.log(
        "Tokens this attempt",
        manifest.attempt_token_usage.total_token_count ?? 0,
        "· Including reused chunks",
        manifest.token_usage.total_token_count ?? 0,
      );
    if (manifest.estimated_job_usd != null)
      console.log(
        "Estimated model cost · this attempt $" +
          manifest.estimated_attempt_usd.toFixed(4) +
          " · whole game $" +
          manifest.estimated_job_usd.toFixed(4),
      );
    if (manifest.site_url) console.log("Game site", manifest.site_url);
    if (manifest.youtube_url)
      console.log("YouTube", manifest.youtube_url, manifest.youtube_privacy);
    console.log("Results saved to", dir);
  };
  if (media) return stageMedia(media, params.S3_BUCKET, job, launchJob);
  return withVisibility(
    { id, visibility, job, key: env.YOUTUBE_API_KEY },
    launchJob,
  );
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
