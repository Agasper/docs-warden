# docs-warden

Rules for keeping a project's documentation easy to search and true to the code, and (planned) a linter that checks them on every commit.

Written for projects where people and coding agents (Claude Code, Codex) write the documentation together and it grows faster than anyone can reread it.

**Status:** draft 0.1. The rules are in use; the linter is planned and not built yet.

## The idea in one table

Every text answers one question, and the question decides the folder:

| Folder | Answers |
|---|---|
| `docs/spec/` | How does it work now, and why this way? Only what works in the main branch. |
| `docs/plans/` | What are we going to build or rebuild, and how? |
| `docs/reports/` | What did we do and check, and what came of it? |
| `docs/research/` | How do others solve this, and what fits us? |
| `docs/attic/` | Side material worth keeping but not maintained. |
| `docs/assets/` | Images, mockups, data and scripts that documents use. |

Main rules:

- **The spec holds only what works.** Plans are kept out of it.
- **Decisions sit inside their rules.** Each rule is written as problem → rule → why.
- **Dropped ideas go to the tail** of the document, with the date and the reason.
- **Finishing work means retelling the plan into the spec.** The steps and measurements go to a dated report.

## What the machine checks

- **Links:** between documents, and between documents and code.
- **Line references:** `File.cs:123 → Symbol` must still point at the symbol.
- **Lists:** a list in a document must match its source in code or configuration.
- **Spec headings:** no dates or milestone numbers.
- **The index:** it must list every document.

Old violations in an existing project are recorded with counts that may only go down.

It does not check the meaning of prose. That stays with people and agents.

## Documents

- [Rules](docs/spec/rules.md): the full rules with the reasons behind each.
- [Linter plan](docs/plans/linter.md): checks, settings, hooks, distribution and order of work.
- [Approaches considered](docs/research/approaches.md): OpenSpec, ADR, Diátaxis, status fields, hook frameworks, and why each was taken or not.

## Using it now

Until the linter exists:

1. Copy the [index template](templates/docs/README.md) to `docs/README.md` in your project.
2. Add the [agent snippet](templates/AGENTS-snippet.md) to `CLAUDE.md` and `AGENTS.md`.
3. For an existing project, follow [adopting the rules](docs/spec/rules.md#10-adopting-the-rules-in-an-existing-project).

## License

[MIT](LICENSE)
