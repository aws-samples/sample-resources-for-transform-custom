---
name: monolith-domain-split
description: Splits a large or very large monolith (1M+ lines of code, any language) into business domains. Measures the code with a deterministic inventory script, groups modules and packages into business-capability domains of about 50k-150k LOC each, tags non-business code (vendored, migrations, tooling, generated), and writes domains.json (no file in two domains; at least 98% of source LOC assigned), DOMAINS.md, analysis-prompts.json with explicit include/exclude lists, and one sparse-checkout pattern file per domain. The output drives one AWS/comprehensive-codebase-analysis run per domain. It does not change source code.
---

# Monolith Domain Split

## Objective
Split a monolith into **non-overlapping domains** that cover at least 98% of source LOC (the rest goes in `unassigned_paths`), so each business domain can be analysed on its own (for example with `AWS/comprehensive-codebase-analysis`, one run per domain in a sparse worktree).

## Must-follow rules
- **CRITICAL: Run Step 0 first**, before reading the repository or writing any file.
- **CRITICAL: The repository is read-only.** Never edit, move, rename or delete a source file. Never commit, create branches or create worktrees.
- **CRITICAL: Write only inside `ATXDocumentation/domain-split/`** (in the repository root), scripts (Step 1) and temporary files included; never `/tmp`. The scripts exit 5 if asked to write elsewhere.
- **CRITICAL: Never edit the scripts.** If a script prints a Python traceback, STOP and report the traceback; do not work around it.
- **CRITICAL: `depends_on` and `dependency_counts` come only from `derive_deps.py`.** Never add, remove or reorder them by hand.
- **IMPORTANT: Run every command from the repository root.** All paths below are relative to it; `--repo .` is the repository.
- **IMPORTANT: Do not try to read the whole code base.** Work from the inventory, then sample.
- **IMPORTANT: Never open `inventory.json` in full** (it can be many MB). Query it with `python3 -c` (Step 2).
- **IMPORTANT: Do not run `make_domain_workspace.py` or `atx`.** They are for the user, after this transformation (Step 10).

Script exit codes: `0` OK; `1` validation failed (`validate_domains.py`) or prompt over the limit (`make_prompts.py`); `2` bad arguments; `3` Windows; `4` Python older than 3.8; `5` write outside `ATXDocumentation/domain-split/` or unsafe domain id; `6` git older than 2.35 (`make_domain_workspace.py`); `7` target branch or folder already exists, re-run with `--force` to replace it (`make_domain_workspace.py`).

## Step 0: not on Windows (run first, before anything else)
This transformation runs on **Linux and macOS**, including WSL 2, **not** on Windows. Do these checks in this order, before reading the repository or writing any file. The first needs no Python, so it also works on Windows without Python.

**0a. Operating system, without Python.** Run:
```
uname -s
```
Continue ONLY if the output is exactly `Linux` or `Darwin`. Treat ANY other result as Windows, such as:
- `uname` is not found (PowerShell: `The term 'uname' is not recognized`; `cmd.exe`: `'uname' is not recognized as an internal or external command`);
- the output starts with `MINGW`, `MSYS` or `CYGWIN` (Git Bash, MSYS2, Cygwin);
- any error, or no output.

**CRITICAL:** If Windows is detected: **STOP immediately**, whether or not Python is installed. Do not run any other step, do not create `ATXDocumentation/`, and do not change any file. End the transformation and report exactly this message to the user:
  `ERROR: monolith-domain-split does not support Windows; detected Windows. Nothing was analysed or changed. Run this transformation on Linux or macOS, for example in WSL 2, a Linux VM, a container or a cloud instance.`
Otherwise (`uname -s` prints `Linux` or `Darwin`), continue.

**0b. Python.** Run `python3 --version`. If `python3` is not found or the version is older than 3.8, STOP, change nothing, and report: `ERROR: monolith-domain-split needs Python 3.8 or later (python3). Nothing was analysed or changed. Install Python 3 and run the transformation again.`

Every script also refuses Windows (exit 3, same message, before reading or writing anything) and Python older than 3.8 (exit 4). **If any script exits 3 or 4, STOP and report its message as written.**

## Entry Criteria
1. Step 0 passed: `uname -s` printed `Linux` or `Darwin`, and `python3` is 3.8 or later.
2. The repository path is a git checkout (preferred: only tracked files are counted) or a plain directory with source code.
3. git 2.35 or later, for the per-domain worktrees the user creates afterwards (`make_domain_workspace.py` exits 6 on older git; `check_platform.py` only warns).
4. `ATXDocumentation/domain-split/` either does not exist or holds only output of an earlier run of this transformation (it is overwritten).

## Implementation Steps

### 1. Set up the output folder and scripts
1. Run `mkdir -p ATXDocumentation/domain-split/scripts`.
2. Retrieve every file of this transformation's `scripts/` folder (`check_platform.py`, `inventory.py`, `validate_domains.py`, `derive_deps.py`, `make_prompts.py`, `make_domain_workspace.py`) and save each unchanged into `ATXDocumentation/domain-split/scripts/` (one folder: the others import `check_platform.py`).
3. Run `python3 ATXDocumentation/domain-split/scripts/check_platform.py`. It must print a line starting with `OK:` and exit 0. If it exits 3 or 4, STOP and report its message. A `WARN: git` line does not stop the run; repeat it in `DOMAINS.md`.

### 2. Inventory (deterministic, no guessing)
```
python3 ATXDocumentation/domain-split/scripts/inventory.py --repo . --out ATXDocumentation/domain-split/inventory.json
```
In a git checkout, `inventory.py` and `validate_domains.py` count only git-tracked files, the same way (same extensions, 2 MB file cap). Tracked third-party code still counts: tag it `kind: vendored` (Step 4).

`inventory.json` holds:
- `code_loc` (source files only, the same basis as the validator) and `total_loc` (also markup and config);
- `languages` (LOC per language) and `dirs` (LOC and top languages per directory, to depth 6);
- `module_markers`: build and manifest files (`pom.xml`, `build.gradle`, `package.json`, `__manifest__.py`, `composer.json`, `go.mod`, ...; full list in `MARKERS` in `inventory.py`);
- `dir_edges` (directory-to-directory import counts, same-directory imports included, used by `derive_deps.py`), plus `import_edges` and `java_package_edges`. Imports are resolved for Java (wildcards included), PHP `use`, Python (absolute and relative), JS/TS relative imports, Ruby `require_relative` and Clojure `:require`. Other code languages are counted but their imports are not resolved: Kotlin, Scala, Go, Rust, C#, C/C++, JSP, Groovy, COBOL, VB, Swift, Dart, Perl, Lua, shell, Razor, Elixir, Erlang, F#, Haskell, OCaml, Pascal, PL/SQL, ABAP, RPG. For those, rely on module markers and directory structure.

Read it only with targeted queries, for example:
```
python3 -c "import json; d=json.load(open('ATXDocumentation/domain-split/inventory.json')); print(d['code_loc'], d['total_loc'], d['languages']); print(len(d['module_markers']), d['module_markers'][:200])"
python3 -c "import json; d=json.load(open('ATXDocumentation/domain-split/inventory.json')); rows=sorted(((v['loc'], k, v['languages']) for k, v in d['dirs'].items() if k.count('/') <= 2), key=lambda r: (-r[0], r[1]))[:150]; print('\n'.join(f'{l} {k} {g}' for l, k, g in rows))"
```

**Small repository guard (exit point):** if `code_loc` < 20,000 (too small to split into domains of at least 20k LOC), write `ATXDocumentation/domain-split/DOMAINS.md` saying the repository is too small or has no source code (give `code_loc` and `languages`), and STOP. Do not write `domains.json` or run any later step. This is a successful end of the transformation.

### 3. Choose the unit of grouping
Pick the strongest signal that exists, in this order:
1. Build modules (Maven/Gradle modules, npm workspaces, Odoo/ERP addons, Magento modules, Rails engines, Composer packages, Clojure namespaces).
2. Top-level packages/namespaces (Java `com.org.product.<area>`, Python packages, PHP namespaces).
3. Directory tree, when 1 and 2 give no clear boundaries.

Record it as `grouping_signal` (`build-modules`, `packages`, `directories` or `other`) and the reason in `DOMAINS.md`.

### 4. Draft domains
- **Business capabilities, not layers.** A domain is a business area (Patients, Orders, Billing). When code is layered (model / dao / service / web), group each entity's model, persistence, service and UI code into its business domain. **Never make a domain per layer** (`persistence`, `services-impl`, `validation`).
- **Feature-named folders go to their feature.** A folder named after a feature (`api/dashboard/`) belongs to that feature's domain, even inside a shared parent folder. A feature-named file in a shared folder (`api/dashboard.ts`) stays with the domain that owns its folder; mention notable cases in `DOMAINS.md`.
- **Sizing (one rule).** Each `business` domain holds 20k-300k LOC. **IMPORTANT: aim for 50k-150k.** The validator warns on a business domain over 150k LOC: split it when it has clear sub-areas (sub-packages, addons, modules). Aim for at least `ceil(business LOC / 150,000)` business domains, and never fewer than 2 when the repository has over 300k LOC of code (validator error). So the number of business and platform domains is about `code_loc / 100,000`, but never more than `code_loc / 20,000` (1-3 below 100k LOC, at least 8 at 1M, about 30 at 3M). Merge a `business` domain under 20k LOC into its closest neighbour (the validator warns). Never merge unrelated subsystems to reach a count, and never merge business capabilities just to raise cohesion.
- **CRITICAL: a `business` or `platform` domain over 300,000 LOC is a validator error.** Split it by sub-package or class family. Other kinds may exceed it (the validator only warns).
- **Flat layered packages.** Paths are directories only. When one flat package holds several business entities, group each entity's model, service and DAO folders across the layers where folders allow it, and accept fewer, larger business domains. Record this in `DOMAINS.md` under "Known limits".
- Set `kind` on every domain:
  - `business`: a business capability. Most domains must be this. **IMPORTANT:** a domain model, a process or document engine, workflow, or reporting that holds business entities and rules (orders, invoices, patients, accounting, products) is `business`, even when many other domains import it. Only truly cross-cutting or technical code is `platform`. **CRITICAL: above 300k LOC of code, business domains must hold at least 35% of the business + platform LOC (validator error; under 50% is a warning, normal only for framework-heavy monoliths).**
  - `platform`: cross-cutting code. Use one `shared-kernel` domain (utils, base classes, security, config, framework glue). Technical services are `platform` too, even when large: protocol servers (MCP, gRPC, RPC), SDKs and client libraries, integration adapters, connectors, drivers, gateways and proxies. The validator warns when a `business` domain's id or name looks like one of these.
  - `generated`: generated code (for example `X_*` model classes, protobuf output).
  - `vendored`: third-party code copied in (`vendor/`, `third_party/`, `*/static/lib`, minified bundles).
  - `migration`: schema or data migration scripts. Put **all** versioned migration folders (`migration/<version>/...`, per-dialect copies included) in **one** `schema-migrations` domain. Never one domain per version or dialect.
  - `tooling`: tests and build tooling outside domain folders, docs, CI. Tests that sit beside code stay with that code's domain.
- Sample 3-5 files per business domain (entry points, main entities) to confirm its name and description; no more.
- Write `confidence: low` for now; Step 7 sets it from `cohesion`.

**Path rules (checked by the validator):**
- `id` is kebab-case (`[a-z0-9]` words joined by `-`), unique.
- `paths` are repository-relative directories that exist, without globs, `..` or a leading `/`. A path may appear in only one domain.
- If a domain must own a parent folder whose subfolders belong to other domains, list **every** such subfolder in that domain's `exclude_paths`. The validator fails otherwise. An excluded folder that no other domain owns counts as uncovered.
- Files directly in the repository root (build files, README) go to the `shared-kernel` domain through `"root_files": true`. Set it on exactly one domain.
- Never invent paths. Put a path you cannot place in `unassigned_paths` with a reason in `DOMAINS.md`; it counts as uncovered.

**Checked by scripts:** the path rules above, schema, coverage >= 98% (`unassigned_paths` itself is not checked), no overlap, 300k error, 150k and 20k warnings, at least 2 business domains and at least 35% business share above 300k code LOC (warning under 50%), technical-name warning, prompt length, `depends_on`, `confidence`/`cohesion` warning. **Agent judgement (unchecked):** capabilities not layers, feature folders, no top-level container (`src`, `app`, `base`, `dev`, `test`, `migration`) as a path when its subfolders belong to other domains, one `schema-migrations` and one `shared-kernel`, sampling, names, `DOMAINS.md` sections.

### 5. Write domains.json
Write `ATXDocumentation/domain-split/domains.json` exactly in this shape, with `depends_on: []` on every domain, `loc: 0` and `languages: {}` (Step 6 fills them):
```
{
  "repository": "<name of the repository folder>",
  "code_loc": 0,
  "primary_languages": {"Java": 0},
  "grouping_signal": "build-modules | packages | directories | other",
  "domains": [
    {
      "id": "kebab-case-id",
      "name": "Human name",
      "kind": "business | platform | generated | vendored | migration | tooling",
      "description": "1-3 sentences on business purpose",
      "paths": ["relative/dir/one"],
      "exclude_paths": ["relative/dir/one/owned-by-other-domain"],
      "root_files": false,
      "loc": 0,
      "languages": {"Java": 0},
      "entry_points": ["relative/file/or/class"],
      "depends_on": [],
      "confidence": "high | medium | low",
      "confidence_reason": ""
    }
  ],
  "unassigned_paths": []
}
```
Take `code_loc` from `inventory.json` and `primary_languages` from its `languages` (code languages only). `derive_deps.py` adds the dependency fields (Step 7).

### 6. Validate (must pass)
```
python3 ATXDocumentation/domain-split/scripts/validate_domains.py --repo . --domains ATXDocumentation/domain-split/domains.json
```
It is read-only, runs the script checks listed in Step 4, and ends with `RESULT PASS` (exit 0) or `RESULT FAIL` (exit 1).

1. Fix every `ERROR` in `domains.json` and re-run. `WARN` lines are advice; explain kept ones in `DOMAINS.md`.
2. **Exit rule:** if it still fails after 10 runs, STOP, write `DOMAINS.md` with the remaining `ERROR` lines under "Validation failures", and end as failed. Do not run Steps 7-9.
3. When it passes, copy `domain_loc[<id>]` into each domain's `loc` and `domain_languages[<id>]` into its `languages`.

### 7. Derive dependencies (deterministic)
```
python3 ATXDocumentation/domain-split/scripts/derive_deps.py --inventory ATXDocumentation/domain-split/inventory.json --domains ATXDocumentation/domain-split/domains.json
```
It rewrites `domains.json` in place (folders map to domains as in the validator): per domain `depends_on` and `dependency_counts` (non-test code; an edge needs at least 10 imports and 10% of the domain's outgoing cross-domain imports) and `cohesion` (share of its imports staying inside it); top-level `dependency_cycles` (ignoring edges from `platform`, `tooling` and `generated` domains) and `boundary_violations` (`platform` -> `business` edges, largest first).

1. **Boundary loop (exit criterion).** If `boundary_violations` is not empty, find the folders behind its top entries (`dir_edges` in `inventory.json`) and move them to the business domain they serve; re-run Step 6 and this step. Stop when the list is empty or after 3 rounds. List what remains, and every remaining cycle, in `DOMAINS.md` under "Boundary violations" with their import counts.
2. **Confidence.** `derive_deps.py` sets `confidence` itself from `cohesion` (and keeps the value in `confidence_suggested`), with thresholds by the domain's main language: Java, Kotlin, Scala, C#, Groovy and PHP link classes without import lines, so cohesion is a lower bound there (`high` >= 0.45, `medium` >= 0.25); other languages use `high` >= 0.70 and `medium` >= 0.50; fewer than 20 resolved imports gives `low`. Do not edit `confidence` by hand. To keep a different value, add a one-line `confidence_reason` to that domain and set `confidence`; the script then leaves it alone. In `DOMAINS.md`, describe `low` as "unverified (little import evidence)" when the domain has fewer than 20 resolved imports.
3. Re-run the validator (Step 6 command) once more; it must print `RESULT PASS`. If you moved folders, update `loc` and `languages` from its report.

### 8. Generate prompts and scope files (deterministic)
```
python3 ATXDocumentation/domain-split/scripts/make_prompts.py --repo . --domains ATXDocumentation/domain-split/domains.json --out ATXDocumentation/domain-split
```
It writes `analysis-prompts.json` (business and platform domains only, each with `include` and `exclude` lists and an `additionalPlanContext` of at most 3,900 characters, below the atx limit of 4,096) and `sparse/<id>.txt` (git sparse-checkout patterns, one per domain, including the build and manifest files of every ancestor folder). Each prompt tells the analysis to document only files present in the sparse checkout and to name other domains only by id and name, never by path. It prints the longest prompt length and exits 1 if any prompt reaches 4,096 characters. **Never hand-write or edit prompts or sparse files.**

### 9. Write DOMAINS.md
Write `ATXDocumentation/domain-split/DOMAINS.md` with these sections, in this order:
1. Summary: repository, `code_loc`, number of domains per kind.
2. Grouping signal and why.
3. Domain table: id, name, kind, LOC, languages, depends_on, cohesion, confidence.
4. Dependency cycles and "Boundary violations" (or "None").
5. One short section per domain: purpose, paths, entry points, notable exclusions.
6. Unassigned paths, kept warnings and "Known limits", with reasons (or "None").
7. The final validator output (the JSON report and the `WARN`/`RESULT` lines), in a code block.
8. This "How to analyse each domain" section, verbatim:

> Run one analysis per business domain, each in its own git worktree that holds only that domain's files, so the run cannot read or document other domains and runs cannot overwrite each other's ATXDocumentation:
> ```
> python3 ATXDocumentation/domain-split/scripts/make_domain_workspace.py --repo <repo> --domains ATXDocumentation/domain-split/domains.json --id <id> --out <dir outside the repo>
> atx custom def exec -n AWS/comprehensive-codebase-analysis -p <dir> -x -t -g file://<abs path>
> ```
> `<abs path>` is a JSON file holding `{"additionalPlanContext": <prompt for id>}`, for example `-g file:///home/me/billing.json` (three slashes; `-g` is `--configuration`). `make_domain_workspace.py` refuses an existing branch or `<dir>` unless you pass `--force`, needs git 2.35 or later (exit 6) and works when the repository is a subfolder of a larger git repo. atx commits its output to an `atx-result-staging-*` branch, not to the branch you started from.

### 10. Final check
1. Run `python3 -c "import json; p=json.load(open('ATXDocumentation/domain-split/analysis-prompts.json'))['prompts']; print(max(x['context_chars'] for x in p), len(p))"`: the first number must be below 4096.
2. In a git checkout, run `git status --porcelain --untracked-files=all | grep -v -E '^.. ATXDocumentation/domain-split/'`. It must print nothing; any line is a changed file outside the output folder: report it as a failure.

## Validation / Exit Criteria
The transformation succeeded when ALL of these hold:
1. `ATXDocumentation/domain-split/` holds `inventory.json`, `domains.json`, `DOMAINS.md`, `analysis-prompts.json`, `sparse/<id>.txt` for every domain id, and `scripts/`.
2. The last validator run printed `RESULT PASS` and exited 0, after the last `derive_deps.py` run.
3. Every domain has `dependency_counts` and `cohesion` keys (proof that `depends_on` came from `derive_deps.py`), and `loc` equals the validator's `domain_loc` for it.
4. Every `business` and `platform` domain has an entry in `analysis-prompts.json`, and every `context_chars` is below 4,096.
5. No `business` or `platform` domain is over 300,000 LOC.
6. The validator printed no `business domains hold only` warning, or `DOMAINS.md` explains it.
7. The Step 10 `git status` check printed nothing: no file outside `ATXDocumentation/domain-split/` changed.

Other valid ends: the Step 0 stop (nothing written), the small repository guard (only `DOMAINS.md` and `inventory.json`), and the Step 6 exit rule (reported as failed).

## Failure Handling
- Monorepo with unrelated products: split inside each product; say so in `DOMAINS.md`.
- Very flat code with no signal: split by directory size and `dir_edges` clusters; `confidence` still follows `cohesion` (Step 7).
- Languages whose imports are not resolved (Step 2): dependencies and `cohesion` will be sparse; say so in `DOMAINS.md`.
- `derive_deps.py` warns that `dir_edges` were dropped: mention it in `DOMAINS.md`.
- A script exits 5: fix the output path or the non-kebab-case domain id; never pass an output path outside `ATXDocumentation/domain-split/`.
