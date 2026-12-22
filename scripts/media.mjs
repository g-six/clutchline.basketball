import { execFileSync } from "node:child_process";
import { statSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";
import { ownerClient } from "./youtube-auth.mjs";

export function mediaInput(values, env, params) {
  const file = values["video-file"];
  const url = values["video-url"] ?? (file ? undefined : env.VIDEO_SOURCE_URL);
  if ((url !== undefined) === (file !== undefined))
    throw new Error("Provide one MP4 source.");
  if (url !== undefined) {
    let parsed;
    try {
      parsed = new URL(url);
    } catch {
      throw new Error("Invalid MP4 link");
    }
    if (
      parsed.protocol !== "https:" ||
      parsed.username ||
      parsed.password ||
      parsed.port ||
      parsed.hash
    )
      throw new Error("Use a direct HTTPS MP4 URL on port 443.");
  }
  const limit = Number(env.MAX_VIDEO_SIZE_GB || 40);
  if (!Number.isInteger(limit) || limit < 1 || limit > 40)
    throw new Error("MAX_VIDEO_SIZE_GB must be 1–40");
  if (file !== undefined) {
    const stat = statSync(file);
    if (!stat.isFile() || !stat.size || stat.size > limit * 1024 ** 3)
      throw new Error("Invalid MP4 file or file exceeds configured limit");
  }
  const privacy =
    values["youtube-privacy"] ?? env.YOUTUBE_DEFAULT_PRIVACY ?? "unlisted";
  if (!["unlisted", "private", "public"].includes(privacy))
    throw new Error("Choose unlisted, private or public");
  const title =
    values["youtube-title"] ??
    params.HOME_TEAM_NAME + " vs " + params.AWAY_TEAM_NAME;
  if (!title.trim() || title.length > 100 || /[<>]/.test(title))
    throw new Error("Invalid YouTube title");
  const setting = (env.YOUTUBE_AUTO_UPLOAD ?? "true").trim().toLowerCase();
  if (!["true", "false"].includes(setting))
    throw new Error("YOUTUBE_AUTO_UPLOAD must be true or false");
  const upload = setting === "true" && values["youtube-replay"] === undefined;
  if (!upload && (values["youtube-privacy"] || values["youtube-title"]))
    throw new Error("YouTube upload is disabled");
  const calibration = values["court-calibration"]
    ? JSON.parse(readFileSync(values["court-calibration"], "utf8"))
    : undefined;
  return {
    id: randomUUID(),
    file,
    url,
    privacy,
    title,
    limit,
    upload,
    calibration,
  };
}

export async function stageMedia(media, bucket, job, work) {
  const root = "s3://" + bucket + "/ingest/" + media.id + "/";
  const { file, id, ...descriptor } = media;
  const put = (name, input) =>
    execFileSync(
      "aws",
      [
        "s3",
        "cp",
        input ? "-" : resolve(file),
        root + name,
        "--sse",
        "AES256",
        "--only-show-errors",
      ],
      { input, stdio: ["pipe", "inherit", "inherit"] },
    );
  let launched = false;
  try {
    if (media.upload) ownerClient();
    if (file) put("source.mp4");
    if (media.upload) {
      try {
        descriptor.token = (await ownerClient().getAccessToken()).token;
        if (!descriptor.token) throw new Error();
      } catch {
        throw new Error(
          "Run pnpm youtube:auth with the upload scope before uploading MP4s.",
        );
      }
    }
    put("request.json", JSON.stringify({ ...descriptor, job }));
    console.log(
      "MP4 analysis · YouTube upload:",
      media.upload ? media.privacy : "disabled",
    );
    return await work(() => {
      launched = true;
    });
  } finally {
    // Once accepted, the task owns input cleanup even if the launcher disconnects.
    if (!launched) {
      for (const name of file
        ? ["request.json", "source.mp4"]
        : ["request.json"]) {
        try {
          execFileSync("aws", ["s3", "rm", root + name, "--only-show-errors"]);
        } catch {
          console.error("Temporary input cleanup pending for", root + name);
        }
      }
    }
  }
}
