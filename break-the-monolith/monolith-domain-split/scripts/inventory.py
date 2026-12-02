#!/usr/bin/env python3
"""Deterministic repo inventory: LOC by language and directory, module markers, coarse import graph.

Usage: inventory.py --repo <repo> --out <repo>/ATXDocumentation/domain-split/inventory.json [--depth 6]
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from check_platform import require_supported_os, require_domain_split_path  # noqa: E402
require_supported_os()  # not on Windows: exit 3 with a clear message there
import argparse, json, os, re, collections

# Source-code extensions -> language. Keep CODE_EXT, SKIP_DIRS, MAX_FILE and the line count identical in
# validate_domains.py (same LOC basis). Only real code here: markup and styles go in MARKUP_EXT.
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
MARKUP_EXT = {'.xml': 'XML', '.xsl': 'XML', '.ftl': 'FreeMarker', '.scss': 'CSS', '.css': 'CSS', '.html': 'HTML'}
EXT = dict(CODE_EXT, **MARKUP_EXT)  # every extension counted in languages/dirs; only CODE_EXT counts as code_loc
SKIP_DIRS = {'.git','node_modules','vendor','target','build','dist','__pycache__','.idea','.gradle','.svn','.hg','bower_components','.tox','venv','.venv','ATXDocumentation'}
MAX_FILE = 2_000_000
MAX_DIR_EDGES = 200_000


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
            dirs[:] = sorted(d for d in dirs if d not in skip)  # sorted: deterministic order and output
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


MARKERS = ('pom.xml','build.gradle','build.gradle.kts','package.json','__manifest__.py','__openerp__.py','composer.json','project.clj','deps.edn','go.mod','Cargo.toml','setup.py','pyproject.toml','Gemfile','module.xml')
IMPORT_RE = {
 'Java': re.compile(r'^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;', re.M),
 'Python': re.compile(r'^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))', re.M),
 'PHP': re.compile(r'^\s*use\s+([\w\\]+)', re.M),
 'Ruby': re.compile(r'^\s*require_relative\s*\(?\s*[\'"]([^\'"]+)', re.M),  # plain `require` uses the load path: not resolved
 'JavaScript': re.compile(r'(?:from|require\()\s*[\'"]([^\'"]+)', re.M),
 'TypeScript': re.compile(r'(?:from|require\()\s*[\'"]([^\'"]+)', re.M),
 'Clojure': re.compile(r'\[([\w.\-]+)\s+:(?:as|refer|as-alias)\b', re.M),
}
CLJ_NS_RE = re.compile(r'^\s*\(ns\s+(?:\^[:\w{}\s]+\s+)?([\w.\-]+)', re.M)

ap = argparse.ArgumentParser(); ap.add_argument('--repo', required=True); ap.add_argument('--out', required=True); ap.add_argument('--depth', type=int, default=6)
a = ap.parse_args()
repo = os.path.abspath(a.repo)
require_domain_split_path(a.out, repo)  # write scope: only <repo>/ATXDocumentation/domain-split
code_loc = 0
php_ns_to_dir = {}
clj_ns_to_dir = {}
pkg_of_dir = {}
pkg_edges = collections.Counter()
dir_edges = collections.Counter()
self_edges = collections.Counter()  # imports that stay inside the importing file's own directory
lang_loc = collections.Counter(); dir_loc = collections.defaultdict(collections.Counter); markers = []
edges = collections.Counter()
pkg_to_dir = {}
pkg_dirs = collections.defaultdict(list)  # Java package -> every dir declaring it (split packages)
file_imports = []
for root, dirs, files in walk_tracked(repo, SKIP_DIRS):
    rel = os.path.relpath(root, repo); rel = '' if rel == '.' else rel
    for f in files:
        if f in MARKERS or f.endswith(('.gemspec', '.csproj')):
            markers.append(os.path.join(rel, f))
        lang = EXT.get(os.path.splitext(f)[1].lower())
        if not lang: continue
        p = os.path.join(root, f)
        try:
            if os.path.getsize(p) > MAX_FILE: continue
            with open(p, 'r', errors='ignore') as fh:
                txt = fh.read()
        except OSError: continue
        n = txt.count('\n') + (1 if txt and not txt.endswith('\n') else 0)
        lang_loc[lang] += n
        if os.path.splitext(f)[1].lower() in CODE_EXT: code_loc += n
        parts = rel.split(os.sep) if rel else []
        for d in range(0, min(len(parts), a.depth) + 1):
            dir_loc[os.sep.join(parts[:d])][lang] += n
        rx = IMPORT_RE.get(lang)
        if rx and n < 20000:
            file_imports.append((rel, lang, rx.findall(txt)))
        if lang == 'Java':
            m = re.search(r'^\s*package\s+([\w.]+)\s*;', txt, re.M)
            if m:
                pkg_to_dir.setdefault(m.group(1), rel); pkg_of_dir.setdefault(rel, m.group(1))
                if rel not in pkg_dirs[m.group(1)]: pkg_dirs[m.group(1)].append(rel)
        elif lang == 'PHP':
            m = re.search(r'^\s*namespace\s+([\w\\]+)\s*;', txt, re.M)
            if m: php_ns_to_dir.setdefault(m.group(1), rel)
        elif lang == 'Clojure':
            m = CLJ_NS_RE.search(txt)
            if m: clj_ns_to_dir.setdefault(m.group(1), rel)

# Edge nodes: the nearest enclosing module (dir holding a build/module marker; for etc/module.xml its parent),
# else the first 6 path segments. Module-level nodes keep edges between modules of a multi-module repo.
module_dirs = set()
for mk in markers:
    d = os.path.dirname(mk)
    if os.path.basename(mk) == 'module.xml' and os.path.basename(d) == 'etc':
        d = os.path.dirname(d)
    if d:
        module_dirs.add(d)
_top_cache = {}
def top(rel, d=6):
    if not rel:
        return ''
    if rel in _top_cache:
        return _top_cache[rel]
    parts = rel.split(os.sep); node = None
    for i in range(len(parts), 0, -1):
        q = os.sep.join(parts[:i])
        if q in module_dirs:
            node = q; break
    node = node or os.sep.join(parts[:d])
    _top_cache[rel] = node
    return node


def isdir(rel):
    return os.path.isdir(os.path.join(repo, rel)) if rel else True


def relative_target(rel, imp):
    """JS/TS relative import or Ruby require_relative: the imported directory, or the file's directory."""
    t = os.path.normpath(os.path.join(rel, imp))
    if t == '.':
        return ''
    if t.startswith('..'):
        return None
    return t if isdir(t) else os.path.dirname(t)


def python_target(rel, imp):
    """Directory of a Python import: package dir, or the dir holding module.py. Relative imports supported."""
    if imp.startswith('.'):
        level = len(imp) - len(imp.lstrip('.'))
        base = rel.split(os.sep) if rel else []
        if level - 1 > len(base):
            return None
        base = base[:len(base) - (level - 1)]
        rest = [x for x in imp[level:].split('.') if x]
        cands = [os.sep.join(base + rest)]
    else:
        c = imp.replace('.', os.sep)
        cands = [c, os.path.join('src', c)]
    for c in cands:
        if isdir(c):
            return c
        if os.path.isfile(os.path.join(repo, c + '.py')):
            return os.path.dirname(c)
    return None


def nearest(rel, cands):
    """Of the dirs declaring a split Java package, the one sharing the longest path prefix with the importer
    (same module first); ties keep walk order, so the choice is deterministic."""
    if len(cands) == 1:
        return cands[0]
    rp = rel.split(os.sep)
    def shared(c):
        n = 0
        for x, y in zip(rp, c.split(os.sep)):
            if x != y: break
            n += 1
        return n
    return max(cands, key=shared)  # max keeps the first of equal keys


internal_roots = {'.'.join(k.split('.')[:3]) for k in pkg_to_dir}
for rel, lang, imps in file_imports:
    src = top(rel)
    for imp in imps:
        if isinstance(imp, tuple): imp = next((x for x in imp if x), '')
        if not imp: continue
        dst = None
        if lang == 'Java':
            wildcard = imp.endswith('.*')
            if wildcard: imp = imp[:-2]
            sp = pkg_of_dir.get(rel)
            if sp and '.'.join(imp.split('.')[:3]) in internal_roots:
                dp = '.'.join(imp.split('.')[:4]); s4 = '.'.join(sp.split('.')[:4])
                if dp != s4: pkg_edges[(s4, dp)] += 1
            pk = imp if wildcard else imp.rsplit('.', 1)[0]
            while pk and pk not in pkg_to_dir: pk = pk.rsplit('.', 1)[0] if '.' in pk else ''
            if pk: dst = nearest(rel, pkg_dirs[pk])
        elif lang == 'PHP':
            ns = imp.strip('\\')
            while ns and ns not in php_ns_to_dir: ns = ns.rsplit('\\', 1)[0] if '\\' in ns else ''
            if ns: dst = php_ns_to_dir[ns]
        elif lang in ('JavaScript', 'TypeScript', 'Ruby'):
            if lang == 'Ruby' or imp.startswith('.'):
                dst = relative_target(rel, imp)
        elif lang == 'Python':
            dst = python_target(rel, imp)
        elif lang == 'Clojure':
            dst = clj_ns_to_dir.get(imp)
        if dst is None or dst.startswith('..') or os.path.isabs(dst): continue
        if dst != rel: dir_edges[(rel, dst)] += 1
        else: self_edges[rel] += 1
        if top(dst) != src: edges[(src, top(dst))] += 1
out = {
  'repo': repo, 'code_loc': code_loc, 'total_loc': sum(lang_loc.values()), 'languages': dict(lang_loc.most_common()),
  'module_markers': sorted(markers)[:2000],
  'dirs': {k or '.': {'loc': sum(v.values()), 'languages': dict(v.most_common(4))} for k, v in sorted(dir_loc.items())},
  # file-directory to file-directory import counts; derive_deps.py maps them to domains
  'dir_edges': [{'from': s or '.', 'to': d or '.', 'count': c} for (s, d), c in dir_edges.most_common(MAX_DIR_EDGES)],
  'dir_edges_total': len(dir_edges),
  # same-directory import counts per directory (not in dir_edges); derive_deps.py uses them for cohesion
  'self_edges': {(k or '.'): c for k, c in sorted(self_edges.items())},
  'java_package_edges': [{'from': s, 'to': d, 'count': c} for (s, d), c in pkg_edges.most_common(1500)],
  'import_edges': [{'from': s or '.', 'to': d or '.', 'count': c} for (s, d), c in edges.most_common(1500)],
}
os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
with open(a.out, 'w') as fh:
    json.dump(out, fh, indent=1)
print('code_loc', code_loc, 'total_loc', out['total_loc'], 'languages', dict(list(out['languages'].items())[:6]),
      'markers', len(markers), 'edges', len(edges), 'dir_edges', len(dir_edges), 'self_edges', sum(self_edges.values()))
