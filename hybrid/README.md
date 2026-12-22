# MP4 cost and provider pilot

Use a new job ID for economy mode. For a failed full-game run, keep its original FPS, window length, overlap, model, media resolution and thinking setting. Changing rates or the budget is safe on resume.

## Full-game worker

Deploy the updated worker once with `pnpm run deploy:aws`. Add `--economy` to a **new** analysis to override the five analysis settings below. The regular command keeps your existing settings.

| Setting | Existing example | Economy |
|---|---:|---:|
| VIDEO_FPS | 4 | 2 |
| CHUNK_SECONDS | 180 | 300 |
| OVERLAP_SECONDS | 15 | 10 |
| GEMINI_MEDIA_RESOLUTION | HIGH | MEDIUM |
| GEMINI_THINKING_LEVEL | DEFAULT | LOW |

For the 5,451-second recording starting at 00:38 this changes the plan from 33 to 19 windows and from 23,572 to 11,186 nominal frame samples including overlap. Tokens, charges, missed actions and legibility depend on the footage and model. The model must support the chosen thinking level. If it does not, omit `--economy` and configure the other settings individually in .env with `GEMINI_THINKING_LEVEL=DEFAULT`.

Set `VIDEO_SOURCE_URL` in the private .env file. For an existing YouTube replay, pass the matching recording's URL to `--youtube-replay`. The following command only previews the configuration. Remove `--dry-run` to launch a paid job.

```bash
YOUTUBE_AUTO_UPLOAD=false pnpm analyze --economy --start-from 00:38 \
  --home-team SJP --home-color White --away-team EMS --away-color Green \
  --dry-run
```

### Estimates and spending limits

Enter your model's actual USD rates per million tokens in `INPUT_USD_PER_MILLION` and `OUTPUT_USD_PER_MILLION`. Optionally set a positive `JOB_BUDGET_USD`. Both prices are required for a budget. Leave all three unset for token-only reporting. The estimate uses prompt tokens at the input rate and candidate plus thinking tokens at the output rate. Cached-token discounts, pricing tiers, unsuccessful requests, network, storage and compute charges are outside this estimate.

The launcher reports per-clip tokens, cumulative and current-attempt estimated costs, and a projection based on average completed chunk cost. In job_manifest.json or last_interruption.json, `token_usage` includes restored checkpoints. `attempt_token_usage` excludes restored chunks. A projection can be inaccurate when later clips differ.

**The budget is checked between calls.** A single request can exceed it. The worker stops before the next new chunk when recorded usage reaches the threshold or cost cannot be calculated. It saves completed chunks and skips optional color sampling when the budget is exhausted. A retry reprices restored chunks with the configured rates. Raise the threshold before resuming if needed. This is not a billing cap across jobs or expired checkpoints.

## Local experiment with a direct MP4 URL

This experiment does not launch Fargate, upload to YouTube, or publish a box score. Use Python 3.11 or 3.12, FFmpeg and FFprobe, Node 22.9+ and pnpm. Run from the repository root in Bash. Put your full HTTPS MP4 address in `VIDEO_SOURCE_URL` in .env. Keep signed URLs private.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
pnpm hybrid:sample --start-from 00:38 --seconds 60
```

This downloads the full file once to `results/pilot/game.mp4` and writes a 60-second plan. Allow space for the full file. There is no model call. For further samples, pass `--video-file results/pilot/game.mp4` and a new `--out` directory. The time base always starts at the beginning of the original recording.

### Compare providers on the same plan

Choose either command or run both. Model calls start only when you run `hybrid:run`. Store each experiment in a separate private directory. The example uses a short interval before applying any detection filters.

```bash
game=results/pilot/game.mp4
options=(--home-color White --away-color Green --fps 2)
plan=results/pilot/sample.json

# Local Qwen-compatible server. Replace the model ID with the served model.
pnpm hybrid:run "$game" "${options[@]}" --plan "$plan" \
  --provider qwen --model YOUR_SERVED_MODEL_ID --out results/pilot/qwen

# Optional paid Gemini pass using GEMINI_API_KEY in .env
pnpm hybrid:run "$game" "${options[@]}" --plan "$plan" \
  --provider gemini --out results/pilot/gemini

pnpm hybrid:benchmark results/pilot/qwen results/pilot/gemini
```

Qwen requires a separately running OpenAI-compatible vision server on this machine, with chat completions, multiple image inputs and JSON output enabled. Set `QWEN_ENDPOINT` if different from `http://127.0.0.1:8000/v1/chat/completions`. The client supplies timestamped JPEG frames and requires a loopback URL. A 20-second clip at 2 FPS needs capacity for 40 images. Gemini uses the Files API, medium resolution and low thinking. The local runner splits long intervals into clips of at most 20 seconds with 2 seconds of overlap. It checkpoints in the output folder. Repeating an identical command reuses these clips. Model tokenizers and preprocessing differ.

Usage and elapsed time appear in `usage.json`. Gemini reads the pricing and budget environment settings. For either provider, `--input-rate`, `--output-rate` and `--budget` can supply provider-specific values. Qwen has no default token prices. Local inference still uses hardware and electricity.

### Reuse an existing machine-generated export

If you already have Gemini events for the same recording and timeline, skip the paid Gemini pass. Specify the actual path to the earlier export.

```bash
pnpm hybrid:benchmark results/pilot/qwen --baseline-events results/GAME_ID/events.json
```

Without reviewed labels the benchmark lists disagreements and missing jersey numbers. It pairs plays one-to-one by team and event type within two seconds. Agreement does not establish correctness. Check that old exports refer to the same footage. When a human has reviewed the entire interval, pass `--reference reviewed.json` instead, using the same event schema. Precision, recall and matched known-jersey accuracy then include the effect of skipped time. Keep the same interval for every run.

### Optional candidate filtering

Use a separate environment for the detector if your PyTorch or PaddlePaddle build needs different OpenCV dependencies. Use compatible CPU or GPU packages for your OS. Verify model and library licenses before deployment.

```bash
python -m pip install -r hybrid/requirements.txt
pnpm hybrid:scan "$game" --weights yolo11n.pt --start 38 --end 98 \
  --out results/pilot/detection
```

This runs YOLO and ByteTrack locally. The first run may download weights. Use trusted weights only. The default model recognizes people and sports balls but does not identify basketball rims. An observed ball and at least two tracked people trigger candidate windows. If available, a custom hoop detector can also trigger a window. Inspect `tracks.jsonl` and `plan.json` before starting inference.

For fixed-camera footage, add one `--hoop x,y,width,height` per basket. For a fixed scoreboard add `--score x,y,width,height` per score digit region. Values are normalized from the top left. Measure these regions on your own footage. With regions configured, the scan uses ball proximity to hoops and stable score increases instead of general ball visibility. PaddleOCR runs on score regions and optionally on tracked torso crops with `--ocr`. Jersey readings are review hints only. Track IDs can change and are not jersey numbers.

The scanner selects eight seconds before and six after each trigger and merges overlapping ranges. A scan with no candidates stops. A scan covering most of the game offers little saving. To test the selected windows, replace the plan argument with `--plan results/pilot/detection/plan.json` and use a fresh output directory. A scoreboard or basket filter may miss turnovers, substitutions, fouls and missed shots. These experiments never replace the full-game worker's published results.

Local files remain until removed manually. The S3 lifecycle rule does not clean up local recordings.
