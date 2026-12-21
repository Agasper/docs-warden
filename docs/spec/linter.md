# Linter

`warden.py` checks the forms of the [rules](rules.md) that a machine can check. It is one Python file that needs Python 3.9 or later and git, nothing else. A project copies it to `tools/docs-warden/warden.py`, and keeps its settings in `docs-warden.json` at the repository root.

## What it reads

**Problem.** Several people and agents work in one working tree. If the hook read the working tree, someone else's unfinished change would block a commit, and a commit that stages a configuration change without its document fix would pass.

**How it works.**

- With `--staged`, every file comes from the git index:
  - the file list comes from `git ls-files --stage`;
  - contents come from `git cat-file --batch`;
  - searches use `git grep --cached`.

  Documents, link targets, configuration, markers, settings and the baseline all come from the version being committed.
- Without `--staged`, it reads the working tree. The file list includes untracked files that git does not ignore.
- It never walks the file system. Build output, dependencies and editor caches are invisible because git does not track them. Binary files are never read; only their paths count.
- Plugins are loaded from the working tree in both modes.

**Speed.** The two `git grep` runs are the slowest part: references from code to documents, and mentions of assets. They run in parallel with Markdown parsing.

## Commands

| Command | What it does |
|---|---|
| `warden.py` | check the working tree; exit code 1 on errors |
| `warden.py --staged --quiet` | check the staged version and print errors only; the hook runs this |
| `warden.py --report` | print every violation of every check, grouped by check, ignoring the baseline and the `enabled` setting; exit code 0 |
| `warden.py --accept-baseline` | write the current violations of enabled checks to the baseline; refuses if that would add any |
| `warden.py --accept-baseline --adopting` | the same, allowed to add violations; only while a project adopts the rules |
| `warden.py generate` | rewrite every generated block from its generator |
| `warden.py assets` | list unused assets; with `--delete`, remove them with `git rm` |
| `warden.py install-hooks` | install the hook shims |

`--root` points at another repository, `--config` at a settings file outside it. Exit code 2 means a setup problem: bad settings, a git failure.

## Checks

Each check has a name used in the output, in the `enabled` setting and in the baseline. Every error names the file and line, says what is wrong and, where it can, what to do.

### links

Every Markdown link, image, reference definition and HTML `href` or `src` in a Markdown file outside the attic resolves to an existing file, folder or heading anchor.

- External targets (with a scheme such as `https:` or starting with `//`) are skipped.
- A target is URL-decoded and resolved relative to the document. A leading `/` means the repository root. Symbolic links are followed.
- In `reports/` and `research/`, links to missing files outside `docs/` are not errors. They point at code as it was, and are counted as not checked.
- A link to a file that git ignores is a local result (see **local-results**).
- A wrong anchor gets a suggestion: the heading with the same section number, or the closest heading.

### code-to-docs

References to documents in tracked files outside `docs/` resolve. Markdown files are left to **links** and **docs-to-code**, and the linter's own file is skipped.

- A reference is `docs/<path>.md` with an optional `#anchor` and an optional `§ N` after it. One or more leading `../` or `/` are allowed. A match right after another `/` is part of a URL and is ignored.
- `§ N` is an error unless `sectionRefs` is on; then the document must have a heading that starts with that number.
- A reference to a document in the attic is reported under **genre**.

### docs-to-code

Applies to current documents: everything outside `reports/`, `research/`, `attic/` and `plans/`, including Markdown files outside `docs/`. Plans may name files that do not exist yet.

Only two forms in inline code are contracts:

1. **A path from the repository root.**
   - Its first component must be a top-level entry of the repository.
   - It contains no spaces, `* ? < > { } $ | : …`, quotes or `://`.
   - A leading `./` is dropped, a trailing `/` is allowed, a `#anchor` after a Markdown path is checked.
   - A missing path is an error; a path that git ignores is a local result.
2. **A line reference `path:line → Symbol`.**
   - `->` is accepted for `→`, lines may be ranges and lists: `12-14,30`.
   - The symbol must stand as a whole word within three lines of each named line; otherwise the error says where it stands now.
   - A line reference without a symbol is an error.
   - A bare file name resolves only with `resolveBareNames`, and only if it is unique.
   - A path whose first component is listed in `externalRepos` is counted as not checked.

A Markdown link with a `#L123` anchor to a source file, in a current document, is an error: it is a line reference without a symbol.

Everything else in inline code is plain text.

### values

Markers in Markdown files outside the attic, read outside code blocks and inline code:

| Marker | Rule |
|---|---|
| `<!-- lint:list … -->` | the names in inline code on the following lines, up to the first empty line, equal the names from the source; duplicates on either side are errors. A name is the inline code up to the first space or `(`. |
| `<!-- lint:value … -->VALUE<!-- /lint:value -->` | on one line; the value equals the source. If both sides read as numbers they are compared as numbers: spaces, no-break and thin spaces are ignored, a comma counts as a decimal point. Otherwise they are compared as text without surrounding `*`, `` ` `` and `_`. |
| `<!-- generated:NAME -->` … `<!-- /generated:NAME -->` | the lines between equal what the plugin generator `NAME` returns, ignoring trailing spaces and blank lines at the edges. |

Sources of a list or a value:

- `src=<file> re=<expression>`, optionally with `in=<expression>`.
  - The expression has exactly one group and finds the names in the file.
  - `in=` first narrows the file to its first match: group 1 if it has one, otherwise the whole match.
- `json=<file>:<path>`.
  - The path is dot-separated; `[*]` takes every element of an array, `[3]` one element.
  - `where=<field>!=<value>` or `where=<field>==<value>` filters the elements of the last `[*]`. The value is read as JSON (`true`, `3`, `"x"`), and a missing field counts as `null`.
- `source=<name>`: a function from a project plugin.

### genre

- Spec headings must not match `specHeadingForbidden`. By default these are a date, a milestone or iteration number like `M4.2` or `I25`, `Proposal` and `Decision`.
- A spec document may link to `plans/` only inside a section whose heading is one of `relatedPlansHeadings`.
- Nothing outside the attic links into it: neither documents nor code.
- Report file names match `reportNamePattern`, except `README.md`.

### reachability

Every Markdown file under `docs/` outside the attic and the asset folders is reachable from the index (`docs/README.md` by default). Reachable means linked from the index, or from a `README.md` that is itself reachable. Links from other documents do not count.

### assets

Every file and symbolic link in the asset folders is used, except Markdown files, which are documents. A file is used when:

- a Markdown link outside the attic points to it, directly or through a symbolic link, or points to a folder that contains it;
- it lies in a folder from `assetOwners` whose owner exists; if the owner does not, that is an error of its own;
- a symbolic link outside the asset folders points to it;
- a tracked text file outside the attic mentions it by path:
  - the last two path components (`art/pic.png`) count from anywhere;
  - a bare file name counts only from a file in the same folder;
  - the last two components of an asset folder count only from files that are not Markdown;
- it is pointed to or mentioned by an asset that is itself used.

Computed paths, such as an icon name joined to a folder in code, are not seen. Such folders are declared in `assetOwners`.

### local-results

A link or path to a file that git ignores is allowed only in documents of the genres in `localResultsAllowedIn` (`reports` and `research` by default). There it is counted and listed in the summary. Elsewhere it is an error.

## Baseline

**Problem.** A project that adopts the rules has hundreds of old violations. The checks must block new ones from the first day without forcing everything to be fixed at once.

**How it works.**

- **Format.** The baseline (`tools/docs-warden/baseline.json` by default) lists violations as check, file, key and count. The key is the offending text, such as the link target or the heading, not the line number, so editing elsewhere in the file does not disturb it.
- **Matching.** A violation that matches an entry with count left is accepted; any other is an error.
- **Stale entries.** An entry whose count exceeds the violations still found is an error too, until `--accept-baseline` removes it. So fixing one old violation and adding another in the same file does not pass, and every improvement is recorded.
- **Growth.** With `--staged`, the baseline being committed is compared with the one in `HEAD`. Any entry that grew is an error unless the commit runs with `DOCS_WARDEN_ADOPTING=1`.
- **Renames.** A renamed document carries no entries with it: the old entries go stale and the violations show up under the new name.

## Summary

Without `--quiet`, a run ends with the number of errors, counts of what it checked (documents, links, references, markers, assets) and what it could not check:
- local results;
- code links in reports and research;
- references to other repositories.

## Supported Markdown

**Code**
- Fenced code blocks with ``` or `~~~`, closed by a fence of the same character at least as long.
- Inline code spans of any number of backticks.
- HTML comments, also across lines.

Nothing inside them is a link. Markers are comments, so they are read before comments are removed but after inline code is.

**Links**
- Inline links and images with optional titles, angle-bracket targets and balanced parentheses.
- Reference definitions `[id]: target`; footnotes `[^1]:` are not links.
- `href` and `src` attributes.

**Headings**
- ATX headings `#` to `######`. Setext headings (underlined) are not recognised.
- Indented code blocks are not recognised; use fences.
- Heading anchors follow GitHub:
  - the rendered text: link text without the link, inline code content, no emphasis markers or tags;
  - lower case;
  - letters, marks, numbers, `_` and `-` of any script are kept, every space becomes a hyphen, everything else is removed;
  - repeated headings get `-1`, `-2`.
- `<a name>` and `<a id>` also define anchors.
- Anchors are compared without regard to case; paths with it.

## Settings

| Key | Default | Meaning |
|---|---|---|
| `docs` | `docs` | documentation folder |
| `index` | `<docs>/README.md` | entry point for reachability |
| `genres` | the seven genres of the rules | folders that are genres |
| `extraFolders` | none | other top-level folders inside `docs/`, such as `marketing` |
| `assetFolders` | `<docs>/assets` | folders checked by **assets** |
| `assetOwners` | none | folder → file whose existence keeps the folder used |
| `codeRoots` | whole repository | where **code-to-docs** looks |
| `exclude` | none | glob patterns of files no check reads |
| `externalRepos` | none | first path components that name other repositories |
| `resolveBareNames` | `false` | resolve `File.cs:12 → Symbol` by a unique file name |
| `sectionRefs` | `false` | allow `docs/x.md § N` in code |
| `specHeadingForbidden` | date, `M4.2`, `I25`, `Proposal`, `Decision` | regular expressions for spec headings |
| `relatedPlansHeadings` | `Related plans` | headings of sections that may link to plans |
| `reportNamePattern` | starts with `YYYY-MM-DD-` | regular expression for report file names |
| `localResultsAllowedIn` | `reports`, `research` | genres that may link to local results |
| `enabled` | all checks | checks that block; `--report` runs all |
| `baseline` | `tools/docs-warden/baseline.json` | baseline file |
| `pluginsDir` | `tools/docs-warden/plugins` | folder of plugin modules |

An unknown key is an error.

## Plugins

Every `.py` file in the plugin folder (except those starting with `_`) is loaded. A plugin may define three names:

- **`SOURCES`:** a dict of name → function returning a list (for `lint:list`) or a value (for `lint:value`);
- **`GENERATORS`:** a dict of name → function returning the Markdown of a generated block;
- **`CHECKS`:** a list of functions that report violations of their own.

Each function receives a context with:
- `read_text(path)` and `read_json(path)`, which read from the same snapshot as the checks;
- `exists(path)`;
- `files(prefix)`;
- `root`, `staged` and `settings`;
- `add(check, file, line, message, hint, key)`.

Violations from plugin checks always count and use the baseline like any other.

## Hooks

`install-hooks` writes shims named `pre-commit` and `pre-merge-commit` into the folder `git rev-parse --git-path hooks` names. That is normally `.git/hooks`, or the folder of `core.hooksPath` if a project already uses one.

- A shim calls `python3 <path of warden.py> --staged --quiet` from the repository root.
- An existing hook of the same name is renamed to `<name>.local`, and the shim runs it first. Running `install-hooks` again replaces only the shim.
- Other hooks, including the Git LFS hooks, are not touched.

## Tried and dropped

- **Three separate `git grep` runs for asset mentions** (2026-12): by path suffix, by bare name, and by folder with an extended regular expression. On a repository of about six thousand files they took 3.3 seconds. One fixed-string search with matching in Python takes about 0.7.

## Related plans

- [Linter plan](../plans/linter.md): renaming documents with their baseline entries, moving line numbers, setting up and updating projects.
