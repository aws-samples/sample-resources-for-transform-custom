#!/usr/bin/env python3
"""Fill depends_on in domains.json from inventory.json dir_edges (deterministic; no guessing).

A depends on B when files in A import code in B at least --min-count times AND that is at least
--min-share of A's outgoing cross-domain imports. Per domain it writes depends_on, dependency_counts and
cohesion (imports_internal / imports_total: share of the domain's resolved imports, same-directory ones
included, that stay inside it; null when it has no resolved imports). Top level it writes
dependency_cycles (strongly connected components of depends_on, ignoring edges whose source domain is
platform, tooling or generated; those edges stay in depends_on and dependency_counts) and
boundary_violations (every platform -> business import edge, with its count, before thresholds).
Edges with either end in a test, fixture or mock directory are ignored.
Paths are mapped to domains exactly as validate_domains.py does (deepest owned path, honouring exclude_paths).

Usage: derive_deps.py --inventory inventory.json --domains domains.json [--min-count 10] [--min-share 0.10]
Both files must be inside ATXDocumentation/domain-split/. Rewrites --domains in place (atomically).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from check_platform import require_supported_os, require_domain_split_path, require_safe_ids  # noqa: E402
require_supported_os()  # not on Windows: exit 3 with a clear message there
import argparse, collections, json, os, re

ap = argparse.ArgumentParser()
ap.add_argument('--inventory', required=True); ap.add_argument('--domains', required=True)
ap.add_argument('--min-count', type=int, default=10); ap.add_argument('--min-share', type=float, default=0.10)
a = ap.parse_args()
require_domain_split_path(a.domains)  # write scope: this script rewrites domains.json in place
with open(a.inventory) as fh:
    inv = json.load(fh)
with open(a.domains) as fh:
    dj = json.load(fh)
doms = dj['domains']
require_safe_ids([d.get('id') for d in doms])
norm = lambda p: os.path.normpath(p).strip('/')
owner = {norm(p): d['id'] for d in doms for p in d.get('paths', []) if norm(p) not in ('', '.')}
excluded = collections.defaultdict(set)
for d in doms:
    for e in d.get('exclude_paths', []):
        excluded[norm(e)].add(d['id'])
root_owner = next((d['id'] for d in doms if d.get('root_files')), None)
TEST = re.compile(r'(^|/)(test|tests|spec|specs|__tests__|__mocks__|e2e|testing|testsuite|fixtures|cypress|playwright'
                  r'|test_[^/]*|[^/]*_test|[^/]*_spec)(/|$)')
NO_CYCLE_SOURCE = {'platform', 'tooling', 'generated'}  # outgoing edges of these kinds are not used for cycles
if inv.get('dir_edges_total', 0) > len(inv.get('dir_edges', [])):
    print(f"WARN inventory.json holds the top {len(inv['dir_edges'])} of {inv['dir_edges_total']} dir_edges; "
          "the smallest edges were dropped")


def own(path):
    if path in ('', '.'):
        return root_owner
    parts = path.split('/'); excl_by = set()
    for i in range(len(parts), 0, -1):
        q = '/'.join(parts[:i])
        if q in owner:
            return None if owner[q] in excl_by else owner[q]
        excl_by |= excluded.get(q, set())
    return None


cnt = collections.defaultdict(collections.Counter)
internal = collections.Counter(); total = collections.Counter()  # resolved imports per source domain
for e in inv.get('dir_edges', []):
    if TEST.search(e['from']) or TEST.search(e['to']):
        continue
    s, t = own(e['from']), own(e['to'])
    if not s:
        continue
    total[s] += e['count']
    if s == t:
        internal[s] += e['count']
    elif t:
        cnt[s][t] += e['count']
for dname, c in sorted(inv.get('self_edges', {}).items()):  # same-directory imports are internal by definition
    s = None if TEST.search(dname) else own(dname)
    if s:
        internal[s] += c; total[s] += c
if 'self_edges' not in inv:
    print('WARN inventory.json has no self_edges (old inventory.py); cohesion ignores same-directory imports')
kind = {d['id']: d.get('kind') for d in doms}
# Cohesion is a LOWER bound where the language links code without an import line (Java/Kotlin/Scala/C#/Groovy
# classes in the same package, PHP autoloading), so those languages get lower thresholds.
IMPLICIT_LINK_LANGS = {'Java', 'Kotlin', 'Scala', 'C#', 'Groovy', 'PHP'}
THRESHOLDS = {'implicit': (0.45, 0.25), 'explicit': (0.70, 0.50)}  # (high >=, medium >=)
MIN_IMPORTS_FOR_CONFIDENCE = 20


def suggest_confidence(d):
    c, n = d.get('cohesion'), d.get('imports_total', 0)
    if c is None or n < MIN_IMPORTS_FOR_CONFIDENCE:
        return 'low'  # too little import evidence to claim more
    langs = d.get('languages') or {}
    top = max(langs, key=langs.get) if langs else None
    hi, med = THRESHOLDS['implicit' if top in IMPLICIT_LINK_LANGS else 'explicit']
    return 'high' if c >= hi else ('medium' if c >= med else 'low')


for d in doms:
    out = cnt[d['id']]; tot = sum(out.values())
    keep = {t: c for t, c in out.items() if c >= a.min_count and tot and c / tot >= a.min_share}
    d['depends_on'] = sorted(keep, key=lambda t: (-keep[t], t))
    d['dependency_counts'] = {t: keep[t] for t in d['depends_on']}
    d['imports_internal'] = internal[d['id']]; d['imports_total'] = total[d['id']]
    d['cohesion'] = round(internal[d['id']] / total[d['id']], 3) if total[d['id']] else None
    d['confidence_suggested'] = suggest_confidence(d)
    # N2: confidence is set here, deterministically. The agent may keep a different value only by writing a
    # one-line `confidence_reason`; then this script leaves its value alone.
    if not str(d.get('confidence_reason') or '').strip():
        d['confidence'] = d['confidence_suggested']
violations = sorted(({'from': s, 'to': t, 'count': c} for s in cnt if kind.get(s) == 'platform'
                     for t, c in cnt[s].items() if kind.get(t) == 'business'),
                    key=lambda v: (-v['count'], v['from'], v['to']))

graph = {d['id']: (d['depends_on'] if d.get('kind') not in NO_CYCLE_SOURCE else []) for d in doms}
index, low, onstk, stk, sccs, n = {}, {}, set(), [], [], [0]
_sys.setrecursionlimit(max(1000, 4 * len(graph) + 100))
def strong(v):
    index[v] = low[v] = n[0]; n[0] += 1; stk.append(v); onstk.add(v)
    for w in graph[v]:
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
dj['dependency_cycles'] = sorted(sccs)
dj['boundary_violations'] = violations
tmp = a.domains + '.tmp'  # atomic rewrite: a crash never leaves a half-written domains.json
with open(tmp, 'w') as fh:
    json.dump(dj, fh, indent=2)
    fh.flush(); os.fsync(fh.fileno())
os.replace(tmp, a.domains)
edges = sum(len(d['depends_on']) for d in doms)
print(json.dumps({'edges': edges, 'cycle_edges': sum(len(g) for g in graph.values()), 'cycles': dj['dependency_cycles'],
                  'boundary_violations': violations,
                  'cohesion': {d['id']: [d['cohesion'], d.get('confidence'), d['imports_total']] for d in doms}}, indent=1))
