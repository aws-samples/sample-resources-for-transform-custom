#!/usr/bin/env python3
"""Seed a valid domains.json from the inventory (deterministic): the agent then names, merges, splits and re-kinds.

Units: build-module folders (nearest marker), split by sub-folder until each is <= --max-unit LOC. Candidate
vendored / generated / migration / tooling folders from the inventory become one domain per kind. Test folders
join the code they test. Units under --min-loc are merged with the neighbour they share most imports with
(then the nearest folder), never above --max-domain. Ids come from the main path, so reruns give the same ids;
--previous keeps the ids, names, kinds and descriptions of an earlier domains.json where the code overlaps.

Paths, exclude_paths and root_files are computed so that validate_domains.py passes on coverage and exclusions.
Descriptions of business/platform domains start with TODO: the validator fails until the agent writes them.

Usage: propose_domains.py --inventory inventory.json --out domains.json [--previous old.json] [--force]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
import posixpath  # noqa: E402
import re  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--inventory', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--previous', help='earlier domains.json: keep its ids/names/kinds/descriptions where code overlaps')
ap.add_argument('--force', action='store_true', help='overwrite --out when it exists')
ap.add_argument('--max-unit', type=int, default=150000)
ap.add_argument('--min-loc', type=int, default=20000)
ap.add_argument('--max-domain', type=int, default=150000)
a = ap.parse_args()

if os.path.exists(a.out) and not a.force and not (a.previous and os.path.abspath(a.previous) == os.path.abspath(a.out)):
    sys.exit('ERROR: %s exists. Pass --previous %s to keep its ids (it is then overwritten), or --force.' % (a.out, a.out))
prev = None
if a.previous:
    prev, err = C.load_domains(a.previous)
    if err:
        sys.exit('ERROR: ' + err)

inv = C.read_json(a.inventory)
files = C.read_json(C.sibling(a.inventory, inv.get('file_index', 'file-index.json.gz')))['files']
edges = C.read_json(C.sibling(a.inventory, inv.get('dir_edges_file', 'dir-edges.json.gz')))['edges']
code_loc = inv['code_loc']
min_loc = min(a.min_loc, max(1, code_loc // 2))
module_dirs = {('' if m['path'] == '.' else m['path']) for m in inv.get('modules', []) if m.get('marker')}
SPECIAL_ID = {'vendored': 'vendored', 'generated': 'generated-code', 'migration': 'schema-migrations',
              'tooling': 'tooling'}
SPECIAL_DESC = {
    'vendored': 'Third-party code copied into the repository (libraries, minified bundles). Not analysed.',
    'generated': 'Generated code (by folder name or generated-code header). Not analysed.',
    'migration': 'All versioned schema and data migration scripts, in one domain. Not analysed.',
    'tooling': 'Top-level tests, build tooling, scripts, CI and docs outside the domain folders. Not analysed.'}
PLATFORM = {'common', 'commons', 'core', 'shared', 'share', 'util', 'utils', 'utilities', 'kernel', 'base',
            'framework', 'infra', 'infrastructure', 'platform', 'support', 'foundation', 'security', 'config',
            'configuration', 'helpers', 'helper', 'toolkit', 'sdk', 'runtime', 'starter', 'parent', 'bom'}
GENERIC = {'src', 'main', 'java', 'kotlin', 'scala', 'groovy', 'python', 'py', 'lib', 'libs', 'app', 'apps',
           'packages', 'package', 'modules', 'module', 'com', 'org', 'net', 'io', 'de', 'fr', 'nl', 'uk', 'eu', 'co',
           'source', 'sources', 'code', 'internal', 'pkg', 'cmd', 'js', 'ts', 'php', 'resources', 'webapp',
           'components', 'addons', 'extensions', 'plugins', 'services', 'impl', 'test', 'tests'}
TEST_NAMES = {'test', 'tests', 'spec', 'specs', '__tests__', 'testing', 'it', 'e2e'}

# ------------------------------------------------------------------ specials (one domain per kind)
sub = collections.Counter()
for rel, lang, n, g in files:
    for x in C.ancestors(C.parent(rel)):
        sub[x] += n
specials = []
for kind in ('vendored', 'generated', 'migration', 'tooling'):
    for c in inv.get('candidates', {}).get(kind, []):
        if sub[c['path']] > 0:
            specials.append((c['path'], kind))
specials.sort(key=lambda x: (x[0].count('/'), x[0]))
top_special = {}
for p, kind in specials:
    if not any(C.under(p, q) for q in top_special):
        top_special[p] = kind


def special_of(d):
    for x in C.ancestors(d):
        if x in top_special:
            return x
    return None


def anchor_of(d):
    for x in C.ancestors(d):
        if x in module_dirs:
            return x
    return ''


# ------------------------------------------------------------------ units
scope_sub, own_scoped, kids = collections.Counter(), collections.Counter(), collections.defaultdict(set)
root_loc = 0
for rel, lang, n, g in files:
    d = C.parent(rel)
    if not d:
        root_loc += n
        continue
    if special_of(d):
        continue
    A = anchor_of(d)
    own_scoped[(A, d)] += n
    x = d
    while True:
        scope_sub[(A, x)] += n
        if x == A:
            break
        p = C.parent(x)
        kids[(A, p)].add(x)
        x = p


def split(A, d):
    size = scope_sub[(A, d)]
    if size == 0:
        return []
    ks = sorted(kids[(A, d)])
    if d and (size <= a.max_unit or not ks):
        return [d]
    res = []
    for c in ks:
        res += split(A, c)
    if d and own_scoped[(A, d)] > 0:
        res.append(d)
    return res


anchors = sorted({A for (A, d) in scope_sub})
units = []
for A in anchors:
    for u in split(A, A):
        if u not in units:
            units.append(u)
unit_set = set(units)


def unit_of_dir(d):
    if special_of(d):
        return None
    for x in C.ancestors(d):
        if x in unit_set:
            return x
    return None


uloc, ulang = collections.Counter(), collections.defaultdict(collections.Counter)
for rel, lang, n, g in files:
    u = unit_of_dir(C.parent(rel))
    if u:
        uloc[u] += n
        ulang[u][lang] += n
units = [u for u in units if uloc[u] > 0]

# ------------------------------------------------------------------ union-find groups
par = {u: u for u in units}


def find(u):
    while par[u] != u:
        par[u] = par[par[u]]
        u = par[u]
    return u


def union(u, v):
    ru, rv = find(u), find(v)
    if ru != rv:
        big, small = (ru, rv) if uloc[ru] >= uloc[rv] else (rv, ru)
        par[small] = big
        uloc[big] += uloc[small]
        uloc[small] = 0


def segs(p):
    return p.split('/')


def is_platform(path):
    tail = [s for s in segs(path) if s.lower() not in GENERIC] or segs(path)
    return tail[-1].lower() in PLATFORM


# tests join the code they test
for u in list(units):
    wrapped = '/' + u + '/'
    target = None
    if '/src/test/' in wrapped or wrapped.endswith('/src/test/'):
        m = (wrapped.replace('/src/test/', '/src/main/', 1)).strip('/')
        # the main-code unit at the same place, or containing it, or the largest one inside it
        cands = [x for x in units if x != u and (C.under(m, x) or C.under(x, m))]
        target = max(cands, key=lambda x: (C.under(m, x), uloc[x], x)) if cands else None
    elif posixpath.basename(u) in TEST_NAMES:
        target = next((x for x in C.ancestors(C.parent(u)) if x in par), None)
    if target:
        union(target, u)

W = collections.defaultdict(collections.Counter)
for s, t, w in edges:
    us, ut = unit_of_dir(s), unit_of_dir(t)
    if us and ut and us in par and ut in par:
        gs, gt = find(us), find(ut)
        if gs != gt:
            W[gs][gt] += w
            W[gt][gs] += w
kind = {}
for u in units:
    r = find(u)
    if r == u:
        kind[r] = 'platform' if is_platform(u) else 'business'


def common_prefix(p, q):
    n = 0
    for x, y in zip(segs(p), segs(q)):
        if x != y:
            break
        n += 1
    return n


frozen = set()
while True:
    active = sorted({find(u) for u in units})
    small = [g for g in active if uloc[g] < min_loc and g not in frozen]
    if not small or len(active) == 1:
        break
    g = min(small, key=lambda x: (uloc[x], x))
    best = None
    for same in (True, False):
        for h in active:
            if h == g or (same and kind[h] != kind[g]) or uloc[g] + uloc[h] > a.max_domain:
                continue
            score = (W[g][h], common_prefix(g, h), -uloc[h], h)
            if best is None or score > best[0]:
                best = (score, h)
        if best:
            break
    if not best:
        frozen.add(g)
        continue
    h = best[1]
    kg, kh = kind[g], kind[h]
    keep = h if uloc[h] >= uloc[g] else g
    union(g, h)
    r = find(g)
    kind[r] = kh if keep == h else kg
    row = W.pop(g, collections.Counter()) + W.pop(h, collections.Counter())
    row.pop(g, None)
    row.pop(h, None)
    W[r] = row
    for o in list(row):
        W[o].pop(g, None)
        W[o].pop(h, None)
        W[o][r] = row[o]

groups = collections.defaultdict(list)
for u in units:
    groups[find(u)].append(u)

# fan-in: a business group imported by most others, and importing little, is platform code
biz = [g for g in groups if kind[g] == 'business']
if len(biz) >= 4:
    for g in biz:
        ins = [h for h in biz if h != g and W[h][g] > 0]
        win = sum(W[h][g] for h in ins)
        wout = sum(W[g][h] for h in biz if h != g)
        if len(ins) >= max(3, 0.6 * (len(biz) - 1)) and win > 2 * wout:
            kind[g] = 'platform'

# ------------------------------------------------------------------ domains
used = set()


def make_id(path):
    meaningful = [s for s in segs(path) if s.lower() not in GENERIC and not re.match(r'^v?\d+$', s)] or segs(path)
    meaningful = [re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-') or 'x' for s in meaningful]
    cand = meaningful[-1]
    i = len(meaningful) - 2
    while cand in used and i >= 0:
        if not cand.startswith(meaningful[i] + '-'):
            cand = meaningful[i] + '-' + cand
        i -= 1
    if cand in used:  # meaningful segments exhausted: add the last raw segment (for example a source set)
        raw = re.sub(r'[^a-z0-9]+', '-', segs(path)[-1].lower()).strip('-')
        if raw and not cand.endswith('-' + raw) and cand != raw:
            cand = cand + '-' + raw
    base, k = cand, 2
    while cand in used:
        cand = '%s-%d' % (base, k)
        k += 1
    used.add(cand)
    return cand


doms = []
for g in sorted(groups, key=lambda x: -uloc[x]):
    us = sorted(groups[g])
    main = g  # union() keeps the largest unit as the group root, so ids come from the main path
    langs = collections.Counter()
    for u in us:
        langs.update(ulang[u])
    whole_modules = all(u in module_dirs for u in us)
    doms.append({'id': make_id(main), 'name': '', 'kind': kind[g],
                 'description': 'TODO: describe the business purpose in 1-3 sentences (proposed from %s).' % main,
                 'paths': us, 'exclude_paths': [], 'root_files': False, 'loc': 0, 'languages': {},
                 'entry_points': [], 'depends_on': [], 'confidence': 'medium' if whole_modules else 'low'})
by_kind = collections.defaultdict(list)
for p, k in sorted(top_special.items()):
    by_kind[k].append(p)
for k in ('vendored', 'generated', 'migration', 'tooling'):
    if by_kind[k]:
        i = SPECIAL_ID[k] if SPECIAL_ID[k] not in used else make_id(SPECIAL_ID[k] + '-code')
        used.add(i)
        doms.append({'id': i, 'name': '', 'kind': k, 'description': SPECIAL_DESC[k], 'paths': by_kind[k],
                     'exclude_paths': [], 'root_files': False, 'loc': 0, 'languages': {}, 'entry_points': [],
                     'depends_on': [], 'confidence': 'medium'})

# keep ids/names/kinds/descriptions of a previous run where the code overlaps (stable ids across reruns)
if prev:
    po = C.Owners(prev['domains'])
    pby = {d['id']: d for d in prev['domains']}
    no = C.Owners(doms)
    ov = collections.Counter()
    nloc = collections.Counter()
    for rel, lang, n, g in files:
        x, y = no.of_file(rel), po.of_file(rel)
        nloc[x] += n
        if x and y:
            ov[(x, y)] += n
    taken_new, taken_old, rename = set(), set(), {}
    for (x, y), n in sorted(ov.items(), key=lambda kv: -kv[1]):
        if x in taken_new or y in taken_old or n < 0.5 * nloc[x]:
            continue
        taken_new.add(x); taken_old.add(y); rename[x] = y
    for d in doms:
        old = pby.get(rename.get(d['id']))
        if old:
            for k in ('id', 'name', 'kind', 'description', 'entry_points', 'confidence'):
                if old.get(k) not in (None, '', []):
                    d[k] = old[k]
    seen = collections.Counter(d['id'] for d in doms)
    for d in doms:
        if seen[d['id']] > 1:
            sys.exit('ERROR: id clash %s while reusing --previous ids; rename by hand' % d['id'])

for d in doms:
    if not d['name']:
        d['name'] = d['id'].replace('-', ' ').title()

# root files: first platform domain, else tooling, else the largest
dl = {d['id']: 0 for d in doms}
tmp = C.Owners(doms)
for rel, lang, n, g in files:
    o = tmp.of_file(rel)
    if o:
        dl[o] += n
if doms:  # root-level files (build files, README, root code) always need one owner
    pick = next((d for d in sorted(doms, key=lambda x: -dl[x['id']]) if d['kind'] == 'platform'), None) or \
        next((d for d in doms if d['kind'] == 'tooling'), None) or max(doms, key=lambda x: dl[x['id']])
    pick['root_files'] = True

# exclude_paths: every owned path whose nearest owned ancestor belongs to another domain
owner = {}
for d in doms:
    for p in d['paths']:
        owner[p] = d['id']
byid = {d['id']: d for d in doms}
for q, i in owner.items():
    anc = next((x for x in C.ancestors(C.parent(q)) if x in owner), None)
    if anc and owner[anc] != i:
        byid[owner[anc]]['exclude_paths'].append(q)
own = C.Owners(doms)
dl = collections.Counter()
dlang = collections.defaultdict(collections.Counter)
for rel, lang, n, g in files:
    o = own.of_file(rel)
    dl[o] += n
    dlang[o][lang] += n
for d in doms:
    d['exclude_paths'] = sorted(set(d['exclude_paths']))
    d['loc'] = dl[d['id']]
    d['languages'] = dict(dlang[d['id']].most_common(6))
mod_share = sum(m['loc'] for m in inv.get('modules', []) if m.get('marker') and m['path'] != '.')
doc = {'repository': os.path.basename(inv.get('repo', '').rstrip('/')), 'code_loc': code_loc,
       'primary_languages': dict(list(inv.get('languages', {}).items())[:6]),
       'grouping_signal': 'build-modules' if mod_share >= 0.5 * max(code_loc, 1) else 'directories',
       'generated_by': 'propose_domains.py', 'domains': doms, 'unassigned_paths': []}
C.write_json(a.out, doc, indent=2)
print(json.dumps({'domains': len(doms), 'by_kind': dict(collections.Counter(d['kind'] for d in doms)),
                  'target_business_count': max(1, int(round(code_loc / 100000.0))),
                  'small_unmerged': [d['id'] for d in doms if d['loc'] < min_loc and d['kind'] in C.ANALYSE],
                  'reused_ids': bool(prev),
                  'sizes': {d['id']: d['loc'] for d in doms}}, indent=1))
