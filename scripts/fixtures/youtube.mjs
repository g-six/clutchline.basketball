import { youtube_v3 } from "@googleapis/youtube";
import { appendFileSync } from "node:fs";

let visibility = process.env.TEST_VISIBILITY || "public";
youtube_v3.Resource$Videos.prototype.list = async () => ({
  data: {
    items: [
      {
        status: {
          privacyStatus: visibility,
          embeddable: false,
          uploadStatus: "processed",
        },
        contentDetails: { duration: "PT1H30M51S" },
      },
    ],
  },
});
youtube_v3.Resource$Videos.prototype.update = async ({ requestBody }) => {
  visibility = requestBody.status.privacyStatus;
  appendFileSync("operations", visibility + "\n");
  return { data: requestBody };
};
