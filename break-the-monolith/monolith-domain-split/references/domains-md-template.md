# DOMAINS.md template

Write `ATXDocumentation/domain-split/DOMAINS.md` with these headings, in this order. `validate_domains.py --final`
checks the headings (case-insensitive), that every domain id appears, that every dependency cycle's ids are under
"Boundary violations", and that the file contains no `TODO`.

```
# Domains of <repository>

## Grouping signal
<build-modules | packages | directories | other>, and why (2-4 sentences). Mention if the repository is a
monorepo of unrelated products, and that each product was split on its own.

## Domains
| id | name | kind | LOC | languages | depends_on | cohesion | confidence |
|---|---|---|---:|---|---|---:|---|
<one row per domain, values copied from domains.json>

## Import graph quality
<graph_quality per language from domains.json; say which languages have no import graph>

## Boundary violations
<every dependency_cycles entry with the top import counts from cycle_evidence, and every boundary_leaks entry
(platform -> business). Write "None." when both are empty.>

## Domain details
### <id>: <name>
<description, main paths, entry points sampled, notes on what was moved and why>

## Validator output
<the last validate_domains.py output: the JSON block and every WARN line; on failure also every ERROR line>

## How to analyse each domain
<copy the section below verbatim: keep the <repo>, <id>, <dir> and <out> placeholders as they are>
```

## Section to copy verbatim

> Run one analysis per business or platform domain, each in its own git worktree that holds only that domain's
> files, so the run cannot read or document other domains and runs cannot overwrite each other's
> ATXDocumentation. `<out>` is `<repo>/ATXDocumentation/domain-split`; the scripts are this transformation's
> `scripts/` folder, copied outside the repository (`$MDS`).
> ```
> python3 "$MDS/make_domain_workspace.py" --repo <repo> --domains <out>/domains.json --id <id> --out <dir>
> atx custom def exec -n AWS/comprehensive-codebase-analysis -p <dir> -x -t --configuration <out>/configs/<id>.json
> ```
> Use the `analyse_path` the first command prints as `-p` when the repository is a sub-folder of a git checkout.
> `analysis-prompts.json` lists the domains largest first.
>
> Run the analyses one after another, or in small batches of at most 3: all worktrees share one `.git`, so many
> parallel runs contend for git locks. atx commits its output to an `atx-result-staging-*` branch, not to the
> branch you started from.
>
> Clean up after each run, once its results are saved:
> ```
> python3 "$MDS/make_domain_workspace.py" --repo <repo> --domains <out>/domains.json --id <id> --out <dir> --remove
> ```
> This runs `git worktree remove` and a safe `git branch -d domain-<id>`; it keeps the branch if it has
> unmerged commits. `git sparse-checkout` in a worktree sets `extensions.worktreeConfig` in the repository's git
> config; that is harmless and can stay.
>
> Without git there is no worktree isolation: run the analysis on the whole folder with
> `--configuration <out>/configs/<id>.json`, and the include/exclude list in the prompt is the only scope
> control.
