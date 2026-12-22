import { youtube_v3 } from "@googleapis/youtube";

youtube_v3.Resource$Videos.prototype.list = async () => ({
  data: {
    items: [
      {
        status: { privacyStatus: process.env.TEST_VISIBILITY || "public" },
        contentDetails: { duration: "PT1H30M51S" },
      },
    ],
  },
});
