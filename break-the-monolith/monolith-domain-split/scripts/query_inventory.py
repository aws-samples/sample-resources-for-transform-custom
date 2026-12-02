#!/usr/bin/env python3
"""Targeted questions about the inventory, so the agent never loads inventory.json at 1M+ LOC.

  query_inventory.py --inventory inv.json --modules [--limit 50]
  query_inventory.py --inventory inv.json --loc DIR                 LOC and languages of DIR (any depth)
  query_inventory.py --inventory inv.json --dir DIR --depth 2       LOC tree under DIR ('.' = root)
  query_inventory.py --inventory inv.json --edges-from DIR [--group-depth N]   who DIR imports
  query_inventory.py --inventory inv.json --edges-to DIR [--group-depth N]     who imports DIR
  query_inventory.py --inventory inv.json --find REGEX              folders whose path matches REGEX
  query_inventory.py --inventory inv.json --files DIR               largest files under DIR (to pick samples)
  query_inventory.py --inventory inv.json --package PREFIX          packages/namespaces with that prefix

Edges are grouped by the target's module (build-marker folder) unless --group-depth is given.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import collections  # noqa: E402
import re  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--inventory', required=True)
g = ap.add_mutually_exclusive_group(required=True)
g.add_argument('--modules', action='store_true')
g.add_argument('--loc')
g.add_argument('--dir')
g.add_argument('--edges-from')
g.add_argument('--edges-to')
g.add_argument('--find')
g.add_argument('--files')
g.add_argument('--package')
ap.add_argument('--depth', type=int, default=1)
ap.add_argument('--group-depth', type=int, default=None)
ap.add_argument('--limit', type=int, default=40)
a = ap.parse_args()
inv = C.read_json(a.inventory)
fmt = '{:,}'.format


def nd(x):
    x = (x or '').strip('/')
    return '' if x in ('.', '') else x


def files():
    return C.read_json(C.sibling(a.inventory, inv.get('file_index', 'file-index.json.gz')))['files']


module_set = {m['path'] if m['path'] != '.' else '' for m in inv.get('modules', []) if m.get('marker')}


def group(d):
    if a.group_depth is not None:
        return '/'.join(d.split('/')[:a.group_depth]) if d else ''
    for x in C.ancestors(d):
        if x in module_set:
            return x
    return d.split('/')[0] if d else ''


if a.modules:
    mods = inv.get('modules', [])
    print('%d modules (marker = build file present)' % len(mods))
    for m in mods[:a.limit]:
        print('%10s  %-3s %s  %s' % (fmt(m['loc']), 'M' if m['marker'] else '-', m['path'],
                                    ', '.join('%s %s' % kv for kv in m['languages'].items())))
elif a.loc is not None or a.dir is not None or a.files is not None:
    root = nd(a.loc if a.loc is not None else (a.dir if a.dir is not None else a.files))
    tot, langs, kids, nfiles, big = 0, collections.Counter(), collections.defaultdict(collections.Counter), 0, []
    base_depth = root.count('/') + 1 if root else 0
    for rel, lang, n, gen in files():
        d = C.parent(rel)
        if not C.under(d, root):
            continue
        tot += n; langs[lang] += n; nfiles += 1
        big.append((n, rel, gen))
        if a.dir is not None and d != root:
            parts = d.split('/')
            for k in range(base_depth + 1, min(len(parts), base_depth + a.depth) + 1):
                kids['/'.join(parts[:k])][lang] += n
    print('%s: %s LOC in %d code files (%s)' % (root or '.', fmt(tot), nfiles,
                                               ', '.join('%s %s' % (l, fmt(v)) for l, v in langs.most_common(5))))
    if a.dir is not None:
        rows = sorted(kids.items(), key=lambda kv: (kv[0].count('/'), -sum(kv[1].values())))
        for d, c in rows[:a.limit * max(1, a.depth)]:
            ind = '  ' * (d.count('/') + 1 - base_depth)
            print('%s%s: %s (%s)' % (ind, d, fmt(sum(c.values())), ', '.join(l for l, v in c.most_common(2))))
        if len(rows) > a.limit * max(1, a.depth):
            print('... %d more folders; narrow --dir or lower --depth' % (len(rows) - a.limit * max(1, a.depth)))
    if a.files is not None:
        for n, rel, gen in sorted(big, reverse=True)[:a.limit]:
            print('%8s  %s%s' % (fmt(n), rel, '  [generated header]' if gen else ''))
elif a.edges_from is not None or a.edges_to is not None:
    x = nd(a.edges_from if a.edges_from is not None else a.edges_to)
    outgoing = a.edges_from is not None
    agg, inside, tot = collections.Counter(), 0.0, 0.0
    for s, t, w in C.read_json(C.sibling(a.inventory, inv.get('dir_edges_file', 'dir-edges.json.gz')))['edges']:
        me, other = (s, t) if outgoing else (t, s)
        if not C.under(me, x):
            continue
        tot += w
        if C.under(other, x):
            inside += w
            continue
        agg[group(other)] += w
    print('%s %s: %s import weight, %s inside, %s crossing' % ('imports from' if outgoing else 'imports into', x or '.',
                                                               fmt(round(tot)), fmt(round(inside)),
                                                               fmt(round(tot - inside))))
    for k, w in agg.most_common(a.limit):
        print('%10s  %s' % (fmt(round(w, 1)), k or '.'))
elif a.find is not None:
    rx = re.compile(a.find)
    sub = collections.Counter()
    for rel, lang, n, gen in files():
        for d in C.ancestors(C.parent(rel)):
            sub[d] += n
    rows = [(d, n) for d, n in sub.items() if rx.search(d)]
    # keep only the top-most match of each chain, so 'migrations' lists folders, not every subfolder
    rs = {d for d, _ in rows}
    rows = [(d, n) for d, n in rows if not any(x in rs for x in C.ancestors(C.parent(d)))]
    for d, n in sorted(rows, key=lambda r: -r[1])[:a.limit]:
        print('%10s  %s' % (fmt(n), d))
    print('(%d top-most folders match)' % len(rows))
elif a.package is not None:
    pk = inv.get('packages', {})
    rows = sorted(((k, v) for k, v in pk.items() if k.startswith(a.package)), key=lambda kv: -kv[1]['loc'])
    for k, v in rows[:a.limit]:
        print('%10s  %s  %s' % (fmt(v['loc']), k, ', '.join(v['dirs'][:4]) + (' ...' if len(v['dirs']) > 4 else '')))
    print('(%d packages match)' % len(rows))
