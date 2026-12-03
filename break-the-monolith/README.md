# Break the Monolith Sample
A large code base cannot be analysed in a single pass. This example identifies its business domains, without changing the source code, so that you can later analyse each domain on its own.
| Sample | Purpose |
|---|---|
| [monolith-domain-split](monolith-domain-split/) | A transformation definition (TD) for [AWS Transform custom](https://aws.amazon.com/transform/custom/) that identifies the business domains of a monolith. It consists of a `SKILL.md` file, a `references/` folder that the agent reads during the run, and a `scripts/` folder with the Python scripts it runs. |
---
## monolith-domain-split
This TD identifies the business domains of a large monolith (1M+ lines of code, any language) and maps each source file to exactly one domain. It does not split or modify the code. The key output is a list of domains that you can use as the input for one analysis run per domain.
### How it works
The agent does not read the whole code base. It follows these steps:
1. Measures the code with a deterministic inventory script (lines of code per language and directory, build modules, import graph).
2. Groups modules and packages into business capabilities of about 50k-150k lines of code each, and tags non-business code (`platform`, `generated`, `vendored`, `migration`, `tooling`).
3. Validates the result with a script: no file belongs to two domains and at least 98% of the source lines are assigned.
4. Derives the dependencies between domains from the import graph, and generates one analysis prompt and one sparse-checkout file per domain.
Python scripts do the measuring, validating and dependency derivation, so the agent only makes the judgement calls: domain names, boundaries and descriptions.
### What gets generated
Everything is written to `ATXDocumentation/domain-split/` in the repository root. No other file changes.
| File | Content |
|---|---|
| `domains.json` | The domains, their paths, size, languages, dependencies, cohesion and confidence. |
| `DOMAINS.md` | A human-readable summary of the domains, the dependency cycles and the known limits. |
| `analysis-prompts.json` | For each business and platform domain, the include and exclude lists and a prompt below the 4,096-character `atx` limit. |
| `sparse/<id>.txt` | One git sparse-checkout pattern file per domain. |
| `inventory.json`, `scripts/` | The measurements and the scripts used by the run. |
### Prerequisites
- macOS or Linux (including WSL 2). Windows is not supported, and the TD stops before changing anything.
- Python 3.8 or later (`python3`).
- A git checkout of the monolith (preferred, so that only tracked files are counted) or a plain folder with source code.
- git 2.35 or later, to create one worktree per domain after the run.
- The [AWS Transform CLI](https://docs.aws.amazon.com/transform/latest/userguide/custom-get-started.html) (`atx`) installed and configured.
A repository under 20,000 lines of code is too small to split. The TD then writes a short `DOMAINS.md` and stops.
### Running the TD
Publish the TD to your registry, then run it against the monolith. See the [command reference](https://docs.aws.amazon.com/transform/latest/userguide/custom-command-reference.html) for all options.
```bash
# Publish the TD from this folder
atx custom def publish \
  -n monolith-domain-split \
  --sd ./monolith-domain-split \
  --description "Identifies the business domains of a large monolith and maps each file to exactly one domain, without changing the source code"
# Run it against the monolith repository
atx custom def exec \
  -n monolith-domain-split \
  -p /path/to/monolith
```
### Suggested follow-up transformations
Run one analysis per business domain, each in its own git worktree that holds only that domain's files. The run cannot read or document other domains, and parallel runs cannot overwrite each other's output.
```bash
python3 ATXDocumentation/domain-split/scripts/make_domain_workspace.py \
  --repo . \
  --domains ATXDocumentation/domain-split/domains.json \
  --id <id> \
  --out <dir outside the repo>
atx custom def exec -n AWS/comprehensive-codebase-analysis -p <dir> -x -t -g file://<abs path>
```
`<abs path>` is a JSON file holding `{"additionalPlanContext": <prompt for id>}`, taken from `analysis-prompts.json`. The same pattern works with `AWS/business-rules-extraction`.
Run `atx custom def list` to see the exact transformation names available in your registry.
