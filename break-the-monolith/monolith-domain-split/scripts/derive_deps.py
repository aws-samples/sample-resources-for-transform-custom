#!/usr/bin/env python3
"""Fill depends_on, dependency_counts and cohesion in domains.json from real import counts (deterministic).

A depends on B when non-test files in A import code in B with weight >= --min-count AND that is >= --min-share
of A's outgoing cross-domain imports. cohesion = internal / (internal + outgoing) import weight of non-test code
(same-folder imports count as internal). Also writes dependency_cycles, cycle_evidence (top folder pairs behind
each edge of a cycle), boundary_leaks (platform -> business imports), graph_quality (share of imports resolved per
language, from the inventory) and deps_fingerprint (validate_domains.py flags depends_on as stale when paths
change afterwards). Exclusions are honoured. The file is written atomically.

Usage: derive_deps.py --inventory inventory.json --domains domains.json [--min-count 5] [--min-share 0.02]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--inventory', required=True)
ap.add_argument('--domains', required=True)
ap.add_argument('--min-count', type=float, default=5)
ap.add_argument('--min-share', type=float, default=0.02)
a = ap.parse_args()
inv = C.read_json(a.inventory)
dj, err = C.load_domains(a.domains)
if err:
    sys.exit('ERROR: ' + err)
doms = dj['domains']
edges = C.read_json(C.sibling(a.inventory, inv.get('dir_edges_file', 'dir-edges.json.gz')))['edges']
own = C.Owners(doms)
kind = {d['id']: d.get('kind') for d in doms}

cnt = collections.defaultdict(collections.Counter)
pairs = collections.defaultdict(collections.Counter)
internal, unowned_to, test_w = collections.Counter(), collections.Counter(), 0.0
for f, t, w in edges:
    if C.TEST_RE.search(f):
        test_w += w
        continue
    s, d = own.of_dir(f), own.of_dir(t)
    if not s:
        continue
    if not d:
        unowned_to[s] += w
    elif s == d:
        internal[s] += w
    else:
        cnt[s][d] += w
        pairs[(s, d)][(f or '.', t or '.')] += w
for d in doms:
    i = d['id']
    out = cnt[i]
    tot = sum(out.values())
    keep = {t: c for t, c in out.items() if c >= a.min_count and tot and c / tot >= a.min_share}
    d['depends_on'] = sorted(keep, key=lambda t: (-keep[t], t))
    d['dependency_counts'] = {t: round(keep[t], 1) for t in d['depends_on']}
    d['internal_imports'] = round(internal[i], 1)
    d['outgoing_imports'] = round(tot, 1)
    d['cohesion'] = round(internal[i] / (internal[i] + tot), 3) if internal[i] + tot else None

graph = {d['id']: d['depends_on'] for d in doms}
cycles = C.sccs(graph)
evidence = []
for comp in cycles:
    cs = set(comp)
    for s in comp:
        for t in graph[s]:
            if t in cs:
                evidence.append({'from': s, 'to': t, 'count': round(cnt[s][t], 1),
                                 'top_folder_pairs': [[x, y, round(w, 1)] for (x, y), w in
                                                      pairs[(s, t)].most_common(3)]})
leaks = []
for (s, t), pc in sorted(pairs.items()):
    if kind.get(s) == 'platform' and kind.get(t) == 'business':
        leaks.append({'from': s, 'to': t, 'count': round(sum(pc.values()), 1),
                      'top_folder_pairs': [[x, y, round(w, 1)] for (x, y), w in pc.most_common(3)]})
leaks.sort(key=lambda x: -x['count'])
dj['dependency_cycles'] = cycles
dj['cycle_evidence'] = evidence
dj['boundary_leaks'] = leaks
dj['graph_quality'] = {l: r.get('resolved_share') for l, r in (inv.get('import_resolution') or {}).items()}
dj['deps_fingerprint'] = C.paths_fingerprint(doms)
C.write_json(a.domains, dj, indent=2)
print(json.dumps({'edges': sum(len(g) for g in graph.values()), 'cycles': cycles,
                  'cohesion': {d['id']: d['cohesion'] for d in doms},
                  'platform_to_business': [(x['from'], x['to'], x['count']) for x in leaks[:10]],
                  'test_import_weight_ignored': round(test_w, 1),
                  'graph_quality': dj['graph_quality']}, indent=1))
