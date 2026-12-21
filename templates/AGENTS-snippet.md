## Documentation

Documentation lives in `docs/` and follows the docs-warden rules (`docs/README.md` links to them). Start with `docs/README.md`, then the spec of your area.

- `docs/spec/` describes only what is in force in the main branch, in the present tense. Procedures go to `docs/guides/`, plans to `docs/plans/`, history to `docs/reports/`, studies to `docs/research/`.
- A decision is written inside its rule as problem → rule → why. No separate decision paragraphs, no copies in other documents. Add `[decided YYYY-MM-DD]` only when the date is known.
- Values that live in code or configuration are not copied by hand: use a `lint:list` or `lint:value` marker, or a generated block.
- Closing a work item includes closing its plan: invariants and pitfalls are retold into the spec, steps and measurements go to a dated report, the plan is deleted.
- If the code and the spec disagree, fix one of them in the same change.
- Deleting or moving a document deletes or moves its assets in the same change.
- The temporary folder (for example `artifacts/`) holds only disposable things and may be emptied at any time. Anything worth keeping, including iterations and sources of content, goes into git right away.
- The pre-commit hook runs the documentation linter on the staged version. Do not bypass it with `--no-verify`.
