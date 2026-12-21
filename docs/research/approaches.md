# Approaches considered

Research from 2026-08 and 2026-12. Question: how should a project keep its documentation findable and true to the code, with a git hook that blocks a commit when they diverge? Marks: **fact** — found in a source or measured; **idea** — our own proposal.

## Where the problem was measured (fact)

**First project, August 2026.** A single-player Unity game with about twenty design documents.

- One design document of 516 lines held about 320 lines of iteration chronicle, under headings like `## I25 — …`.
- An index table showed statuses that had drifted from the documents.
- An audit found two systems described in the spec that did not exist in code, and four working ones marked as not done.
- Three of eight `File.cs:line` references pointed 17 to 100 lines away from their target.

The project introduced genre folders and a linter on the pre-commit hook. Four months later it has 975 anchored code references and 20 `lint:list` markers, all checked on every commit.

The linter had one gap. It recognised spec documents by file name (`00-` to `10-`), while the spec grew to `16-`, so six documents escaped the genre check. Hence the rule that the genre is decided by the folder.

**Second project, December 2026.** A multiplayer Unity and .NET strategy game.

- 96 documents lived in one folder, with 1545 relative links between them. Code, configuration and scripts referred to 12 of the documents 83 times.
- 323 headings carried a date, a milestone number, "Proposal" or "Decision"; 573 lines contained "decision of the owner".
- One decision lived in four documents, and three of them still described the state before it was built.

## OpenSpec (fact)

[OpenSpec](https://github.com/Fission-AI/OpenSpec) is a spec-driven workflow for coding agents.

- `openspec/specs/` holds current behaviour.
- `openspec/changes/<name>/` holds a proposal, requirement deltas (`ADDED`, `MODIFIED`, `REMOVED`), a design and `tasks.md`.
- `openspec archive` merges the deltas into the specs and moves the change to `changes/archive/YYYY-MM-DD-<name>/`.
- `openspec validate` checks the structure of these files: requirements with SHALL/MUST and `#### Scenario:` blocks, and deltas that match the main specs. `--archived` checks that the tasks of archived changes are ticked.
- It does not compare anything with the code. Comparison is an optional agent step, `/opsx:verify`.
- It needs Node.js 22 or later ([CLI reference](https://github.com/Fission-AI/OpenSpec/blob/main/docs/cli.md)).

**Taken (idea):** the life cycle — current spec, proposed change, closing the change into the spec. **Not taken:** the tool and its format.

- What drifts is text against code, which its validator does not see.
- Narrative design documents with formulas and tables would have to be rewritten as SHALL/Scenario requirements, at a large cost and with no gain in checking against code.
- `tasks.md` duplicates the checklists of a tracker.

## Architecture Decision Records (fact)

ADRs, described by Michael Nygard in 2011 and common in variants such as MADR, keep each decision in its own file with context, decision, consequences and a status such as `superseded`.

**Not taken (idea):** in both projects the reasons are part of the rule's prose ("problem → rule → why"). A separate record creates a second place that drifts from the rule. The date of a decision is kept as a mark next to the rule instead.

## Diátaxis (fact)

[Diátaxis](https://diataxis.fr/) splits documentation by the reader's need: tutorials, how-to guides, reference and explanation.

**Not taken as the main axis (idea):** it fits product documentation for users. Internal project documentation first needs to separate current truth from plans, history and research. Inside `spec/`, a project may still follow Diátaxis.

## Status in front matter (idea, rejected)

A `status:` field in each document, with a generated index. Rejected because the status changes constantly and drifts from the text, as the first project's index table showed. The folder carries the genre; the text carries decisions with their dates.

## Warnings on covered code (idea, rejected)

Each spec document declares the code paths it covers. When a commit changes covered code without touching the document, the hook warns.

Rejected:

- most code changes do not change behaviour;
- a noisy check teaches people to bypass the hook;
- a warning nobody acts on is worse than none.

## Distribution (fact and idea)

The [pre-commit framework](https://pre-commit.com/) shares hooks across repositories: a hook repository declares `.pre-commit-hooks.yaml`, and a project pins it by version in `.pre-commit-config.yaml`.

It requires `pre-commit` to be installed on every machine and in every new container, and it downloads the hook repository on first run. `pre-commit install` also refuses to work when `core.hooksPath` is set.

**Chosen (idea):** a single standard-library Python file copied into each project, updated by a command. See the [linter plan](../plans/linter.md).
