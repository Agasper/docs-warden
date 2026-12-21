# Linter: what is left

The linter core is built and described in [spec/linter.md](../spec/linter.md); the report on building it is [2026-12-21-linter-core](../reports/2026-12-21-linter-core.md). This plan holds what is not built yet.

## Commands

| Command | What it will do | Why it is needed |
|---|---|---|
| `warden.py rename-map <map.json>` | rewrite links in documents, code, configuration and agent instructions by a map of old and new paths with anchors, and move baseline entries with the documents | moving a hundred documents by hand breaks links; today a renamed document leaves stale baseline entries behind |
| `warden.py reanchor` | move line numbers of `path:line → Symbol` references to where the symbol now stands, carrying them through `git diff`; references whose symbol is gone are only reported | without it, every edit above a referenced line forces a manual fix |
| `warden.py init` | create the genre folders, `docs/README.md` from the template, `docs-warden.json`, the hook shims, and print the agent snippet | a new project should start in one command |
| `warden.py update` | replace the copy of `warden.py` with the latest version from this repository and show what changed | copies in projects drift from the source |

`rename-map` also has to handle:

- symbolic links whose target is a moved document: retarget them;
- generated source files: report them, so their generator is run instead of a text replacement;
- links in a tracker such as Trello: print the map in a form a script can apply through the tracker's API.

## Measurements

- **Container.** Time `--staged` inside a container that mounts the repository from the host. On the host it takes 0.78 seconds for about six thousand files (report); the target is under one second in both places.
- **Hooks under real conditions.** Commit, checkout, merge and push with the shims on a repository that uses Git LFS with a custom transfer adapter, on the host and in the container.

## Adopters

1. **First adopter:** a Unity and .NET game project with about a hundred documents in one folder, a JSON game configuration and protobuf contracts. It starts with `--report` on a fixed commit and adopts the rules by [§11 of the rules](../spec/rules.md#11-adopting-the-rules-in-an-existing-project). Its first report run is in the report on the core.
2. **Second adopter:** a project that already has an in-house linter of this kind, with about 1100 anchored line references and 16 list markers. Its general checks are replaced by the core with `resolveBareNames` and `externalRepos`. Its own checks (assembly boundaries, UI strings, file size) become plugins.

The core is general enough when both adopters run on it without special cases in the core.

## Open questions

1. Language of messages: English only, or messages and default patterns per language? The first adopter writes its documents in Russian and already needs `relatedPlansHeadings` in Russian.
