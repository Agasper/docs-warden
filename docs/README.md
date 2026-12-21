# Documentation of docs-warden

This repository follows its own rules, and `warden.py` checks it on every commit.

## spec

| Document | Answers |
|---|---|
| [rules.md](spec/rules.md) | How documentation is kept: genres and folders, rules for the spec, plans, reports and research, forms the machine checks |
| [linter.md](spec/linter.md) | How `warden.py` works: what it reads, its checks, baseline, supported Markdown, settings, plugins and hooks |

## plans

| Document | Answers |
|---|---|
| [linter.md](plans/linter.md) | What remains for line references, project setup, updates and adopters |

## reports

| Document | Answers |
|---|---|
| [2026-12-21-linter-core.md](reports/2026-12-21-linter-core.md) | What the linter core contains, how it was tested, what its first run on a real project found |
| [2026-12-21-linter-review.md](reports/2026-12-21-linter-review.md) | What two independent reviews of the linter found, what version 0.2.0 fixed, how it was tested |
| [2026-12-21-rename-map.md](reports/2026-12-21-rename-map.md) | How version 0.3.0 was tested for file moves, reference updates and baseline migration |

## research

| Document | Answers |
|---|---|
| [approaches.md](research/approaches.md) | Which approaches were considered (OpenSpec, ADR, Diátaxis, status fields, hook frameworks) and why they were taken or not |
