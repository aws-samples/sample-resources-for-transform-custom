#!/usr/bin/env python3
"""Validate domains.json and write per-domain loc and languages into it (deterministic).

Checks: strict schema; unique kebab-case ids; kinds; depends_on ids; every path relative, inside the repository,
an existing folder, not '.', no globs; no path in two domains; every owned path nested in another domain's path
listed in that domain's exclude_paths; every exclude_paths entry inside one of the domain's own paths AND owned by
another domain or listed in unassigned_paths; coverage (uncovered code LOC <= --max-uncovered) with exclusions
honoured; size bounds; TODO descriptions; confidence 'high' only with cohesion >= --min-high-cohesion; depends_on
not stale (derive_deps.py fingerprint).

--final also checks every output file, one prompt + sparse + config + scope file per business/platform domain,
the DOMAINS.md sections, that every dependency cycle is listed under "Boundary violations", the business share,
and that git shows no change outside ATXDocumentation/. "--final exits 0" is the exit criterion of the TD.

Coverage uses file-index.json.gz from inventory.py (same basis), unless --rescan, or the index is missing, or HEAD
moved since the inventory. Exit 0 = PASS, 1 = FAIL, 2 = unreadable input.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--repo', required=True)
ap.add_argument('--domains', required=True)
ap.add_argument('--inventory', help='inventory.json (default: next to domains.json)')
ap.add_argument('--rescan', action='store_true', help='count LOC from disk instead of file-index.json.gz')
ap.add_argument('--no-write', action='store_true', help='do not write loc/languages into domains.json')
ap.add_argument('--final', action='store_true', help='also check every output file (exit criterion)')
ap.add_argument('--max-uncovered', type=float, default=0.02)
ap.add_argument('--max-loc', type=int, default=300000)
ap.add_argument('--small-loc', type=int, default=20000)
ap.add_argument('--min-high-cohesion', type=float, default=0.7)
ap.add_argument('--min-business-share', type=float, default=0.5)
a = ap.parse_args()
repo = os.path.abspath(a.repo)
real_repo = os.path.realpath(repo)
errs, warns = [], []

doc, err = C.load_domains(a.domains)
if err:
    print('ERROR', err)
    print('RESULT FAIL')
    sys.exit(2)
doms = doc['domains']
if not doms:
    errs.append('no domains')
TOP_KEYS = {'repository', 'code_loc', 'primary_languages', 'grouping_signal', 'domains', 'unassigned_paths',
            'dependency_cycles', 'cycle_evidence', 'boundary_leaks', 'graph_quality', 'deps_fingerprint',
            'generated_by', 'notes'}
DOM_KEYS = {'id', 'name', 'kind', 'description', 'paths', 'exclude_paths', 'root_files', 'loc', 'languages',
            'entry_points', 'depends_on', 'dependency_counts', 'confidence', 'cohesion', 'internal_imports',
            'outgoing_imports', 'notes'}
REQ = ('id', 'name', 'kind', 'description', 'paths', 'depends_on', 'confidence')
for k in sorted(set(doc) - TOP_KEYS):
    warns.append('unknown top-level key %r (ignored)' % k)
if doc.get('grouping_signal') not in ('build-modules', 'packages', 'directories', 'other'):
    errs.append('grouping_signal must be one of build-modules, packages, directories, other')
ids = [d.get('id') if isinstance(d, dict) else None for d in doms]
for i, n in collections.Counter(ids).items():
    if n > 1:
        errs.append('duplicate id %s' % i)


def check_path(i, p, what):
    q, e = C.norm_rel(p)
    if e:
        errs.append('%s: %s %s' % (i, what, e))
        return None
    full = os.path.join(repo, q)
    rp = os.path.realpath(full)
    if not (rp == real_repo or rp.startswith(real_repo + os.sep)):
        errs.append('%s: %s %s resolves outside the repository' % (i, what, p))
        return None
    if not os.path.isdir(full):
        errs.append('%s: %s %s is not a directory' % (i, what, p))
        return None
    return q


unassigned = []
ua = doc.get('unassigned_paths', [])
if not isinstance(ua, list):
    errs.append('unassigned_paths must be a list')
    ua = []
for p in ua:
    q = check_path('unassigned_paths', p, 'path')
    if q:
        unassigned.append(q)

owner, root_owner, clean = {}, None, []
for x in doms:
    if not isinstance(x, dict):
        errs.append('every domain must be an object')
        continue
    i = x.get('id')
    for k in REQ:
        if k not in x:
            errs.append('%s: missing %s' % (i, k))
    for k in sorted(set(x) - DOM_KEYS):
        warns.append('%s: unknown key %r (ignored)' % (i, k))
    if not isinstance(i, str) or not re.match(r'^[a-z0-9]+(-[a-z0-9]+)*$', i):
        errs.append('%r: id must be kebab-case (a-z, 0-9, -)' % (i,))
    if not isinstance(x.get('name'), str) or not x.get('name', '').strip():
        errs.append('%s: name must be a non-empty string' % i)
    if x.get('kind') not in C.KINDS:
        errs.append('%s: kind must be one of %s' % (i, ', '.join(C.KINDS)))
    desc = x.get('description')
    if not isinstance(desc, str) or not desc.strip():
        errs.append('%s: description must be a non-empty string' % i)
    elif 'TODO' in desc:
        errs.append('%s: description still says TODO; write the business purpose (1-3 sentences)' % i)
    elif len(desc) > 600:
        warns.append('%s: description has %d characters; prompts keep the first 600' % (i, len(desc)))
    if x.get('confidence') not in C.CONFIDENCE:
        errs.append('%s: confidence must be high, medium or low' % i)
    for k, typ, tn in (('paths', list, 'list'), ('exclude_paths', list, 'list'), ('depends_on', list, 'list'),
                       ('entry_points', list, 'list'), ('root_files', bool, 'true/false'),
                       ('languages', dict, 'object'), ('dependency_counts', dict, 'object')):
        if k in x and not isinstance(x[k], typ):
            errs.append('%s: %s must be a %s' % (i, k, tn))
    if 'loc' in x and (not isinstance(x['loc'], int) or isinstance(x['loc'], bool)):
        errs.append('%s: loc must be an integer' % i)
    paths = x.get('paths') if isinstance(x.get('paths'), list) else []
    excl = x.get('exclude_paths') if isinstance(x.get('exclude_paths'), list) else []
    deps = x.get('depends_on') if isinstance(x.get('depends_on'), list) else []
    for dep in deps:
        if dep not in ids or dep == i:
            errs.append('%s: unknown or self dependency %s' % (i, dep))
    if x.get('root_files') is True:
        if root_owner:
            errs.append('root_files set on both %s and %s (exactly one domain owns root-level files)' % (root_owner, i))
        else:
            root_owner = i
    if not paths and x.get('root_files') is not True:
        errs.append('%s: paths is empty' % i)
    mine = []
    for p in paths:
        q = check_path(i, p, 'path')
        if not q:
            continue
        if q in owner and owner[q] != i:
            errs.append('path %s in both %s and %s' % (q, owner[q], i))
            continue
        if q in unassigned:
            errs.append('%s: path %s is also in unassigned_paths' % (i, q))
        owner[q] = i
        mine.append(q)
    ex = []
    for e in excl:
        q = check_path(i, e, 'exclude_paths entry')
        if q:
            ex.append(q)
    clean.append((i, mine, ex))
if not root_owner:
    warns.append('no domain has root_files: true; root-level files are uncovered')

# nested paths: the nearest owned ancestor's domain must exclude it (prefix index: O(paths x depth))
excl_of = {i: set(ex) for i, mine, ex in clean}
for q, j in sorted(owner.items()):
    anc = next((x for x in C.ancestors(C.parent(q)) if x in owner), None)
    if anc and owner[anc] != j and q not in excl_of.get(owner[anc], ()):
        errs.append('%s: owns %s but does not list nested path %s (owned by %s) in exclude_paths'
                    % (owner[anc], anc, q, j))
# excludes: inside one of my paths (nearest owned ancestor is mine) and owned by another domain or unassigned
for i, mine, ex in clean:
    for e in ex:
        anc = next((x for x in C.ancestors(C.parent(e)) if x in owner), None)
        if anc is None or owner[anc] != i:
            errs.append('%s: exclude_paths entry %s is not inside one of its own paths' % (i, e))
        elif owner.get(e) == i:
            errs.append('%s: excludes %s, which it also owns' % (i, e))
        elif e not in owner and e not in unassigned:
            errs.append('%s: excludes %s, but no other domain owns it: give it to a domain or list it in '
                        'unassigned_paths (otherwise it is silently left out of every analysis)' % (i, e))

# coverage
inv_path = a.inventory or C.sibling(a.domains, 'inventory.json')
inv = None
try:
    inv = C.read_json(inv_path)
except (OSError, ValueError):
    pass
basis, files, skipped = 'rescan', None, {}
if not a.rescan and inv:
    try:
        fi = C.read_json(C.sibling(inv_path, inv.get('file_index', 'file-index.json.gz')))
        head = C.git_head(repo)
        if fi.get('head') and head and fi['head'] != head:
            warns.append('HEAD moved since inventory.py (%s -> %s): rescanning; re-run inventory.py'
                         % (fi['head'][:10], head[:10]))
        else:
            files, basis = fi['files'], 'file-index'
            skipped = {k: v.get('count', 0) for k, v in (fi.get('skipped_files') or {}).items()}
    except (OSError, ValueError, KeyError):
        warns.append('file-index.json.gz unreadable: rescanning')
if files is None:
    mode, files, sk, info = C.scan_code(repo)
    skipped = {k: v[0] for k, v in sk.items()}
own = C.Owners([x for x in doms if isinstance(x, dict)])
ua_set = set(unassigned)
loc, langs = collections.Counter(), collections.defaultdict(collections.Counter)
unc = total = ua_loc = 0
uncl = collections.Counter()
for rel, lang, n, g in files:
    total += n
    o = own.of_file(rel)
    if o:
        loc[o] += n
        langs[o][lang] += n
    else:
        unc += n
        d = C.parent(rel)
        if any(C.under(d, u) for u in ua_set):
            ua_loc += n
        uncl['/'.join(d.split('/')[:2]) if d else '(root files)'] += n
kinds = collections.Counter()
for x in doms:
    if not isinstance(x, dict):
        continue
    i, n = x.get('id'), loc[x.get('id')]
    kinds[x.get('kind')] += n
    if n == 0:
        errs.append('%s: covers no source code' % i)
    elif n > a.max_loc:
        # business and platform domains get analysed, so an oversized one is an error; the other kinds only warn
        (errs if x.get('kind') in C.ANALYSE else warns).append(
            '%s: large (%d LOC > %d), split it by sub-package or class family' % (i, n, a.max_loc))
    elif n < a.small_loc and x.get('kind') in C.ANALYSE and total >= 2 * a.small_loc:
        warns.append('%s: small (%d LOC < %d), merge it into its closest neighbour' % (i, n, a.small_loc))
    coh = x.get('cohesion')
    if x.get('confidence') == 'high':
        if coh is None:
            warns.append('%s: confidence high but no cohesion yet (run derive_deps.py)' % i)
        elif coh < a.min_high_cohesion:
            errs.append('%s: confidence high needs cohesion >= %.2f, got %.2f' % (i, a.min_high_cohesion, coh))
frac = unc / float(total) if total else 0.0
if frac > a.max_uncovered:
    errs.append('uncovered %d LOC = %.1f%% (limit %.1f%%); top: %s' % (unc, 100 * frac, 100 * a.max_uncovered,
                                                                     uncl.most_common(5)))
elif unc:
    warns.append('uncovered %d LOC (%.2f%%, %d of them in unassigned_paths): %s' % (unc, 100 * frac, ua_loc,
                                                                                    uncl.most_common(5)))
non_bus = kinds['generated'] + kinds['vendored'] + kinds['migration']
bshare = kinds['business'] / float(total - non_bus) if total - non_bus > 0 else 1.0
if bshare < a.min_business_share:
    (errs if a.final else warns).append(
        'business domains hold %.0f%% of LOC outside generated/vendored/migration code (minimum %.0f%%)'
        % (100 * bshare, 100 * a.min_business_share))
graph = {x.get('id'): [d for d in (x.get('depends_on') or []) if d in ids] for x in doms if isinstance(x, dict)}
cycles = C.sccs(graph)
for c in cycles:
    warns.append('dependency cycle among: ' + ', '.join(c))
fp = C.paths_fingerprint([x for x in doms if isinstance(x, dict)])
if doc.get('deps_fingerprint') and doc['deps_fingerprint'] != fp:
    errs.append('depends_on is stale (paths changed after derive_deps.py): re-run derive_deps.py')
elif not doc.get('deps_fingerprint') and any(x.get('depends_on') for x in doms if isinstance(x, dict)):
    errs.append('depends_on was not written by derive_deps.py: run it, never edit depends_on by hand')
for k, v in sorted(skipped.items()):
    if v:
        warns.append('skipped %d files (%s); see inventory-summary.md' % (v, k))

# --final: every output, prompts, DOMAINS.md sections, cycles listed, no source change
if a.final:
    out = os.path.dirname(os.path.abspath(a.domains))
    for f in ('inventory.json', 'inventory-summary.md', 'file-index.json.gz', 'dir-edges.json.gz', 'domains.json',
              'DOMAINS.md', 'analysis-prompts.json'):
        if not os.path.isfile(os.path.join(out, f)):
            errs.append('final: missing %s' % f)
    if not doc.get('deps_fingerprint'):
        errs.append('final: derive_deps.py has not been run')
    try:
        ap_doc = C.read_json(os.path.join(out, 'analysis-prompts.json'))
    except (OSError, ValueError):
        ap_doc = {}
    want = {x['id'] for x in doms if isinstance(x, dict) and x.get('kind') in C.ANALYSE}
    have = {p.get('id') for p in ap_doc.get('prompts', [])}
    if ap_doc and ap_doc.get('prompts_fingerprint') != C.prompts_fingerprint(doms):
        errs.append('final: analysis-prompts.json is stale: re-run make_prompts.py')
    for i in sorted(want - have):
        errs.append('final: no prompt for %s' % i)
    for i in sorted(have - want):
        errs.append('final: prompt for %s, which is not a business/platform domain' % i)
    for i in sorted(want):
        for sub, ext in (('sparse', 'txt'), ('scope', 'txt'), ('configs', 'json')):
            if not os.path.isfile(os.path.join(out, sub, '%s.%s' % (i, ext))):
                errs.append('final: missing %s/%s.%s' % (sub, i, ext))
        cf = os.path.join(out, 'configs', i + '.json')
        if os.path.isfile(cf):
            try:
                ctx = C.read_json(cf).get('additionalPlanContext', '')
                if not ctx or len(ctx) > 4096:
                    errs.append('final: configs/%s.json additionalPlanContext empty or over 4096 characters' % i)
            except (OSError, ValueError):
                errs.append('final: configs/%s.json is not valid JSON' % i)
    md = ''
    try:
        with open(os.path.join(out, 'DOMAINS.md'), encoding='utf-8', errors='replace') as fh:
            md = fh.read()
    except OSError:
        pass
    if md:
        heads = [ln.lstrip('#').strip().lower() for ln in md.splitlines() if ln.startswith('#')]
        for h in ('grouping signal', 'domains', 'boundary violations', 'validator output', 'how to analyse each domain'):
            if not any(x.startswith(h) for x in heads):
                errs.append('final: DOMAINS.md has no "%s" section' % h)
        m = re.search(r'^#+\s*boundary violations[^\n]*\n(.*?)(?=^#{1,2}\s|\Z)', md, re.M | re.S | re.I)
        sect = m.group(1) if m else ''
        for c in cycles:
            if not all(re.search(r'\b%s\b' % re.escape(i), sect) for i in c):
                errs.append('final: cycle %s is not listed under "Boundary violations" in DOMAINS.md' % ', '.join(c))
        for i in ids:
            if isinstance(i, str) and not re.search(r'\b%s\b' % re.escape(i), md):
                errs.append('final: domain %s does not appear in DOMAINS.md' % i)
        if 'TODO' in md:
            errs.append('final: DOMAINS.md still contains TODO')
    if C.is_git(repo):
        st = subprocess.run(['git', '-C', repo, 'status', '--porcelain', '-z', '--untracked-files=all', '--', '.'],
                            capture_output=True).stdout.decode('utf-8', 'replace')
        top = subprocess.run(['git', '-C', repo, 'rev-parse', '--show-prefix'], capture_output=True,
                             text=True).stdout.strip()
        changed, ents, k = [], st.split('\0'), 0
        while k < len(ents):
            ent = ents[k]
            k += 1
            if ent[:1] in ('R', 'C'):
                k += 1          # rename/copy: the next entry is the original path
            if len(ent) > 3:
                pth = ent[3:]
                if top and pth.startswith(top):
                    pth = pth[len(top):]
                if not pth.startswith(C.OUTPUT_ROOT + '/'):
                    changed.append(pth)
        if changed:
            errs.append('final: files changed outside ATXDocumentation/: %s' % ', '.join(changed[:10]))
    else:
        warns.append('final: not a git checkout, cannot check that no source file changed')

# write deterministic loc / languages
if not a.no_write:
    changed = False
    for x in doms:
        if not isinstance(x, dict):
            continue
        lv, lg = loc[x.get('id')], dict(langs[x.get('id')].most_common(6))
        if x.get('loc') != lv or x.get('languages') != lg:
            x['loc'], x['languages'], changed = lv, lg, True
    allc = collections.Counter()
    for rel, lang, n, g in files:
        allc[lang] += n
    pl = dict(allc.most_common(6))
    if doc.get('code_loc') != total or doc.get('primary_languages') != pl:
        doc['code_loc'], doc['primary_languages'], changed = total, pl, True
    if changed:
        C.write_json(a.domains, doc, indent=2)

print(json.dumps({'basis': basis, 'code_loc': total, 'uncovered_loc': unc, 'unassigned_loc': ua_loc,
                  'loc_by_kind': dict(kinds), 'business_share': round(bshare, 3), 'domain_loc': dict(loc),
                  'domains': len(doms), 'cycles': cycles, 'final': a.final}, indent=1))
for w in warns:
    print('WARN', w)
for e in errs:
    print('ERROR', e)
print('RESULT', 'FAIL' if errs else 'PASS')
sys.exit(1 if errs else 0)
