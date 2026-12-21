# Linter, hooks and setup

Plan from 2026-12-21, second edition after an independent review the same day. Not built yet. The rules it enforces: [rules](../spec/rules.md).

## Goal

One tool that any project can adopt in an afternoon. It checks the machine-checkable forms of the rules on every commit and gives an existing project a way to adopt the rules gradually.

Non-goals: checking the meaning of prose; running project tests; replacing project-specific architecture checks (those plug in, see below).

## Form

- One Python file, standard library only, Python 3.9 or later. It runs wherever `python3` exists: on a developer machine, in a disposable container, in a coding agent's sandbox. No installation and no network access.
- The file is **copied into each project** as `tools/docs-warden/warden.py`, with a version line at the top. `warden.py update` replaces it with a newer version from this repository.
- Project settings live in `docs-warden.json` at the repository root.
- Project plugins are Python files in `tools/docs-warden/plugins/`. A plugin can define:
  - named **sources** for list, value and generated-block markers;
  - extra **checks** with the signature `check(ctx, report)`.

**Why a copy and not a package.** A package or the pre-commit framework needs an installed tool on every machine and in every new container, and a download on first run. A copy works in a fresh clone with nothing else. The price is updating copies with `update`, which is acceptable for a file that changes rarely.

## What it reads

- **On commit (`--staged`)** the linter reads the staged version. The file list comes from `git ls-files --stage`, and file contents come from `git cat-file --batch`. Documents, link targets, configuration, markers and the baseline all come from the same staged version.
  - Unfinished changes by someone else in the working tree neither block the commit nor hide a broken one.
  - A change staged in one file with its document fix left unstaged is caught.
- **In the project test command (default mode)** it reads the working tree, through the same file list from git plus untracked files that are not ignored.
- It never walks the file system blindly. Build output, dependencies and editor caches are invisible because git does not track them. Binary files are never read; only their existence and paths matter.

**Target:** under one second for a typical commit, measured on a developer machine and inside a container with the repository mounted from the host.

## Commands

| Command | What it does |
|---|---|
| `warden.py` | check the working tree; exit code 1 on errors |
| `warden.py --staged --quiet` | check the staged version, print errors only (used by the hook) |
| `warden.py --report` | report-only mode for adopting: print every violation grouped by check, never fail |
| `warden.py --accept-baseline` | write the current violations of enabled checks to the baseline; only allowed to remove entries, or to add entries during adoption with `--adopting` |
| `warden.py generate` | rewrite generated blocks from their sources |
| `warden.py assets` | list unused assets; `--delete` removes them with `git rm` |
| `warden.py rename-map <map.json>` | rewrite links in documents, code, configuration and agent instructions by a map of old and new paths, and move baseline entries with them |
| `warden.py reanchor` | move line numbers of `File:line → Symbol` references to where the symbol now stands, carrying them through `git diff`; references whose symbol is gone are only reported |
| `warden.py init` | create the genre folders, `docs/README.md` from the template, `docs-warden.json`, the hook shims and the agent snippet |
| `warden.py install-hooks` | install the hook shims (below) |
| `warden.py update` | replace the copy with the latest version from this repository |

## Checks

Each check can be turned on separately in the settings. An error names the file and line, what is wrong and what to do.

1. **Links between documents.** Every Markdown link and image in a tracked `*.md` file resolves to an existing file, folder or heading anchor. The supported Markdown is defined below and covered by tests.
2. **References from code to documents.** `docs/<path>.md` and `docs/<path>.md#anchor` in code, configuration and scripts resolve. `docs/<path>.md §N` is supported only if the project enables it while it migrates to anchors.
3. **References from documents to code.** Only the two contract forms of the rules (§6.1): Markdown links and backticked paths from the repository root. Line references in current documents follow `path:line → Symbol`, and the symbol must stand within ±3 lines. Reports are not checked for code references; their links should be permalinks to a commit.
4. **Values under markers.** `lint:list` compares sets and rejects duplicates. `lint:value` compares one value. Generated blocks must equal their fresh rendering. Sources:
   - `src=<file> re=<expression>` with optional `in=<expression>` to narrow the search to part of the file;
   - `json=<file>:<path>` with `[*]` for arrays, and an optional filter, for example `where=identity.disabled!=true`;
   - `source=<name>` for a named source from a project plugin.
5. **Genre rules.**
   - Spec headings do not match the configured forbidden patterns.
   - Spec bodies do not link to `plans/` or `attic/`; plans may be linked only in a `Related plans` section.
   - Nothing outside `attic/` links into it.
   - Report file names start with a date.
6. **Reachability.** Every document outside `attic/` and `assets/` is reachable from `docs/README.md` through links in index files.
7. **Unused assets.** Every file in the asset folders is used, as defined in the rules (§7): linked from a document outside `attic/`, named by path in tracked code or configuration, or inside a folder declared with an owner that exists. Symbolic links are followed both ways.
8. **Local results.** Links to files that git ignores (local test logs, measurement tables) are allowed only in `reports/` and `research/`. They are counted and listed at the end, never reported as broken.
9. **Baseline.** Known violations are stored in `tools/docs-warden/baseline.json` one by one, with the check, the file and a fingerprint of the offending text (not the line number). A violation not in the baseline is an error. A baseline entry that no longer matches anything is also an error until it is removed, so improvements are kept. The staged baseline is compared with the one in `HEAD`: entries may only disappear, except in a commit made with `--adopting`.
10. **Honest summary.** At the end, the run prints how many references of each kind it checked, and lists those it could not check (other repositories, local results).

### Supported Markdown

- Inline links and images `[text](target)`, reference links `[text][id]` with their definitions, and HTML `href` and `src` attributes in Markdown files.
- Nothing inside fenced code blocks or inline code is a link.
- Targets are URL-decoded and resolved relative to the document. Folder targets are allowed. Case must match exactly, as on Linux, even on macOS.
- Heading anchors follow GitHub: lower case, punctuation removed, spaces turned into hyphens, letters of any script kept, duplicate headings numbered `-1`, `-2`.
- `#L123` anchors into source files are line links and follow the rules of check 3.

## Settings

```json
{
  "docs": "docs",
  "genres": ["spec", "guides", "plans", "reports", "research", "attic", "assets"],
  "extraFolders": ["marketing"],
  "assetFolders": ["docs/assets"],
  "assetOwners": {
    "docs/assets/science/icons/": "docs/assets/science/build.py"
  },
  "codeRoots": ["src", "server", "client/Assets", "configs", "tools"],
  "sectionRefs": true,
  "specHeadingForbidden": ["\\b20\\d\\d-\\d\\d-\\d\\d\\b", "\\bM\\d+(\\.\\d+)?\\b", "Proposal", "Decision"],
  "reportNamePattern": "^\\d{4}-\\d{2}-\\d{2}-",
  "enabled": ["links", "codeToDocs", "values", "reachability"]
}
```

## Hooks

- `install-hooks` writes small shims into `.git/hooks/pre-commit` and `.git/hooks/pre-merge-commit`. Each shim only calls `python3 tools/docs-warden/warden.py --staged --quiet`. The logic stays versioned in the repository; the shims never change.
- The installer does not set `core.hooksPath` and does not touch other hooks, so Git LFS hooks keep working. If a `pre-commit` hook already exists, the installer chains it: the old hook runs first, then the linter.
- A container that mounts the repository from the host sees the same `.git/hooks`, so one installation covers both.
- `git commit --no-verify` bypasses the hook. The project's test command calls the linter first, before slower tests. A team that needs a hard guarantee on the main branch adds the same command to CI or a server-side check.

## Tests

The repository carries small fixture projects, and each test runs the linter on one and compares the output. Scenarios:

- broken links, anchors in other scripts, duplicate headings, links inside code that must be ignored;
- a reference from code to a deleted heading;
- a list that differs from its JSON source, a duplicate in a list, a disabled entry, a value that changed in one game mode only;
- a stale generated block;
- a renamed RPC or configuration path named in a document;
- a staged change with its document fix left unstaged, and the opposite: someone else's unstaged mess that must not block the commit;
- a document renamed with an old violation that must move with it in the baseline;
- one old violation fixed and a new one added in the same commit;
- a deleted document whose assets stay behind; an asset used only through a symbolic link; a folder with an owner that was deleted;
- a source file deleted after a report linked to it;
- a fresh clone without local results.

## Order of work

1. Core with checks 1–10, the staged mode, settings, plugins, tests on fixtures.
2. `install-hooks`, `generate`, `assets`, `rename-map`.
3. First adopter: a Unity and .NET game project with about a hundred documents in one folder, a JSON game configuration and protobuf contracts. It starts with `--report` on a fixed commit and adopts the rules by [§11 of the rules](../spec/rules.md#11-adopting-the-rules-in-an-existing-project).
4. Second adopter: a project that already has an in-house linter of this kind. Its general checks are replaced by the core; its own checks (assembly boundaries, UI strings, file size) become plugins.
5. `reanchor`, `init`, `update`.

The core is general enough when both adopters run on it without special cases in the core.

## Open questions

1. Settings format: JSON (works on any Python 3) or TOML (needs Python 3.11 for `tomllib`)?
2. Language of messages: English only, or messages and default patterns per language?
