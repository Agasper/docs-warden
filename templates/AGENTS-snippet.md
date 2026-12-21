## Documentation

Documentation lives in `docs/` and follows the docs-warden rules (`docs/README.md` links to them). Start with `docs/README.md`, then the spec of your area.

- `docs/spec/` describes only what works in the main branch, in the present tense. Plans go to `docs/plans/`, history to `docs/reports/`, studies to `docs/research/`.
- A decision is written inside its rule as problem → rule → why, with one `[decided YYYY-MM-DD]` mark. No separate decision paragraphs, no copies in other documents.
- Closing a work item includes closing its plan: invariants and pitfalls are retold into the spec, steps and measurements go to a dated report, the plan is deleted.
- If the code and the spec disagree, fix one of them in the same change.
- Line references to code are written `File.cs:123 → Symbol`. Lists that repeat code or configuration stay under their `lint:list` marker.
- The pre-commit hook runs the documentation linter. Do not bypass it with `--no-verify`.
