# Deploy Clutchline and run a game

Run from the project root in Bash on Linux or macOS. Deployment creates AWS resources. Each analysis runs one paid Fargate task and can incur Gemini, network, storage and log charges. The Fargate task exits between games. The public CloudFront site stays online.

## 1. Prepare the workstation

Install Node.js 22.9 or newer, pnpm, `tar` and AWS CLI v2. AWS CodeBuild runs Docker remotely. Use an AWS profile that can manage CloudFormation stacks, VPC networking, security groups, CodeBuild, ECR, S3, CloudWatch Logs, IAM roles and policies, ECS, CloudFront and Secrets Manager. The deployer needs iam:PassRole for the CodeBuild service role and both worker roles. It also needs s3:PutObject under builds/, codebuild:StartBuild and codebuild:BatchGetBuilds. The first ECS cluster in an account may require iam:CreateServiceLinkedRole.

```bash
pnpm install --frozen-lockfile
tar --version
aws --version
export AWS_PROFILE=clutchline
export AWS_DEFAULT_REGION=us-west-2
aws configure sso --profile "$AWS_PROFILE"  # once for an IAM Identity Center profile
aws sso login --profile "$AWS_PROFILE"
aws sts get-caller-identity
cp -n .env.example .env
chmod 600 .env
```

For an existing authenticated profile, select it and skip the SSO setup. Verify the account and region before deploying. Shell variables take priority over both environment files.

## 2. Configure Google keys once

- Get a [Gemini API key](https://aistudio.google.com/apikey). Verify that the selected model supports public YouTube input and that the project has sufficient billing and quota.
- For every live YouTube URL run, [enable YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) and [create a restricted key](https://console.cloud.google.com/apis/credentials). Put it in `YOUTUBE_API_KEY` in `.env`. Only an offline preview with `--dry-run --duration SECONDS` can skip this key.
- Set `GEMINI_API_KEY` in your private `.env` or shell. Leave `GEMINI_SECRET_ARN` unset. CloudFormation creates a dedicated secret and the deployer writes the key with `secretsmanager:PutSecretValue`. Each deployment with a key adds a secret version. AWS recommends avoiding sustained updates more often than once every ten minutes.
- Alternatively, set only `GEMINI_SECRET_ARN` to an existing same-account, same-region raw string secret using the default AWS encryption key. The deployer checks that secret without changing its value.

Keep the region in `.env` consistent with your AWS profile. The deployer uses a temporary owner-only file for the AWS CLI and removes it after the write. ECS receives a secret ARN and injects the key when a task starts. The generated `.env.aws` contains no API keys. Keep your local `.env` private.

### Temporary YouTube publication

Public games keep their existing visibility. The launcher only changes videos that start unlisted. Private videos are excluded. Make sure you have permission to publish the footage. During the run anyone can watch or share the video and YouTube may notify subscribers. People who save the link can keep watching after the video becomes unlisted.

For unlisted games, set up owner authorization once on the machine that will run `pnpm analyze`.

1. In the Google Cloud project with YouTube Data API v3 enabled, configure [Google Auth Platform](https://console.cloud.google.com/auth/overview). Add the owning Google account as a test user if the app is in Testing. Enable the `https://www.googleapis.com/auth/youtube.force-ssl` scope under Data Access.
2. Create a [Desktop app OAuth client](https://console.cloud.google.com/auth/clients). In your private `.env`, set `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` from that client. Keep `YOUTUBE_API_KEY` for the independent public visibility check.
3. Run `pnpm youtube:auth` and open the printed URL on the same computer. Select the channel that owns the footage and grant access. The callback uses a temporary loopback port. The Google refresh token is saved in the Git-ignored file `.youtube-token.json` with owner-only permissions. Do not share it. A launcher with an existing refresh token can supply `YOUTUBE_REFRESH_TOKEN` instead. Repeat authorization if access expires or is revoked. Testing-mode tokens can expire after seven days.
4. Run the usual analysis command. No AWS redeployment is needed. No YouTube OAuth credentials are included in the task overrides. Preview mode never writes to YouTube.

Keep the launcher connected until it reports that the video is no longer public. It waits for Fargate to stop and for result retrieval before reverting visibility. It also attempts cleanup if publishing, launching, polling, processing or downloading fails. If monitoring is lost it prioritizes restoring privacy, which may interrupt Gemini input for a still-running task. The reusable AWS infrastructure remains in place.

The local marker `.youtube-restore-VIDEO_ID.json` prevents another run for the same video in this checkout. Avoid concurrent runs across machines. If the launcher is killed or loses connectivity, a video can remain public. Check the job status, then run `pnpm youtube:restore VIDEO_ID` in the same checkout with the owning account, or set visibility to Unlisted immediately in YouTube Studio. The recovery command requires a pending marker. If you manually set the video to private, cleanup preserves that choice.

## 3. Deploy once and repeat after worker changes

```bash
pnpm run deploy:aws
```

The command runs launcher tests, checks your AWS configuration and applies `deploy/stack.yaml`. It uploads a compressed archive of the Dockerfile, .dockerignore, requirements, build script, worker and Python tests to the private bucket under `builds/`. S3 expires these archives after one day. The archive uses your local source files, including any uncommitted edits. It excludes environment files.

CodeBuild runs `deploy/build.sh` on Linux amd64, tests the image with networking disabled and pushes it to Amazon ECR with a unique immutable tag. The build role can read the source archive and publish images without access to the Gemini secret. CodeBuild minutes and ECR storage can incur charges. The deployer prints the build ID and polls every ten seconds. For a failure, check the CodeBuild logs in CloudWatch, retained for 14 days.

After CodeBuild succeeds, the deployer updates the managed key if supplied, registers the new ECS task revision and writes `.env.aws`. Keep this file for future runs. The launcher automatically loads it after `.env`. If you change AWS profiles or regions, check the active settings before running.

The stack creates a dedicated VPC, one public subnet, an internet gateway and a security group with no inbound rules and outbound HTTPS. Each task receives a temporary public IPv4 address to reach Google and AWS. No NAT gateway is required. It creates separate execution and S3 task roles, a private encrypted results bucket, an ECR repository, an ECS cluster and a log group with 30-day retention. There is no always-on ECS service.

For later runs, the launcher identity needs ecs:RunTask, ecs:DescribeTasks, iam:PassRole on the two roles and s3:GetObject for the eight outputs. Monitoring additionally needs CloudWatch Logs read access. On a second workstation, copy the generated `.env.aws` securely and configure local credentials and `.env`.

## Moving from Singapore to Oregon

Use a fresh regional deployment. Keep the Singapore stack online until you verify the Oregon results and have a plan for existing public links. The read-only check below requires EC2 offering lookup and `servicequotas:GetServiceQuota`. Confirm four unused G/VT Spot vCPUs in the selected region and verify the AWS account.

```bash
aws sts get-caller-identity
pnpm gpu:regions us-west-2
if [ -f .env.aws ]; then cp -n .env.aws .env.aws.ap-southeast-1; fi
export AWS_REGION=us-west-2 AWS_DEFAULT_REGION=us-west-2
```

Set `AWS_DEFAULT_REGION=us-west-2` in `.env` and remove any conflicting `AWS_REGION`. Enable Qwen as below and run `pnpm run deploy:aws`. If using `GEMINI_SECRET_ARN`, replace it with an Oregon ARN or use `GEMINI_API_KEY`. A Qwen-only deployment can omit both. Wait for the new `.env.aws` before launching. A successful deployment replaces that file with Oregon settings.

The new stack has separate S3 buckets, CloudFront domain, ECR images, secrets and logs. No Singapore data is copied. Use a new job ID. Existing checkpoints are region and bucket specific. For rollback restore the saved launcher file and Singapore region settings. Before retiring Singapore, verify the target account, explicitly use `--region ap-southeast-1` for the old stack and review section 6. Public links to the old distribution stop working when you remove it.

## Qwen on EC2 GPUs

This optional MP4 path uses AWS Batch. Gemini stays the default for existing commands. For a Qwen-only run, skip the Gemini setup in section 2. Set these values in your private `.env` before deploying.

```dotenv
ENABLE_QWEN_SPOT=true
YOUTUBE_AUTO_UPLOAD=false
VIDEO_SOURCE_URL=https://example.org/game.mp4
HOME_JERSEY_COLOR=White
AWAY_JERSEY_COLOR=Green
HOME_TEAM_NAME=EMS
AWAY_TEAM_NAME=SJP
PUBLISH_SITE=false
```

Replace the example URL and team assignments. You can also use `--video-file game.mp4`. Set `PUBLISH_SITE=true` to publish stats and eligible replay links publicly. To add timestamped replays, set `YOUTUBE_API_KEY` and pass `--youtube-replay "https://youtu.be/VIDEO_ID"` for the matching full-length recording. This leaves visibility unchanged and requires no owner OAuth.

Check your region's **All G and VT Spot Instance Requests** quota for at least four vCPUs. Deployment uses `ec2:DescribeInstanceTypeOfferings` to configure Batch with compatible `g5.xlarge`, `g6.xlarge`, and `g6e.xlarge` offerings across up to three standard availability zones. The script maximizes the number of type and zone pairs while requiring every selected type to be offered in every selected zone. Batch can choose among those pools with the compute environment configured for four vCPUs. Set `GPU_INSTANCE_TYPE` or `GPU_ZONE` in `.env` to narrow the selection. An offering does not guarantee launch capacity. For an explicit On-Demand deployment, run `GPU_ON_DEMAND=true pnpm deploy:aws` and check that the **Running On-Demand G and VT instances** quota allows at least four vCPUs. The deploying identity needs permissions to manage Batch compute environments, job queues and job definitions, EC2 launch templates, IAM instance profiles and service-linked roles for Batch and EC2 Spot. Keep `ENABLE_QWEN_SPOT` enabled across deployments. Wait for active jobs to finish before updating the stack.

```bash
pnpm run deploy:aws
pnpm analyze --qwen --start-from 00:38 --duration 98 --dry-run
pnpm analyze --qwen --start-from 00:38 --duration 98
```

The last command is a **paid** one-minute test, from 38 to 98 seconds. The worker downloads the full source. CodeBuild builds both images and pushes them to ECR. No local GPU is needed. Inspect the events against the footage before committing to a full game. For the full run use a fresh job ID and omit the end time.

```bash
pnpm analyze --qwen --start-from 00:38 --job-id ems-sjp-qwen-01
```

- Fargate uses 2 vCPU and 8 GiB while it downloads, samples with FFmpeg, waits for Batch and exports the game. It stages 20-second windows with 2 seconds of overlap at 2 FPS, up to 560 × 420 per frame. Private frames, plans and results follow the seven-day job lifecycle. Gemini MP4 jobs keep their existing 8 vCPU and 32 GiB.
- A single Batch job downloads Qwen2.5-VL-7B-Instruct from Hugging Face at the revision saved for this run. Its role can read Qwen staging data and write GPU results. It receives no Google keys. No paid Qwen API is used. Inspect the Batch ID in progress logs and the GPU log stream in the stack log group.
- With `--qwen` alone, unreadable numbers remain UNKNOWN and two invalid model responses stop the job. Automatic Gemini jersey sampling is disabled. Use `--home-hex` and `--away-hex` to set exact colors.
- Invalid responses are retried with validation feedback. GPU logs contain `gpu_invalid_response` entries with error types and field locations, not the model's response. An invalid JSON error can also indicate a truncated response.
- For **paid review**, deploy with a Gemini key and add `--gemini-fallback` to a new Qwen job. Gemini replaces the entire window if any jersey is UNKNOWN, visibility confidence is below 0.70, or the response fails validation twice. This can affect most windows. A GPU capacity or download failure never switches providers. The manifest lists zero-based fallback windows. Token budgets and cost estimates cover Gemini alone. AWS charges include Fargate wait time, Spot, disk, public IPv4, builds, logs, storage and networking. Savings and accuracy depend on the game.
- For recovery, rerun the same command with the same job ID, source, start, end and flags. Completed GPU windows and finalized checkpoints are reused. Existing Gemini checkpoints require their original Gemini settings. Avoid concurrent runs of the same ID. Ctrl+C stops terminal monitoring only.
- Batch retries a host interruption once. The coordinator terminates unfinished work on a handled stop, a 30-minute initial queue timeout or a 4½-hour overall Batch wait. GPU attempts have a four-hour timeout and check the coordinator heartbeat between windows. If Fargate disappears abruptly, check the Batch console and terminate any outstanding job. Batch scales the Spot pool to zero after idle time and deletes instance disks on termination. The queue, images, logs, buckets, IAM resources and site persist.

## 4. Preview and run

For lower sampling costs on a new game, see the [economy mode and local provider benchmark guide](hybrid/README.md). Set both model prices before using JOB_BUDGET_USD. The limit is checked between calls. Do not change analysis settings when resuming earlier jobs.

To change models on an existing deployment, set `GEMINI_MODEL=gemini-3.8-flash` in `.env` and rerun `pnpm analyze`. The launcher passes this setting to Fargate on each run. Use a new job ID when switching models if the previous run saved any chunks.

Replace the sample YouTube ID and team values. A preview with an explicit duration contacts neither Google nor AWS. Use the actual full length in seconds if overriding duration on a real run.

```bash
game=(
  "https://www.youtube.com/watch?v=abcdefghijk"
  --home-team "West High" --home-color "White with red trim"
  --away-team "North Prep" --away-color "Navy blue"
  --start-from "05:30"
)
pnpm analyze "${game[@]}" --dry-run --duration 5400
JOB_ID="game-$(date -u +%Y%m%dT%H%M%SZ)"
echo "$JOB_ID"
pnpm analyze "${game[@]}" --job-id "$JOB_ID"
```

The live command checks public visibility and duration with Google's YouTube SDK before launching Fargate. Unlisted videos require owner authorization and confirmation of public visibility. If the video is private or unverifiable, no task starts. After launch the command polls every 15 seconds. The Python worker sends the URL and absolute clip offsets to Gemini. Analysis begins at 330 seconds and continues to the end. Set `--start-from 00:00` to include the entire game. Omit `--job-id` for a generated UUID. Save the printed job ID and task ARN.

## 5. Monitor, verify and recover

The launcher polls ECS and the task's CloudWatch stream about every 15 seconds. It shows elapsed time, transfer sizes, FFmpeg and Gemini stages, video time ranges, completed chunks, checkpoint reuse and publication. The percentage counts completed chunks including restored ones. It does not predict remaining time. Per-clip event counts can include overlapping plays. The exported total uses merged events.

When no new stage arrives for a minute, the launcher repeats the ECS status and last known stage. CloudWatch delivery can lag. Missing log access leaves ECS monitoring active. For detailed stages deploy the updated worker with `pnpm run deploy:aws` before the next run.

To follow an existing task from another project terminal, paste its ID or full ARN. This only reads logs. Older workers show fewer stages.

```bash
read -r -p "ECS task ARN or ID: " TASK
pnpm task:logs "$TASK" --follow
```

Follow mode uses `logs:GetLogEvents` and `ECS_LOG_GROUP` from the deployment. It exits on a terminal worker message. If the task was killed without a final log, press Ctrl+C to stop following and use the ECS status command below.

In another terminal with the same AWS profile, load only the generated AWS settings. Substitute the printed task ARN.

```bash
set -a
source .env.aws
set +a
TASK_ARN='paste-task-arn'
aws ecs describe-tasks --cluster "$ECS_CLUSTER" --tasks "$TASK_ARN" \
  --query 'tasks[0].{status:lastStatus,exit:containers[0].exitCode,reason:stoppedReason}'
aws logs tail "$ECS_LOG_GROUP" --since 30m --follow \
  --log-stream-names "worker/worker/${TASK_ARN##*/}"
```

For a stopped task, run `pnpm task:logs "$TASK_ARN"` from the deployment folder. It reads the last 20 CloudWatch events using `ECS_LOG_GROUP` and requires `logs:GetLogEvents`. It does not start another task. The launcher also requests these logs on failure when the group is configured.

After exit code 0 the launcher downloads the job outputs and checks the manifest. In the launching terminal inspect the results.

```bash
ls -lh "results/$JOB_ID/"
cat "results/$JOB_ID/job_manifest.json"
cat "results/$JOB_ID/summary_report.md"
```

Open `game_report.html` locally for the reconciled team box scores. Select Play-by-play to review event links against the footage. Team totals include unidentified events. The player CSV excludes UNKNOWN rows. Review each unidentified play in `unknown_events.csv` using its timestamped link. For an older game, run `pnpm review "results/$JOB_ID"` locally with Python 3. A skipped part of the game is excluded from totals.

- If the launcher disconnects, the task keeps running. Check ECS before resubmitting. After success, load `.env.aws` as above and use `aws s3 cp "s3://$S3_BUCKET/jobs/$JOB_ID/output/" "results/$JOB_ID/" --recursive` with the original ID.
- If the task stopped early, correct the cause and repeat the live command with the same ID and analysis settings. Completed chunks are reused. Use a fresh ID when changing video, start time, colors, model or chunk settings.
- For a failed launch, check CloudFormation events, the task's stopped reason, secret ARN, iam:PassRole and network access. For Gemini errors check model availability, quota and whether the video is public. See [README](README.md) for overrides and roster format.
- To revert an image, set ECS_TASK_DEFINITION in the shell to a prior active revision ARN with compatible infrastructure. Unset it to return to the generated revision.

### Resume a stopped task

**Retention window** — Run `pnpm run deploy:aws` once to update the worker, its IAM role and the S3 lifecycle rule. The worker tags each new result and checkpoint with `clutchline=job-artifact`. S3 Lifecycle expires matching objects under `jobs/` seven days after each write, rounded up to midnight UTC. Deletion is asynchronous. Existing untagged objects, rosters, published pages and local downloads are unaffected.

Resume within seven days of the earliest checkpoint. Reading a checkpoint does not reset its age. If checkpoints have expired, the worker must repeat missing analysis. Check YouTube Studio before retrying an MP4 upload because an expired media checkpoint can lead to a duplicate upload.

**Run the original `pnpm analyze` command with its original `--job-id`.** This starts a new Fargate task that reads completed chunks from S3. The ECS task ID identifies one attempt. The analysis job ID identifies the saved work across attempts.

#### 1. Check the last attempt

From the project root, use the AWS profile and deployment that launched the game. Paste the task ARN or task ID from the failure message.

```bash
set -a
source .env.aws
set +a
read -r -p "ECS task ARN or ID: " TASK
aws ecs describe-tasks --cluster "$ECS_CLUSTER" --tasks "$TASK" \
  --query 'tasks[0].{status:lastStatus,exit:containers[0].exitCode,reason:stoppedReason}'
pnpm task:logs "$TASK"
```

- If the task is still active, keep monitoring it. A disconnected launcher can leave the worker running. Avoid two active tasks for one job.
- If it stopped with exit code 0, retrieve the results using the download command above. A failed local download does not require another analysis.
- If it stopped early, look for the `failed` and `interrupted` lines. For Gemini HTTP 402 with depleted credits, add funds to the API key's project in [Google AI Studio](https://aistudio.google.com/) before retrying. A credit refill alone requires no redeployment.

#### 2. Recover the job ID and check progress

Copy `job_id` from the worker logs or the original launcher's `Job … → s3://…/jobs/…/output/` line. If the worker was killed before logging it, a recent ECS task can still expose the original ID through its overrides.

```bash
aws ecs describe-tasks --cluster "$ECS_CLUSTER" --tasks "$TASK" \
  --query "tasks[0].overrides.containerOverrides[0].environment[?name=='JOB_ID'].value" \
  --output text
```

Use the same Bash session for the remaining steps. The S3 listing is optional and requires `s3:ListBucket`.

```bash
read -r -p "Original analysis job ID: " JOB_ID
aws s3 ls "s3://$S3_BUCKET/jobs/${JOB_ID:?Missing job ID}/checkpoints/"
```

Each `chunk_*.json` is a saved chunk. The worker can reuse these even if an abrupt stop prevented it from writing `last_interruption.json`. With no saved chunks, it begins at the original start time. A request interrupted before its checkpoint was saved may incur another charge.

#### 3. Relaunch with matching inputs

Keep the original source, team settings, duration, start time, model, FPS, chunk length, overlap and bucket. **Keep `--start-from 00:38` if that was the original value.** Advancing it changes the chunk boundaries. For an MP4, resupply the same file or a fresh signed URL for identical bytes and preserve the original upload or replay options.

If you still have the `game` array from section 4 in this shell and it matches the failed run, execute only this line. Skip the line that generates a new ID.

```bash
pnpm analyze "${game[@]}" --job-id "${JOB_ID:?Missing original job ID}"
```

Otherwise, recall the original command from shell history and add or replace its `--job-id` argument. For example, for an existing YouTube input with a 38-second start, substitute the original URL and team values.

```bash
pnpm analyze "https://www.youtube.com/watch?v=abcdefghijk" \
  --home-team "SJP" --home-color "White" \
  --away-team "EMS" --away-color "Green" \
  --start-from 00:38 --job-id "${JOB_ID:?Missing original job ID}"
```

#### 4. Verify the retry

Use `pnpm task:logs` with the **new** task ARN. A `chunk_complete` entry with `"resumed": true` confirms reuse. The first missing chunk runs normally. After success, check `status` and `chunks_resumed` in the downloaded manifest.

```bash
cat "results/$JOB_ID/job_manifest.json"
```

If you see `Checkpoint configuration mismatch`, restore the original settings or choose a fresh job ID for a separate analysis. Keep the old checkpoints intact.

### Reuse chunks from several failed MP4 jobs

Run this from the deployment directory while the target job is stopped. The local tool reads the results bucket and region from the environment or generated .env.aws. It requires Python 3.11+, boto3, Pydantic 2 and AWS credentials with s3:ListBucket and s3:GetObject. No worker redeployment is required.

```bash
pnpm recover:setup
read -r -p "Failed MP4 job ID to resume: " JOB_ID
settings=(--job-id "$JOB_ID" --home-color White --away-color Green --fps 4 --chunk-seconds 180 --overlap-seconds 15)
pnpm recover "${settings[@]}"
```

Use the original labels, including case, FPS and window settings. The preview reads the target media.json and last_interruption.json and checks every surviving target chunk. It checks other MP4 folders for the same file hash and validates each candidate against its own job ID, video URL, expected analysis configuration, time window and event timestamps. Each missing index is selected at most once. Overlapping retries often add zero new chunks. Jobs without an MP4 hash cannot be matched safely.

If the preview found additional compatible chunks, the following command writes only missing checkpoint objects to the target. It requires s3:PutObject and s3:PutObjectTagging. It leaves donor objects intact, preserves token history and uses conditional writes to prevent overwrites. The seven-day expiration rule applies to imports. If interrupted, rerun the preview.

```bash
pnpm recover "${settings[@]}" --apply
pnpm recover "${settings[@]}"
```

Neither command calls Gemini or starts ECS. Follow the relaunch instructions above with the original target ID to process remaining gaps and generate reports. MP4 site publication may still call Gemini to sample jersey colors. Setting both HOME_HEX and AWAY_HEX skips that optional request.

## 6. Retire the deployment

Stop submitting jobs and wait for active tasks to finish. Record the bucket name, repository URI and task family. Delete the stack through CloudFormation only when ready to remove its networking, roles, cluster and logs. Both S3 buckets, ECR repository, external secret and separately registered task revisions remain. Review and remove those separately when their data is no longer needed. Retained storage and secrets can continue to incur charges.

## MP4 input and public game pages

Redeploy once with `pnpm run deploy:aws`. The stack creates a dedicated private S3 origin and a public HTTPS CloudFront distribution. Allow CloudFront distribution, function and origin access control management. The distribution can take several minutes to deploy. Storage, requests and transfer may incur charges. Only generated pages go in this bucket. The private results bucket holds raw exports and checkpoints.

**Visibility** — Public stats include play descriptions, roster names and links to public and unlisted games. Anyone with site access can share these links. The launcher prints the permanent game address stored in `job_manifest.json`. The domain root and shortcuts such as `/team/green/` and `/player/14/` use a JavaScript redirect to the latest published game. Share `/games/JOB_ID/` for a specific game. Each folder has an index.html. Shared jersey numbers have team anchors. Use a new ID for each game. Set `PUBLISH_SITE=false` to skip publishing future jobs. To withdraw an existing game, remove its games/JOB_ID/ objects and update or remove the root pointer if current. Allow for caching. Deleting the CloudFormation stack removes distribution access and retains both buckets.

### Reuse completed games

Use Python 3.11+ and the original result files. Both event formats work, with JSON preferred. Modern exports require team_box_score.csv to include unattributed points. Legacy box scores containing UNKNOWN rows already include these points. No Gemini call, Fargate task or YouTube visibility change is needed.

```bash
pnpm site "results/$JOB_ID" --home-color White --away-color Green
# Optional public upload with the generated .env.aws and s3:PutObject on the site bucket
python3 -m pip install boto3
pnpm site "results/$JOB_ID" --home-color White --away-color Green --publish "$JOB_ID"
```

### Process an MP4

Enable YouTube Data API v3, set the desktop OAuth client details and run `pnpm youtube:auth` again for upload permission. For analysis without uploading, set `YOUTUBE_AUTO_UPLOAD=false` and skip OAuth. The launcher needs s3:PutObject, s3:DeleteObject and s3:AbortMultipartUpload on the results bucket under ingest/. Ensure the regional Fargate On-Demand quota allows 8 vCPUs. MP4 runs use Linux 1.4.0, 8 vCPUs, 32 GiB RAM and 50 GiB scratch space. YouTube URL runs keep the smaller task size.

```bash
teams=(--home-team SJP --home-color White --away-team EMS --away-color Green --start-from 00:38)
pnpm analyze --video-url "https://example.org/game.mp4" "${teams[@]}" --youtube-title "EMS vs SJP" --youtube-privacy unlisted
# Alternatively use a local file
pnpm analyze --video-file ./game.mp4 "${teams[@]}"
```

Use a direct public IPv4 HTTPS endpoint on port 443. For signed URLs put VIDEO_SOURCE_URL in private .env and omit --video-url to avoid shell history. MAX_VIDEO_SIZE_GB defaults to 40 GiB. The worker retrieves the staged request and optional local video from encrypted S3 storage, deletes inputs and verifies the video with FFprobe. A one-day lifecycle rule covers abandoned inputs. The OAuth refresh token stays local. Restrict access to ingest/ because it can contain temporary links and short-lived access tokens. Long downloads may outlast those tokens. Retry with the same job ID and a fresh source link if needed. Check YouTube Studio before retrying a crash during upload, since a successful upload might precede its checkpoint.

The original MP4 uploads as unlisted by default. YouTube may restrict uploads from unaudited API projects to private. Public stats omit private upload links. FFmpeg creates bounded clips for Gemini independently of YouTube processing. No YouTube download is attempted.

### Jersey colors and shot locations

For MP4 publication the worker sends up to five game frames in one additional Gemini request for jersey patch locations. A median pixel sample from consistent frames sets each team's color. Lighting and compression can shift the measured color. See sampled_jersey_hex and jersey_hex in the manifest. Missing measurements and YouTube-only input use named color defaults. To override, add `--home-hex '#FFFFFF' --away-hex '#07855B'` to analyze or site, or set HOME_HEX and AWAY_HEX in .env for analyze. Providing both overrides skips frame sampling. Background shades are darkened separately for contrast.

MP4 exports add shot_chart.csv and unresolved_shot_locations.csv. To supply reviewed calibration, repeat the same job with `--court-calibration file.json`. Use the manifest source_sha256, a views object keyed by camera view, and a shots object keyed by the shot chart's one-based event_index. Each view needs at least six distinct normalized [image_x,image_y,court_x,court_y] landmarks. Each shot needs view, timestamp, team, event_type and foot [image_x,image_y]. Image coordinates start at top left. Court x runs left to right and y from baseline to half court. Use a new view for any camera movement. Only reviewed points inside the calibrated area with acceptable projection error get coordinates. Others remain blank.

### Timestamped replays without automatic uploads

For a public YouTube source the normal YouTube command already generates replay links. To analyze an MP4 and link to an existing public or unlisted YouTube copy, set YOUTUBE_API_KEY and use the following command after deploying the updated worker.

```bash
YOUTUBE_AUTO_UPLOAD=false pnpm analyze --video-file ./game.mp4 \
  --youtube-replay "https://www.youtube.com/watch?v=naXiSBMTons" \
  --home-team SJP --home-color White --away-team EMS --away-color Green \
  --start-from 00:38
```

Replace the sample ID with the same cut of your recording. You can substitute --video-url with an HTTPS MP4 link for --video-file and its path. The replay option disables uploads for this job and uses only a read-only metadata lookup. No OAuth or visibility change is required. An unlisted link becomes accessible to everyone viewing the published site. Use a new job ID for a new pairing. The worker rejects duration differences over one second. Matching durations cannot rule out edits. Both recordings must start at the same frame and remain synchronized. The --start-from option skips analysis while preserving absolute playback time.
With --start-from 00:38, Watch game opens at 38 seconds. A play six seconds into the first clip opens at 44 seconds. Rebuilding the site reads start_from_seconds from job_manifest.json and preserves the absolute event links.
