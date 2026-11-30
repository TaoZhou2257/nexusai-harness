#!/usr/bin/env bash
#
# Re-queue macOS jobs that GitHub cancelled before a runner was assigned.
#
# A hosted macOS arm64 job (`macos-15`, and `macos-latest` / `macos-26` too)
# is often cancelled after about 15 minutes with no runner and no steps.
# The annotation is "not acquired by Runner". The job never starts, so it
# cannot retry itself. An Ubuntu job runs this after the macOS jobs settle.
#
# Each successful re-run starts a new workflow attempt. GITHUB_RUN_ATTEMPT
# counts those. Past MAX_ATTEMPT this script fails instead of looping.
set -euo pipefail

MAX_ATTEMPT="${MAX_ATTEMPT:-6}"

unacquired_message() {
  [[ "$1" == *"not acquired by Runner"* ]]
}

if [[ "${1:-}" == "--self-check" ]]; then
  unacquired_message "The job was not acquired by Runner of type hosted even after multiple attempts"
  if unacquired_message "The packaged app did not launch"; then
    echo "self-check: a real failure was treated as a missing runner" >&2
    exit 1
  fi
  echo "self-check ok"
  exit 0
fi

: "${GITHUB_REPOSITORY:?}"
: "${GITHUB_RUN_ID:?}"
: "${GITHUB_RUN_ATTEMPT:?}"
: "${GH_TOKEN:?}"

if (( GITHUB_RUN_ATTEMPT > MAX_ATTEMPT )); then
  echo "macOS runner was still not acquired after ${MAX_ATTEMPT} attempts" >&2
  exit 1
fi

mapfile -t candidates < <(
  gh api --paginate \
    "repos/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}/attempts/${GITHUB_RUN_ATTEMPT}/jobs" \
    --jq '.jobs[] | select(.name | startswith("macOS ")) | select((.steps | length) == 0) | .id'
)

rerun=0
failed=0
for id in "${candidates[@]+"${candidates[@]}"}"; do
  annotations="$(gh api "repos/${GITHUB_REPOSITORY}/check-runs/${id}/annotations" --jq '[.[].message] | join("\n")')"
  if ! unacquired_message "$annotations"; then
    echo "macOS job ${id} never started, but not because a runner was missing; leaving it"
    continue
  fi
  echo "re-queue macOS job ${id}: runner was not acquired"
  if gh api --method POST \
    -H "Accept: application/vnd.github+json" \
    "repos/${GITHUB_REPOSITORY}/actions/jobs/${id}/rerun" \
    --silent; then
    rerun=$((rerun + 1))
  else
    echo "could not re-queue macOS job ${id}" >&2
    failed=$((failed + 1))
  fi
done

if (( rerun == 0 && failed > 0 )); then
  exit 1
fi
if (( rerun == 0 )); then
  echo "no macOS job is waiting on a runner"
fi
