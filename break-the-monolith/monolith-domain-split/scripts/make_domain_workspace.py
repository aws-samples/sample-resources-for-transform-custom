#!/usr/bin/env python3
"""Create (or remove) a git worktree that holds ONLY one domain's files (sparse checkout, non-cone).

  make_domain_workspace.py --repo <repo> --domains <domains.json> --id <id> --out <dir> [--ref HEAD] [--force]
  make_domain_workspace.py --repo <repo> --domains <domains.json> --id <id> --out <dir> --remove

Uses sparse/<id>.txt and scope/<id>.txt next to domains.json (written by make_prompts.py), and copies the scope
file to <dir>/ATXDocumentation/domain-scope/<id>.txt, where the prompt points. Refuses when branch domain-<id>
or a non-empty <dir> already exists, unless --force (which resets that branch: commits only on it are lost).
Checks the files on disk against domains.json and exits 1 if any file of another domain is present.
--remove runs `git worktree remove` and a safe `git branch -d` (never forced).
Needs git >= 2.36 (sparse-checkout set --no-cone --stdin, per-worktree sparse config).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

MIN_GIT = (2, 36)
ap = argparse.ArgumentParser()
ap.add_argument('--repo', required=True)
ap.add_argument('--domains', required=True)
ap.add_argument('--id', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--ref', default='HEAD')
ap.add_argument('--force', action='store_true')
ap.add_argument('--remove', action='store_true')
a = ap.parse_args()
repo = os.path.abspath(a.repo)
out = os.path.abspath(a.out)
branch = 'domain-' + a.id


def git(*args, **kw):
    return subprocess.run(['git'] + list(args), check=kw.pop('check', True), **kw)


ver = subprocess.run(['git', '--version'], capture_output=True, text=True).stdout
m = re.search(r'(\d+)\.(\d+)', ver)
if not m or (int(m.group(1)), int(m.group(2))) < MIN_GIT:
    sys.exit('ERROR: git %d.%d or later is needed (found: %s)' % (MIN_GIT[0], MIN_GIT[1], ver.strip() or 'none'))
if not C.is_git(repo):
    sys.exit('ERROR: %s is not a git checkout; without git there is no worktree isolation (see DOMAINS.md)' % repo)
dj, err = C.load_domains(a.domains)
if err:
    sys.exit('ERROR: ' + err)
doms = dj['domains']
if a.id not in [d['id'] for d in doms]:
    sys.exit('ERROR: unknown domain id %s' % a.id)

if a.remove:
    # delete only what this script copied in (the scope file); anything else untracked makes git refuse
    for base_dir in sorted({out} | {os.path.join(out, x) for x in [subprocess.run(
            ['git', '-C', repo, 'rev-parse', '--show-prefix'], capture_output=True, text=True).stdout.strip()] if x}):
        sf = os.path.join(base_dir, C.OUTPUT_ROOT, 'domain-scope', a.id + '.txt')
        if os.path.isfile(sf):
            os.remove(sf)
            for d in (os.path.dirname(sf), os.path.dirname(os.path.dirname(sf))):
                try:
                    os.rmdir(d)
                except OSError:
                    break
    r = git('-C', repo, 'worktree', 'remove', out, check=False)
    if r.returncode:
        sys.exit('ERROR: git worktree remove failed (uncommitted changes in %s?); nothing deleted' % out)
    r = git('-C', repo, 'branch', '-d', branch, check=False, capture_output=True, text=True)
    print(json.dumps({'removed_worktree': out, 'branch_deleted': r.returncode == 0,
                      'note': '' if r.returncode == 0 else 'branch %s kept (not merged): %s' % (branch, r.stderr.strip())},
                     indent=1))
    sys.exit(0)

base = os.path.dirname(os.path.abspath(a.domains))
pat = os.path.join(base, 'sparse', a.id + '.txt')
scope = os.path.join(base, 'scope', a.id + '.txt')
if not os.path.exists(pat):
    sys.exit('ERROR: missing %s; run make_prompts.py first' % pat)
exists = git('-C', repo, 'show-ref', '--verify', '--quiet', 'refs/heads/' + branch, check=False).returncode == 0
if (exists or (os.path.isdir(out) and os.listdir(out))) and not a.force:
    sys.exit('ERROR: branch %s or folder %s already exists. Remove it first (--remove), or pass --force to reset the '
             'branch (commits only on it are lost).' % (branch, out))
prefix = subprocess.run(['git', '-C', repo, 'rev-parse', '--show-prefix'], capture_output=True,
                        text=True).stdout.strip()
with open(pat) as fh:
    lines = fh.read()
if prefix:  # the repository is a sub-folder of a git checkout: patterns are relative to the checkout root
    lines = ''.join(('!/' + prefix + ln[2:]) if ln.startswith('!/') else (('/' + prefix + ln[1:]) if ln.startswith('/')
                                                                         else ln) for ln in lines.splitlines(True))
analyse = os.path.join(out, prefix) if prefix else out
cmd = ['-C', repo, 'worktree', 'add', '--no-checkout'] + (['-f', '-B'] if a.force else ['-b']) + [branch, out, a.ref]
git(*cmd)
git('-C', out, 'sparse-checkout', 'set', '--no-cone', '--stdin', input=lines, text=True)
git('-C', out, 'checkout')
if os.path.exists(scope):
    dst = os.path.join(analyse, C.OUTPUT_ROOT, 'domain-scope')
    os.makedirs(dst, exist_ok=True)
    shutil.copyfile(scope, os.path.join(dst, a.id + '.txt'))

# verify: every file on disk is this domain's (or a root build file); every file of this domain is on disk
ls = git('-C', out, 'ls-files', '-t', '-z', capture_output=True).stdout.decode('utf-8', 'replace').split('\0')
own = C.Owners(doms)
incl = [C.norm_rel(p)[0] for d in doms if d['id'] == a.id for p in d['paths'] if C.norm_rel(p)[0]]
on_disk = unexpected = missing = total = 0
bad = []
for ent in ls:
    if len(ent) < 3:
        continue
    tag, p = ent[0], ent[2:]
    if prefix:
        if not p.startswith(prefix):
            continue
        p = p[len(prefix):]
    total += 1
    mine = own.of_file(p) == a.id
    is_root = C.context_file(p, incl)
    if tag == 'H':
        on_disk += 1
        if not mine and not is_root:
            unexpected += 1
            if len(bad) < 5:
                bad.append(p)
    elif mine and '/' in p:
        missing += 1
print(json.dumps({'worktree': out, 'analyse_path': analyse, 'branch': branch, 'files_on_disk': on_disk, 'files_in_repo': total,
                  'unexpected_files': unexpected, 'examples': bad, 'domain_files_missing': missing}, indent=1))
if unexpected or missing:
    sys.exit('ERROR: the sparse worktree does not match domains.json (see counts above)')
