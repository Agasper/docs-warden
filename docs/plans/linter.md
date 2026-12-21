# Linter, hooks and setup

Plan from 2026-12-21. Not built yet. The rules it enforces: [rules](../spec/rules.md).

## Goal

One tool that any project can adopt in minutes. It checks the machine-checkable forms of the rules on every commit, and it gives an existing project a way to adopt the rules gradually.

Non-goals: checking the meaning of prose; running project tests; replacing project-specific architecture checks (those plug in, see below).

## Form

- One Python file, standard library only, Python 3.9 or later. It runs wherever `python3` exists: on a developer machine, in a disposable container, in a coding agent's sandbox. No installation and no network access.
- The file is **copied into each project** as `tools/docs-warden/warden.py`, with a version line at the top. `warden.py update` replaces it with a newer version from this repository.
- Project settings live in `docs-warden.json` at the repository root.
- Project-specific checks are Python files in `tools/docs-warden/checks/`. Each defines `check(ctx, report)`. The core loads them after its own checks.

**Why a copy and not a package.** A package or the pre-commit framework needs an installed tool on every machine and in every new container, and a download on first run. A copy works in a fresh clone with nothing else. The price is updating copies by hand with `update`, which is acceptable for a file that changes rarely.

## Commands

| Command | What it does |
|---|---|
| `warden.py` | run all checks; exit code 1 on errors |
| `warden.py --quiet` | print errors only (used by the hook) |
| `warden.py --lower-baseline` | lower baseline counters to the current counts; never raises them |
| `warden.py reanchor` | move line numbers of `File:line → Symbol` references to where the symbol now stands, carrying them through `git diff`; references whose symbol is gone are only reported |
| `warden.py init` | create the genre folders, `docs/README.md` from the template, `docs-warden.json`, the hooks, and the agent snippet to paste into `CLAUDE.md` / `AGENTS.md` |
| `warden.py install-hooks` | install `.githooks/` and set `core.hooksPath` |
| `warden.py update` | replace the copy with the latest version from this repository |

## Checks

All checks block the commit. Each error names the file and line, what is wrong, and what to do.

1. **Links between documents.** Every relative link and heading anchor in `*.md` files of the repository resolves. Excluded: `docs/attic/` and directories listed in settings (build output, dependencies). Anchors follow GitHub's heading slug rules, including non-Latin text.
2. **References from code to documents.** `docs/<path>.md`, `docs/<path>.md#anchor` and, if enabled, `docs/<path>.md §N` in code, configuration and scripts resolve to an existing file and heading.
3. **References from documents to code.** Paths in backticks with configured extensions exist. Line references follow `File:line → Symbol`; the symbol must stand within ±3 lines. A bare line number is an error. References to other repositories are counted and listed.
4. **Lists under `lint:list`.** The set of names under the marker equals the set from the source. Sources:
   - `src=<file> re=<expression>` with optional `in=<expression>` to narrow the search to part of the file;
   - `json=<file>:<path>` with `[*]` for arrays, for example `json=configs/config.json:general.technologies[*].identity.key`, with an optional filter `where=<field>!=true`.
5. **Genre rules.** Spec headings do not match the configured forbidden patterns (dates, milestone numbers, "Proposal", "Decision"). The spec does not link to `plans/` or `attic/`. Report file names start with a date.
6. **Index.** Every document outside `attic/` and `assets/` is linked from `docs/README.md`.
7. **Baseline (ratchet).** Existing violations of checks 1, 5 and 6 are recorded in `tools/docs-warden/baseline.json` with exact counts per file. A count that goes up is an error. A count that goes down without `--lower-baseline` is also an error, so every improvement is recorded and cannot slip back.
8. **Honest summary.** At the end, the run prints how many references it checked and lists those it could not check.

## Settings

```json
{
  "docs": "docs",
  "genres": ["spec", "plans", "reports", "research", "attic", "assets"],
  "extraGenres": ["marketing"],
  "codeRoots": ["src", "server", "client/Assets", "configs", "tools"],
  "exclude": ["**/obj/**", "**/bin/**", "**/Library/**", "**/node_modules/**"],
  "codeExtensions": [".cs", ".proto", ".asmdef", ".csproj", ".uxml", ".uss", ".py", ".json"],
  "sectionRefs": true,
  "specHeadingForbidden": ["\\b20\\d\\d-\\d\\d-\\d\\d\\b", "\\bM\\d+(\\.\\d+)?\\b", "Proposal", "Decision"],
  "reportNamePattern": "^\\d{4}-\\d{2}-\\d{2}-"
}
```

## Hooks

- `.githooks/` lives in the repository, so the hook is versioned and reaches every clone. `install-hooks` sets `git config core.hooksPath .githooks` once per clone.
- Setting `core.hooksPath` turns off the hooks in `.git/hooks/`. If the repository uses Git LFS, `install-hooks` writes the four standard LFS hooks (`post-checkout`, `post-commit`, `post-merge`, `pre-push`) into `.githooks/` as well; without them LFS would silently stop working. Other existing hooks are copied, and the installer reports each one.
- The pre-commit hook runs only fast static checks. Tests stay in the project's test command.
- `git commit --no-verify` bypasses the hook. The project's test command runs the same checks, so a bypass is caught later.

## Tests

The repository carries small fixture projects: broken links and anchors, a moved line reference, a list that differs from its JSON source, a forbidden spec heading, a missing index entry, a baseline that went up and one that went down. Each test runs the linter on a fixture and compares the output.

## Order of work

1. Core with checks 1–8, settings, `--lower-baseline`, tests on fixtures.
2. `install-hooks` with the LFS hooks.
3. First adopter: a Unity and .NET game project with about a hundred documents in one folder, a JSON game configuration and protobuf contracts. It adopts the rules by [§10 of the rules](../spec/rules.md#10-adopting-the-rules-in-an-existing-project).
4. Second adopter: a project that already has an in-house linter of this kind. Its general checks are replaced by the core; its own checks (assembly boundaries, UI strings, file size) become plugins.
5. `reanchor`, `init`, `update`.

The core is general enough when both adopters run on it without special cases in the core.

## Open questions

1. Settings format: JSON (works on any Python 3) or TOML (needs Python 3.11 for `tomllib`)?
2. Should `§N` section references from code be supported, or should projects move to heading anchors?
3. Language of messages: English only, or messages and default patterns per language?
