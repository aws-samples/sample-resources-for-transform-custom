#!/usr/bin/env python3
"""From domains.json write, under --out (deterministic, atomic):
  analysis-prompts.json   business and platform domains: include/exclude lists and additionalPlanContext;
                          other kinds are listed under "skipped". Carries prompts_fingerprint.
  configs/<id>.json       {"additionalPlanContext": ...}, ready for `atx custom def exec --configuration`.
  scope/<id>.txt          the full include/exclude list (the prompt points to it when it has to shorten lists).
  sparse/<id>.txt         git sparse-checkout patterns (non-cone) per domain, special characters escaped.

Usage: make_prompts.py --domains domains.json --out ATXDocumentation/domain-split [--allow-stale-deps]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import json  # noqa: E402

ROOT_FILES = ['/' + b for b in C.BUILD_FILES] + ['/README*']
MAX_CTX = 3900          # atx rejects configuration values over 4096 characters
MAX_DESC = 600
MAX_NAME = 100
MAX_DEPS = 15

ap = argparse.ArgumentParser()
ap.add_argument('--domains', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--allow-stale-deps', action='store_true')
a = ap.parse_args()
dj, err = C.load_domains(a.domains)
if err:
    sys.exit('ERROR: ' + err)
doms = dj['domains']
if not a.allow_stale_deps and dj.get('deps_fingerprint') != C.paths_fingerprint(doms):
    sys.exit('ERROR: depends_on is missing or stale; run derive_deps.py (and the validator) before make_prompts.py')
by_id = {d['id']: d for d in doms}
owner = {}
for d in doms:
    for p in d['paths']:
        q, e = C.norm_rel(p)
        if q:
            owner[q] = d['id']


def esc(path):
    """Escape a literal path for a gitignore-style sparse pattern."""
    out = []
    for ch in path:
        if ch in '\\*?[!# ':
            out.append('\\' + ch)
        else:
            out.append(ch)
    return ''.join(out)


def excludes_for(d):
    """Explicit exclude_paths plus any other domain's path nested in d's paths whose nearest owner is d."""
    mine = {C.norm_rel(p)[0] for p in d['paths']} - {None}
    ex = {C.norm_rel(e)[0] for e in d.get('exclude_paths', [])} - {None}
    for q, j in owner.items():
        if j == d['id']:
            continue
        anc = next((x for x in C.ancestors(C.parent(q)) if x in owner), None)
        if anc in mine:
            ex.add(q)
    return sorted(ex)


def clip(s, n):
    s = ' '.join(str(s).split())
    return s if len(s) <= n else s[:n - 3].rstrip() + '...'


def join_fit(items, room):
    shown = []
    for p in items:
        if len(', '.join(shown + [p])) > room:
            break
        shown.append(p)
    return shown


for sub in ('sparse', 'scope', 'configs'):
    os.makedirs(os.path.join(a.out, sub), exist_ok=True)
prompts, skipped = [], []
for d in doms:
    inc = sorted({C.norm_rel(p)[0] for p in d['paths']} - {None})
    exc = excludes_for(d)
    reinc = sorted(p for p in inc if any(C.under(p, e) for e in exc))
    above = sorted({x for p in inc for x in C.ancestors(C.parent(p))})   # module build files above the paths
    ctx = ['/%s/%s' % (esc(x), b) for x in above for b in C.BUILD_FILES]
    lines = (list(ROOT_FILES) + ctx + ['/%s/' % esc(p) for p in inc if p not in reinc] + ['!/%s/' % esc(e) for e in exc]
             + ['/%s/' % esc(p) for p in reinc])
    C.atomic_write(os.path.join(a.out, 'sparse', d['id'] + '.txt'), '\n'.join(lines) + '\n')
    C.atomic_write(os.path.join(a.out, 'scope', d['id'] + '.txt'),
                   '# scope of domain %s (%s)\n# INCLUDE\n%s\n# EXCLUDE (other domains)\n%s\n'
                   % (d['id'], d.get('kind'), '\n'.join(p + '/' for p in inc), '\n'.join(e + '/' for e in exc)))
    if d.get('kind') not in C.ANALYSE:
        skipped.append({'id': d['id'], 'kind': d.get('kind')})
        continue
    dl = [x for x in d.get('depends_on', []) if x in by_id]
    deps = ', '.join('%s (%s)' % (x, clip(by_id[x]['name'], 40)) for x in dl[:MAX_DEPS])
    deps = (deps + (' and %d more' % (len(dl) - MAX_DEPS) if len(dl) > MAX_DEPS else '')) or 'none'
    scope_ref = 'ATXDocumentation/domain-scope/%s.txt' % d['id']
    head = ('Domain: %s (id %s, kind %s). %s ' % (clip(d['name'], MAX_NAME), d['id'], d['kind'],
                                                  clip(d['description'], MAX_DESC)))
    tail = ('This domain depends on: %s. Treat all code outside the included directories as external dependencies: '
            'name them at the boundary, but do not document their internals. The complete include/exclude list is '
            'in %s in this checkout.' % (deps, scope_ref))
    full = (head + 'INCLUDE only these directories: %s. ' % ', '.join(p + '/' for p in inc)
            + ('EXCLUDE these subdirectories, which belong to other domains: %s. ' % ', '.join(e + '/' for e in exc)
               if exc else '') + tail)
    if len(full) <= MAX_CTX:
        text = full
    else:
        room = MAX_CTX - len(head) - len(tail) - 120
        ri, re_ = int(room * 0.6), int(room * 0.4)
        si = join_fit([p + '/' for p in inc], ri)
        se = join_fit([e + '/' for e in exc], re_ + (ri - len(', '.join(si))))
        text = (head + 'INCLUDE only these directories: %s%s. ' % (', '.join(si), ' and %d more' % (len(inc) - len(si))
                                                                    if len(si) < len(inc) else '')
                + ('EXCLUDE: %s%s. ' % (', '.join(se), ' and %d more' % (len(exc) - len(se)) if len(se) < len(exc)
                                        else '') if exc else '') + tail)
    if len(text) > MAX_CTX:
        sys.exit('ERROR: prompt for %s is %d characters even after shortening' % (d['id'], len(text)))
    C.write_json(os.path.join(a.out, 'configs', d['id'] + '.json'), {'additionalPlanContext': text}, indent=2)
    prompts.append({'id': d['id'], 'kind': d['kind'], 'include': inc, 'exclude': exc, 'loc': d.get('loc'),
                    'additionalPlanContext': text, 'context_chars': len(text),
                    'config': 'configs/%s.json' % d['id'], 'sparse': 'sparse/%s.txt' % d['id'],
                    'scope': 'scope/%s.txt' % d['id'], 'lists_shortened': text != full})
prompts.sort(key=lambda p: (-(p['loc'] or 0), p['id']))
C.write_json(os.path.join(a.out, 'analysis-prompts.json'),
             {'prompts_fingerprint': C.prompts_fingerprint(doms), 'prompts': prompts, 'skipped': skipped}, indent=2)
known = {d['id'] for d in doms}
stale = sorted(f for sub in ('sparse', 'scope', 'configs') for f in os.listdir(os.path.join(a.out, sub))
               if os.path.splitext(f)[0] not in known and not f.startswith('.'))
print('prompts: %d, skipped: %d (%s)' % (len(prompts), len(skipped),
                                         ', '.join('%s:%s' % (s['id'], s['kind']) for s in skipped)))
if stale:
    print('WARN files for domains that no longer exist (delete them by hand if unwanted): ' + ', '.join(stale))
