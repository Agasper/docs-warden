# docs-warden

Rules for keeping a project's documentation easy to search and true to the code, and a linter that checks them on every commit.

Written for projects where people and coding agents (Claude Code, Codex) write the documentation together and it grows faster than anyone can reread it.

The linter (0.3.0) implements the checks below for rules 0.2. Its [rename-map command](docs/spec/linter.md#moving-files-with-rename-map) moves files and updates references and baseline entries.

## The idea in one table

Every text answers one question, and the question decides its folder inside `docs/`:

| Folder | Answers |
|---|---|
| `spec/` | How does it work now, and why this way? Only what is in force in the main branch. |
| `guides/` | How do I do this? Procedures and methods. |
| `plans/` | What are we going to build or rebuild, and how? |
| `reports/` | What did we do and check, and what came of it? |
| `research/` | How do others solve this, and what fits us? |
| `attic/` | Side material worth keeping but not maintained. |
| `assets/` | Images, mockups, data and scripts that documents use. |

Main rules:

- **The spec holds only what is in force.** Plans and history stay out.
- **A decision sits inside its rule,** written as problem → rule → why.
- **Values the code owns are never copied by hand.** Lists, values and tables in documents are checked against their source or generated from it.
- **Finishing work means retelling the plan into the spec.** Steps and measurements go to a dated report.
- **Deleting a document deletes its assets.** An asset nobody uses is an error.

## What the machine checks

On every commit, on the staged version:

- links between documents, and between documents and code;
- lists, values and generated tables against the code or configuration they repeat;
- spec headings without dates or milestone numbers;
- every document reachable from the index;
- no unused assets.

Old violations in an existing project are recorded one by one and may only go away.

It does not check the meaning of prose. That stays with people and agents.

## Documents

- [Rules](docs/spec/rules.md): the full rules with the reasons behind each.
- [Linter](docs/spec/linter.md): what `warden.py` reads, its checks, baseline, settings, plugins and hooks.
- [Linter plan](docs/plans/linter.md): what is left to build.
- [Report on the linter core](docs/reports/2026-12-21-linter-core.md): tests and the first run on a real project.
- [Review and version 0.2.0](docs/reports/2026-12-21-linter-review.md): what two independent reviews found and what was fixed.
- [File moves in version 0.3.0](docs/reports/2026-12-21-rename-map.md) covers the migration tests.
- [Approaches considered](docs/research/approaches.md): measurements in two projects, OpenSpec, ADR, Diátaxis, status fields, hook frameworks, and why each was taken or not.

## Using it

Python 3.9 or later and git 2.24 or later; nothing to install.

**Trust.** The linter imports the project's plugins from `tools/docs-warden/plugins/` and runs them with your rights. Run it only on repositories you trust, or pass `--no-plugins`.

1. Copy `warden.py` into your project as `tools/docs-warden/warden.py`.
2. Copy the [index template](templates/docs/README.md) to `docs/README.md`. For every folder you keep, create its `README.md`; remove the rows of folders you do not have. Add the [agent snippet](templates/AGENTS-snippet.md) to `AGENTS.md` and `CLAUDE.md`.
3. Add `docs-warden.json` at the repository root if the defaults do not fit; every setting is listed in [the linter spec](docs/spec/linter.md#settings).
4. See what is there: `python3 tools/docs-warden/warden.py --report`.
5. In an existing project, record the old violations once with `python3 tools/docs-warden/warden.py --accept-baseline --adopting`, and commit with `DOCS_WARDEN_ADOPTING=1`. Then follow [adopting the rules](docs/spec/rules.md#11-adopting-the-rules-in-an-existing-project). In a new project, fix what the report shows until `python3 tools/docs-warden/warden.py` passes.
6. Install the hook: `python3 tools/docs-warden/warden.py install-hooks`.
   - Existing hooks, including Git LFS, keep working.
   - Branches without the linter can still commit.
   - If your hooks live in a folder shared by several repositories (`core.hooksPath`), the command refuses; call `python3 tools/docs-warden/warden.py --staged --quiet` from your hook manager instead.

Tests: `python3 -m unittest discover -s tests`.

## License

[MIT](LICENSE)
