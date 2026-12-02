#!/usr/bin/env python3
"""Deterministic repository inventory (Python 3.8+, stdlib only).

Writes, next to --out (inventory.json):
  inventory.json        totals, languages, skipped files by reason, modules, dirs (to --depth), packages,
                        candidate vendored/generated/migration/tooling folders, import-resolution quality,
                        module-to-module edges. Nothing is truncated; big lists live in the two .gz files.
  inventory-summary.md  a few hundred lines for the agent to read instead of inventory.json.
  file-index.json.gz    every code file with language and LOC (validate_domains.py and query_inventory.py use it).
  dir-edges.json.gz     folder-to-folder import weights, including same-folder imports (derive_deps.py uses it).

Exit 4 when more than --max-missing of the tracked code files are missing on disk (sparse or partial clone).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402  (runs the Windows guard)
import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
import posixpath  # noqa: E402
import re  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
ap.add_argument('--repo', required=True)
ap.add_argument('--out', required=True, help='path of inventory.json (other outputs go next to it)')
ap.add_argument('--depth', type=int, default=6, help='folder depth of the "dirs" table (query_inventory.py goes deeper)')
ap.add_argument('--max-missing', type=float, default=0.01, help='fail above this share of code files missing on disk')
a = ap.parse_args()
repo = os.path.abspath(a.repo)
out_path = os.path.abspath(a.out)
outdir = os.path.dirname(out_path)

MARKER_NAMES = {'pom.xml', 'build.gradle', 'build.gradle.kts', 'package.json', '__manifest__.py', '__openerp__.py',
                'composer.json', 'project.clj', 'deps.edn', 'go.mod', 'Cargo.toml', 'setup.py', 'setup.cfg',
                'pyproject.toml', 'Gemfile', 'build.sbt', 'BUILD', 'BUILD.bazel', 'CMakeLists.txt'}
MARKER_SUFFIX = ('.gemspec', '.csproj', '.fsproj', '.vbproj')
FAMILY = {'Java': 'jvm', 'Kotlin': 'jvm', 'Scala': 'jvm', 'Groovy': 'jvm', 'JSP': 'jsp', 'Python': 'py',
          'JavaScript': 'js', 'TypeScript': 'js', 'Vue': 'js', 'Svelte': 'js', 'PHP': 'php', 'Ruby': 'rb',
          'Clojure': 'clj', 'Go': 'go', 'C#': 'cs'}
MAX_IMPORT_LINES = 50000

JVM_IMPORT = re.compile(r'^[ \t]*import[ \t]+(?:static[ \t]+)?([A-Za-z_][\w.]*)', re.M)
JVM_PKG = re.compile(r'^[ \t]*package[ \t]+([A-Za-z_][\w.]*)', re.M)
FQN_RE = re.compile(r'\b((?:[a-z_][a-z0-9_]*\.){2,}[A-Z]\w*)')
JSP_IMPORT = re.compile(r'import\s*=\s*"([^"]+)"')
CS_USING = re.compile(r'^[ \t]*(?:global[ \t]+)?using[ \t]+(?:static[ \t]+)?([A-Za-z_][\w.]*)[ \t]*;', re.M)
CS_NS = re.compile(r'^[ \t]*namespace[ \t]+([A-Za-z_][\w.]*)', re.M)
PY_FROM = re.compile(r'^[ \t]*from[ \t]+(\.*)[ \t]*([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#;]*)', re.M)
PY_IMPORT = re.compile(r'^[ \t]*import[ \t]+([\w.]+(?:[ \t]+as[ \t]+\w+)?(?:[ \t]*,[ \t]*[\w.]+(?:[ \t]+as[ \t]+\w+)?)*)',
                       re.M)
JS_RE = re.compile(r'''(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\()\s*['"]([^'"\n]+)['"]''')
PHP_USE = re.compile(r'^use[ \t]+([^;]+);', re.M)  # unindented only: indented `use` inside a class is a trait
PHP_NS = re.compile(r'^[ \t]*namespace[ \t]+([\w\\]+)[ \t]*[;{]', re.M)
RB_REQ = re.compile(r'''^[ \t]*(require_relative|require|load)[ \t(]+['"]([^'"]+)['"]''', re.M)
CLJ_NS = re.compile(r'\(ns\s+(?:\^\S+\s+)?([\w.\-*+!?]+)')
CLJ_TOK = re.compile(r'[\w*+!?-]+(?:\.[\w*+!?-]+)+')
GO_BLOCK = re.compile(r'^import[ \t]*\(([^)]*)\)', re.M)
GO_ONE = re.compile(r'^import[ \t]+(?:[\w.]+[ \t]+)?"([^"]+)"', re.M)
JS_EXT = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts', '.cts', '.vue', '.svelte', '.d.ts')

mode, paths, info = C.list_tracked(repo)
fileset = set(paths)
dirset = {''}
for p in paths:
    for d in C.ancestors(C.parent(p)):
        if d in dirset:
            break
        dirset.add(d)

# ---------------------------------------------------------------- pass 1: count, declarations, raw imports
skipped = {}
missing_code = tracked_code = 0
lang_loc, all_loc = collections.Counter(), collections.Counter()
code_loc = 0
file_index = []
markers, module_dirs = [], set()
config_files = collections.defaultdict(list)
file_imports = []          # (rel_dir, language, family, specs)
imports_skipped_large = 0
pkg_dirs = collections.defaultdict(collections.Counter)    # JVM package -> {dir: files}
class_index = {}                                          # JVM fqcn -> dir
file_pkg = {}                                             # JVM file -> package
cs_ns_dirs = collections.defaultdict(collections.Counter)
php_ns_dirs = collections.defaultdict(collections.Counter)
php_class = {}
clj_ns = {}
pkg_loc = collections.Counter()
pkg_lang = {}


def marker_module(p):
    name, d = posixpath.basename(p), C.parent(p)
    if name == 'module.xml':
        return C.parent(d) if posixpath.basename(d) == 'etc' else None   # Magento: <module>/etc/module.xml
    if name in MARKER_NAMES or name.endswith(MARKER_SUFFIX):
        return d
    return None


for rel in paths:
    base = posixpath.basename(rel)
    m = marker_module(rel)
    if m is not None:
        markers.append(rel)
        module_dirs.add(m)
    if base in ('package.json', 'composer.json', 'go.mod', '.gitattributes', 'manage.py') or \
            (base.startswith(('tsconfig', 'jsconfig')) and base.endswith('.json')) or base.endswith('.gemspec') \
            or base in ('pyproject.toml', 'setup.py', 'setup.cfg'):
        config_files[base if not base.startswith(('tsconfig', 'jsconfig')) else 'tsconfig'].append(rel)
    lang, code = C.language_of(rel)
    if not lang:
        continue
    if code:
        tracked_code += 1
    data, why = C.read_file(repo, rel)
    if why:
        C.note_skip(skipped, why, rel)
        if code and why == 'missing':
            missing_code += 1
        continue
    n = C.count_lines(data)
    all_loc[lang] += n
    if not code:
        continue
    lang_loc[lang] += n
    code_loc += n
    gen = 1 if C.is_generated(data) else 0
    file_index.append([rel, lang, n, gen])
    fam = FAMILY.get(lang)
    if not fam:
        continue
    if n > MAX_IMPORT_LINES:
        imports_skipped_large += 1
        continue
    txt = data.decode('utf-8', 'replace')
    d = C.parent(rel)
    stem = posixpath.splitext(base)[0]
    specs = []
    if fam == 'jvm':
        pm = JVM_PKG.search(txt)
        if pm:
            pk = pm.group(1)
            pkg_dirs[pk][d] += 1
            class_index.setdefault(pk + '.' + stem, d)
            file_pkg[rel] = pk
            pkg_loc[pk] += n
            pkg_lang.setdefault(pk, 'JVM')
        imps = [x.rstrip('.') for x in JVM_IMPORT.findall(txt)]
        specs = [('imp', x) for x in imps if x]
        seen = set(imps)
        specs += [('fqn', x) for x in sorted(set(FQN_RE.findall(txt))) if x not in seen]
    elif fam == 'jsp':
        for grp in JSP_IMPORT.findall(txt):
            specs += [('imp', x.strip().rstrip('.*').rstrip('.')) for x in grp.split(',') if x.strip()]
    elif fam == 'cs':
        nm = CS_NS.search(txt)
        if nm:
            cs_ns_dirs[nm.group(1)][d] += 1
            pkg_loc[nm.group(1)] += n
            pkg_lang.setdefault(nm.group(1), 'C#')
        specs = [('using', x) for x in CS_USING.findall(txt)]
    elif fam == 'py':
        for dots, mod, names in PY_FROM.findall(txt):
            nl = [re.split(r'\s+as\s+', x.strip())[0].strip() for x in
                  names.strip().strip('()').replace('\\\n', ' ').split(',')]
            specs.append(('from', len(dots), mod, [x for x in nl if re.match(r'^\w+$', x)]))
        for grp in PY_IMPORT.findall(txt):
            for x in grp.split(','):
                x = re.split(r'\s+as\s+', x.strip())[0].strip()
                if x:
                    specs.append(('import', 0, x, []))
    elif fam == 'js':
        specs = [('js', x.split('?')[0].split('#')[0]) for x in JS_RE.findall(txt)]
    elif fam == 'php':
        nm = PHP_NS.search(txt)
        ns = nm.group(1).strip('\\') if nm else ''
        if ns:
            php_ns_dirs[ns][d] += 1
            pkg_loc[ns] += n
            pkg_lang.setdefault(ns, 'PHP')
        php_class.setdefault((ns + '\\' + stem) if ns else stem, d)
        for stmt in PHP_USE.findall(txt):
            stmt = re.sub(r'^(function|const)\s+', '', stmt.strip())
            if '{' in stmt:
                prefix, rest = stmt.split('{', 1)
                prefix = prefix.strip().rstrip('\\')
                for it in rest.rstrip('}').split(','):
                    it = re.sub(r'^(function|const)\s+', '', it.strip())
                    it = re.split(r'\s+as\s+', it)[0].strip()
                    if it:
                        specs.append(('use', (prefix + '\\' + it).strip('\\')))
            else:
                for it in stmt.split(','):
                    it = re.split(r'\s+as\s+', it.strip())[0].strip().strip('\\')
                    if it:
                        specs.append(('use', it))
    elif fam == 'rb':
        specs = [('rel' if k == 'require_relative' else 'lib', x) for k, x in RB_REQ.findall(txt)]
    elif fam == 'clj':
        nm = CLJ_NS.search(txt)
        if nm:
            clj_ns.setdefault(nm.group(1), d)
            start, depth, end = nm.start(), 0, None
            for i in range(start, min(len(txt), start + 20000)):
                ch = txt[i]
                if ch in '([':
                    depth += 1
                elif ch in ')]':
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            form = txt[start:end or start + 20000]
            specs = [('ns', x) for x in sorted(set(CLJ_TOK.findall(form))) if x != nm.group(1)]
    elif fam == 'go':
        for blk in GO_BLOCK.findall(txt):
            specs += [('go', x) for x in re.findall(r'"([^"]+)"', blk)]
        specs += [('go', x) for x in GO_ONE.findall(txt)]
    if specs:
        file_imports.append((rel, lang, fam, specs))

if mode == 'git' and tracked_code and missing_code / float(tracked_code) > a.max_missing:
    print('ERROR: %d of %d tracked code files (%.1f%%) are missing on disk (sparse or partial clone?). The LOC basis '
          'would be wrong. Check out the full tree, or re-run with a higher --max-missing if this is intended.'
          % (missing_code, tracked_code, 100.0 * missing_code / tracked_code))
    sys.exit(4)


# ---------------------------------------------------------------- resolution indexes
def read_text(rel):
    data, why = C.read_file(repo, rel)
    return data.decode('utf-8', 'replace') if data is not None else ''


def loads_jsonc(text):
    """JSON with // and /* */ comments and trailing commas (tsconfig.json)."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == '\\' and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True; out.append(c); i += 1; continue
        if text.startswith('//', i):
            j = text.find('\n', i); i = n if j < 0 else j; continue
        if text.startswith('/*', i):
            j = text.find('*/', i + 2); i = n if j < 0 else j + 2; continue
        out.append(c); i += 1
    return json.loads(re.sub(r',(\s*[}\]])', r'\1', ''.join(out)))


def inside(p):
    """Normalised repo-relative path, or None when it escapes the repository."""
    q = posixpath.normpath(p) if p else ''
    q = '' if q == '.' else q
    if q.startswith('/') or q == '..' or q.startswith('../'):
        return None
    return q


# JS/TS workspaces and tsconfig paths
js_pkgs = {}
for pj in config_files.get('package.json', []):
    try:
        nm = json.loads(read_text(pj) or '{}').get('name')
    except ValueError:
        nm = None
    if isinstance(nm, str) and nm:
        js_pkgs.setdefault(nm, C.parent(pj))
js_pkg_names = sorted(js_pkgs, key=len, reverse=True)
ts_cfg = {}


def ts_load(rel, depth=0):
    try:
        cfg = loads_jsonc(read_text(rel) or '{}')
    except ValueError:
        return {}
    cdir = C.parent(rel)
    res = {}
    ext = cfg.get('extends')
    if isinstance(ext, str) and ext.startswith('.') and depth < 5:
        er = inside(posixpath.join(cdir, ext if ext.endswith('.json') else ext + '.json'))
        if er and er in fileset:
            res = dict(ts_load(er, depth + 1))
    co = cfg.get('compilerOptions') or {}
    if isinstance(co.get('baseUrl'), str):
        res['base'] = inside(posixpath.join(cdir, co['baseUrl']))
    if isinstance(co.get('paths'), dict):
        res['paths'] = co['paths']
        res.setdefault('paths_dir', cdir)
        res['paths_dir'] = cdir
    return res


for tc in config_files.get('tsconfig', []):
    cfg = ts_load(tc)
    if cfg.get('paths'):
        base = cfg.get('base') if cfg.get('base') is not None else cfg.get('paths_dir', C.parent(tc))
        cur = ts_cfg.get(C.parent(tc))
        if cur is None or posixpath.basename(tc) == 'tsconfig.json':
            ts_cfg[C.parent(tc)] = (base, cfg['paths'])
_ts_cache = {}


def ts_for(d):
    if d not in _ts_cache:
        res = None
        for x in C.ancestors(d) + ['']:
            if x in ts_cfg:
                res = ts_cfg[x]
                break
        _ts_cache[d] = res
    return _ts_cache[d]


def js_target(p):
    p = inside(p)
    if p is None:
        return None
    if p in fileset:
        return C.parent(p)
    for e in JS_EXT:
        if p + e in fileset:
            return C.parent(p + e)
    if p in dirset:
        return p           # a folder (index.ts inside) is the edge node itself
    return None


# Python source roots
py_roots = {''}
for key in ('pyproject.toml', 'setup.py', 'setup.cfg', 'manage.py'):
    for f in config_files.get(key, []):
        py_roots.add(C.parent(f))
for r in list(py_roots) + ['']:
    s = posixpath.join(r, 'src') if r else 'src'
    if s in dirset:
        py_roots.add(s)
py_roots = sorted(py_roots, key=len, reverse=True)
odoo_addons = {posixpath.basename(m): m for m in module_dirs
               if (m + '/__manifest__.py') in fileset or (m + '/__openerp__.py') in fileset}
py_top = set()
for rel, lang, n, g in file_index:
    if lang == 'Python':
        for r in py_roots:
            if C.under(rel, r):
                rest = rel[len(r) + 1:] if r else rel
                py_top.add(posixpath.splitext(rest.split('/')[0])[0])


def py_path(p):
    """Folder node for module path p ('a/b/c'): a/b/c.py -> a/b; a/b/c/ (package) -> a/b/c."""
    if p is None:
        return None
    if p == '':
        return ''
    if p + '.py' in fileset:
        return C.parent(p + '.py')
    if p + '/__init__.py' in fileset or p in dirset:
        return p
    return None


def py_abs(dotted):
    parts = dotted.split('.')
    if len(parts) >= 3 and parts[0] in ('odoo', 'openerp') and parts[1] == 'addons' and parts[2] in odoo_addons:
        return py_path(posixpath.join(odoo_addons[parts[2]], *parts[3:])) if parts[3:] else odoo_addons[parts[2]]
    for r in py_roots:
        t = py_path(posixpath.join(r, *parts) if r else '/'.join(parts))
        if t is not None:
            return t
    return None


# PHP composer autoload
psr4 = []
for cj in config_files.get('composer.json', []):
    try:
        cfg = json.loads(read_text(cj) or '{}')
    except ValueError:
        continue
    for sect in ('autoload', 'autoload-dev'):
        for kind in ('psr-4', 'psr-0'):
            for pref, dirs in ((cfg.get(sect) or {}).get(kind) or {}).items():
                for dd in (dirs if isinstance(dirs, list) else [dirs]):
                    if isinstance(dd, str):
                        b = inside(posixpath.join(C.parent(cj), dd))
                        if b is not None:
                            psr4.append((pref.strip('\\'), b, kind))
psr4.sort(key=lambda x: -len(x[0]))
php_first = {k.split('\\')[0] for k in php_ns_dirs} | {p.split('\\')[0] for p, b, k in psr4 if p}

# Ruby load roots, Go modules
rb_roots = [r for r in ['lib', 'app'] if r in dirset]
for g in config_files.get('.gemspec', []) + [f for f in paths if f.endswith('.gemspec')]:
    lr = posixpath.join(C.parent(g), 'lib') if C.parent(g) else 'lib'
    if lr in dirset and lr not in rb_roots:
        rb_roots.append(lr)
go_mods = []
for gm in config_files.get('go.mod', []):
    mm = re.search(r'^module\s+(\S+)', read_text(gm), re.M)
    if mm:
        go_mods.append((mm.group(1).strip('"'), C.parent(gm)))
go_mods.sort(key=lambda x: -len(x[0]))

jvm_roots3 = {'.'.join(k.split('.')[:3]) for k in pkg_dirs}
cs_roots2 = {'.'.join(k.split('.')[:2]) for k in cs_ns_dirs}
clj_first = {k.split('.')[0] for k in clj_ns}

# ---------------------------------------------------------------- pass 2: resolve
dir_edges = collections.Counter()
stats = collections.defaultdict(collections.Counter)


def split_dirs(counter):
    """Share one import between the folders of a split package/namespace (test folders only if nothing else)."""
    ds = sorted(dd for dd in counter if not C.TEST_RE.search(dd)) or sorted(counter)
    return [(dd, 1.0 / len(ds)) for dd in ds]


def jvm_resolve(imp):
    cand = imp
    while cand:
        if cand in class_index:
            return [(class_index[cand], 1.0)]
        if cand in pkg_dirs:
            return split_dirs(pkg_dirs[cand])     # split package: share the weight between its folders
        cand = cand.rsplit('.', 1)[0] if '.' in cand else ''
    return None


def ns_resolve(ns, index):
    cand = ns
    while cand:
        if cand in index:
            return split_dirs(index[cand])
        cand = cand.rsplit('.', 1)[0] if '.' in cand else ''
    return None


def php_resolve(name):
    if name in php_class:
        return [(php_class[name], 1.0)]
    for pref, b, kind in psr4:
        if pref and not (name == pref or name.startswith(pref + '\\')):
            continue
        rest = name[len(pref):].strip('\\').replace('\\', '/') if kind == 'psr-4' else name.replace('\\', '/')
        p = inside(posixpath.join(b, rest)) if rest else b
        if p is not None and p + '.php' in fileset:
            return [(C.parent(p + '.php'), 1.0)]
        if p is not None and p in dirset:
            return [(p, 1.0)]
    cand = name
    while cand:
        if cand in php_ns_dirs:
            return split_dirs(php_ns_dirs[cand])
        cand = cand.rsplit('\\', 1)[0] if '\\' in cand else ''
    return None


for rel, lang, fam, specs in file_imports:
    src = C.parent(rel)
    st = stats[lang]
    for spec in specs:
        targets, internal = None, False
        kind = spec[0]
        if fam in ('jvm', 'jsp'):
            imp = spec[1]
            if kind == 'fqn':
                if imp in class_index:
                    targets = [(class_index[imp], 1.0)]
                    st['fqn_refs'] += 1
                else:
                    continue           # an unknown dotted name is not necessarily an import
            else:
                internal = '.'.join(imp.split('.')[:3]) in jvm_roots3
                targets = jvm_resolve(imp) if internal or imp in class_index else None
        elif fam == 'cs':
            internal = '.'.join(spec[1].split('.')[:2]) in cs_roots2
            targets = ns_resolve(spec[1], cs_ns_dirs)
        elif fam == 'py':
            level, mod, names = spec[1], spec[2], spec[3]
            if level:
                internal = True
                base = src
                ok = True
                for _ in range(level - 1):
                    if base == '':
                        ok = False
                        break
                    base = C.parent(base)
                if ok:
                    p = inside(posixpath.join(base, mod.replace('.', '/'))) if mod else base
                    tset = set()
                    for nm in names or []:
                        t = py_path(inside(posixpath.join(p, nm)) if p else nm)
                        if t is not None and t != p:
                            tset.add(t)
                    if not tset:
                        t = py_path(p)
                        if t is not None:
                            tset.add(t)
                    targets = [(t, 1.0) for t in sorted(tset)] or None
            else:
                internal = mod.split('.')[0] in py_top or mod.startswith(('odoo.addons.', 'openerp.addons.'))
                if internal:
                    tset = set()
                    for nm in names or []:
                        t = py_abs(mod + '.' + nm)
                        if t is not None:
                            tset.add(t)
                    if not tset:
                        t = py_abs(mod)
                        if t is not None:
                            tset.add(t)
                    targets = [(t, 1.0) for t in sorted(tset)] or None
        elif fam == 'js':
            sp = spec[1]
            t = None
            if sp.startswith('.'):
                internal = True
                t = js_target(posixpath.join(src, sp))
            else:
                cfg = ts_for(src)
                if cfg:
                    tbase, tpaths = cfg
                    for pat in sorted(tpaths, key=len, reverse=True):
                        tl = tpaths[pat] if isinstance(tpaths[pat], list) else [tpaths[pat]]
                        if pat.endswith('*') and sp.startswith(pat[:-1]):
                            rest = sp[len(pat) - 1:]
                        elif pat == sp:
                            rest = ''
                        else:
                            continue
                        internal = True
                        for tt in tl:
                            if isinstance(tt, str):
                                t = js_target(posixpath.join(tbase or '', tt.replace('*', rest)))
                                if t is not None:
                                    break
                        break
                if t is None and not internal:
                    for nm in js_pkg_names:
                        if sp == nm or sp.startswith(nm + '/'):
                            internal = True
                            pdir, sub = js_pkgs[nm], sp[len(nm) + 1:]
                            if sub:
                                t = js_target(posixpath.join(pdir, sub)) or js_target(posixpath.join(pdir, 'src', sub))
                            t = pdir if t is None else t
                            break
            targets = [(t, 1.0)] if t is not None else None
        elif fam == 'php':
            nm = spec[1]
            internal = nm.split('\\')[0] in php_first
            targets = php_resolve(nm) if internal else None
        elif fam == 'rb':
            sp = spec[1]
            t = None
            if kind == 'rel':
                internal = True
                p = inside(posixpath.join(src, sp))
                if p is not None:
                    t = C.parent(p + '.rb') if p + '.rb' in fileset else (C.parent(p) if p in fileset else
                                                                          (p if p in dirset else None))
            else:
                for r in rb_roots:
                    p = inside(posixpath.join(r, sp))
                    if p is not None and (p + '.rb' in fileset or p in dirset):
                        internal = True
                        t = C.parent(p + '.rb') if p + '.rb' in fileset else p
                        break
            targets = [(t, 1.0)] if t is not None else None
        elif fam == 'clj':
            nm = spec[1]
            if nm in clj_ns:
                internal, targets = True, [(clj_ns[nm], 1.0)]
            elif nm.split('.')[0] in clj_first:
                internal = True
        elif fam == 'go':
            imp = spec[1]
            for mp, mdir in go_mods:
                if imp == mp or imp.startswith(mp + '/'):
                    internal = True
                    p = inside(posixpath.join(mdir, imp[len(mp) + 1:])) if imp != mp else mdir
                    if p is not None and p in dirset:
                        targets = [(p, 1.0)]
                    break
        if targets:
            st['resolved'] += 1
            for t, w in targets:
                if t is None or t.startswith('/') or t.startswith('..'):
                    continue
                dir_edges[(src, t)] += w
        elif internal:
            st['unresolved_internal'] += 1
        else:
            st['external'] += 1

# same-package references across the folders of a split JVM package (no import needed in Java/Kotlin)
split_pkgs = {pk: c for pk, c in pkg_dirs.items() if len(c) > 1}
if split_pkgs:
    classes = collections.defaultdict(lambda: collections.defaultdict(set))
    for fq, dd in class_index.items():
        pk, cls = fq.rsplit('.', 1)
        if pk in split_pkgs:
            classes[pk][dd].add(cls)
    for rel, pk in file_pkg.items():
        if pk not in split_pkgs:
            continue
        idents = set(re.findall(r'\b[A-Z]\w*', read_text(rel)))
        here = C.parent(rel)
        for od, cl in classes[pk].items():
            if od != here:
                hits = len(idents & cl)
                if hits:
                    dir_edges[(here, od)] += hits
                    stats['Java' if rel.endswith('.java') else 'JVM']['same_package_refs'] += hits


# ---------------------------------------------------------------- aggregates
def module_of(d):
    for x in C.ancestors(d):
        if x in module_dirs:
            return x
    if '' in module_dirs or not d:
        return ''
    return d.split('/')[0]


mod_loc = collections.Counter()
mod_lang = collections.defaultdict(collections.Counter)
dir_loc = collections.defaultdict(collections.Counter)
sub_loc, gen_loc, min_loc = collections.Counter(), collections.Counter(), collections.Counter()
for rel, lang, n, g in file_index:
    d = C.parent(rel)
    m = module_of(d)
    mod_loc[m] += n
    mod_lang[m][lang] += n
    parts = d.split('/') if d else []
    for k in range(0, min(len(parts), a.depth) + 1):
        dir_loc['/'.join(parts[:k])][lang] += n
    minified = rel.endswith(('.min.js', '.bundle.js', '-min.js', '.min.css'))
    for x in C.ancestors(d) + ['']:
        sub_loc[x] += n
        if g:
            gen_loc[x] += n
        if minified:
            min_loc[x] += n
# split packages that matter for boundaries: one package in folders of different modules
cross_split = {pk: c for pk, c in split_pkgs.items() if len({module_of(dd) for dd in c}) > 1}
mod_edges = collections.Counter()
for (s, t), w in dir_edges.items():
    ms, mt = module_of(s), module_of(t)
    if ms != mt:
        mod_edges[(ms, mt)] += w

VENDOR = {'vendor', 'vendors', 'third_party', 'thirdparty', 'third-party', 'external', 'externals',
          'bower_components', 'node_modules', 'jspm_packages'}
GEN = {'generated', 'gen', 'generated-sources', 'generated_sources', '__generated__', 'autogen', 'codegen'}
MIG = {'migrations', 'migration', 'migrate', 'flyway', 'liquibase', 'alembic', 'evolutions', 'changelogs'}
TESTS = {'test', 'tests', 'spec', 'specs', 'e2e', 'testing', '__tests__', 'integration-tests', 'it', 'qa'}
TOOLS = {'scripts', 'script', 'tools', 'tooling', 'bin', 'ci', '.github', '.circleci', 'docs', 'doc', 'build-tools',
         'devtools', 'dev', 'buildSrc', 'hack', 'examples', 'samples', 'benchmarks', 'benchmark', 'perf', 'docker'}
candidates = {k: [] for k in ('vendored', 'generated', 'migration', 'tooling')}
for d in sorted(sub_loc, key=lambda x: (x.count('/'), x)):
    if not d or not sub_loc[d]:
        continue
    b, depth1 = posixpath.basename(d), '/' not in d
    why = None
    if b in VENDOR or d.endswith('static/lib') or b == 'lib' and posixpath.basename(C.parent(d)) == 'static':
        kind, why = 'vendored', 'folder name'
    elif min_loc[d] >= 0.5 * sub_loc[d] and sub_loc[d] >= 500:
        kind, why = 'vendored', 'mostly minified bundles'
    elif b in GEN:
        kind, why = 'generated', 'folder name'
    elif gen_loc[d] >= 0.8 * sub_loc[d] and sub_loc[d] >= 500:
        kind, why = 'generated', '%d%% of LOC has a generated-code header' % (100 * gen_loc[d] // sub_loc[d])
    elif b in MIG or d.endswith('db/migrate'):
        kind, why = 'migration', 'folder name'
    elif depth1 and b in TESTS:
        kind, why = 'tooling', 'top-level test folder'
    elif depth1 and b in TOOLS:
        kind, why = 'tooling', 'top-level tooling/docs folder'
    if why and not any(C.under(d, c['path']) for c in candidates[kind]):
        candidates[kind].append({'path': d, 'loc': sub_loc[d], 'why': why})

res = {}
for lang, st in sorted(stats.items()):
    r, u = st['resolved'], st['unresolved_internal']
    res[lang] = dict(st)
    res[lang]['resolved_share'] = round(r / float(r + u), 3) if r + u else None

lfs = []
for ga in config_files.get('.gitattributes', []):
    for line in read_text(ga).splitlines():
        if 'filter=lfs' in line:
            lfs.append((C.parent(ga) + '/' if C.parent(ga) else '') + line.split()[0])
head = C.git_head(repo) if mode == 'git' else None
edges_sorted = sorted(dir_edges.items(), key=lambda kv: (-kv[1], kv[0]))
inv = {
    'repo': repo, 'mode': mode, 'head': head, 'code_loc': code_loc, 'total_loc': sum(all_loc.values()),
    'code_files': len(file_index), 'languages': dict(lang_loc.most_common()), 'all_languages': dict(all_loc.most_common()),
    'skipped_files': {k: {'count': v[0], 'examples': v[1]} for k, v in sorted(skipped.items())},
    'missing_code_files': missing_code, 'imports_skipped_large_files': imports_skipped_large,
    'submodules': info['submodules'], 'lfs_patterns': lfs, 'sparse_checkout': info['sparse_checkout'],
    'symlinks': info['symlinks'], 'non_utf8_names': info['non_utf8_names'],
    'module_markers': markers,
    'modules': [{'path': m or '.', 'loc': mod_loc[m], 'marker': m in module_dirs,
                 'languages': dict(mod_lang[m].most_common(3))} for m in sorted(mod_loc, key=lambda x: -mod_loc[x])],
    'dirs': {k or '.': {'loc': sum(v.values()), 'languages': dict(v.most_common(4))} for k, v in sorted(dir_loc.items())},
    'packages': {pk: {'lang': pkg_lang.get(pk), 'loc': pkg_loc[pk],
                      'dirs': sorted((pkg_dirs.get(pk) or cs_ns_dirs.get(pk) or php_ns_dirs.get(pk) or {}))}
                 for pk in sorted(pkg_loc)},
    'split_packages': {pk: sorted(c) for pk, c in sorted(cross_split.items())},
    'candidates': candidates,
    'import_resolution': res,
    'module_edges': [{'from': s or '.', 'to': t or '.', 'count': round(w, 3)}
                     for (s, t), w in sorted(mod_edges.items(), key=lambda kv: (-kv[1], kv[0]))],
    'file_index': 'file-index.json.gz', 'dir_edges_file': 'dir-edges.json.gz', 'dir_edges_total': len(dir_edges),
    'truncated': False,
}
C.write_json(os.path.join(outdir, 'file-index.json.gz'),
             {'version': 1, 'repo': repo, 'mode': mode, 'head': head, 'skipped_files': inv['skipped_files'],
              'files': file_index}, indent=None)
C.write_json(os.path.join(outdir, 'dir-edges.json.gz'),
             {'version': 1, 'edges': [[s, t, round(w, 3)] for (s, t), w in edges_sorted]}, indent=None)
C.write_json(out_path, inv)


# ---------------------------------------------------------------- summary
def fmt(n):
    return '{:,}'.format(int(round(n)))


def langs(c, k=3):
    return ', '.join('%s %s' % (l, fmt(v)) for l, v in c.most_common(k))


L = []
L.append('# Inventory summary: %s' % os.path.basename(repo))
L.append('')
L.append('Basis: %s (%s). code_loc **%s** in %s code files; total_loc %s (with markup/config). HEAD %s.'
         % ('files git tracks' if mode == 'git' else 'all files outside the skip list (no git)', mode, fmt(code_loc),
            fmt(len(file_index)), fmt(inv['total_loc']), head or 'n/a'))
L.append('Full data: inventory.json, file-index.json.gz, dir-edges.json.gz. Ask targeted questions with '
         'query_inventory.py instead of reading them.')
L.append('')
L.append('## Languages (code)')
L.append('| language | LOC | share |')
L.append('|---|---:|---:|')
for l, v in lang_loc.most_common(15):
    L.append('| %s | %s | %.1f%% |' % (l, fmt(v), 100.0 * v / max(code_loc, 1)))
L.append('')
L.append('## Skipped files and repository features')
if skipped:
    for k, v in sorted(skipped.items()):
        L.append('- skipped %s: %s (for example %s)' % (k, fmt(v[0]), ', '.join(v[1][:3])))
else:
    L.append('- no file was skipped')
L.append('- missing code files on disk: %d of %d tracked' % (missing_code, tracked_code))
L.append('- git submodules (not recursed, their code is not counted): %s'
         % (', '.join(info['submodules'][:10]) + (' ...' if len(info['submodules']) > 10 else '') or 'none'))
L.append('- Git LFS patterns (pointer files are skipped): %s' % (', '.join(lfs[:10]) or 'none'))
L.append('- sparse checkout: %s; symlinks ignored: %d; non-UTF-8 file names: %d; files too large for import scan: %d'
         % ('yes' if info['sparse_checkout'] else 'no', info['symlinks'], info['non_utf8_names'],
            imports_skipped_large))
L.append('')
L.append('## Import graph quality')
L.append('resolved_share = resolved / (resolved + unresolved imports that look internal). Below 0.6, treat '
         'dependencies and cohesion for that language as a lower bound.')
L.append('')
L.append('| language | resolved | unresolved internal | external | resolved_share | notes |')
L.append('|---|---:|---:|---:|---:|---|')
for l, st in sorted(res.items()):
    note = []
    if st.get('fqn_refs'):
        note.append('%d fully-qualified refs' % st['fqn_refs'])
    if st.get('same_package_refs'):
        note.append('%d same-package refs' % st['same_package_refs'])
    L.append('| %s | %d | %d | %d | %s | %s |' % (l, st.get('resolved', 0), st.get('unresolved_internal', 0),
                                              st.get('external', 0), st.get('resolved_share'), '; '.join(note)))
nolang = [l for l in lang_loc if l not in res]
if nolang:
    L.append('')
    L.append('No import graph for: %s (LOC counted only).' % ', '.join(nolang))
L.append('')
in_deg, out_deg = collections.Counter(), collections.Counter()
for (s, t), w in mod_edges.items():
    out_deg[s] += w
    in_deg[t] += w
mods = sorted(mod_loc, key=lambda x: -mod_loc[x])
L.append('## Modules (%d; build marker = yes, else first-level folder)' % len(mods))
L.append('| module | marker | LOC | languages | imports out | imports in |')
L.append('|---|---|---:|---|---:|---:|')
for m in mods[:80]:
    L.append('| %s | %s | %s | %s | %s | %s |' % (m or '.', 'yes' if m in module_dirs else 'no', fmt(mod_loc[m]),
                                              langs(mod_lang[m]), fmt(out_deg[m]), fmt(in_deg[m])))
if len(mods) > 80:
    L.append('')
    L.append('%d more modules: `query_inventory.py --modules`.' % (len(mods) - 80))
L.append('')
L.append('## Top folders per level')
for depth, k in ((1, 30), (2, 40), (3, 40)):
    rows = sorted(((d, sum(v.values())) for d, v in dir_loc.items() if d and d.count('/') == depth - 1),
                  key=lambda x: -x[1])
    L.append('')
    L.append('Depth %d (%d folders, top %d):' % (depth, len(rows), min(k, len(rows))))
    L.append('')
    for d, n in rows[:k]:
        L.append('- %s: %s (%s)' % (d, fmt(n), langs(dir_loc[d], 2)))
L.append('')
L.append('## Module-to-module imports')
top = [m for m in mods[:12]]
if len(top) > 1:
    L.append('Matrix of the %d largest modules (row imports column):' % len(top))
    L.append('')
    L.append('| # | module | ' + ' | '.join('M%d' % (i + 1) for i in range(len(top))) + ' |')
    L.append('|---|---|' + '---:|' * len(top))
    for i, s in enumerate(top):
        L.append('| M%d | %s | ' % (i + 1, s or '.') + ' | '.join(
            ('.' if s == t else (fmt(mod_edges[(s, t)]) if mod_edges[(s, t)] else '')) for t in top) + ' |')
    L.append('')
me = sorted(mod_edges.items(), key=lambda kv: (-kv[1], kv[0]))
L.append('Top module edges (%d in total):' % len(me))
L.append('')
for (s, t), w in me[:60]:
    L.append('- %s -> %s: %s' % (s or '.', t or '.', fmt(w)))
if cross_split:
    L.append('')
    L.append('## Split packages (%d; same package in folders of different modules)' % len(cross_split))
    for pk in sorted(cross_split, key=lambda x: -pkg_loc[x])[:20]:
        L.append('- %s: %s' % (pk, ', '.join(sorted(cross_split[pk]))))
L.append('')
L.append('## Candidate non-business folders (by name or content; confirm before tagging)')
for kind in ('vendored', 'generated', 'migration', 'tooling'):
    c = candidates[kind]
    L.append('')
    L.append('%s (%d):' % (kind, len(c)))
    L.append('')
    for x in sorted(c, key=lambda y: -y['loc'])[:25]:
        L.append('- %s: %s LOC (%s)' % (x['path'], fmt(x['loc']), x['why']))
    if len(c) > 25:
        L.append('- %d more in inventory.json "candidates"' % (len(c) - 25))
L.append('')
C.atomic_write(os.path.join(outdir, 'inventory-summary.md'), '\n'.join(L) + '\n')
print(json.dumps({'code_loc': code_loc, 'total_loc': inv['total_loc'], 'code_files': len(file_index),
                  'languages': dict(lang_loc.most_common(6)), 'markers': len(markers), 'modules': len(mods),
                  'dir_edges': len(dir_edges), 'module_edges': len(mod_edges),
                  'skipped': {k: v[0] for k, v in skipped.items()},
                  'resolved_share': {l: r['resolved_share'] for l, r in res.items()}}, indent=1))
