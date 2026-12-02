#!/usr/bin/env python3
"""From domains.json, write analysis-prompts.json (explicit include/exclude lists) and sparse/<id>.txt.

Usage: make_prompts.py --repo <repo> --domains <domains.json> --out <repo>/ATXDocumentation/domain-split
Only business and platform domains get a prompt; others are listed under "skipped" with their kind.
Every additionalPlanContext aims at MAX_CTX (3,900) characters, below the atx limit of 4,096. The include
list is never cut: free text (description, dependency names, exclude list) is shortened first. The script
exits 1 if a prompt still reaches the atx limit (measured as characters, UTF-8 bytes and JSON-escaped length).

Sparse files hold, in this order: the root build files, the domain's folders (shallowest rule first, since
the last matching pattern wins), then the build and manifest files of every ancestor folder of each included
path (non-recursive, only files git tracks). Pattern lines are gitignore-escaped.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from check_platform import require_supported_os, require_domain_split_path, require_safe_ids  # noqa: E402
require_supported_os()  # not on Windows: exit 3 with a clear message there
import argparse, json, os, re, subprocess

ROOT_FILES = ['/pom.xml', '/build.gradle', '/build.gradle.kts', '/settings.gradle', '/settings.gradle.kts',
              '/package.json', '/composer.json', '/Gemfile', '/pyproject.toml', '/setup.py', '/project.clj',
              '/deps.edn', '/go.mod', '/Cargo.toml', '/README*']
# Build and manifest files looked up in every ancestor folder of an included path (relative to that folder).
MARKERS = ['pom.xml', 'build.gradle', 'build.gradle.kts', 'settings.gradle', 'settings.gradle.kts',
           'package.json', 'composer.json', 'setup.py', 'setup.cfg', 'pyproject.toml', 'Gemfile', '*.gemspec',
           'go.mod', 'Cargo.toml', '__manifest__.py', 'etc/module.xml', 'deps.edn', 'project.clj']
ANALYSE = {'business', 'platform'}
ATX_LIMIT = 4096  # atx limit for clientMetadata.configuration values, in characters
MAX_CTX = 3900    # safety margin below ATX_LIMIT
DESC_CAP, DEPS_CAP = 600, 800

ap = argparse.ArgumentParser()
ap.add_argument('--repo', required=True); ap.add_argument('--domains', required=True); ap.add_argument('--out', required=True)
a = ap.parse_args()
require_domain_split_path(a.out, a.repo)  # write scope: only <repo>/ATXDocumentation/domain-split
with open(a.domains) as fh:
    doms = json.load(fh)['domains']
require_safe_ids([d.get('id') for d in doms])  # ids become sparse/<id>.txt file names
norm = lambda p: os.path.normpath(p).strip('/')
by_id = {d['id']: d for d in doms}
owner = {norm(p): d['id'] for d in doms for p in d.get('paths', [])}

try:  # tracked files, relative to --repo (ls-files prints paths relative to the current directory)
    tracked = set(subprocess.run(['git', 'ls-files', '-z'], cwd=a.repo, capture_output=True, check=True)
                  .stdout.decode('utf-8', 'surrogateescape').split('\0')) - {''}
except (OSError, subprocess.CalledProcessError):
    tracked = None  # not a git checkout: write the marker patterns without checking they exist
gemspecs = {}  # folder -> tracked *.gemspec files directly in it
for f in sorted(tracked or ()):
    if f.endswith('.gemspec') and '/' in f:
        gemspecs.setdefault(f.rsplit('/', 1)[0], []).append(f)


def esc(p):
    """Escape gitignore-special characters so a path matches literally (pages/[id], a#b, trailing space)."""
    p = re.sub(r'([\\\[\]?*!#])', r'\\\1', p)
    if p.startswith(' '):
        p = '\\' + p
    if p.endswith(' '):
        p = p[:-1] + '\\ '
    return p


def excludes_for(d):
    """Nested paths inside d's paths owned by other domains (explicit list plus any the validator would demand)."""
    mine = [norm(p) for p in d.get('paths', [])]
    ex = {norm(e) for e in d.get('exclude_paths', [])}
    for q, j in owner.items():
        if j != d['id'] and any(q.startswith(p + '/') for p in mine):
            ex.add(q)
    return sorted(ex)


def ancestor_markers(inc):
    """Build/manifest files directly in each ancestor folder (not the root, not recursive) of the included paths."""
    dirs = sorted({'/'.join(p.split('/')[:i]) for p in inc for i in range(1, p.count('/') + 1)})
    out = []
    for anc in dirs:
        for m in MARKERS:
            if tracked is None:
                pat = esc(anc) + '/' + m  # '*' in '*.gemspec' stays a wildcard
                out.append('/' + pat)
            elif '*' in m:
                out += ['/' + esc(f) for f in gemspecs.get(anc, [])]
            elif f'{anc}/{m}' in tracked:
                out.append('/' + esc(f'{anc}/{m}'))
    return out


def sparse_lines(d, inc, exc):
    """Non-cone sparse-checkout patterns. The last matching pattern wins, so rules are written shallowest
    first: a deeper include or exclude always overrides the rule of its parent folder. Ancestor build files
    come last so an exclude of a parent folder cannot drop them."""
    lines = list(ROOT_FILES)
    if d.get('root_files'):
        lines += ['/*', '!/*/']  # every file directly in the repository root, no folders
    rules = [(p, True) for p in inc] + [(e, False) for e in exc]
    rules.sort(key=lambda r: (r[0].count('/'), r[0]))
    lines += [(f'/{esc(p)}/' if keep else f'!/{esc(p)}/') for p, keep in rules]
    for m in ancestor_markers(inc):
        if m not in lines:
            lines.append(m)
    return lines


def cap(s, n):
    return s if len(s) <= n else s[:max(0, n - 3)].rstrip() + '...'


def size(s):
    """Length as atx may count it: characters, UTF-8 bytes or JSON-escaped characters, whichever is largest."""
    return max(len(s), len(s.encode('utf-8')), len(json.dumps(s)) - 2)


def brace_list(paths):
    """Lossless short form of a path list: spree/core/{a,b/{c,d}}/ means spree/core/a/, .../b/c/, .../b/d/."""
    if not paths:
        return ""
    tree = {}
    for p in paths:
        node = tree
        for part in p.split('/'):
            node = node.setdefault(part, {})
        node[''] = {}  # marks a listed path

    def render(node):
        parts = []
        for k in sorted(x for x in node if x):
            sub, s = node[k], k
            while len(sub) == 1 and '' not in sub:
                (k2, sub), = sub.items()
                s += '/' + k2
            r = render(sub)
            parts.append(s + ('/' + r if r else ''))
        if '' in node and parts:
            parts.insert(0, '')  # the folder itself and folders below it are both listed
        return parts[0] if len(parts) == 1 else ('{' + ','.join(parts) + '}' if parts else '')
    return render(tree) + '/'


def build_text(d, inc, exc, dep_ids, desc_cap, deps_named, exc_full, braces=False):
    root = ' and the files in the repository root' if d.get('root_files') else ''
    if deps_named:
        deps = ', '.join(f"{x} ({by_id[x]['name']})" for x in dep_ids)
    else:
        deps = ', '.join(dep_ids)
    deps = cap(deps, DEPS_CAP) or 'none'
    desc = cap(d.get('description', ''), desc_cap)
    if not exc:
        excl = ''
    elif exc_full:
        excl = f"EXCLUDE these subdirectories, which belong to other domains and are not in this checkout: {', '.join(e + '/' for e in exc)}. "
    else:
        excl = f"EXCLUDE: {len(exc)} subdirectories inside the included ones belong to other domains and are not in this checkout. "
    return (f"Domain: {cap(d['name'], 120)} (id {d['id']}). " + (f"{desc} " if desc else '')
            + "This checkout is a sparse worktree that holds only this domain's files. "
            + (f"INCLUDE only these directories{root} (braces group folders: a/{{b,c}}/ means a/b/ and a/c/): "
               f"{brace_list(inc)}. " if braces else
               f"INCLUDE only these directories{root}: {', '.join(p + '/' for p in inc)}. ") + excl
            + "Document only files present in this checkout; never cite a file path outside the INCLUDE list. "
            "Refer to code of other domains only by domain id and name (for example the class or endpoint name "
            f"plus the domain id), never by file path. This domain depends on: {deps}.")


def prompt_text(d, inc, exc, dep_ids):
    """Shorten free text step by step until the prompt fits MAX_CTX. The include list is never cut: when the
    full list does not fit, it is written in the lossless brace form, then free text is shortened again."""
    text = ''
    steps = [(DESC_CAP, True, True), (DESC_CAP, True, False), (300, True, False), (300, False, False), (0, False, False)]
    for braces in (False, True):
        for desc_cap, deps_named, exc_full in steps:
            text = build_text(d, inc, exc, dep_ids, desc_cap, deps_named, exc_full, braces)
            if size(text) <= MAX_CTX:
                return text
    return text


os.makedirs(os.path.join(a.out, 'sparse'), exist_ok=True)
prompts, skipped = [], []
for d in doms:
    inc = sorted(norm(p) for p in d.get('paths', []))
    exc = excludes_for(d)
    with open(os.path.join(a.out, 'sparse', f"{d['id']}.txt"), 'w') as fh:
        fh.write('\n'.join(sparse_lines(d, inc, exc)) + '\n')
    if d.get('kind') not in ANALYSE:
        skipped.append({'id': d['id'], 'kind': d.get('kind')})
        continue
    dep_ids = [x for x in d.get('depends_on', []) if x in by_id]
    text = prompt_text(d, inc, exc, dep_ids)
    prompts.append({'id': d['id'], 'kind': d['kind'], 'include': inc, 'exclude': exc, 'loc': d.get('loc'),
                    'additionalPlanContext': text, 'context_chars': size(text)})
prompts.sort(key=lambda p: (-(p['loc'] or 0), p['id']))
with open(os.path.join(a.out, 'analysis-prompts.json'), 'w') as fh:
    json.dump({'prompts': prompts, 'skipped': skipped}, fh, indent=2)
longest = max((p['context_chars'] for p in prompts), default=0)
over = [p['id'] for p in prompts if p['context_chars'] > MAX_CTX]
print(f"prompts: {len(prompts)}, skipped: {len(skipped)} ({', '.join(s['id'] + ':' + str(s['kind']) for s in skipped)}), "
      f"longest additionalPlanContext: {longest} chars (target {MAX_CTX}, limit {ATX_LIMIT})")
if over:
    print(f"WARNING over the {MAX_CTX} target (include list kept whole): {', '.join(over)}")
if longest >= ATX_LIMIT:
    print('ERROR additionalPlanContext over the atx limit; split the domain or merge its folders into fewer paths')
    _sys.exit(1)
