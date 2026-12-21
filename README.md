# docs-warden

Rules for keeping a project's documentation easy to search and true to the code, and (planned) a linter that checks them on every commit.

Written for projects where people and coding agents (Claude Code, Codex) write the documentation together and it grows faster than anyone can reread it.

**Status:** draft 0.2. The rules are in use; the linter is planned and not built yet.

## The idea in one table

Every text answers one question, and the question decides the folder:

| Folder | Answers |
|---|---|
| `docs/spec/` | How does it work now, and why this way? Only what is in force in the main branch. |
| `docs/guides/` | How do I do this? Procedures and methods. |
| `docs/plans/` | What are we going to build or rebuild, and how? |
| `docs/reports/` | What did we do and check, and what came of it? |
| `docs/research/` | How do others solve this, and what fits us? |
| `docs/attic/` | Side material worth keeping but not maintained. |
| `docs/assets/` | Images, mockups, data and scripts that documents use. |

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
- [Linter plan](docs/plans/linter.md): what it reads, checks, settings, hooks, tests and order of work.
- [Approaches considered](docs/research/approaches.md): measurements in two projects, OpenSpec, ADR, Diátaxis, status fields, hook frameworks, and why each was taken or not.

## Using it now

Until the linter exists:

1. Copy the [index template](templates/docs/README.md) to `docs/README.md` in your project.
2. Add the [agent snippet](templates/AGENTS-snippet.md) to `AGENTS.md` and `CLAUDE.md`.
3. For an existing project, follow [adopting the rules](docs/spec/rules.md#11-adopting-the-rules-in-an-existing-project).

## License

[MIT](LICENSE)
