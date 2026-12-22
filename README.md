# Basketball game worker

Start with the [deployment and game run guide](PIPELINE.md). Use `pnpm run deploy:aws` for automatic setup. AWS CodeBuild builds and tests the worker and publishes it to Amazon ECR. Local Docker is optional. Set `GEMINI_API_KEY` in your private `.env` for automatic Secrets Manager setup, or supply an existing `GEMINI_SECRET_ARN`. Skip the manual deployment section when using this command.

One ECS RunTask invocation processes one YouTube game, direct HTTPS MP4 or local MP4. The container runs `python -m src.main`, writes JSON logs to stdout, uploads the results and exits. No listening port or persistent service is needed.

## Self-hosted Qwen for MP4

For Oregon use `AWS_DEFAULT_REGION=us-west-2` and check `pnpm gpu:regions us-west-2` before deploying. See [moving from Singapore](PIPELINE.md#moving-from-singapore-to-oregon) for preserving old settings, results and public links.

Set `ENABLE_QWEN_SPOT=true` and `YOUTUBE_AUTO_UPLOAD=false` in `.env`, configure your team colors, then run `pnpm run deploy:aws`. Try `pnpm analyze --qwen --video-file game.mp4 --start-from 00:38 --duration 98` for a one-minute sample. Fargate prepares frames and publishes results. AWS Batch runs Qwen2.5-VL-7B on EC2 GPU Spot and scales back to zero. AWS charges apply. A Qwen-only deployment can omit both Gemini credentials. Add `--gemini-fallback` only to enable paid review of uncertain windows on a deployment with a Gemini key.

See [GPU quotas, deployment, replay links, costs and recovery](PIPELINE.md#qwen-on-ec2-gpu-spot). Use a fresh job ID when switching providers. The local hybrid benchmark remains separate.

## Reduce video analysis costs

For a new job, add `--economy` for 2 FPS, medium resolution, low thinking and 300-second windows with 10 seconds of overlap. Keep previous settings when resuming. See [cost reporting, budgets and the local Gemini/Qwen pilot](hybrid/README.md) for an experiment using a direct MP4 link and existing event exports.

## Run a game with pnpm

After deploying the task once, install Node.js 22.9+, pnpm, AWS CLI v2 and run `pnpm install` on the launching machine. Configure AWS credentials with ecs:RunTask, ecs:DescribeTasks, iam:PassRole for both task roles and s3:GetObject for outputs. For manual deployment, uncomment the infrastructure variables in `.env` and replace the example AWS values. Use comma-separated subnet and security group IDs. Keep the Gemini key in Secrets Manager.

```sh
pnpm analyze "https://www.youtube.com/watch?v=abcdefghijk" \
  --start-from "05:30" \
  --home-team "West High" --home-color "White with red trim" \
  --away-team "North Prep" --away-color "Navy blue"
```

Use `--start-from MM:SS` to skip pregame footage. The default is `00:00`. Minutes can exceed 99. Supply the full video length for `--duration`. Event times and links stay relative to the original video. The launcher passes the offset as `START_FROM_SECONDS` to ECS. Deploy the updated worker image before using the flag. Choose a new job ID when changing the start time.

Replace the sample link with the public game URL. Flags override environment settings. To run with only the URL, save both colors in `.env` and optionally set HOME_TEAM_NAME and AWAY_TEAM_NAME. Otherwise the names default to Home and Away. Remove sample colors if they vary each game.

For every live run, [enable YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) and [create an API key](https://console.cloud.google.com/apis/credentials) in the same project and put a key restricted to that API in `YOUTUBE_API_KEY` in the launcher's local `.env`. The official `@googleapis/youtube` SDK requests only video metadata. The worker uses `google-genai` with the public URL for analysis. Neither process downloads a local video file. The launcher checks visibility and duration in one request before starting Fargate. Already-public videos stay public. To analyze an unlisted game, [authorize its channel once](PIPELINE.md#temporary-youtube-publication). The launcher makes the video public before starting ECS and restores it to unlisted after the task stops and results download. Private or inaccessible videos stop the run. An explicit `--duration` still requires a visibility check and cannot exceed the video length.

**Keep the launcher running until it confirms restoration.** A public video can appear in search, recommendations and subscriber notifications. Switching back to unlisted cannot retract views or shared links. If cleanup is interrupted, check YouTube Studio or run `pnpm youtube:restore VIDEO_ID` from the original working directory.

The launcher generates a job ID, launches one Fargate task, polls every 15 seconds and downloads the job outputs to `results/<job-id>/`. To resume a stopped job, pass `--job-id game-001` with the original ID and matching inputs. Interrupting the launcher leaves the ECS task running.

Add `--dry-run --duration 5400` to inspect overrides without contacting AWS or YouTube. Run `pnpm test` for an offline launcher test on Linux or macOS.

## Optional local Docker verification

```sh
docker build --platform linux/amd64 -t basketball-worker:1 .
docker run --rm --network none -v "$PWD/tests:/app/tests:ro" \
  --entrypoint python basketball-worker:1 -m unittest discover -s tests
```

The offline tests simulate Gemini and S3. On networks with a private CA, add `--secret id=pip_ca,src=/path/to/ca-bundle.pem` to the build. For a live local run, use Python 3.11 in a virtual environment, run `pip install -r requirements.txt`, configure AWS credentials and the environment below, then run `python -m src.main`. Live calls incur charges.

## Manual alternative for existing infrastructure

1. Create an S3 bucket, an ECR repository named `basketball-worker`, a CloudWatch log group named `/ecs/basketball-worker`, and a Secrets Manager secret containing the raw Gemini API key. Use a model and account that support public YouTube input.
2. Give the ECS execution role ECR pull and CloudWatch log permissions plus `secretsmanager:GetSecretValue` for this secret. Give the task role `s3:GetObject` for checkpoints and any roster, `s3:PutObject` and `s3:PutObjectTagging` for checkpoints and outputs, and `s3:ListBucket` on the bucket so a missing checkpoint returns 404. Grant relevant KMS permissions for customer-managed keys. Both roles must trust `ecs-tasks.amazonaws.com`.
3. Update the account, region, role ARNs, image URI and full secret ARN in `deploy/ecs-task-definition.json`. Use a private subnet with NAT and outbound HTTPS to Google and AWS. Replace the sample identifiers, URL, duration and bucket below.

```sh
export AWS_DEFAULT_REGION=us-east-1
REGISTRY="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.$AWS_DEFAULT_REGION.amazonaws.com"
aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
docker tag basketball-worker:1 "$REGISTRY/basketball-worker:1"
docker push "$REGISTRY/basketball-worker:1"
aws ecs register-task-definition --cli-input-json file://deploy/ecs-task-definition.json

aws ecs run-task --cluster basketball --launch-type FARGATE --count 1 \
  --task-definition basketball-worker \
  --network-configuration 'awsvpcConfiguration={subnets=[subnet-0123456789abcdef0],securityGroups=[sg-0123456789abcdef0],assignPublicIp=DISABLED}' \
  --overrides '{"containerOverrides":[{"name":"worker","environment":[
    {"name":"YOUTUBE_URL","value":"https://www.youtube.com/watch?v=VIDEO_ID"},
    {"name":"VIDEO_DURATION_SECONDS","value":"5400"},
    {"name":"JOB_ID","value":"game-001"},
    {"name":"S3_BUCKET","value":"example-game-stats"},
    {"name":"HOME_JERSEY_COLOR","value":"White with red trim"},
    {"name":"AWAY_JERSEY_COLOR","value":"Navy blue"}
  ]}]}'
```

Check the RunTask response for failures. Use the returned task ARN with `aws ecs describe-tasks --cluster basketball --tasks TASK_ARN` to inspect the stopped container's exit code. Success is 0. Failure or interruption is 1. RunTask itself does not resubmit failed jobs.

## Configuration

All six overrides shown above are required. Also supply `GEMINI_API_KEY` through the task secret. Use an untrimmed public HTTPS YouTube URL and the full length in whole seconds. Choose a unique JOB_ID of up to 128 letters, digits, underscores, periods or hyphens, with no leading period.

The launcher reads `GEMINI_MODEL`, `VIDEO_FPS`, `CHUNK_SECONDS` and `OVERLAP_SECONDS` from `.env` on every run. The example uses 4 FPS and 180-second chunks with a 15-second overlap. If the model is blank or missing, the launcher sends `gemini-3.8-flash` even to previously deployed workers. The table lists worker defaults when no overrides are supplied.

| Optional variable | Default | Meaning |
|---|---|---|
| HOME_TEAM_NAME | Home | Display name |
| AWAY_TEAM_NAME | Away | Display name |
| ROSTER_S3_KEY | unset | JSON object key in the same bucket |
| GEMINI_MODEL | gemini-3.8-flash | Override per run with a video-capable model available to your API key |
| CHUNK_SECONDS | 300 | Positive integer |
| OVERLAP_SECONDS | 15 | Integer from zero to one less than chunk length |
| VIDEO_FPS | 2.0 | Frames per second, greater than 0 and at most 24 |

Example roster at `jobs/game-001/roster.json`

```json
{"HOME":{"00":"Alex Smith","7":"Sam Lee"},"AWAY":{"23":"Jordan Chen"}}
```

Names are joined locally by team and exact digits. Missing entries and UNKNOWN produce null names. Omit the key entirely when no roster exists. A configured but unreadable roster fails the job.

## Progress

`pnpm analyze` shows elapsed time, the current processing step, video ranges and completed chunks as CloudWatch logs arrive. To monitor an existing job independently, run `pnpm task:logs <task-id-or-arn> --follow`. See [monitoring and recovery](PIPELINE.md#5-monitor-verify-and-recover).

## Recovery and results

For multiple failed attempts with different job IDs, [preview and reuse compatible MP4 chunks](PIPELINE.md#reuse-chunks-from-several-failed-mp4-jobs) with `pnpm recover` before relaunching.

The managed results bucket expires new outputs and checkpoints after **seven days per object**. Download results and resume interrupted jobs promptly. Local copies, uploaded rosters and public pages are unaffected. For manual infrastructure, copy the `ExpireJobArtifacts` lifecycle rule from `deploy/stack.yaml` into the results bucket configuration.

**Task stopped early?** Follow [Resume a stopped task](PIPELINE.md#resume-a-stopped-task). Check `pnpm task:logs <task-arn>`, fix the cause, then repeat your original `pnpm analyze` command with `--job-id <original-job-id>`. Keep `--start-from` unchanged. After a Gemini credit refill, you can retry without redeploying.

Each validated clip is saved under `s3://$S3_BUCKET/jobs/$JOB_ID/checkpoints/chunk_{index}.json`, starting at zero. Retry with the same job ID and analysis inputs. Mismatched checkpoints fail validation. Use a new ID for changed footage or analysis settings and avoid concurrent tasks for one ID. SIGTERM interrupts analysis and records progress in `checkpoints/last_interruption.json` when possible. An in-flight call may be billed again if its checkpoint never reached S3. The interruption file is historical.

The worker stages files in `/tmp/$JOB_ID/` and uploads to `s3://$S3_BUCKET/jobs/$JOB_ID/output/`.

- `events.json` and `events.csv` include absolute timestamps and YouTube links. Import jersey numbers as text to preserve leading zeros.
- `player_box_score.csv` lists only identified jersey numbers, sorted by points. `team_box_score.csv` includes every attributed and unattributed event.
- `game_report.html` opens offline with team box scores and video-ordered play-by-play. The pinned Unattributed / Team row reconciles the player lines to each team total. HOME wears white and AWAY green in the report regardless of color detections. For a past game, run `pnpm report results/<job-id>` with its original player CSV, team CSV and events file. A player-only CSV needs its original UNKNOWN rows to recover unattributed stats.
- `unknown_events.csv` lists each unidentified event separately in video order. Open `youtube_link` to jump to the action. Enter corrections in `reviewed_jersey_number` and `review_notes`. Import jersey columns as text to preserve 00. The 1-based `event_index` refers to the full event log, excluding the CSV header. Editing the review sheet does not recalculate the scores.
- `summary_report.md` lists each team's scoring leaders, shooting splits and the game's unattributed event rate.
- `job_manifest.json` uploads last. It records successful analysis time before export, video duration, chunk counts and aggregate token counts including reused chunks. Per-call usage is in each checkpoint.

Only events inside the shared window are paired across clips. The closest same-team, same-type observations within ten seconds match one-to-one. A readable number wins, then higher visibility confidence. Fast repeated plays can still be ambiguous. High media resolution requests more detail but cannot guarantee readable jerseys or correct scoring. Review timestamps against the video.

Percentages use a 0–100 scale. Undefined ratios are blank. eFG% uses (FGM + 0.5 × 3PM) / FGA, TS% uses PTS / (2 × (FGA + 0.44 × FTA)), AST/TOV divides assists by turnovers, and OREB% uses OREB / (OREB + opponent DREB). Pace estimates possessions per team over the supplied game by averaging FGA + 0.44 × FTA − OREB + TOV across teams. It assumes a full game because elapsed video time includes stoppages.


## Review a previously processed game

With Python 3 installed, run `pnpm review results/<job-id>` (replace the placeholder with the actual folder name). The folder must contain `player_box_score.csv` and either `events.json` or `events.csv` from the same run. The command creates `review/player_box_score.csv` and `review/unknown_events.csv` without modifying the original files or calling Google or AWS. Back up completed review notes before downloading fresh results for the same job.

## Public game site and MP4 analysis

See [the run guide](PIPELINE.md#mp4-input-and-public-game-pages) for direct MP4 links, local videos, jersey sampling, calibration and site publication. The managed deployment publishes stats and replay links, **including unlisted videos**, through CloudFront. Set `PUBLISH_SITE=false` to skip publication. Public pages persist after Fargate exits.

Rebuild a game offline with Python 3.11+ and `pnpm site results/GAME_ID --home-color White --away-color Green`. Open `site/index.html` inside the results folder. Supply player_box_score.csv, team_box_score.csv for modern exports, and events.json or events.csv for replays. No Google credentials are needed.

Use `--youtube-replay URL` with an MP4 for [timestamped YouTube replays without OAuth or uploads](PIPELINE.md#timestamped-replays-without-automatic-uploads). The public or unlisted copy must match the MP4 timeline.
