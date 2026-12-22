import { youtube } from "@googleapis/youtube";

export async function videoMetadata(id, key, api = youtube("v3")) {
  let response;
  try {
    response = await api.videos.list(
      { id: [id], part: ["status", "contentDetails"], key },
      { timeout: 30000 },
    );
  } catch (error) {
    // The SDK error can contain the full request URL and API key.
    const status = error.response?.status;
    throw new Error(
      `YouTube visibility check failed${status ? " (HTTP " + status + ")" : ""}. Check YOUTUBE_API_KEY and API quota. Fargate task was not launched.`,
    );
  }
  const video = response.data.items?.[0];
  if (!video)
    throw new Error(
      "YouTube video not found or inaccessible. Check the URL and make sure it is public. Fargate task was not launched.",
    );
  const visibility = video.status?.privacyStatus;
  if (!["public", "unlisted"].includes(visibility)) {
    const reason = visibility
      ? `YouTube video is ${visibility}.`
      : "Could not verify YouTube video visibility.";
    throw new Error(
      `${reason} Gemini requires a public YouTube video. Fargate task was not launched.`,
    );
  }
  const duration = video.contentDetails?.duration;
  const match =
    /^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$/.exec(
      duration,
    );
  if (match) {
    const [, days = 0, hours = 0, minutes = 0, seconds = 0] = match;
    const total = Math.ceil(
      days * 86400 + hours * 3600 + minutes * 60 + Number(seconds),
    );
    if (Number.isSafeInteger(total) && total > 0)
      return { visibility, duration: String(total) };
  }
  throw new Error(
    "No usable YouTube duration. Check that the recording is available. Fargate task was not launched.",
  );
}
