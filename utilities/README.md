# Recover MP4 checkpoints across failed jobs

Use [recover.pyz](recover.pyz) when several job IDs processed the same MP4. Pick one stopped, incomplete job as the **target**. The utility looks for compatible chunks in the other jobs in the same S3 results bucket. Recovery runs locally without Gemini, ECS or a new deployment. Normal S3 request charges apply.

If every attempt used the same job ID, [resume the original analysis](../PIPELINE.md#resume-a-stopped-task) directly. The worker already reuses that job's checkpoints.

## 1. Set up once

Run from the repository root in Bash on Linux or macOS with pnpm and Python 3.11+ installed.

```bash
pnpm recover:setup
```

This installs boto3 and Pydantic in `utilities/.venv`. The scripts use that environment automatically. Use the AWS profile for the original deployment. The utility reads `S3_BUCKET` and `AWS_DEFAULT_REGION` from the shell or the generated `.env.aws` file. Shell values take precedence.

Scanning requires `s3:ListBucket` on the results bucket and `s3:GetObject` on job checkpoints. Applying also requires `s3:PutObject` and `s3:PutObjectTagging` on the target checkpoint prefix. Use credentials with the corresponding KMS permissions if applicable.

## 2. Preview compatible chunks

Keep the target stopped throughout recovery. Use the analysis job ID printed in the original launcher's S3 path. An ECS task ID identifies only one attempt. The target needs both `checkpoints/media.json` and `checkpoints/last_interruption.json`. A job with a completion manifest is excluded as a target.

Use the original jersey labels including capitalization, frame rate, chunk length and overlap. Run the following commands in the same Bash session.

```bash
read -r -p "Target analysis job ID: " JOB_ID
settings=(
  --job-id "${JOB_ID:?Missing job ID}"
  --home-color White --away-color Green
  --fps 4 --chunk-seconds 180 --overlap-seconds 15
)
pnpm recover:scan "${settings[@]}"
```

The scan reads the original start time, duration and model from the target. It checks the MP4 hash, job-specific configuration fingerprint, clip boundaries and event timestamps. It counts each missing index at most once. Jobs without MP4 metadata are skipped.

Compare **verified in target** with **Reusable**. The first count is already saved. The second includes proposed imports. If they match, skip the import. Several failed attempts may all cover the same opening minutes.

## 3. Import missing chunks

```bash
pnpm recover:apply "${settings[@]}"
```

This rescans S3 and writes compatible missing chunks to the target with its fingerprint. Conditional writes prevent overwrites. Source files stay untouched. If interrupted, scan again before retrying. Imported checkpoints follow the managed bucket's seven-day expiration rule once deployed. Reading existing checkpoints does not extend their lifetime.

## 4. Verify and resume

```bash
pnpm recover:verify "${settings[@]}"
```

Verification repeats the read-only scan. Confirm that **verified in target** now matches the previous **Reusable** count. The **still missing** count shows how many chunks still need analysis. A successful scan can report gaps.

Rerun the original `pnpm analyze` command with `--job-id "$JOB_ID"` and unchanged inputs, including `--start-from`. Only the analysis command launches Fargate. It processes missing chunks and generates the final reports. Even with full coverage, site generation may call Gemini for jersey sampling unless both hex colors are supplied.

`pnpm recover` is an alias for the default preview. Only use the `--apply` flag when you intend to write checkpoints.

## Singapore cleanup

Use AWS CLI v2 and Python 3 from the repository root. Run `pnpm cleanup:singapore` to preview the retained resources of the original Singapore stack after CloudFormation reports DELETE_COMPLETE. The script checks the account, stack ID and region. Deleted stack records are generally available for 90 days.

**Permanent deletion:** `pnpm cleanup:singapore --apply` removes both buckets and their contents, including checkpoints and published games, the ECR repository and its images, and matching ECS task revisions. It schedules the stack-managed Gemini secret for deletion with a seven-day recovery window. Run the preview again to check remaining resources.
