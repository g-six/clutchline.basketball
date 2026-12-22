#!/usr/bin/env bash
set -euo pipefail

image="$IMAGE_REPOSITORY:$IMAGE_TAG"
registry="${IMAGE_REPOSITORY%%/*}"
export DOCKER_BUILDKIT=1

docker build --platform linux/amd64 \
  -t "$image" .
chmod 755 tests
chmod 644 tests/*.py
docker run --rm --network none --platform linux/amd64 \
  -v "$PWD/tests:/app/tests:ro" --entrypoint python "$image" \
  -m unittest discover -s tests

aws ecr get-login-password --region "$AWS_DEFAULT_REGION" |
  docker login --username AWS --password-stdin "$registry"
docker push "$image"

if [[ "${BUILD_GPU:-false}" == true ]]; then
  docker build --platform linux/amd64 --build-arg WORKER="$image" \
    -f deploy/Gpu.Dockerfile -t "$image-gpu" .
  docker run --rm --network none -v "$PWD/tests:/app/tests:ro" --entrypoint python "$image-gpu" -m unittest discover -s tests -p test_spot.py
  docker push "$image-gpu"
fi
