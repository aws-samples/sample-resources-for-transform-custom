---
name: monolith-domain-split
description: Splits a large monolith (1M+ LOC) into business domains with deterministic inventory, proposal, validation and dependency scripts, so each domain can be analysed on its own. Outputs domains.json, DOMAINS.md, analysis-prompts.json and sparse files; does not change source code.
---

# Monolith Domain Split

Produce a **complete, non-overlapping partition** of a monolith into domains, so each business domain can then be
analysed on its own (for example with `AWS/comprehensive-codebase-analysis`, one run per domain). The repository is
**read-only**: never edit, move or delete source files. Write only under `ATXDocumentation/domain-split/`.

## Step 0: not on Windows, Python, scripts (run first, before anything else)
This transformation runs on **Linux and macOS**, including WSL 2. It does **not** support Windows. Do these checks
in this order, before reading the repository or writing any file. The first one needs no Python.

**0a. Operating system, without Python.** Run `uname -s`. Continue ONLY if the output is exactly `Linux` or
`Darwin`. Treat ANY other result as Windows, for example:
- `uname` is not found (PowerShell: `The term 'uname' is not recognized`; `cmd.exe`: `'uname' is not recognized as an internal or external command`);
- the output starts with `MINGW`, `MSYS` or `CYGWIN` (Git Bash, MSYS2, Cygwin);
- any error, or no output.

If Windows is detected: **STOP immediately**, whether or not Python is installed. Do not run any other step, do not
create `ATXDocumentation/`, and do not change any file. End the transformation and report exactly this message:
  `ERROR: monolith-domain-split does not support Windows; detected Windows. Nothing was analysed or changed. Run this transformation on Linux or macOS, for example in WSL 2, a Linux VM, a container or a cloud instance.`

**0b. Python.** Run `python3 --version`. If `python3` is not found or is older than 3.8, STOP, change nothing, and
report: `ERROR: monolith-domain-split needs Python 3.8 or later (python3). Nothing was analysed or changed. Install Python 3 and run the transformation again.`

**0c. Scripts, outside the repository.** Create a temporary folder and put every file of this transformation's
`scripts/` folder there (download each one: `common.py`, `check_platform.py`, `inventory.py`, `query_inventory.py`,
`propose_domains.py`, `validate_domains.py`, `derive_deps.py`, `make_prompts.py`, `make_domain_workspace.py`):
```
MDS=$(mktemp -d)
REPO=<absolute path of the repository>
OUT="$REPO/ATXDocumentation/domain-split"
python3 "$MDS/check_platform.py"
```
**Never write the scripts into the repository**, and never run `scripts/...` relative to the repository: many
monoliths have their own `scripts/` folder. Always call `python3 "$MDS/<script>.py"`. Every script prints the same
Windows message as 0a and exits 3 on Windows; if any script exits 3, STOP and report its first output line.

## Entry Criteria
1. The repository is a git checkout with source code. A plain directory also works for steps 1 to 8, but without
   git there is no worktree isolation: the include/exclude list in the prompt is then the only scope control.
2. `python3` 3.8+ is available (step 0b).
3. The current git checkout is complete: `inventory.py` exits 4 when more than 1% of tracked code files are missing
   on disk (sparse or partial clone).

## Implementation Steps
Do not try to read the whole code base: at 1M+ LOC that is impossible. Work from `inventory-summary.md` and
`query_inventory.py`, never by loading `inventory.json`, then sample files. Script references:
`references/domains-schema.md` (schema, path and exclusion rules), `references/kind-taxonomy.md` (kinds, sizing,
confidence, import-graph coverage), `references/domains-md-template.md` (DOMAINS.md).

### 1. Inventory (deterministic)
```
python3 "$MDS/inventory.py" --repo "$REPO" --out "$OUT/inventory.json"
```
It counts only files git tracks (build output and untracked files are ignored; tracked third-party code still
counts, so tag it `vendored`). It writes `inventory.json`, `inventory-summary.md`, `file-index.json.gz` (LOC per
code file, reused by the validator) and `dir-edges.json.gz` (folder-to-folder import weights). Nothing is truncated.
If it exits 4, STOP and report its message. Then read **only** `inventory-summary.md`: totals, languages, skipped
files by reason, submodules and LFS, import-graph quality per language, modules with LOC, top folders per level,
module-to-module imports, split packages and candidate vendored/generated/migration/tooling folders.

**Small repository guard:** if `code_loc` < 5,000, write only `DOMAINS.md` saying the repository is too small or has
no source code, and STOP. Do not write `domains.json`.

### 2. Choose the unit of grouping
Pick the strongest signal that exists, in this order:
1. Build modules (Maven/Gradle modules, npm workspaces, Odoo/ERP addons, Magento `etc/module.xml` modules, Rails
   engines, Composer packages, Clojure projects).
2. Top-level packages/namespaces (Java `com.org.product.<area>`, Python packages, PHP namespaces).
3. Directory tree, when 1 and 2 give no clear boundaries.

Ask targeted questions instead of reading files:
```
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --modules --limit 100
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --dir <folder> --depth 2
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --edges-from <folder>
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --edges-to <folder>
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --package com.acme. --limit 60
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --find '(^|/)migrations?$'
python3 "$MDS/query_inventory.py" --inventory "$OUT/inventory.json" --files <folder> --limit 10
```

### 3. Seed domains.json (deterministic)
- If `$OUT/domains.json` already exists from an earlier run, copy it to `$OUT/domains.previous.json` and seed with
  `--previous "$OUT/domains.previous.json" --force`, so ids, names, kinds and descriptions stay the same where the
  code overlaps. Change an existing id only on purpose, and say why in `DOMAINS.md`.
- Otherwise:
```
python3 "$MDS/propose_domains.py" --inventory "$OUT/inventory.json" --out "$OUT/domains.json"
```
It builds a valid partition: build-module units split by folder to <= 150k LOC, tests joined to their code, units
under 20k LOC merged with the neighbour they share most imports with, one domain per kind for candidate
vendored/generated/migration/tooling folders, `exclude_paths` and `root_files` already right, ids derived from the
main path. Business/platform descriptions start with `TODO`; the validator fails until you replace them.

### 4. Refine the draft (judgment)
Edit `domains.json` following `references/kind-taxonomy.md` and `references/domains-schema.md`:
- Rename ids and names to business capabilities; merge domains that are one capability; split any over 300k LOC.
  Expected business-domain count: `max(1, round(code_loc / 100k))`; at least 8 above about 800k LOC.
- Set `kind`. Confirm each candidate vendored/generated/migration/tooling folder before keeping its kind. Several
  `platform` domains are allowed; exactly one domain has `root_files: true`.
- Sample 3-5 files per business domain (`--files <folder>`: entry points, main entities) and write the
  description (1-3 sentences, no `TODO`) and `entry_points`.
- When you move a folder: keep paths specific (never `.` or a top-level container whose subfolders belong to other
  domains); every folder nested in another domain's path goes in that domain's `exclude_paths`; every
  `exclude_paths` entry must be owned by another domain or listed in `unassigned_paths`.
- Leave `confidence` at the proposed value for now, and never edit `loc`, `languages`, `depends_on`,
  `dependency_counts` or `cohesion`: scripts write them.

### 5. Validate, derive dependencies, re-validate (loop, at most 8 iterations)
Repeat these three commands in order until the last one exits 0, at most 8 times:
```
python3 "$MDS/validate_domains.py" --repo "$REPO" --domains "$OUT/domains.json"
python3 "$MDS/derive_deps.py" --inventory "$OUT/inventory.json" --domains "$OUT/domains.json"
python3 "$MDS/validate_domains.py" --repo "$REPO" --domains "$OUT/domains.json"
```
- If the first validation fails, fix every ERROR in `domains.json` and start the iteration again (skip the other two).
- The validator writes `loc` and `languages` per domain into `domains.json` itself. `derive_deps.py` writes
  `depends_on`, `dependency_counts`, `cohesion`, `dependency_cycles`, `cycle_evidence`, `boundary_leaks` and
  `graph_quality`.
- After `derive_deps.py`: if a `platform` domain depends on a `business` domain (`boundary_leaks`) or a cycle shows
  a misplaced folder (`cycle_evidence` names the folder pairs), move those folders to the business domain they
  serve and start the iteration again. Cycles that remain are listed in `DOMAINS.md`; they do not fail validation.
- Then set `confidence` per `references/kind-taxonomy.md`: `high` only when the domain matches build modules or
  packages AND `cohesion >= 0.7` (the validator rejects `high` below that); `medium` when one holds; `low` otherwise,
  or when `graph_quality` for its main language is below 0.6. Re-run the validator after changing confidence.
- If the validator still fails after 8 iterations: write `DOMAINS.md` (step 7) with every remaining ERROR under
  "Validator output", and STOP. Do not run step 6.

### 6. Generate prompts and scope files (deterministic)
```
python3 "$MDS/make_prompts.py" --domains "$OUT/domains.json" --out "$OUT"
```
It writes `analysis-prompts.json` (business and platform domains only), `configs/<id>.json` (the
`additionalPlanContext` for `atx custom def exec --configuration`), `scope/<id>.txt` (the full include/exclude
list) and `sparse/<id>.txt` (git sparse-checkout patterns). It refuses to run when `depends_on` is stale. Do not
hand-write prompts or configs.

### 7. Write DOMAINS.md
Follow `references/domains-md-template.md` exactly: grouping signal, domain table, import graph quality, boundary
violations (every cycle and leak, with top import counts), domain details, the last validator output, and the
"How to analyse each domain" section copied verbatim with its placeholders (`<repo>`, `<id>`, `<dir>`, `<out>`)
kept as they are.

### 8. Final check
```
python3 "$MDS/validate_domains.py" --repo "$REPO" --domains "$OUT/domains.json" --final
```
It re-runs every check and also verifies all output files, one prompt, config, scope and sparse file per
business/platform domain, the prompts are not stale, the `DOMAINS.md` sections, every cycle under "Boundary
violations", business share >= 50%, and that git shows no change outside `ATXDocumentation/`. Fix and re-run until it
exits 0 (at most 3 times). If the business share is legitimately lower (for example a framework repository), re-run
with `--min-business-share <value>` and explain why in `DOMAINS.md` under "Grouping signal".

## Validation / Exit Criteria
1. `python3 "$MDS/validate_domains.py" --repo "$REPO" --domains "$OUT/domains.json" --final` exits 0. This single
   command checks every other criterion: outputs present, full coverage and no overlap, deterministic
   `loc`/`languages`/`depends_on`, prompts for every business/platform domain, `DOMAINS.md` complete, and no source
   file changed.
2. If step 5 or 8 hit its iteration limit, the transformation ends with `DOMAINS.md` listing the remaining errors
   instead, and you report that the split is incomplete.

## Failure Handling
- Monorepo with unrelated products: treat each product as a top-level group and split inside it; say so in
  `DOMAINS.md`.
- Very flat code with no signal: split by folder size and import clusters (`--edges-from`), and set
  `confidence: low`.
- Import graph weak for a language (`graph_quality` < 0.6, or a language with no import graph in
  `inventory-summary.md`): dependencies and cohesion are a lower bound; say so in `DOMAINS.md`.
- Git submodules are not recursed and their code is not counted; list them in `DOMAINS.md`. Git LFS pointer files
  are skipped (reported as `lfs_pointer`). Generated code without a naming convention is only caught when it has a
  generated-code header; check large folders of near-identical files by sampling.
- `inventory.py` exits 4 (files missing on disk): STOP and report; the LOC basis would be wrong.
- Never invent paths. If unsure, put the folder in `unassigned_paths` and explain in `DOMAINS.md`.
