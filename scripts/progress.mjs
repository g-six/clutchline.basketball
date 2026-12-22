import { readEvents } from "./task-logs.mjs";

function clock(seconds) {
  return [Math.floor(seconds / 60), seconds % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}
const mib = (bytes) => (bytes / 1048576).toFixed(1) + " MiB";
const stages = new Map(
  Object.entries({
    preparing_mp4: "Preparing MP4",
    mp4_ready: "MP4 ready",
    youtube_upload: "Uploading original to YouTube",
    encoding_clip: "Encoding clip with FFmpeg",
    gemini_processing: "Waiting for Gemini to process the clip",
    gemini_analysis: "Waiting for Gemini analysis",
    jersey_sampling: "Sampling jersey colors",
    jersey_color_fallback: "Using fallback jersey colors",
    publishing_site: "Publishing game pages",
    saving_outputs: "Saving results to S3",
    sigterm: "Worker received a stop request",
    budget_stop:
      "Job budget reached or token usage unavailable. Review billing before resuming.",
    interrupted: "Worker interrupted",
    failed: "Worker reported an error",
  }),
);

export function describeProgress(e) {
  switch (e?.message) {
    case "gpu_staging":
      return `Preparing Qwen frames ${e.index}/${e.total}`;
    case "gpu_status":
      return `GPU Spot ${e.status} · ${e.completed}/${e.total} windows · Batch ${e.batch_id}`;
    case "download":
      return (
        "Downloading MP4 · " +
        mib(e.received) +
        (e.total
          ? " / " +
            mib(e.total) +
            " (" +
            Math.floor((100 * e.received) / e.total) +
            "%)"
          : "")
      );
    case "probing_mp4":
      return "Checking MP4 with FFprobe · " + mib(e.size);
    case "checking_mp4":
      return "Verifying MP4 · duration " + clock(e.duration);
    case "analysis_plan":
      return (
        "Analyzing " +
        clock(e.start) +
        "–" +
        clock(e.end) +
        " · " +
        e.total +
        " chunks"
      );
    case "chunk_start":
      return (
        "Chunk " +
        (e.index + 1) +
        "/" +
        e.total +
        " · " +
        clock(e.start) +
        "–" +
        clock(e.end)
      );
    case "gemini_upload":
      return "Uploading clip to Gemini · " + mib(e.size);
    case "chunk_complete": {
      const n = e.index + 1;
      const total = e.total
        ? "/" +
          e.total +
          " · " +
          Math.floor((100 * n) / e.total) +
          "% of chunks · through " +
          clock(e.end)
        : "";
      return (
        "Chunk " +
        n +
        total +
        " · " +
        (e.resumed ? "reused checkpoint" : "saved") +
        " · " +
        e.event_count +
        " events in clip" +
        (e.tokens != null
          ? " · " + e.tokens.toLocaleString("en-US") + " tokens"
          : "") +
        (e.estimated_job_usd != null
          ? " · estimate $" +
            e.estimated_attempt_usd.toFixed(3) +
            " this attempt · $" +
            e.estimated_job_usd.toFixed(3) +
            " cumulative · $" +
            e.projected_job_usd.toFixed(3) +
            " projected"
          : "")
      );
    }
    case "export":
      return "Generating reports · " + e.event_count + " merged events";
    case "complete":
      return (
        "Worker finished · " +
        e.event_count +
        " events · " +
        e.chunks_resumed +
        " chunks reused"
      );
    default:
      return stages.get(e?.message);
  }
}

// The ECS task remains authoritative even if CloudWatch is delayed or unavailable.
export function progressMonitor(
  task,
  {
    enabled = Boolean(process.env.ECS_LOG_GROUP),
    read = readEvents,
    print = console.log,
    now = Date.now,
  } = {},
) {
  const started = now();
  let lastUpdate = started;
  let cursor;
  let stage;
  let warned = false;
  let lastStatus;
  return (status) => {
    const elapsed = () => clock(Math.floor((now() - started) / 1000));
    if (lastStatus !== status) {
      lastStatus = status;
      print("[" + elapsed() + "] " + status);
      lastUpdate = now();
    }
    if (enabled && ["RUNNING", "DEPROVISIONING", "STOPPED"].includes(status)) {
      try {
        const page = read(task, cursor);
        if (page.nextForwardToken && page.nextForwardToken !== cursor) {
          cursor = page.nextForwardToken;
          for (const event of page.events) {
            let entry;
            try {
              entry = JSON.parse(event.message);
            } catch {
              continue;
            }
            const text = describeProgress(entry);
            if (!text) continue;
            stage = text;
            print("[" + elapsed() + "] " + text);
            lastUpdate = now();
          }
        }
      } catch {
        if (!warned && now() - started >= 60000) {
          warned = true;
          print(
            "Worker logs unavailable. Check ECS_LOG_GROUP and logs:GetLogEvents. Continuing ECS polling.",
          );
        }
      }
    }
    if (status !== "STOPPED" && now() - lastUpdate >= 60000) {
      print(
        "[" +
          elapsed() +
          "] " +
          status +
          " · " +
          (stage ? "Last update: " + stage : "Waiting for worker logs"),
      );
      lastUpdate = now();
    }
  };
}
