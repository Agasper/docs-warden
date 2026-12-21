# Linter review and version 0.2.0

Report from 2026-12-21. Reviewed: `warden.py` 0.1.0 with its rules, spec and tests, commit `72aca97`. Result: `warden.py` 0.2.0. How it works now: [spec/linter.md](../spec/linter.md).

## Review

Two independent reviewers read the repository in parallel. Neither saw the other's findings or the author's conclusions. Both confirmed most findings by running small repositories.

| Reviewer | Findings | Confirmed by running |
|---|---|---|
| first | 37, nine of them to fix before use | most |
| second | 34 | almost all |

**Confirmed correct by both:**
- Python 3.9.17 and 3.14;
- Apple git 2.39 and git 2.53;
- `GIT_INDEX_FILE` with `git commit <path>` and `git commit -a`;
- staged reads with `cat-file --batch`;
- ordinary symbolic links and loops;
- matching against the baseline;
- the order of chained hooks and `pre-merge-commit`;
- no private names or machine paths in the files or the history.

## What was fixed

**Data loss and safety**
- `assets --delete` passed file names to `git rm` as patterns: `icon[1].png` also removed `icon1.png`. Names are now literal, and untracked files are removed from disk.
- The hook shim put the script path into shell code unquoted, so `tools/$team/warden.py` ran another path. It is quoted now.
- `install-hooks` could rewrite a hooks folder shared by other repositories through `core.hooksPath`. It now refuses a folder outside the repository and checks everything before changing anything.
- On a branch without `warden.py`, the hook blocked every commit. The shim now does nothing there.
- The baseline and `generate` could write outside the repository or through symbolic links. Writes are now atomic and confined to the repository.
- Plugins could be loaded from outside the repository. They are confined to it, `--no-plugins` exists, and the trust boundary is documented.

**Wrong results**
- The user's `grep.column` and `color.grep` settings broke the parsing of `git grep` output: references were silently skipped, or the run crashed.
- The staged check read the working tree's `.gitignore` and personal excludes.
- A merge conflict was checked as one of its sides.
- A regular expression for references from code took exponential time on long paths.
- In Markdown:
  - `<!--` inside inline code hid the rest of a document;
  - images inside link text were not checked;
  - fences indented in lists were not seen;
  - a line like `[decided 2026-11-14]: text` read as a link definition;
  - link text across two lines was missed;
  - anchors differed from GitHub for HTML entities, links in headings, escaped underscores and repeated headings;
  - HTML attributes outside tags counted as links.
- Unused reference definitions made documents reachable, and a reference used in the body of a spec escaped the plan rule.
- `..` after a symbolic link resolved against the link instead of its target.
- `docs/x.md.meta` read as a reference to `docs/x.md`.
- A line reference into a folder deleted by the commit stopped being checked.
- Line ranges past the end of a file passed.
- `127.0.0.1:5432` read as a bare file reference.
- Assets:
  - the linter's own settings counted as a mention of every owned folder;
  - paths with spaces were split;
  - one link to an asset folder excused every file in it.
- Enabling a subset of checks changed what the remaining checks found.
- Links to local files in inline code were errors, although a guide may say where a build goes.
- Plans were treated inconsistently between checks.

**Baseline**
- A baseline entry for one wrong value covered any other wrong value under the same marker. Keys now include the mismatch.
- Stale entries of plugin checks were never reported.
- In a shared working tree, `--accept-baseline` mixed in other people's unstaged work. `--accept-baseline --staged` now records from the index and stages the file.
- A merge that brought baseline entries from another branch was blocked. Growth is now measured against `HEAD` and `MERGE_HEAD`.

**Robustness**
- Bad settings, a malformed baseline, failing plugins and unknown generators printed tracebacks with exit code 1, the same code as violations. They now exit with code 2 and a message.
- Settings are type-checked; `"exclude": "*.tmp"` used to exclude everything.
- `exclude` meant different things to Python and to git; both now follow git's glob rules.
- Numbers lost precision above 2^53; `true` and `null` never matched.
- `generate` dropped the byte order mark and CRLF line endings and rewrote files that were not UTF-8.
- In staged mode every line-reference target was read by its own `git cat-file`; they are read in one batch.
- The asset search slowed down with the number of asset names; it now searches for extensions and folder names.

## Tests

56 scenario tests, up from 30, pass on Python 3.9.17 and 3.14.6. New scenarios cover each fixed finding, and the scenarios the reviewers listed as missing:
- partial commits;
- merge conflicts;
- a branch without the linter;
- shell characters in the script path;
- a hooks folder outside the repository;
- git colour and column settings;
- the staged baseline;
- plugin baselines;
- setup errors;
- `exclude` semantics.

Two tests used to pass by accident: an asset assertion that looked for a path that could not appear, and a helper that ignored a failed commit. Both were rewritten.

## Run on the first adopter

Run read-only, with the same temporary settings as for version 0.1.0.

| Check | Violations, staged |
|---|---|
| links | 10 |
| docs-to-code | 109 |
| local-results | 2 |
| reachability | 19 |
| assets | 223 |

**Changes since 0.1.0:**
- **local-results** fell from 109 to 2, because paths in inline code to ignored files are no longer errors; 116 of them are listed as not checked.
- **docs-to-code** rose by 8. The new findings are paths to deleted folders and files, plus examples in a plan that is not yet in `plans/`.

**Time on macOS.** 0.82 seconds with `--staged`, 1.25 seconds on the working tree. The first version of 0.2.0 took 1.15 seconds because it scanned Markdown character by character in Python. Jumping straight to backticks, backslashes and `<` brought it back under a second.

## Not done

Left in the [plan](../plans/linter.md):
- measuring the container;
- files added with `git add -N`;
- headings inside list items;
- paths that are not UTF-8 in a Linux working tree.
