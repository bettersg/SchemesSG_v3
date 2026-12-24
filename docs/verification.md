# Change verification

The required secretless checks run in
[PR Quality](../.github/workflows/pr-quality.yml). Reproduce its commands with
the checked-in npm and uv lockfiles. For harness changes, run
`./scripts/test-harness.sh` and verify instruction discovery in fresh sessions.

## Test impact

For each observable change, identify the focused regression test and the
behavior it exercises. For fixes, capture the failure before and the same
scenario passing after when practical. For a documentation or mechanical
change, record why a test is unnecessary and give the substitute evidence.

Exercise changed UI in a browser. Verify real Firebase or search wiring with
the [development search smoke](smoke-testing.md) for API, auth, streaming,
runtime configuration or cross-stack changes that affect that wiring.

## Evidence

Record the worktree and base, exact commands, results, durations, acceptance
criteria and checks skipped in the [pull request](../pull_request_template.md).
Capture visible behavior at the merge base and PR tip. Attach images and traces
to the PR. See `gh pr edit --help` for `--attach`.
