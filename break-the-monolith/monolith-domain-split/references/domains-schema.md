# domains.json schema and path rules

`validate_domains.py` enforces everything on this page. Fields marked (script) are written by a script: never
edit them by hand.

```json
{
  "repository": "<name>",
  "code_loc": 0,
  "primary_languages": {"Java": 0},
  "grouping_signal": "build-modules | packages | directories | other",
  "domains": [
    {
      "id": "kebab-case-id",
      "name": "Human name",
      "kind": "business | platform | generated | vendored | migration | tooling",
      "description": "1-3 sentences on business purpose (max 600 characters are used in prompts)",
      "paths": ["relative/dir/one"],
      "exclude_paths": ["relative/dir/one/owned-by-other-domain"],
      "root_files": false,
      "loc": 0,
      "languages": {"Java": 0},
      "entry_points": ["relative/file/or/class"],
      "depends_on": ["other-domain-id"],
      "dependency_counts": {"other-domain-id": 0},
      "cohesion": 0.0,
      "confidence": "high | medium | low"
    }
  ],
  "unassigned_paths": []
}
```

| field | type | rule |
|---|---|---|
| id | string | kebab-case, unique. Derive it from the main path (module name). Keep ids stable across reruns. |
| name | string | non-empty |
| kind | string | one of the six kinds, see `kind-taxonomy.md` |
| description | string | non-empty, no `TODO` (the validator fails on `TODO`) |
| paths | list of strings | repository-relative folders. Empty only when `root_files` is true. |
| exclude_paths | list of strings | see "Exclusions" below |
| root_files | boolean | exactly one domain is true: it owns the files directly in the repository root |
| entry_points | list of strings | optional; files or classes you sampled |
| confidence | string | see `kind-taxonomy.md`; `high` needs cohesion >= 0.7 |
| loc, languages, code_loc, primary_languages | (script) | written by `validate_domains.py` |
| depends_on, dependency_counts, cohesion, internal_imports, outgoing_imports | (script) | written by `derive_deps.py` |
| dependency_cycles, cycle_evidence, boundary_leaks, graph_quality, deps_fingerprint | (script, top level) | written by `derive_deps.py` |
| unassigned_paths | list of strings | folders deliberately left to no domain; their LOC counts as uncovered (limit 2%) |

## Path rules

- Paths are repository-relative folders that exist, written with `/`, without globs, without a leading `/`, and
  never resolving outside the repository (no `..`, no symlink escape).
- Never use `.` or a top-level container (`src`, `app`, `base`, `dev`, `test`, `migration`) as a path when its
  subfolders belong to other domains. Use the most specific folders instead.
- A folder appears in at most one domain's `paths`.
- A file belongs to the domain that owns its nearest owned ancestor folder, unless that domain excludes a folder
  in between. Files directly in the root belong to the `root_files` domain.

## Exclusions

- Nested ownership: when domain B owns `a/x` and the nearest owned ancestor `a` belongs to domain A, `a/x` must be
  in A's `exclude_paths`. `propose_domains.py` computes these; the validator fails when one is missing.
- Every `exclude_paths` entry must be a folder inside one of this domain's own `paths` AND either owned by another
  domain or listed in `unassigned_paths`. Anything else is an error: an excluded folder that nobody owns would be in
  no worktree and no prompt, an analysis gap nobody sees.
- Coverage honours exclusions: an excluded, unowned folder counts as uncovered.

## Fingerprints

- `derive_deps.py` stores `deps_fingerprint` (ids, paths, excludes, root_files). If you change ownership afterwards,
  the validator fails with "depends_on is stale": run `derive_deps.py` again.
- `make_prompts.py` stores `prompts_fingerprint` in `analysis-prompts.json`. `validate_domains.py --final` fails
  when domains changed after the prompts were generated.
