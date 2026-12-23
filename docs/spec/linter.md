# Linter

`warden.py` checks the forms of the [rules](rules.md) that a machine can check.

- **Form.** One Python file; it needs Python 3.9 or later and git 2.24 or later, nothing else.
- **Placement.** A project copies it to `tools/docs-warden/warden.py`.
- **Settings.** They live in `docs-warden.json` at the repository root.

## Trust

Project plugins are Python code that the linter imports and runs with your rights. Run it only on repositories you trust, or pass `--no-plugins`. The plugin folder must lie inside the repository.

## What it reads

**Problem.** Several people and agents work in one working tree. If the hook read the working tree, someone else's unfinished change would block a commit, and a commit that stages a configuration change without its document fix would pass.

**How it works.**

**With `--staged`, every input comes from the git index:**
- the file list comes from `git ls-files --stage`;
- contents come from `git cat-file --batch` in batches;
- searches use `git grep --cached`.

Documents, link targets, configuration, markers, settings, `.gitignore` files and the baseline all come from the version being committed. `GIT_INDEX_FILE` is respected, so `git commit <path>` and `git commit -a` are checked as committed. An unresolved merge conflict is a setup error.

**Without `--staged`, it reads the working tree.** The file list and the searches include untracked files that git does not ignore.

**What counts as ignored** is decided by the project's `.gitignore` files of the checked version only. They are copied into an empty scratch repository and asked there, so unstaged edits to `.gitignore`, `.git/info/exclude` and personal exclude files make no difference. The scratch repository does not see `GIT_DIR` and the other variables that git passes to hooks, so a commit in a linked worktree changes nothing in the project's repository.

**What it never does:**
- walk the file system: build output, dependencies and editor caches are invisible because git does not track them;
- read binary assets: `git grep` skips binary files, and only files named by markers or line references are read as text;
- depend on the user's git settings for colour and columns in `git grep` output.

Plugins are loaded from the working tree in both modes.

**Speed.** The two `git grep` runs run in parallel with Markdown parsing:
- references from code to documents;
- mentions of assets.

The asset search is one short extended regular expression: the extensions of the assets, their extensionless names and the names of the asset folders. git grep slows down sharply with many patterns, above all on the index, so the expression does not grow with the number of assets; matching lines to particular files happens in Python.

## Commands

| Command | What it does |
|---|---|
| `warden.py` | check the working tree; exit code 1 on errors |
| `warden.py --staged --quiet` | check the staged version and print errors only; the hook runs this |
| `warden.py --report` | print every violation of every check, grouped by check, ignoring the baseline and the `enabled` setting; exit code 0 unless the setup is broken |
| `warden.py --accept-baseline` | write the current violations of enabled checks to the baseline; refuses if that would add any. Writing the baseline can change what is found (a document may name the baseline file), so the check runs again until the result settles |
| `warden.py --accept-baseline --staged` | the same for the staged version: writes the baseline file and stages it, so unstaged work of others does not leak into it |
| `warden.py --accept-baseline --adopting` | allowed to add violations; only while a project adopts the rules |
| `warden.py generate` | rewrite every generated block from its generator, keeping the byte order mark and line endings of the file |
| `warden.py assets` | list unused assets; with `--delete`, remove them: tracked files with `git --literal-pathspecs rm`, untracked ones from disk |
| `warden.py rename-map <map.json>` | move files in the working tree and update references, symbolic links and baseline entries |
| `warden.py install-hooks` | install the hook shims |

Options:
- `--root` points at another repository, `--config` at a settings file outside it;
- `--no-plugins` skips the project plugins.

Exit code 2 means the setup or the environment is broken: bad settings or baseline, a failing plugin, a merge conflict, a git failure, or an internal error, which also prints a trace.

### Moving files with rename-map

Moving a document can break links in both directions. The command resolves each reference in the original tree and writes it relative to the final location of the referring document. This also covers a link from a moved document to a file that stays in place.

The map is a JSON object. Write paths from the repository root with `/` separators. For example, this map moves a file and an image folder. It also redirects references to one section that the author has split out into a guide.

```json
{
  "docs/map.md": "docs/spec/map.md",
  "images/maps": "docs/assets/maps",
  "anchors": {
    "docs/map.md#editing": "docs/guides/editor.md#edit-a-map"
  }
}
```

- **Preview.** `--dry-run` lists moves, edits and files to regenerate without writing to disk or changing the index. `--print-map` writes the expanded JSON object of old and new file paths to stdout and sends messages to stderr. Combine the two for a preview. On its own, `--print-map` applies the changes.
- **Moves.** A folder rule covers its files and subfolders. The most specific source wins. The command checks for missing sources, conflicting destinations and paths through symbolic link parents before moving files. It creates parent folders, runs `git mv` for tracked files and moves untracked files without staging them. Content edits stay in the working tree. Review and stage them together with the moves.
- **References.** The command updates the [supported Markdown links and images](#supported-markdown), including reference definitions and HTML attributes, and repository paths in inline code, including line references. A leading `/` on a Markdown destination still means the repository root. In code, configuration and scripts it uses the [code-to-docs](#code-to-docs) search and keeps section numbers and path prefixes.
- **Sections.** An optional `anchors` entry takes precedence over a file move. Its value names the final file and heading. It also applies to a local fragment such as `#editing`. The author moves the section text and edits the headings.
- **Symbolic links.** The target is recalculated when either end moves. Relative links stay relative and absolute links stay absolute.
- **Exceptions.** Files ignored by git, files in the attic and files matching `exclude` stay in place. The command leaves affected files matching `generatedPatterns` untouched and lists them for regeneration. It skips the input map when rewriting references and loads no plugins.

Keep the input map outside the files checked by the linter. It contains old references by design. After the move, regenerate the listed files and run `warden.py`.

## Checks

**What a check is.** Each check has a name used in the output, in the `enabled` setting and in the baseline. Every error names the file and line, says what is wrong and, where it can, what to do.

**What `enabled` changes.** Turning a check off never changes what the others find: the linter runs whatever produces the findings of the enabled checks, then keeps only theirs. A link to a missing local file is reported under **local-results**, so with only **links** enabled it is not an error.

### links

Every link in a Markdown file outside the attic resolves to an existing file, folder or heading anchor. That covers inline links and images, images inside link text, reference definitions, uses of definitions, and HTML `href` and `src` inside tags.

- External targets (with a scheme such as `https:` or starting with `//`) are skipped.
- **Resolution.**
  - Backslash escapes in a target are removed.
  - A target is URL-decoded and resolved relative to the document; a leading `/` means the repository root.
  - Symbolic links are followed component by component, so `..` after a link goes up from its target.
  - Absolute link targets count only if they point inside the repository.
- **Not checked.** In `reports/`, `research/` and `plans/`, links to missing files outside `docs/` are counted as not checked: they point at code as it was or as it will be. The same goes for links into submodules.
- **Local results.** A link to a file that git ignores is reported under **local-results**.
- **Wrong anchors** get a suggestion: the heading with the same section number, or the closest heading.

### code-to-docs

References to documents in tracked files outside `docs/` resolve. Markdown files are left to **links** and **docs-to-code**. The linter's own file, its settings, its baseline and excluded files are skipped.

- **What a reference is.** `docs/<path>.md`, optionally with `#anchor` and with `§ N` after it.
  - One or more leading `../` or `/` are allowed.
  - A match right after another `/` is part of a URL and is ignored.
  - `.md` must end the name, so `<docs>/x.md.meta` is not a reference.
- **Anchors.** A heading anchor is checked when present, and is not required.
- **Section numbers.** `§ N` is an error unless `sectionRefs` is on; then the document must have a heading that starts with that number.
- A reference to a document in the attic is reported under **genre**.

### docs-to-code

Applies to documents outside `reports/`, `research/`, `plans/` and `attic/`, including Markdown files outside `docs/`.

Only two forms in inline code are contracts:

1. **A path from the repository root.**
   - Its first component must be a top-level entry of the checked version or of `HEAD`, so a path into a folder deleted by this commit is still checked.
   - It contains no spaces, `* ? < > { } $ | : …`, quotes or `://`.
   - A leading `./` is dropped, a trailing `/` is allowed, and a `#anchor` after a Markdown path is checked.
   - A missing path is an error. A path to a file that git ignores, or into a submodule, is counted as not checked: a guide may say where the build goes.
2. **A line reference `path:line → Symbol`.**
   - Form: `->` is accepted for `→`; lines may be ranges and lists: `12-14,30`.
   - Any line reference whose path contains `/` is a contract, unless its first component is listed in `externalRepos`; then it is counted as not checked.
   - Each named line must exist, a range must not run backwards, and the symbol must stand as a whole word within three lines of the named lines. Otherwise the error says where the symbol stands now.
   - A line reference without a symbol is an error.
   - A bare file name resolves only with `resolveBareNames`, and only if it is unique. A bare name that matches no file and has no symbol, like `127.0.0.1:5432`, is plain text.

A Markdown link with a `#L123` anchor to a source file, in these documents, is an error: it is a line reference without a symbol.

Everything else in inline code is plain text.

### values

Markers in Markdown files outside the attic, read outside code blocks and inline code:

| Marker | Rule |
|---|---|
| `<!-- lint:list … -->` | the names in inline code on the following lines, up to the first empty line, equal the names from the source; duplicates on either side are errors. A name is the inline code up to the first space or `(`. |
| `<!-- lint:value … -->VALUE<!-- /lint:value -->` | on one line; the value equals the source (see below). |
| `<!-- generated:NAME -->` … `<!-- /generated:NAME -->` | the lines between equal what the plugin generator `NAME` returns, ignoring trailing spaces and blank lines at the edges. |

How a value is compared:
- **Numbers** are compared exactly as decimals: spaces, no-break and thin spaces are ignored, and a single comma counts as a decimal point.
- **`true`, `false` and `null`** are compared as JSON words.
- **Anything else** is compared as text without surrounding `*`, `` ` `` and `_`.

Sources of a list or a value:

- **`src=<file> re=<expression>`**, optionally with `in=<expression>`.
  - The expression has exactly one group and finds the names in the file.
  - `in=` first narrows the file to its first match: group 1 if it has one, otherwise the whole match.
- **`json=<file>:<path>`.**
  - The path is dot-separated; `[*]` takes every element of an array, `[3]` one element.
  - `where=<field>!=<value>` or `where=<field>==<value>` filters the elements of the last `[*]`. The value is read as JSON, and a missing field counts as `null`.
  - JSON numbers are read exactly.
- **`source=<name>`:** a function from a project plugin.

Source files are found through symbolic links.

A violation of a marker is keyed by the marker and the mismatch itself. A baseline entry for one wrong value does not cover a different wrong value under the same marker.

### genre

- **Spec headings** must not match `specHeadingForbidden`. By default these are a date, a milestone or iteration number like `M4.2` or `I25`, `Proposal` and `Decision`.
- **Plans.** A spec document may link to `plans/` only inside a level-two section whose heading is one of `relatedPlansHeadings`. Where a reference link is used counts, not where it is defined. The position of that section in the document is not checked.
- **Attic.** Nothing outside the attic links into it: neither documents nor code.
- **Report names** match `reportNamePattern`, except `README.md`.
- **Folders.** A Markdown file in a folder under `docs/` that is neither a genre, nor in `extraFolders`, nor an asset folder is an error. Documents directly in `docs/` are allowed while a project migrates.

### reachability

Every Markdown file under `docs/` outside the attic and the asset folders must be reachable from the index (`docs/README.md` by default).

- **What reachable means.** Linked from the index, or from a `README.md` that is itself reachable.
- **Folder links.** A link to a folder reaches the `README.md` inside it.
- **What does not count.** Links from other documents and reference definitions that nothing uses.

### assets

Every file and symbolic link in the asset folders is used, except Markdown files, which are documents. A file is used when:

- a link outside the attic points to it, directly or through a symbolic link, or points to a folder that contains it. A link to an asset folder itself does not count, or one link would excuse every file;
- it lies in a folder from `assetOwners` whose owner exists; if the owner does not, that is an error of its own;
- a symbolic link outside the asset folders points to it;
- a tracked text file outside the attic mentions it by path. The linter's settings and baseline do not count. Candidates are path-like words and quoted strings, so paths with spaces count; `%20` is decoded.
  - the last two path components (`art/pic.png`) count from anywhere;
  - a bare file name counts only from a file in the same folder;
  - the last two components of an asset folder count only from files that are not Markdown;
- it is pointed to or mentioned by an asset that is itself used.

Computed paths, such as an icon name joined to a folder in code, are not seen. Such folders are declared in `assetOwners`.

### local-results

A Markdown link to a file that git ignores is allowed only in documents of the genres in `localResultsAllowedIn` (`reports` and `research` by default). There it is counted and listed in the summary. Elsewhere it is an error.

## Baseline

**Problem.** A project that adopts the rules has hundreds of old violations. The checks must block new ones from the first day without forcing everything to be fixed at once.

**How it works.**

- **Format.** The baseline (`tools/docs-warden/baseline.json` by default) lists violations as check, file, key and count. The key is the offending text, such as the link target or the heading, not the line number, so editing elsewhere in the file does not disturb it. A malformed baseline is a setup error.
- **Matching.** A violation that matches an entry with count left is accepted; any other is an error.
- **Stale entries.** An entry whose count exceeds the violations still found is an error too, until `--accept-baseline` removes it. Plugin checks count as known even when they find nothing, so their stale entries are reported as well.
- **Growth.** With `--staged`, the baseline being committed is compared with the one in `HEAD`, and during a merge with the larger of `HEAD` and `MERGE_HEAD`. Any entry that grew is an error unless the commit runs with `DOCS_WARDEN_ADOPTING=1`.
- **Writing.** The baseline is written atomically. Paths that are not valid UTF-8 are escaped in the JSON.
- **Renames.** `rename-map` moves entries with their files and rewrites paths in keys, including relative link targets. Counts are preserved. A manual rename leaves the old entries stale. The staged growth check still compares the exact keys against the parent revisions, so a migration that changes baseline keys needs the same `DOCS_WARDEN_ADOPTING=1` review as initial adoption.

## Summary

Without `--quiet`, a run ends with the number of errors and counts of what it checked: documents, links, references, markers, assets. It also lists what it could not check: local results, code links in reports, research and plans, links into submodules, paths to local or submodule files, references to other repositories.

## Supported Markdown

**Code and comments**
- Fenced code blocks with ``` or `~~~` at any indentation, closed by a fence of the same character at least as long.
- Inline code spans of any number of backticks.
- HTML comments, also across lines.

These are found left to right in one pass, so `<!--` inside inline code opens no comment. Nothing inside them is a link. Markers are comments, so they are read from the comments that pass finds.

**Links**
- **Inline.** Inline links and images, with optional titles, angle-bracket targets, escaped characters and one level of balanced parentheses. Link text may span lines within a paragraph, and images inside link text are found.
- **References.** Definitions `[id]: target`, followed only by an optional title. `[decided 2026-11-14]: text` is not a definition, and footnotes `[^1]:` are not links. Full, collapsed and shortcut uses of a definition are found.
- **HTML.** `href` and `src` attributes count inside HTML tags only; `id` and `name` there define anchors.

**Headings**
- ATX headings `#` to `######`, also inside block quotes.
- **Anchors** follow GitHub:
  - the rendered text: link text without the link, inline code content, no emphasis markers or tags, HTML entities decoded, escaped characters kept;
  - lower case;
  - letters, marks, decimal digits, `_` and `-` of any script are kept, every space becomes a hyphen, everything else is removed;
  - repeated headings get `-1`, `-2`, skipping anchors already taken.
- Anchors are compared without regard to case; paths with it.

**Not recognised**
- setext headings (underlined);
- indented code blocks (use fences);
- headings inside list items;
- link text that spans a blank line.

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
| `exclude` | none | git glob patterns of files that are not checked; links into them are still resolved |
| `generatedPatterns` | `["**/Generated/**"]` | git globs for files that `rename-map` leaves to their generators. An empty list disables this exception. The checks still read these files |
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

**Validation.** Every key is type-checked. Paths must stay inside the repository. An unknown key or a wrong type is a setup error.

**`exclude` and `generatedPatterns`** follow git's glob rules and are relative to the repository root:
- `*` stays inside one folder;
- `**/` crosses folders;
- `notes/**` covers everything under `notes/`.

## Plugins

Every `.py` file in the plugin folder (except those starting with `_`) is imported as a module under its own name, so dataclasses and similar code work. A plugin may define three names:

- **`SOURCES`:** a dict of name → function returning a list (for `lint:list`) or a value (for `lint:value`);
- **`GENERATORS`:** a dict of name → function returning the Markdown of a generated block;
- **`CHECKS`:** a dict of check name → function that reports violations. A check name must not be one of the core checks.

Each function receives a context with:
- `read_text(path)` and `read_json(path)`, which read from the same snapshot as the checks and follow symbolic links;
- `exists(path)`;
- `files(prefix)`;
- `root`, `staged` and `settings`;
- `add(check, file, line, message, hint, key)`.

Violations from plugin checks always block and use the baseline like any other. A plugin that raises an exception is a setup error naming the plugin.

## Hooks

`install-hooks` writes shims named `pre-commit` and `pre-merge-commit` into the folder `git rev-parse --git-path hooks` names.

- **Where.** If that folder lies outside the repository, as with a `core.hooksPath` shared by several repositories, the command refuses and suggests calling the linter from the existing hook manager. It needs git 2.24 or later, which introduced `pre-merge-commit`.
- **What the shim does.**
  - It calls `python3` with the shell-quoted path of `warden.py` relative to the repository root, with `--staged --quiet`.
  - On a branch that has no copy of `warden.py` yet, such as a hotfix branch from before the linter, it does nothing.
- **Existing hooks.**
  - Everything is checked before anything is changed.
  - An existing hook of the same name, also a symbolic link, is renamed to `<name>.local`, and the shim runs it first. A hook that decides what to do by its own name (`$0`) sees `<name>.local` instead; such a hook should call the linter itself.
  - Running `install-hooks` again replaces only the shim.
  - Other hooks, including the Git LFS hooks, are not touched.

## What the linter does not check

These rules are kept by people and agents:
- **meaning:** whether the prose matches the code;
- **decisions:** whether a decision sits inside its rule, and the dates of decision marks;
- **the spec:** what goes into `## Tried and dropped`, and where `## Related plans` stands;
- **reports and research:**
  - whether reports state their revision and link to code by permalink;
  - whether reports stay unchanged after they close;
  - whether research states its question and marks facts and ideas;
- **plans:** whether a closed plan was retold into the spec.

## Tried and dropped

- **Three separate `git grep` runs for asset mentions** (2026-12): by path suffix, by bare name, and by folder with an extended regular expression. On a repository of about six thousand files they took 3.3 seconds. One fixed-string search with matching in Python takes about 0.7.
- **Searching for every asset name** (2026-12). The search grew with the number of assets: 2.6 seconds for about 1400 names.
- **Many fixed-string patterns on the index** (2026-12). With about 400 patterns, `git grep --cached` took 96 seconds on a repository of about eight thousand files; a regular expression with a few hundred alternatives did not finish in two minutes. One expression with about twenty alternatives takes about a second.
- **Reading the working tree's `.gitignore` in the staged check** (2026-12). An unstaged edit to `.gitignore` or a personal exclude file changed whether a link counted as broken or as a local result.
- **Running the scratch repository in the environment of the hook** (2026-12). In a linked worktree git gives the hook `GIT_DIR`, so `git init` opened the project's repository and wrote `core.bare = true` to its shared settings. After that `git status` failed in the main working tree.

## Related plans

- The [linter plan](../plans/linter.md) covers moving line numbers and setting up and updating projects.
