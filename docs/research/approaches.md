# Approaches considered

Research from 2026-08 and 2026-12. Question: how should a project keep its documentation findable and true to the code, with a git hook that blocks a commit when they diverge? Marks: **fact** — found in a source or measured with the stated method; **idea** — our own proposal.

## Where the problem was measured (fact)

**First project, August 2026.** A single-player Unity game with a numbered spec of about twenty documents.

- One design document of 516 lines held about 320 lines of iteration chronicle, under headings like `## I25 — …`.
- An index table showed statuses that had drifted from the documents.
- An audit found two systems described in the spec that did not exist in code, and four working ones marked as not done.
- Three of eight `File.cs:line` references pointed 17 to 100 lines away from their target.

The project introduced genre folders and a linter on the pre-commit hook. By December 2026 its documents hold 1105 anchored code references and 16 `lint:list` markers. Both are counted with the linter's own expressions, outside fenced code blocks, and all are checked on every commit. The same hook also checks file sizes, assembly boundaries and where UI strings live.

That project uses a ratchet only for specific architecture constraints: known exceptions are listed with exact counts that may only go down relative to `HEAD`. A general baseline of documentation violations is our extension of that idea.

The linter had one gap. It recognised spec documents by file name (`00-` to `10-`), while the spec grew to `16-`, so six documents escaped the genre check. Hence the rule that the genre is decided by the folder.

**Second project, December 2026.** A multiplayer Unity and .NET strategy game. Measured on a clean checkout of one commit.

- Documents: 89 in the root of `docs/`, 96 including subfolders.
- Links: 1533 relative Markdown links between them, outside code blocks and inline code. Seven were broken:
  - five pointed to missing headings or a deleted file;
  - two pointed to local results that git ignores.
- Code to documents: code, configuration and scripts referred to 13 documents 84 times.
- Headings: 326 headings in the root documents carried a date, a milestone number, "Proposal" or "Decision".
- Lines: 601 lines mentioned a decision of the owner.
- Duplicated decisions: one decision lived in five documents, and four of them still described the state before it was built.
- Catalog drift: four of 67 catalog entries described their effect differently in the document and in the configuration. The document's tables were generated from a second copy of the catalog.
- The index: 18 of 88 documents were missing from it.
- Media: 253 of 380 image and media files were not mentioned by name in any tracked text file. Some of them are loaded by computed paths, the rest are leftovers.

An independent review of the plan for this project found the gaps that shaped the second edition of the rules and the linter:

- the hook must check the staged version;
- lists need value checks, not only set checks;
- a per-file count baseline lets new violations through;
- asset folders have consumers outside the documentation;
- reports need their own rules for code links.

## OpenSpec (fact)

[OpenSpec](https://github.com/Fission-AI/OpenSpec) is a spec-driven workflow for coding agents.

- `openspec/specs/` holds current behaviour. `openspec/changes/<name>/` holds a proposal, requirement deltas (`ADDED`, `MODIFIED`, `REMOVED`, `RENAMED`), a design and `tasks.md`.
- `openspec archive` merges the deltas into the specs and moves the change to `changes/archive/YYYY-MM-DD-<name>/`.
- `openspec validate` checks the structure of these files: requirements with SHALL/MUST and `#### Scenario:` blocks, and deltas that match the main specs. `--archived` checks that the tasks of archived changes are ticked, without applying the deltas again.
- It does not compare anything with the code. Comparison is an optional agent step, `/opsx:verify`.
- It needs Node.js 22.20.0 or later ([CLI reference](https://github.com/Fission-AI/OpenSpec/blob/main/docs/cli.md)).

**Taken (idea):** the life cycle — current spec, proposed change, closing the change into the spec.

**Not taken:** the tool and its format.

- What drifts is text against code, which its validator does not see.
- Narrative design documents with formulas and tables would have to be rewritten as SHALL/Scenario requirements, at a large cost and with no gain in checking against code.
- `tasks.md` duplicates the checklists of a tracker.

## Architecture Decision Records (fact)

ADRs, described by Michael Nygard in 2011 and common in variants such as MADR, keep each decision in its own file with context, decision, consequences and a status such as `superseded`.

**Not taken (idea):** in both projects the reasons are part of the rule's prose ("problem → rule → why"). A separate record creates a second place that drifts from the rule.

## Diátaxis (fact)

[Diátaxis](https://diataxis.fr/) splits documentation by the reader's need: tutorials, how-to guides, reference and explanation.

**Taken in part (idea):** internal project documentation first needs to separate current truth from plans, history and research. The how-to need is real, though, and became the `guides/` genre. Inside `spec/`, a project may still follow Diátaxis.

## Status in front matter (idea, rejected)

A `status:` field in each document, with a generated index. Rejected because the status changes constantly and drifts from the text, as the first project's index table showed. The folder carries the genre; the text carries decisions.

## Warnings on covered code (idea, rejected)

Each spec document declares the code paths it covers. When a commit changes covered code without touching the document, the hook warns.

Rejected:

- most code changes do not change behaviour;
- a noisy check teaches people to bypass the hook;
- a warning nobody acts on is worse than none.

## Distribution and hooks (fact and idea)

**pre-commit framework (fact).** The [pre-commit framework](https://pre-commit.com/) shares hooks across repositories: a hook repository declares `.pre-commit-hooks.yaml`, and a project pins it by version in `.pre-commit-config.yaml`. It requires `pre-commit` on every machine and in every new container, and downloads the hook repository on first run. `pre-commit install` refuses to work when `core.hooksPath` is set.

**`core.hooksPath` (fact).** `git config core.hooksPath .githooks` makes git run hooks from a versioned folder, and the first project works this way. The setting replaces `.git/hooks` entirely, so the Git LFS hooks must be copied into the folder. On a branch without the folder, no hooks run. `git lfs install` then also writes into the versioned folder.

**Chosen (idea):** a single standard-library Python file copied into each project and updated by a command. Small unchanging shims in `.git/hooks/` call it, and the other hooks stay untouched. See the [linter plan](../plans/linter.md).
