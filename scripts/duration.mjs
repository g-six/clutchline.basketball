import { youtube } from "@googleapis/youtube";

export async function videoDuration(id, key, api = youtube("v3")) {
  let response;
  try {
    response = await api.videos.list(
      { id: [id], part: ["contentDetails"], key },
      { timeout: 30000 },
    );
  } catch (error) {
    // The SDK error can contain the full request URL and API key.
    const status = error.response?.status;
    throw new Error(
      `YouTube duration lookup failed${status ? " (HTTP " + status + ")" : ""}. Check YOUTUBE_API_KEY and API quota or pass --duration SECONDS.`,
    );
  }
  const duration = response.data.items?.[0]?.contentDetails?.duration;
  const match =
    /^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$/.exec(
      duration,
    );
  if (match) {
    const [, days = 0, hours = 0, minutes = 0, seconds = 0] = match;
    const total = Math.ceil(
      days * 86400 + hours * 3600 + minutes * 60 + Number(seconds),
    );
    if (Number.isSafeInteger(total) && total > 0) return String(total);
  }
  throw new Error(
    "No usable YouTube duration. Check video availability or pass --duration SECONDS.",
  );
}
