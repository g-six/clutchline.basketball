#!/usr/bin/env python3
"""Preview with python3 cleanup-singapore.py. Add --apply to delete."""

import argparse
import json
import subprocess

REGION = "ap-southeast-1"
ACCOUNT = "057631392837"
NAME = "clutchline-basketball"
STACK = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{NAME}/f975b780-fdb7-11f1-8b01-02ffe97c49e3"
TYPES = {
    "Results": "AWS::S3::Bucket",
    "SiteBucket": "AWS::S3::Bucket",
    "Repository": "AWS::ECR::Repository",
    "GeminiSecret": "AWS::SecretsManager::Secret",
}


def aws(*args, missing=None):
    p = subprocess.run(
        ["aws", *args, "--region", REGION, "--output", "json", "--no-cli-pager"],
        capture_output=True,
        text=True,
    )
    if p.returncode:
        if missing and f"({missing})" in p.stderr:
            return None
        raise SystemExit(p.stderr.strip())
    return json.loads(p.stdout or "{}")


def check(ok, reason):
    if not ok:
        raise SystemExit(reason)


def inventory():
    check(aws("sts", "get-caller-identity")["Account"] == ACCOUNT, "Wrong AWS account")
    stack = aws("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"][0]
    check(
        stack["StackId"] == STACK and stack["StackStatus"] == "DELETE_COMPLETE",
        "Singapore stack must be DELETE_COMPLETE first",
    )
    resources = aws("cloudformation", "list-stack-resources", "--stack-name", STACK)
    ids = {}
    for r in resources["StackResourceSummaries"]:
        key = r["LogicalResourceId"]
        if key in TYPES:
            check(
                r["ResourceType"] == TYPES[key]
                and r["ResourceStatus"] == "DELETE_SKIPPED",
                f"Unexpected stack record for {key}",
            )
            ids[key] = r["PhysicalResourceId"]
    check(
        ids.get("Results") == "clutchline-basketball-results-rc2xqvnhcvew"
        and ids.get("SiteBucket")
        and ids.get("Repository"),
        "Missing or unexpected stack resources",
    )
    return ids


def cleanup(apply):
    ids = inventory()
    print("Singapore", ACCOUNT, "DELETE" if apply else "PREVIEW", flush=True)
    buckets = []
    for key in ["Results", "SiteBucket"]:
        bucket = ids[key]
        args = ["--bucket", bucket, "--expected-bucket-owner", ACCOUNT]
        location = aws("s3api", "get-bucket-location", *args, missing="NoSuchBucket")
        if location is None:
            print("Already absent", bucket)
            continue
        check(location["LocationConstraint"] == REGION, "Wrong bucket region")
        objects = aws("s3api", "list-object-versions", *args)
        versions = [
            {"Key": o["Key"], "VersionId": o["VersionId"]}
            for field in ("Versions", "DeleteMarkers")
            for o in objects.get(field, [])
        ]
        uploads = aws("s3api", "list-multipart-uploads", *args).get("Uploads", [])
        print(
            bucket,
            len(versions),
            "object versions and markers,",
            len(uploads),
            "unfinished uploads",
        )
        buckets.append((args, versions, uploads))
    repo = ids["Repository"]
    ecr = aws(
        "ecr",
        "describe-repositories",
        "--repository-names",
        repo,
        missing="RepositoryNotFoundException",
    )
    print("ECR", repo, "including all images" if ecr else "already absent")
    image = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{repo}"
    revisions = []
    for status in ("ACTIVE", "INACTIVE"):
        arns = aws(
            "ecs", "list-task-definitions", "--family-prefix", NAME, "--status", status
        )
        for arn in arns.get("taskDefinitionArns", []):
            if not arn.startswith(
                f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{NAME}:"
            ):
                continue
            task = aws("ecs", "describe-task-definition", "--task-definition", arn)[
                "taskDefinition"
            ]
            if any(
                c["image"].startswith((image + ":", image + "@"))
                for c in task["containerDefinitions"]
            ):
                revisions.append((arn, status))
                print("ECS", arn, status)
    secret = ids.get("GeminiSecret")
    if secret:
        check(
            secret.startswith(f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:"),
            "Unexpected secret ARN",
        )
        info = aws(
            "secretsmanager",
            "describe-secret",
            "--secret-id",
            secret,
            missing="ResourceNotFoundException",
        )
        if not info or info.get("DeletedDate"):
            print("Managed secret absent or pending deletion")
            secret = None
        else:
            check(
                not info.get("ReplicationStatus"),
                "Replicated secret requires separate review",
            )
            print("Managed secret", secret, "7-day recovery window")
    if not apply:
        print("No changes made. Add --apply to delete these resources.")
        return
    for args, versions, uploads in buckets:
        for upload in uploads:
            aws(
                "s3api",
                "abort-multipart-upload",
                *args,
                "--key",
                upload["Key"],
                "--upload-id",
                upload["UploadId"],
            )
        for i in range(0, len(versions), 10):
            payload = json.dumps(
                {"Objects": versions[i : i + 10], "Quiet": True}, ensure_ascii=False
            )
            result = aws("s3api", "delete-objects", *args, "--delete", payload)
            check(not result.get("Errors"), str(result.get("Errors")))
        aws("s3api", "delete-bucket", *args)
        print("Removed", args[1])
    for arn, status in revisions:
        if status == "ACTIVE":
            aws("ecs", "deregister-task-definition", "--task-definition", arn)
        result = aws("ecs", "delete-task-definitions", "--task-definitions", arn)
        check(not result.get("failures"), str(result.get("failures")))
        print("Deletion requested", arn)
    if ecr:
        aws("ecr", "delete-repository", "--repository-name", repo, "--force")
        print("Removed", repo)
    if secret:
        result = aws(
            "secretsmanager",
            "delete-secret",
            "--secret-id",
            secret,
            "--recovery-window-in-days",
            "7",
        )
        print("Managed secret scheduled for deletion", result["DeletionDate"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--apply", action="store_true")
    cleanup(parser.parse_args().apply)
