import { youtube } from "@googleapis/youtube";
import { existsSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { ownerApi } from "./youtube-auth.mjs";

function marker(id) {
  if (!/^[\w-]{11}$/.test(id ?? ""))
    throw new Error("Provide the 11-character YouTube video ID.");
  return ".youtube-restore-" + id + ".json";
}

async function request(call) {
  try {
    return (await call()).data;
  } catch (error) {
    const code = error.response?.status;
    throw new Error(
      `YouTube visibility request failed${code ? " (HTTP " + code + ")" : ""}. Check channel authorization and API quota.`,
    );
  }
}

async function status(api, id, key) {
  const data = await request(() =>
    api.videos.list(
      { id: [id], part: ["status"], ...(key ? { key } : {}) },
      { timeout: 15000 },
    ),
  );
  const value = data.items?.[0]?.status;
  if (!value?.privacyStatus)
    throw new Error("Cannot verify YouTube visibility.");
  return value;
}

async function change(api, id, current, privacyStatus) {
  // videos.update replaces the selected part. Retain mutable status fields.
  const next = { privacyStatus };
  for (const key of [
    "license",
    "embeddable",
    "publicStatsViewable",
    "selfDeclaredMadeForKids",
    "containsSyntheticMedia",
  ]) {
    if (current[key] != null) next[key] = current[key];
  }
  await request(() =>
    api.videos.update(
      { part: ["status"], requestBody: { id, status: next } },
      { timeout: 20000, retry: false },
    ),
  );
}

async function restore(api, id, wait) {
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      const current = await status(api, id);
      if (current.privacyStatus === "public") {
        await change(api, id, current, "unlisted");
        if ((await status(api, id)).privacyStatus !== "unlisted")
          throw new Error("Restoration unconfirmed");
      } else if (!["private", "unlisted"].includes(current.privacyStatus)) {
        throw new Error("Unknown visibility");
      }
      unlinkSync(marker(id));
      console.log("YouTube video is no longer public.");
      return;
    } catch (error) {
      if (attempt === 3)
        throw new Error(
          `URGENT: Video ${id} may still be public. Set it to Unlisted in YouTube Studio or retry pnpm youtube:restore ${id}. ${error.message}`,
        );
      await wait(1000 * 2 ** attempt);
    }
  }
}

export async function withVisibility(
  { id, visibility, job, key },
  work,
  options = {},
) {
  const path = marker(id);
  if (existsSync(path))
    throw new Error(
      `Video ${id} already has a pending job. Check ${path} before launching another task.`,
    );
  if (visibility === "public") return work();
  if (visibility !== "unlisted")
    throw new Error("Only unlisted videos may be published.");
  const api = options.api ?? ownerApi();
  const reader = options.reader ?? youtube("v3");
  const wait = options.wait ?? sleep;
  const current = await status(api, id);
  if (current.privacyStatus !== "unlisted")
    throw new Error("Visibility changed during preflight. Retry.");
  writeFileSync(path, JSON.stringify({ id, job }), { flag: "wx", mode: 0o600 });
  let interrupted = false;
  const onSignal = () => {
    interrupted = true;
    console.error(
      "Waiting for task completion and YouTube cleanup. Keep this terminal open.",
    );
  };
  const signals = ["SIGINT", "SIGTERM", "SIGHUP"];
  for (const signal of signals) process.on(signal, onSignal);
  try {
    console.log("Temporarily publishing YouTube video", id);
    await change(api, id, current, "public");
    for (let attempt = 0; ; attempt++) {
      if (interrupted) throw new Error("Interrupted before launch.");
      if ((await status(reader, id, key)).privacyStatus === "public") break;
      if (attempt === 9)
        throw new Error(
          "YouTube did not confirm public visibility. No task launched.",
        );
      await wait(3000);
    }
    if (interrupted) throw new Error("Interrupted before launch.");
    console.log("Public visibility confirmed.");
    return await work();
  } finally {
    try {
      await restore(api, id, wait);
    } finally {
      for (const signal of signals) process.off(signal, onSignal);
    }
  }
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  try {
    const id = process.argv[2];
    if (
      !existsSync(marker(id)) ||
      JSON.parse(readFileSync(marker(id), "utf8")).id !== id
    )
      throw new Error("No pending local restoration for this video.");
    await restore(ownerApi(), id, sleep);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
