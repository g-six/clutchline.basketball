import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";

export function taskLogs(task) {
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
    "20",
    "--no-start-from-head",
    "--no-paginate",
    "--no-cli-pager",
    "--output",
    "json",
    ...(region ? ["--region", region] : []),
  ];
  console.error("CloudWatch", group, stream);
  const response = JSON.parse(
    execFileSync("aws", args, {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "inherit"],
    }),
  );
  for (const event of response.events) console.error(event.message);
  if (!response.events.length) console.error("No events available yet.");
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  try {
    taskLogs(process.argv[2]);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
