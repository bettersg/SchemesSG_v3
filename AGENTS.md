# SchemesSG v3

Read `backend/AGENTS.md` or `frontend/AGENTS.md` when working in that directory.
The colocated `CLAUDE.md` files link to these instruction sources.

## Worktree and delivery

- Create a task worktree with `scripts/worktree-create.sh <branch> [path]` and run
  `scripts/worktree-preflight.sh` there before editing or committing. Use the
  shared checkout for read-only work.
- Base normal work on `origin/stg`. Use `--hotfix` only for an approved fix based
  on `origin/main`. Promote `stg` to `main` separately for production.
  Write imperative, one-line Conventional Commits without co-author
  or signature trailers.
- Push the verified change and open a PR to `stg` with
  `pull_request_template.md`. Leave review and merge to the user. Remove the
  worktree from another checkout when its PR closes or merges. Use
  `scripts/worktree-lifecycle.sh` for removal and moved-worktree diagnostics.
- Define observable acceptance criteria. Follow `docs/verification.md` and
  record results, skipped checks and risks in the PR. Cite the relevant file
  and rule when an instruction blocks completion.
- Keep credentials and production data out of git. Use only `schemessg-v3-dev`
  for credentialed smoke. Check `.github/CODEOWNERS` before changing harness,
  CI, dependency, deployment or secret boundaries.

## References by task

- For architecture, product or UI design, read `DESIGN.md`, `PRODUCT.md` and
  relevant accepted decisions in `docs/adr/`. Impeccable reads both project files.
- Read `docs/data-changes.md` before changing scheme data.
- Use `GLOSSARY.md` for domain terms.
- For user-facing copy and translations, use the relevant playbook from
  `skills/README.md`.
