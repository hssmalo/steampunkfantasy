# Agent Guidance

**SteamPunkFantasy (spf)** is a tabletop hex-based wargame army management tool.
It reads information about races from TOML files in `races/` and
validates/displays them.

## Detailed guides

- **[`docs/agents/workflow.md`](docs/agents/workflow.md)** — implementation
  workflow: scratch-folder plans, TDD in a separate worktree, commit-per-cycle,
  source-comment style, and PR handling.
- **[`docs/agents/cli.md`](docs/agents/cli.md)** — using the `spf` CLI to inspect
  units, models, and equipment (and the legacy-TOML caveat).
- **[`docs/agents/quality-gates.md`](docs/agents/quality-gates.md)** — the `just`
  recipes for formatting, linting, type-checking, spell-checking, and tests. Run
  `just check` before committing.
- **[`docs/agents/game-data-changes.md`](docs/agents/game-data-changes.md)** —
  editing anything that changes printed output (`races/`, `armies/`, `rules/`,
  `templates/`): take a Golden, read the diff, one judgment per commit, and
  when an edit earns a Changelog line.
- **[`docs/agents/testing.md`](docs/agents/testing.md)** — what the tests are
  for: no test may break on a rules-data edit, no assertions on production
  template content, synthetic fixtures, and on-demand goldens.

- **[`docs/agents/async-grilling.md`](docs/agents/async-grilling.md)** — a
  grilling run on a GitHub issue: questions posted as issue comments, answered
  there, and resumed by later sessions. Only on request: a grilling is held
  in the chat by default, even when it is about an issue.

## Agent skills

### Issue tracker

Issues are tracked as GitHub issues on `hssmalo/steampunkfantasy` via the `gh`
CLI; external PRs are not a triage surface. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles map 1:1 to same-named labels. See
`docs/agents/triage-labels.md`.

### Domain docs

Single-context repo (`GLOSSARY.md` + `docs/adr/` at the root, created lazily).
See `docs/agents/domain.md`.
