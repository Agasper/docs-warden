# Documentation rules

These rules keep a project's documentation easy to search and true to the code. They were worked out in two game projects (Unity and .NET) where people and coding agents (Claude Code, Codex) wrote about a hundred documents in a few months. The documents started to contradict the code and each other.

Each rule is written as **problem → rule → why**.

## 1. Genres and folders

**Problem.** Texts that answer different questions look the same from the outside. One document ends up holding the current rule, the history of how it came to be, dated decisions and plans for later. To learn how something works today, a reader has to read all of it and subtract what was cancelled. In one project, about 320 of 516 lines of a design document were a chronicle of iterations.

**Rule.** Every text answers one question. The question decides the top-level folder of `docs/`:

| Folder | Answers | Typical content |
|---|---|---|
| `spec/` | How does it work now, and why this way? | product rules, architecture, formats, policies |
| `plans/` | What are we going to build or rebuild, and how? | roadmap, open questions, work designs |
| `reports/` | What did we do and check, and what came of it? | milestone results, acceptance, reviews, measurement runs |
| `research/` | How do others solve this, and what fits us? | studies of other products, experiments, option comparisons |
| `attic/` | — | side material that is worth keeping but is not maintained |
| `assets/` | — | images, mockups, data and scripts that documents use |

- Any genre may have subfolders by area (`spec/game/`, `spec/tech/`). The genre is always the top-level folder.
- A project adds a genre when texts appear that answer a question none of the above answers, for example `marketing/`: how do we present the product. The new genre gets a line in the project's `docs/README.md`.
- A document that answers two questions is split.

**Why folders and not a status field.** A genre does not change: a description of how something works stays a description after it is built. A status changes all the time, and a status kept in two places drifts. In one project the index table still listed an implemented document as a design and showed one iteration report when there were twenty-one; the status column was removed. A folder can be checked by a machine without reading the text.

**Why not split into "done" and "not done".** Sections would have to move between files on every release, breaking links. Instead, a plan is closed by retelling it into the spec (§3).

## 2. spec: the current truth

### 2.1 Present tense, only what works

**Rule.** The spec describes the product as it is built from the main branch. What is intended but not built lives in `plans/`. There are no notes like "decided, not implemented yet". A rule that is implemented differently from how it is written is a documentation bug, fixed in the same change, not a note.

**Why.** A spec that promises unbuilt things is worse than no spec: people plan and argue from it. One audit found two systems described in the spec that did not exist in the code, and four working features marked as not done.

### 2.2 A decision lives inside its rule

**Rule.** A rule is written as problem → how we solve it → why. Who decided and when is one mark next to it: `[decided YYYY-MM-DD]` (a project may use its own language for the mark). There are no separate paragraphs like "Decision of the owner from …", and no separate decision log. Other documents link to the rule instead of repeating it.

**Why.** A rule cut apart from its reasons drifts away from them. A decision copied into several documents contradicts itself after the first change: in one project, the same decision about a feature lived in four documents, and three of them still described the state before it was built.

### 2.3 Dropped ideas go to the tail

**Rule.** Things that were tried and dropped go to a final section `## Tried and dropped`: a few lines each, with the date and the reason. The full text stays in reports and in git.

**Why.** The reason something was dropped is the most valuable part of it and has to outlive it. In the body of the spec, dropped text makes the reader subtract it every time.

### 2.4 Depth: modules, not functions

**Rule.** The spec describes behaviour and the modules (assemblies, packages, services) responsible for it. It does not describe the inside of functions.

**Why.** Text at module level survives a rewrite of the internals. Text at function level goes stale with every refactoring.

### 2.5 Do not copy what the code owns

**Rule.** Numbers, catalogs and lists that live in code or configuration are referenced by path, not copied. If a list has to be repeated in text, it goes under a `lint:list` marker (§6.2), and the machine compares it with the source.

**Why.** A copied number is right only until the next balance change. Nobody notices a wrong copy: false text looks exactly like true text.

### 2.6 Headings name the subject, not the event

**Rule.** Spec headings contain no dates, no milestone or iteration numbers, and no words like "Proposal" or "Decision". `## Rumours spread on their own`, not `## I26 — rumours spread on their own`. Inside the text, a link to a report is fine.

**Why.** A milestone number in a heading is the surest sign that a section was written as a report. It is also easy to check by machine.

### 2.7 What the spec may link to

**Rule.** The spec may link to `research/` and `reports/` as reasons and history. It does not link to `plans/` or `attic/`.

**Why.** A rule cannot rest on something unbuilt or abandoned. If a rule is about to change, the plan links to the spec, not the other way round.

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
- A report is written once, when the work closes. After that only its links are fixed.
- A report describes the state on its date. It is never cited as the current rule.

**Why.** History is needed to answer "why is it like this" and "when did this break". It must not be mistaken for the present, so it lives apart and is dated.

## 5. research

**Rule.**

- The top of a research document states the question, who asked it and the date.
- Each claim is marked as **fact** (found in a source, with a link) or **idea** (our own proposal). An idea is never presented as common practice.
- Research is not updated when decisions change. The decision lives in the spec, and the research stays as the reasoning on its date.

**Why.** Research is the evidence behind decisions. If it is rewritten after the fact, it stops being evidence.

## 6. Forms the machine checks

These forms are written so that a linter can verify them (see [the linter plan](../plans/linter.md)).

### 6.1 References to code

**Rule.** A file is referenced by its path from the repository root, or by its file name if that name is unique, in backticks: `` `src/Sim/World.cs` ``. A line is referenced only together with a symbol that stands on it: `` `World.cs:710 → SquadSenses` ``. A bare line number is an error. A file from another repository starts with that repository's name: `` `OtherRepo/Builder.cs:114 → Build` ``. Such references cannot be checked; the linter counts them and lists them at the end of the run.

**Why.** Line numbers drift silently. The file is still there, the line is still there, but it now holds something else. When this check was introduced in one project, three of eight line references pointed 17 to 100 lines away from their target.

### 6.2 Lists that repeat code

**Rule.** A list in a document that repeats a list in code or configuration is preceded by a marker:

```
<!-- lint:list src=<path> re=<regular expression with one group> -->
`name`, `name`, `name`
```

The linter collects names from the source with the expression, collects names in backticks from the lines under the marker (up to the first empty line), and compares the two sets.

**Why.** In one project such a check found three tools described in the documentation that did not exist, and three real ones that were not mentioned.

### 6.3 References from code to documents

**Rule.** Code refers to a document by its path from the repository root and a heading anchor: `docs/spec/tech/config.md#activation`. The linter checks that the file and the heading exist.

### 6.4 The index

**Rule.** `docs/README.md` lists every document of every genre except `attic/` and `assets/`, grouped by folder, one line each: what question it answers. The index has no status column.

## 7. attic

**Rule.** The attic is not maintained and not checked. Nothing in the spec links to it. Anything in it may be deleted at any time: git keeps the history.

**Why.** Some material is a pity to delete but no longer true. The attic keeps it out of search results and out of the reader's way.

## 8. For coding agents

- Read `docs/README.md` first, then the spec of the area you work in.
- Do not put plans or history into the spec.
- Closing a work item includes closing its plan (§3).
- If the code and the spec disagree, fix one of them in the same change. Do not leave a note.
- Run the linter before committing. Do not bypass the hook to commit unfinished documentation.

## 9. What the machine checks and what it does not

The linter checks form: links and anchors, references between code and documents, lists against their sources, spec headings, the index. It runs on every commit and in the project's test command. Old violations in a project that adopts these rules are recorded with exact counts that may only go down.

The linter does not check the meaning of prose. It cannot tell that a formula in the text no longer matches the formula in the code. Meaning is kept by people and agents: by closing plans into the spec (§3), by treating "implemented differently" as a bug (§2.1), and by reviewing an area against its code on request.

## 10. Adopting the rules in an existing project

1. Install the linter on the current layout with a baseline of existing violations. Fix broken links.
2. Move the files into genre folders in one commit, at a time when nobody else is editing `docs/`. A script rewrites the links in documents, code, configuration and agent instructions; the linter confirms that none are broken.
3. Copy these rules into the project, or link to them, and point to them from `CLAUDE.md` and `AGENTS.md`.
4. Clean the spec area by area: split mixed documents, move history to reports, rewrite headings. The baseline shows the progress.

## Tried and dropped

- **OpenSpec as the tool** (2026-08, again 2026-12). It validates the form of requirement files, while what drifts is text against code. Rewriting narrative design documents with formulas and tables into its requirement format costs much and checks nothing against the code. Details: [approaches](../research/approaches.md).
- **A separate decision log (ADR)** (2026-08). It separates a rule from its reasons, and the two drift apart.
- **A status field per document** (2026-08). A second place for status that drifts from the first.
- **Warnings when code covered by a document changes without the document** (2026-12). Most code changes do not change behaviour; a noisy check teaches people to bypass the hook.
