import { execFileSync } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";

export function readEvents(task, cursor, tail = false) {
  const group = process.env.ECS_LOG_GROUP;
  if (!group)
    throw new Error("Set ECS_LOG_GROUP or load the deployment's .env.aws");
  const id = task?.split("/").at(-1);
  if (!/^[0-9a-f]{32}$/i.test(id ?? ""))
    throw new Error("Provide an ECS task ARN or task ID");
  const stream = "worker/worker/" + id;
  const region = task.startsWith("arn:") ? task.split(":")[3] : undefined;
  const args = [
    "logs",
    "get-log-events",
    "--log-group-name",
    group,
    "--log-stream-name",
    stream,
    "--limit",
    tail ? "20" : "500",
    tail ? "--no-start-from-head" : "--start-from-head",
    ...(cursor ? ["--next-token", cursor] : []),
    "--no-paginate",
    "--no-cli-pager",
    "--output",
    "json",
    ...(region ? ["--region", region] : []),
  ];
  if (tail) console.error("CloudWatch", group, stream);
  return JSON.parse(
    execFileSync("aws", args, {
      encoding: "utf8",
      stdio: ["ignore", "pipe", tail ? "inherit" : "pipe"],
      timeout: tail ? 30000 : 5000,
    }),
  );
}

export function taskLogs(task) {
  const response = readEvents(task, undefined, true);
  for (const event of response.events) console.error(event.message);
  if (!response.events.length) console.error("No events available yet.");
}

async function follow(task) {
  console.error("Following worker logs. Ctrl+C stops monitoring only.");
  let cursor;
  for (;;) {
    let page;
    try {
      page = readEvents(task, cursor);
    } catch (error) {
      if (!error.stderr) throw error;
      if (!String(error.stderr).includes("ResourceNotFoundException"))
        throw new Error(
          "Cannot read logs. Check AWS credentials, region and logs:GetLogEvents.",
        );
      console.error(
        "Waiting for the task log stream. Check ECS_LOG_GROUP if this persists.",
      );
      await sleep(10000);
      continue;
    }
    for (const event of page.events) {
      console.log(event.message);
      let entry;
      try {
        entry = JSON.parse(event.message);
      } catch {
        continue;
      }
      if (["complete", "failed", "sigterm"].includes(entry?.message)) return;
    }
    cursor = page.nextForwardToken;
    if (page.events.length < 500) await sleep(5000);
  }
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  try {
    const args = process.argv.slice(2);
    if (args.includes("--follow"))
      await follow(args.find((arg) => arg !== "--follow"));
    else taskLogs(args[0]);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
