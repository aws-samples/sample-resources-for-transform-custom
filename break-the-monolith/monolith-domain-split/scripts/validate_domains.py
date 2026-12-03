#!/usr/bin/env python3
"""Validate domains.json: schema, kinds, deps, paths, explicit exclusions, full coverage, no overlap, sizes.

Usage: validate_domains.py --repo <repo> --domains <repo>/ATXDocumentation/domain-split/domains.json [--max-uncovered 0.02]
Read-only. Prints a JSON report (code_loc, uncovered_loc, loc_by_kind, domain_loc, domain_languages), then WARN and
ERROR lines, then `RESULT PASS` (exit 0) or `RESULT FAIL` (exit 1).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from check_platform import require_supported_os, ID_RE  # noqa: E402
require_supported_os()  # not on Windows: exit 3 with a clear message there
import argparse, json, os, re, sys, collections

# Keep CODE_EXT (same text as in inventory.py), SKIP, MAX_FILE and the line count identical to inventory.py
# (same LOC basis).
CODE_EXT = {'.java': 'Java', '.kt': 'Kotlin', '.kts': 'Kotlin', '.scala': 'Scala', '.groovy': 'Groovy',
            '.py': 'Python', '.js': 'JavaScript', '.jsx': 'JavaScript', '.mjs': 'JavaScript', '.cjs': 'JavaScript',
            '.ts': 'TypeScript', '.tsx': 'TypeScript', '.php': 'PHP', '.phtml': 'PHP', '.rb': 'Ruby', '.erb': 'Ruby',
            '.clj': 'Clojure', '.cljs': 'Clojure', '.cljc': 'Clojure', '.go': 'Go', '.rs': 'Rust', '.cs': 'C#',
            '.c': 'C', '.h': 'C', '.cpp': 'C++', '.cc': 'C++', '.cxx': 'C++', '.hpp': 'C++', '.hxx': 'C++',
            '.m': 'Objective-C', '.mm': 'Objective-C', '.swift': 'Swift', '.dart': 'Dart', '.sql': 'SQL',
            '.pls': 'PL/SQL', '.pkb': 'PL/SQL', '.pks': 'PL/SQL', '.vue': 'Vue',
            '.jsp': 'JSP', '.jspx': 'JSP', '.tag': 'JSP', '.aspx': 'ASP.NET', '.ascx': 'ASP.NET',
            '.cshtml': 'Razor', '.razor': 'Razor', '.vb': 'Visual Basic', '.bas': 'Visual Basic',
            '.cls': 'Visual Basic', '.frm': 'Visual Basic', '.cbl': 'COBOL', '.cob': 'COBOL', '.cpy': 'COBOL',
            '.pl': 'Perl', '.pm': 'Perl', '.r': 'R', '.lua': 'Lua', '.sh': 'Shell', '.bash': 'Shell',
            '.ex': 'Elixir', '.exs': 'Elixir', '.erl': 'Erlang', '.fs': 'F#', '.hs': 'Haskell', '.ml': 'OCaml',
            '.pas': 'Pascal', '.abap': 'ABAP', '.rpgle': 'RPG'}
SKIP = {'.git', 'node_modules', 'vendor', 'target', 'build', 'dist', '__pycache__', '.idea', '.gradle', '.svn', '.hg',
        'bower_components', '.tox', 'venv', '.venv', 'ATXDocumentation'}
MAX_FILE = 2_000_000
MAX_LOC = 300_000          # business/platform domains above this are an error
MIN_BUSINESS_LOC = 20_000  # business domains below this should be merged (warning)
TARGET_MAX_LOC = 150_000   # business domains above this should be split when they have clear sub-areas (warning)
MIN_SPLIT_LOC = 300_000    # above this much code, fewer than 2 business domains is an error
MIN_BUSINESS_SHARE = 0.35  # business LOC / (business + platform) LOC below this: error above MIN_SPLIT_LOC
WARN_BUSINESS_SHARE = 0.5  # ... below this: warning (framework-heavy monoliths such as OFBiz or SuiteCRM sit at 40-50%)
# business-domain names that usually mean a technical service, not a business capability (warning only)
TECH_NAME = re.compile(r'(^|[-_ ])(mcp|sdk|grpc|rpc|client|clients|adapter|adapters|gateway|connector|connectors|driver|drivers|'
                       r'protocol|transport|proxy)([-_ ]|$)', re.I)


def walk_tracked(repo, skip):
    """Yield (root, dirs, files) like os.walk, but only for files git tracks (build output and other
    untracked files are ignored). Falls back to a sorted os.walk with a skip list outside a git checkout."""
    import subprocess
    try:
        out = subprocess.run(['git', '-C', repo, 'ls-files', '-z'], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        out = None
    if not out:
        for root, dirs, files in os.walk(repo):
            dirs[:] = sorted(d for d in dirs if d not in skip)
            yield root, dirs, sorted(files)
        return
    by_dir = {}
    for p in out.decode('utf-8', 'replace').split('\0'):
        if not p or p.split('/')[0] == 'ATXDocumentation':
            continue
        d, f = os.path.split(p)
        by_dir.setdefault(d, []).append(f)
    for d, files in sorted(by_dir.items()):
        yield os.path.join(repo, d) if d else repo, [], sorted(files)


KINDS = {'business', 'platform', 'generated', 'vendored', 'migration', 'tooling'}
CONFIDENCE = {'high', 'medium', 'low'}
NO_CYCLE_SOURCE = {'platform', 'tooling', 'generated'}  # their outgoing edges are ignored for cycles (as derive_deps.py)
MIN_COHESION_IMPORTS = 20  # fewer resolved imports than this: cohesion is too noisy to check confidence against

ap = argparse.ArgumentParser()
ap.add_argument('--repo', required=True); ap.add_argument('--domains', required=True)
ap.add_argument('--max-uncovered', type=float, default=0.02)
a = ap.parse_args()
repo = os.path.abspath(a.repo); errs = []; warns = []
with open(a.domains) as fh:
    dj = json.load(fh)
doms = (dj.get('domains') if isinstance(dj, dict) else None) or []
doms = [x for x in doms if isinstance(x, dict)]
if not doms:
    errs.append('no domains')
ids = [x.get('id') for x in doms]
if len(set(ids)) != len(ids):
    errs.append('duplicate ids: ' + ', '.join(sorted({str(i) for i in ids if ids.count(i) > 1})))
norm = lambda p: os.path.normpath(p).strip('/')


def str_list(x, key):
    v = x.get(key, [])
    if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
        errs.append(f"{x.get('id')}: {key} must be a list of strings")
        return []
    return v


owner = {}          # path -> domain id
excluded = collections.defaultdict(set)  # path -> ids of domains that exclude it
root_owner = None
for x in doms:
    i = x.get('id')
    for k in ('id', 'name', 'kind', 'description', 'paths', 'depends_on', 'confidence'):
        if k not in x:
            errs.append(f'{i}: missing {k}')
    if not isinstance(i, str) or not ID_RE.match(i):
        errs.append(f'{i}: id must be kebab-case ([a-z0-9] words joined by -)')
    if x.get('kind') not in KINDS:
        errs.append(f"{i}: kind must be one of {sorted(KINDS)}")
    if x.get('confidence') not in CONFIDENCE:
        errs.append(f"{i}: confidence must be one of {sorted(CONFIDENCE)}")
    for dep in str_list(x, 'depends_on'):
        if dep not in ids:
            errs.append(f'{i}: unknown dependency {dep}')
    if x.get('root_files'):
        if root_owner:
            errs.append(f'root_files set on both {root_owner} and {i}')
        root_owner = i
    paths = str_list(x, 'paths')
    if not paths and not x.get('root_files'):
        errs.append(f'{i}: paths is empty')
    for p in paths:
        q = norm(p)
        if q in ('.', ''):
            errs.append(f"{i}: '.' is not allowed as a path; use root_files for root-level files")
            continue
        if p.startswith('/') or '*' in p or q.startswith('..'):
            errs.append(f'{i}: bad path {p}')
            continue
        if not os.path.isdir(os.path.join(repo, q)):
            errs.append(f'{i}: path not a directory {p}')
        if q in owner and owner[q] != i:
            errs.append(f'path {q} in both {owner[q]} and {i}')
        owner[q] = i
    mine = [norm(p) for p in paths]
    for e in str_list(x, 'exclude_paths'):
        q = norm(e)
        excluded[q].add(i)
        if not any(q.startswith(p + '/') for p in mine):
            warns.append(f'{i}: exclude_paths entry {e} is not inside any of its paths (ignored)')

# Every nested path owned by another domain must be excluded explicitly by each enclosing domain, unless a
# path of the nested path's own domain sits between them. Walk the ancestors of q from deepest to shallowest.
for q, j in sorted(owner.items()):
    parts = q.split('/'); seen_j = False
    for n in range(len(parts) - 1, 0, -1):
        p = '/'.join(parts[:n]); i = owner.get(p)
        if i is None:
            continue
        if i != j and not seen_j and i not in excluded.get(q, ()):
            errs.append(f'{i}: owns {p} but does not list nested path {q} (owned by {j}) in exclude_paths')
        if i == j:
            seen_j = True


def find_owner(rel):
    """Owner of a file directory: the deepest owned ancestor, unless that domain excludes a path in between
    (then the file is uncovered, exactly as make_prompts.py leaves it out of the sparse checkout)."""
    parts = rel.split(os.sep); excl_by = set()
    for n in range(len(parts), 0, -1):
        q = os.sep.join(parts[:n])
        if q in owner:
            return None if owner[q] in excl_by else owner[q]
        excl_by |= excluded.get(q, set())
    return None


loc = collections.Counter(); langs = collections.defaultdict(collections.Counter)
unc = 0; total = 0; uncl = collections.Counter()
for root, dirs, files in walk_tracked(repo, SKIP):
    rel = os.path.relpath(root, repo); rel = '' if rel == '.' else rel
    o = find_owner(rel) if rel else root_owner
    for f in files:
        lang = CODE_EXT.get(os.path.splitext(f)[1].lower())
        if not lang:
            continue
        try:
            fp = os.path.join(root, f)
            if os.path.getsize(fp) > MAX_FILE:  # same cap as inventory.py
                continue
            with open(fp, errors='ignore') as fh:
                txt = fh.read()
            n = txt.count('\n') + (1 if txt and not txt.endswith('\n') else 0)
        except OSError:
            continue
        total += n
        if o:
            loc[o] += n; langs[o][lang] += n
        else:
            unc += n; uncl[rel or '(root files)'] += n
for x in doms:
    i = x.get('id'); n = loc[i]
    if n == 0:
        errs.append(f"{i}: covers no source")
    elif n > MAX_LOC:
        # business and platform domains get analysed, so an oversized one is an error; generated, vendored,
        # migration and tooling code is never analysed, so a large one is only a warning
        (errs if x.get('kind') in ('business', 'platform') else warns).append(
            f"{i}: large ({n} LOC > {MAX_LOC}), split it by sub-package or class family")
    elif x.get('kind') == 'business' and n < MIN_BUSINESS_LOC:
        warns.append(f"{i}: small business domain ({n} LOC < {MIN_BUSINESS_LOC}), merge it into its closest neighbour")
    elif x.get('kind') == 'business' and n > TARGET_MAX_LOC:
        # 150k-300k is allowed, but one analysis of a domain this size is long and coarse: split when the
        # domain has clear sub-areas (sub-packages, addons, modules)
        warns.append(f"{i}: business domain above target ({n} LOC > {TARGET_MAX_LOC}); split it if it has clear sub-areas")
    if x.get('kind') == 'business' and TECH_NAME.search(f"{i} {x.get('name', '')}"):
        warns.append(f"{i}: looks like a technical service (protocol server, SDK, client, adapter, gateway); "
                     "tag it kind 'platform' unless it is a real business capability")
# R1: too few business domains for the code size
biz = [x for x in doms if x.get('kind') == 'business']
biz_loc = sum(loc[x.get('id')] for x in biz)
want = max(2, -(-biz_loc // TARGET_MAX_LOC)) if biz_loc else 0  # ceil(biz_loc / 150k), at least 2
if total > MIN_SPLIT_LOC and len(biz) < 2:
    errs.append(f"only {len(biz)} business domain(s) for {total} code LOC; split business code into at least 2 "
                "business capabilities (group each entity's model, service and UI folders across layers)")
elif biz_loc and len(biz) < want:
    warns.append(f"{len(biz)} business domains hold {biz_loc} LOC; target at least {want} "
                 f"(about one per {TARGET_MAX_LOC // 1000}k LOC)")
kinds = collections.Counter()
for x in doms:
    kinds[x.get('kind')] += loc[x.get('id')]
# N1: business code must not be hidden in platform domains. Compare business with business + platform
# (generated, vendored, migration and tooling code is never business, so it is left out).
bp = kinds['business'] + kinds['platform']
if bp and kinds['business'] < WARN_BUSINESS_SHARE * bp:
    share = kinds['business'] / bp
    hard = total > MIN_SPLIT_LOC and share < MIN_BUSINESS_SHARE
    msg = (f"business domains hold only {kinds['business']} of {bp} business+platform LOC ({share:.0%}; "
           f"error under {MIN_BUSINESS_SHARE:.0%}, warning under {WARN_BUSINESS_SHARE:.0%}); a domain model, process or "
           "document engine, or reporting that holds business entities and rules is 'business', even when other domains import it")
    (errs if hard else warns).append(msg)
for x in doms:  # cohesion (written by derive_deps.py) vs confidence
    c, n = x.get('cohesion'), x.get('imports_total', 0)
    if not isinstance(c, (int, float)) or isinstance(c, bool) or not isinstance(n, int) or n < MIN_COHESION_IMPORTS:
        continue
    s = x.get('confidence_suggested')
    if s in CONFIDENCE and x.get('confidence') != s and not str(x.get('confidence_reason') or '').strip():
        warns.append(f"{x.get('id')}: confidence {x.get('confidence')} but derive_deps.py suggests {s} "
                     f"(cohesion {c:.2f}, {n} imports) and no confidence_reason is given")
graph = {x.get('id'): ([d for d in x.get('depends_on', []) if d in ids] if x.get('kind') not in NO_CYCLE_SOURCE else [])
         for x in doms if isinstance(x.get('depends_on', []), list)}
index, low, onstk, stk, sccs, counter = {}, {}, set(), [], [], [0]
sys.setrecursionlimit(max(1000, 4 * len(graph) + 100))
def strong(v):  # Tarjan's strongly connected components
    index[v] = low[v] = counter[0]; counter[0] += 1; stk.append(v); onstk.add(v)
    for w in graph.get(v, []):
        if w not in index:
            strong(w); low[v] = min(low[v], low[w])
        elif w in onstk:
            low[v] = min(low[v], index[w])
    if low[v] == index[v]:
        comp = []
        while True:
            w = stk.pop(); onstk.discard(w); comp.append(w)
            if w == v:
                break
        if len(comp) > 1:
            sccs.append(sorted(comp))
for v in graph:
    if v not in index:
        strong(v)
for c in sccs:
    warns.append('dependency cycle among: ' + ', '.join(c))
frac = unc / total if total else 0
if frac > a.max_uncovered:
    errs.append(f'uncovered {unc} LOC = {frac:.1%} (limit {a.max_uncovered:.0%}); top uncovered dirs: {uncl.most_common(5)}')
print(json.dumps({'code_loc': total, 'uncovered_loc': unc, 'loc_by_kind': dict(kinds), 'domain_loc': dict(loc),
                  'domain_languages': {k: dict(v.most_common()) for k, v in langs.items()},
                  'domains': len(doms)}, indent=1))
for w in warns:
    print('WARN', w)
for e in errs:
    print('ERROR', e)
print('RESULT', 'FAIL' if errs else 'PASS')
sys.exit(1 if errs else 0)
