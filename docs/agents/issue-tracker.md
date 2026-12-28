# Issue tracker

Engineering tickets for SchemesSG live in GitHub Issues. Use `gh` from a
checkout of `bettersg/SchemesSG_v3`. Triage uses the
[existing label mapping](triage-labels.md).

PRs as a request surface: no.

- Read tickets with `gh issue view <number> --comments` and find them with
  `gh issue list` and its label and state filters.
- When asked to publish a ticket or spec, use `gh issue create --body-file`.
- For parent issues, use native sub-issues with
  `gh issue edit <parent> --add-sub-issue <child>`. Record blockers with
  `gh issue edit <child> --add-blocked-by <blocker>`.

## Wayfinding operations

- Keep the map in a parent issue labeled `wayfinder:map` and decisions in its
  sub-issues. When setting up a wayfinding map, check that the map and ticket
  type labels exist before applying them.
- Find open children whose blockers are closed and that have no assignee.
  Inspect `gh issue view <number> --json assignees,blockedBy` to check.
- Claim a child by assigning it to yourself. Record the decision in the child
  before closing it and link the decision from the map.
