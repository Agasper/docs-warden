# File moves in docs-warden 0.3.0

Report from 2026-12-21. The tested revision was the 0.3.0 working tree based on commit `c32b021`. The [command specification](../spec/linter.md#moving-files-with-rename-map) describes the map format.

## What changed

The new `rename-map` command calculates moves and edits from one working tree snapshot. The Markdown parser now records where each literal target starts. This lets the command replace the destination even when the label, title or a nearby code example repeats the same text.

## Scenarios

Each scenario ran the command in a temporary Git repository.

- Moving a document changed both incoming and outgoing links. A stationary image still resolved. A byte order mark, CRLF line endings and a link title survived the move.
- Links inside labels, reference definitions and HTML attributes changed in place. Examples in comments, code spans and fenced blocks stayed intact.
- A section redirect applied both with and without a file move. Code, configuration and script references kept their prefixes, punctuation and section numbers.
- Two identical broken links kept their baseline count after the reference and document paths changed. A path embedded in a custom key changed without affecting a longer file name.
- Relative and absolute symbolic links still reached their targets. The absolute link test exposed two spellings of the same repository root. The command now recognises both.
- A folder move included an untracked image and left it untracked. The JSON output listed each moved file. Generated, excluded and attic files stayed in place.
- The preview left the index and working tree clean. Invalid destinations failed before the first move.

## Results

The full suite included 12 new scenarios for `rename-map`.

| Check | Result |
|---|---|
| `python3 -m unittest discover -s tests` on Python 3.14.6 | 69 passed |
| The same suite on Python 3.9.17 | 69 passed |
| `python3 warden.py` on this repository | 8 documents, 34 links, 15 paths in documents, 0 errors |

The staged baseline comparison still treats a changed key as a new entry. The migration tests checked the rewritten baseline against the working tree.
