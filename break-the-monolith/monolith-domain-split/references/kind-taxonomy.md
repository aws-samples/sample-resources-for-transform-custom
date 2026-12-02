# Domain kinds, sizing and confidence

## Kinds

| kind | what goes there | analysed? |
|---|---|---|
| `business` | a business capability (Patients, Orders, Billing, Inventory). Most LOC outside generated/vendored/migration code must be here (`--final` checks >= 50%). | yes |
| `platform` | cross-cutting code: utilities, base classes, security, persistence glue, configuration, framework glue. Several platform domains are allowed (for example `platform-security`, `platform-persistence`) so each stays under 300k LOC; only one domain has `root_files: true`. | yes |
| `generated` | generated code: `X_*` model classes, protobuf/OpenAPI output, files with a generated-code header. | no |
| `vendored` | third-party code copied in: `vendor/`, `third_party/`, `*/static/lib`, minified bundles. | no |
| `migration` | schema or data migration scripts. Put **all** versioned migration folders (`migration/<version>/...`, per-dialect copies, `db/migrate`, Django app `migrations/`) in **one** `schema-migrations` domain. Never one domain per version or dialect. | no |
| `tooling` | tests and build tooling outside domain folders, docs, CI, top-level `scripts/`. Tests that sit beside code stay with that code's domain. | no |

## Grouping rules

- Business capabilities, not layers. When code is layered (model / dao / service / service-impl / web), group each
  entity's model, persistence, service and UI code into its business domain. Never make a domain per layer
  (`persistence`, `services-impl`, `validation`).
- Feature-named files go to their feature: a file named after a feature (`api/dashboard.ts`, `resources/metabot/`)
  belongs to that feature's domain, even when it sits in a shared folder.
- Do not merge unrelated subsystems to reach a count.

## Sizing (one consistent rule)

- Aim for about 50k to 150k LOC per business domain. Expected business-domain count:
  `max(1, round(code_loc / 100k))`. Above about 800k LOC, use at least 8 domains.
- Split any business or platform domain over 300k LOC by sub-package or class family (validator error).
- Merge business/platform domains under 20k LOC into their closest neighbour (validator warning), unless the
  whole repository is under 40k LOC, where one or two domains is normal.
- The validator only warns about size for generated, vendored, migration and tooling domains.

## Confidence (checkable)

Run `derive_deps.py` first: it writes `cohesion` = internal / (internal + outgoing) imports of non-test code.

- `high`: the domain matches build modules or packages AND `cohesion >= 0.7`. The validator rejects `high` below 0.7.
- `medium`: only one of the two holds.
- `low`: grouped by folder size or naming alone, or the import graph for its main language has
  `graph_quality` (resolved share) below 0.6.

Expect a mix. If every domain is `high`, revisit.

## Import graph coverage (what the scripts resolve)

| language | resolved | not resolved |
|---|---|---|
| Java, Kotlin, Scala, Groovy, JSP | `import a.b.C`, wildcard `a.b.*`, static imports, fully-qualified references to known classes, same-package references across split packages (weight shared between the folders of a split package) | reflection, Spring XML wiring |
| C# | `using A.B;` to namespace folders | `using X = ...` aliases |
| Python | absolute and relative (`from . import x`, `from ..a import b`) imports, module files and packages, `src/` and `pyproject`/`setup.py`/`manage.py` roots, `odoo.addons.<addon>` | dynamic `importlib`, string-based Django apps |
| JavaScript, TypeScript, Vue | relative specifiers (file or folder), side-effect imports, dynamic `import()`, `require()`, tsconfig `paths` aliases (`@/`, `~/`), workspace packages (package.json `name`) | webpack/Vite-only aliases |
| PHP | top-level `use` (also group `use A\{B, C}`), composer PSR-4/PSR-0, namespaces (trait `use` inside classes is ignored) | magic `__autoload` |
| Ruby | `require_relative`, `require` against `lib/`, `app/` and gem `lib/` | Rails autoloading (constants) |
| Clojure | `ns` form `:require`/`:use` of namespaces defined in the repo | |
| Go | imports under a `go.mod` module path | |
| others (C, C++, Rust, Swift, COBOL, PL/SQL, shell, ...) | LOC only | no import graph |
