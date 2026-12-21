# Linter core

Report from 2026-12-21 on `warden.py` version 0.1.0. How it works now: [spec/linter.md](../spec/linter.md).

## What was built

- **Checks:** links, code-to-docs, docs-to-code, values, genre, reachability, assets and local-results.
- **Baseline:** violations are recorded one by one, and the staged baseline is compared with `HEAD`.
- **Two modes:** the staged version and the working tree.
- **Plugins:** sources, generators and checks.
- **Commands:** `--report`, `--accept-baseline` with `--adopting`, `generate`, `assets --delete` and `install-hooks`.

Not built: `rename-map`, `reanchor`, `init`, `update`. They are in the [plan](../plans/linter.md).

## Tests

`python3 -m unittest discover -s tests` runs 30 scenario tests. Each one builds a git repository in a temporary folder, runs the linter on it and checks the output. All 30 pass. They cover:

- **links:**
  - broken links and anchors, including Cyrillic headings with numbers and repeated headings;
  - headings with inline code and emphasis;
  - links inside fenced code, inline code and footnotes, which must be ignored;
  - links through a symbolic link;
  - code links in reports, which are not checked, against document links in reports, which are;
- **references:**
  - from code to a missing document, a missing heading and a section number, with and without `sectionRefs`;
  - from documents to code: a missing path, a short name that must be ignored, a line reference without a symbol, a symbol that moved, bare names with `resolveBareNames`;
- **values:**
  - a list from JSON with a filter, duplicates and a new entry;
  - a list from a regular expression narrowed with `in=`;
  - a single value with spaces in the number;
  - a plugin source;
  - a stale generated block fixed by `generate`;
- **genre:** spec headings with a milestone, spec links to plans outside and inside `Related plans`, report names, links into the attic;
- **reachability** through folder indexes;
- **assets:**
  - unused files, and a file left behind by a deleted document;
  - owners, and an owner that is gone;
  - mentions by a used and by an unused HTML album;
  - a symbolic link from outside;
  - `assets --delete`;
- **local results:** allowed in reports, an error in the spec;
- **staged mode:** a configuration change staged with its document fix left unstaged fails; someone else's unstaged broken document does not block a commit;
- **baseline:**
  - adopting;
  - refusing new violations;
  - one old violation fixed and a new one added;
  - recording an improvement;
  - growth in a staged commit, and the adopting variable;
  - a renamed document;
- **hooks:** `install-hooks` keeps an existing hook as `.local` and runs it first; a commit with a broken link is refused, a clean one goes through;
- **modes:** `--report` never fails; this repository passes its own check.

## First run on a real project

Run on the first adopter, read-only, with temporary settings outside the project:
- asset folders: the four existing resource folders;
- two owners;
- `sectionRefs` on;
- a Russian `Related plans` heading.

The project has about six thousand tracked files and 97 documents.

| Check | Violations, staged | What they are |
|---|---|---|
| links | 10 | the five broken links already known (one of them points to a heading that exists only in an unstaged change), and five old code links in an architecture review kept at the repository root |
| docs-to-code | 101 | mostly line links in that architecture review; the rest are paths to folders and files that were deleted: an old configuration pipeline, a removed probe scene |
| local-results | 109 | links to local test results from documents that are not yet in `reports/` |
| reachability | 19 | the 18 documents missing from the index, and one new |
| assets | 221 | about 70 science icons loaded by computed paths, which need an owner; the rest are leftovers of design iterations |

Time on macOS: 0.78 seconds with `--staged`, 1.16 seconds on the working tree, which also stats untracked files.

## Problems found while building

- **Paths through symbolic links.** `git check-ignore` refuses a path that passes through a symbolic link, and the whole run stopped. Paths are now followed through links before git is asked.
- **Speed.** Three separate searches for asset mentions took 3.3 seconds on that project. One fixed-string search with matching in Python, run in parallel with Markdown parsing, brought the whole run under a second.
- **URLs.** Addresses of documents on GitHub in the linter's own help text counted as references from code. A match right after a slash is now ignored, and the linter skips its own file.
- **Markers in inline code.** A marker shown as an example in inline code was taken for a real one. Markers are now read after inline code is blanked.
- **Plans.** The project's own plan named files that do not exist yet. Plans are no longer checked for paths to code.
- **This repository.** Its spec linked to a plan outside `Related plans`, and its README named folders that exist only in projects. Both were fixed before release.

## Known false positives

A branch name in inline code that starts with a top-level folder of the repository, like docs/some-topic, reads as a path. Write branch names without inline code, or record them in the baseline.
