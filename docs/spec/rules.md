# Documentation rules

These rules keep a project's documentation easy to search and true to the code. They were worked out in two game projects (Unity and .NET) where people and coding agents (Claude Code, Codex) wrote about a hundred documents in a few months. The documents started to contradict the code and each other.

Each rule is written as **problem → rule → why**.

## 1. Genres and folders

**Problem.** Texts that answer different questions look the same from the outside. One document ends up holding the current rule, the history of how it came to be, dated decisions and plans for later. To learn how something works today, a reader has to read all of it and subtract what was cancelled. In one project, about 320 of 516 lines of a design document were a chronicle of iterations.

**Rule.** Every text answers one question. The question decides the top-level folder of `docs/`:

| Folder | Answers | Typical content |
|---|---|---|
| `spec/` | How does it work now, and why this way? | product rules, architecture, formats, policies in force, approved canon (lore, visual style) |
| `guides/` | How do I do this? | release procedure, balancing method, asset preparation, operating a tool |
| `plans/` | What are we going to build or rebuild, and how? | roadmap, open questions, work designs |
| `reports/` | What did we do and check, and what came of it? | milestone results, acceptance, reviews, measurement runs |
| `research/` | How do others solve this, and what fits us? | studies of other products, experiments, option comparisons |
| `attic/` | — | side material that is worth keeping but is not maintained |
| `assets/` | — | images, mockups, data and scripts that documents use |

- Any genre may have subfolders by area (`spec/game/`, `spec/tech/`). The genre is always the top-level folder.
- A project may add a top-level folder for a separate audience, for example `marketing/` for how the product is presented. Inside such a folder live its working materials (strategy, content plan). Research and technical plans about the same subject still go to `research/` and `plans/`.
- A document that answers two questions is split.

**Why folders and not a status field.** A genre does not change: a description of how something works stays a description after it is built. A status changes all the time, and a status kept in two places drifts. In one project the index table still listed an implemented document as a design and showed one iteration report when there were twenty-one; the status column was removed. A folder can be checked by a machine without reading the text.

**Why not split into "done" and "not done".** Sections would have to move between files on every release, breaking links. Instead, a plan is closed by retelling it into the spec (§3).

**Why `guides/` is separate from `spec/`.** A procedure answers "what do I do", not "how does it work". Mixed into the spec, it either hides the rule or pushes the procedure out.

## 2. spec: the current truth

### 2.1 Present tense, only what is in force

**Rule.** The spec describes the product as it is built from the main branch, plus canon and constraints that are in force now. What is intended but not built lives in `plans/`. There are no notes like "decided, not implemented yet". A rule that is implemented differently from how it is written is a documentation bug, fixed in the same change, not a note.

**Why.** A spec that promises unbuilt things is worse than no spec: people plan and argue from it. One audit found two systems described in the spec that did not exist in the code, and four working features marked as not done.

### 2.2 A decision lives inside its rule

**Rule.** A rule is written as problem → how we solve it → why. There are no separate paragraphs like "Decision of the owner from …", and no separate decision log. Other documents link to the rule instead of repeating it. When the date of a decision is known and helps to understand the rule, it is one mark next to the rule: `[decided YYYY-MM-DD]` (a project may use its own language for the mark). The date is not required: an invented date is worse than none.

**Why.** A rule cut apart from its reasons drifts away from them. A decision copied into several documents contradicts itself after the first change: in one project, the same decision lived in five documents, and four of them still described the state before it was built.

### 2.3 Dropped ideas go to the tail, if they help

**Rule.** A dropped idea stays in the spec only when a future developer would otherwise try it again. It goes to a final section `## Tried and dropped`: a few lines each, with the reason and, if known, the date. Everything else goes to reports and git.

**Why.** The reason something was dropped is often the most valuable part of it. But a tail that keeps every dropped idea turns back into a chronicle inside the spec.

### 2.4 Depth: modules, not functions

**Rule.** The spec describes behaviour and the modules (assemblies, packages, services) responsible for it. It does not describe the inside of functions.

**Why.** Text at module level survives a rewrite of the internals. Text at function level goes stale with every refactoring.

### 2.5 Do not copy what the code owns

**Rule.** Numbers, catalogs and lists that live in code or configuration are not copied by hand. The text describes formulas and the meaning of parameters, and refers to the source by path. Where a reader needs the values in the document, they go into a generated block or under a check marker (§6.2), and the machine compares them with the source.

**Why.** A copied number or description is right only until the next change. Nobody notices a wrong copy: false text looks exactly like true text. In one project, four catalog entries in a document already described their effects differently from the configuration.

### 2.6 Headings name the subject, not the event

**Rule.** Spec headings contain no dates, no milestone or iteration numbers, and no words like "Proposal" or "Decision". `## Rumours spread on their own`, not `## I26 — rumours spread on their own`. Inside the text, a link to a report is fine.

**Why.** A milestone number in a heading is the surest sign that a section was written as a report. It is also easy to check by machine.

### 2.7 What the spec may link to

**Rule.** The body of the spec may link to `research/`, `reports/` and `guides/`. It does not link to `plans/` or `attic/`. Known upcoming changes are listed in a final section `## Related plans`, which is the only place a spec links to plans. Each rule must make sense without opening the plan.

**Why.** A rule cannot rest on something unbuilt or abandoned. But a reader of the current behaviour should be able to find the agreed replacement without searching.

## 3. plans: what is next

**Rule.**

- A plan is detailed, down to steps and code examples. It is a working tool for whoever does the work.
- Task checklists live in the project's tracker if there is one. A plan holds the design, not a copy of the checklist.
- Unresolved questions live in one place, `plans/open-questions.md`. A resolved question is removed from it, and the answer goes into the rule it changes.
- **Closing a plan.** When the work is done, in the same change:
  1. invariants (what must always hold, and what breaks if it does not) and implementation pitfalls that the description would not reveal are **retold** into the spec;
  2. steps, measurements and acceptance criteria go to a report in `reports/`;
  3. the plan is deleted or reduced to what is still not done.

  The retelling is not a move. Step numbers, "done on …", acceptance tables and "first A, then B" do not go into the spec.

**Why.** A plan and a spec have different density on purpose. The plan answers "how is this built" for the person building it. The spec answers "how does this work" for everyone afterwards. A spec that repeats the plan grows unreadable and goes stale faster than the code. Closing the plan is part of the work, not cleanup after it: otherwise the spec falls behind the code from the first release.

## 4. reports: history

**Rule.**

- A report's file name starts with its date: `reports/2026-10-30-m1-simulation.md`.
- A report is written once, when the work closes. After that only links between documents are fixed.
- A report states the revision it describes. Its links to source code point to that revision (a permalink with the commit), not to the current files.
- A report may link to local results that are not in git (test logs, measurement tables). Such links are marked as local and are not expected to work in a fresh clone.
- A report describes the state on its date. It is never cited as the current rule.

**Why.** A report is evidence about a past version. If a source file is deleted a year later, the report must not need rewriting, and a link to today's file could change the meaning of a past finding.

## 5. research

**Rule.**

- The top of a research document states the question, who asked it and the date.
- Each claim is marked as **fact** (found in a source, with a link, or measured with a stated method) or **idea** (our own proposal). An idea is never presented as common practice.
- Research is not updated when decisions change. The decision lives in the spec, and the research stays as the reasoning on its date.

**Why.** Research is the evidence behind decisions. If it is rewritten after the fact, it stops being evidence.

## 6. Forms the machine checks

These forms are written so that a linter can verify them. How the linter of this repository checks each form: [linter](linter.md).

### 6.1 References to code

**Rule.** A reference to code is a contract only in two forms: a Markdown link to the file, or a path from the repository root in backticks: `` `src/Sim/World.cs` ``. Both must resolve. Short file names, glob patterns, file extensions and command examples are plain text and are not checked. So are paths to files that git ignores, such as build output or local secrets: a guide may say where they go.

A current document references a line only together with a symbol that stands on it: `` `src/Sim/World.cs:710 → SquadSenses` ``. A bare line number is an error. Reports use commit permalinks instead (§4). Plans may name files that do not exist yet, so their paths are not checked.

**Why.** Line numbers drift silently: the file and the line are still there, but the line holds something else. When this check was introduced in one project, three of eight line references pointed 17 to 100 lines away from their target. Short names are ambiguous: one repository had eight files named `appsettings.json`.

### 6.2 Values that repeat code or configuration

**Rule.** Where a document has to show values that live in code or configuration, it uses one of three forms:

1. **A list under a marker.** The set of names in backticks under the marker (up to the first empty line) must equal the set from the source, with no duplicates:

   ```
   <!-- lint:list source=<name> -->
   `name`, `name`, `name`
   ```

2. **A single value between markers** on one line:

   ```
   Slots: <!-- lint:value source=<name> -->3<!-- /lint:value -->
   ```

3. **A generated block.** The linter renders the block from the source and compares it with the text between the markers. A project command rewrites the block.

   ```
   <!-- generated:<name> -->
   | … table rendered from the source … |
   <!-- /generated:<name> -->
   ```

A source is either a simple expression in the marker (a regular expression over a file, a path in a JSON file) or a named function in the project's linter plugins, for sources that join several places or need filters.

**Why.** In one project a list check found three tools described in the documentation that did not exist, and three real ones that were not mentioned. A set check alone is not enough: in another project the catalog names matched, but four effect descriptions did not.

### 6.3 References from code to documents

**Rule.** Code refers to a document by its path from the repository root, with a heading anchor when it points at a section:

```
// Activation order: docs/spec/tech/config.md#activation
```

The linter checks that the file and the heading exist. Section numbers (`§11`) are allowed only while a project migrates: after a document is split, the same number can name a different rule.

### 6.4 The index

**Rule.** `docs/README.md` is the entry point. It answers where the rules are, what is planned, why decisions were made and how to do things. Every document outside `attic/` and `assets/` must be reachable from it through index links. A large folder gets its own `README.md`, linked from the level above. An index lists documents one per line with the question each answers. It has no status column.

**Why.** One flat table of a hundred documents is as hard to search as the folder itself, and nobody keeps it complete by hand. In one project, 18 documents were missing from the index.

## 7. assets

**Problem.** When a document is deleted, its pictures and data stay behind. Nobody remembers which file belonged to which text, and the folder grows forever. In one project, more than half of the image files in the documentation were not mentioned by name anywhere.

**Rule.**

- Every file in `assets/` must be used by a document, by code or tooling, or by a declared owner. A file nobody uses is an error.
- A file counts as used when it is the target of a link or image in a document outside `attic/`, when its path appears in tracked code, scripts or configuration, or when it lies in a folder declared as owned by a generator or tool that still exists. Use counts through symbolic links.
- A folder whose files are picked by computed paths (an icon set loaded by name, images a generator lays out) is declared once in the linter settings with its owner, for example `assets/science/icons/` owned by `assets/science/build.py`. When the owner is deleted, the whole folder becomes unused.
- When a document is deleted, its assets are deleted in the same change. When a document moves to `attic/`, assets that only it uses move with it.
- A project command lists unused files and can delete them.

**Why.** Deleting is easy only at the moment the document goes away: then it is clear what belonged to it. A year later nobody knows, and the files stay forever.

## 8. attic

**Rule.** The attic is not maintained and not checked. Nothing outside it links to it. Anything in it may be deleted at any time: git keeps the history.

**Why.** Some material is a pity to delete but no longer true. The attic keeps it out of search results and out of the reader's way.

### 8.1 The temporary folder is not the attic

**Problem.** Builds, logs, run results and screenshots of checks pile up next to material worth keeping. When one folder holds both, nobody dares to empty it, and the needed files exist only on one machine. In one project two such folders grew to seven gigabytes, and the documents linked into them six hundred times.

**Rule.**
- **One temporary folder, outside git.** A project has exactly one, for example `artifacts/`. Only disposable things go there: builds, logs, dumps, run results, screenshots of checks, intermediate files.
- **It can be emptied at any time.** So nothing in it may be needed later. Whoever works there keeps it clean: a result that has been read is deleted, and anything worth keeping is moved to its permanent place at once.
- **Documents never link into it.** A report records the outcome as text and keeps a reference file next to the document.
- **Everything else is tracked in git, including the making of content:** iterations, sources, prompts, recordings. Otherwise the work cannot be reproduced.
- **Sources of content live with the product, outside `docs/`,** for example in a top-level `media/` folder next to the code. The `assets/` folder of the documentation holds only what documents use. The two differ in purpose and life: an asset is deleted with its document, a source with its content.
- **The machine's environment has its own ignored folder** (secrets, keys, service data), which is never emptied and holds no work materials.

**Why.** A folder that is both trash and archive is never emptied and never trusted. The attic is the opposite case: it is tracked and kept, just not maintained.

The linter enforces the "never link" part when the project leaves `localResultsAllowedIn` empty.

## 9. For coding agents

- Read `docs/README.md` first, then the spec of your area.
- Do not put plans or history into the spec.
- Closing a work item includes closing its plan (§3).
- If the code and the spec disagree, fix one of them in the same change. Do not leave a note.
- When you delete or move a document, delete or move its assets (§7).
- Put only disposable things into the temporary folder, and move anything worth keeping out of it at once (§8.1).
- Run the linter before committing. Do not bypass the hook to commit unfinished documentation.

## 10. What the machine checks and what it does not

The linter checks form:

- links and anchors;
- references between code and documents;
- lists, values and generated blocks against their sources;
- spec headings;
- reachability from the index;
- unused assets.

On commit it checks the staged version, so other people's unfinished changes in the working tree neither block a commit nor let a broken one through. Old violations in a project that adopts these rules are recorded one by one and may only go away.

The linter does not check the meaning of prose. It cannot tell that a formula in the text no longer matches the formula in the code. Meaning is kept by people and agents: by closing plans into the spec (§3), by treating "implemented differently" as a bug (§2.1), and by reviewing an area against its code on request.

## 11. Adopting the rules in an existing project

1. **Diagnose first.** Run the linter in report-only mode on a clean checkout of a fixed commit and classify what it finds. Turn on blocking one check at a time.
2. **Move the Markdown, keep the assets.** Move documents into genre folders in one commit, at a time agreed with everyone who edits the affected files. Folders of assets that tools, generators or symbolic links depend on stay in place at first. Moving them is a separate step that checks every consumer.
3. **Use a rename map.** A machine-readable map of old and new paths, with anchors, drives the link rewrite in documents, code, configuration and agent instructions. It also drives updating links in the tracker and other outside places. Generated code is updated by its generator, not by text replacement. Symbolic links are checked after the move.
4. **Copy or link the rules.** Put these rules into the project's `docs/README.md`, or link to them, and point to them from the agent instructions (`AGENTS.md`, `CLAUDE.md`).
5. **Clean the spec area by area.** Split mixed documents, move history to reports, rewrite headings. The baseline shows the progress.

## Tried and dropped

- **OpenSpec as the tool** (2026-08, again 2026-12). It validates the form of requirement files, while what drifts is text against code. Details: [approaches](../research/approaches.md).
- **A separate decision log (ADR)** (2026-08). It separates a rule from its reasons, and the two drift apart.
- **A status field per document** (2026-08). A second place for status that drifts from the first.
- **Warnings when code covered by a document changes without the document** (2026-12). Most code changes do not change behaviour; a noisy check teaches people to bypass the hook.
- **A baseline of violation counts per file** (2026-12). Fixing one old violation and adding a new one keeps the count the same, so the new one passes.
- **Switching git to a versioned hooks folder with `core.hooksPath`** (2026-12). It turns off the hooks already installed in `.git/hooks`, including Git LFS. On an old branch without the folder, no hooks run at all.
