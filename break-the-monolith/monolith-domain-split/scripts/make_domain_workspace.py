#!/usr/bin/env python3
"""Create a git worktree that holds ONLY one domain's code (sparse checkout, non-cone).

Usage: make_domain_workspace.py --repo <repo> --domains <domains.json> --id <domain-id> --out <dir> [--ref HEAD] [--force]

For the user, AFTER the monolith-domain-split transformation has finished. The transformation itself never
runs this script: it creates a new git branch domain-<id> and a worktree outside the repo (both recorded in
the repository's .git). It refuses if the branch or the target directory already exists; --force resets the
branch and replaces a worktree previously created at --out. Remove a worktree with `git worktree remove <dir>`.
Uses sparse/<id>.txt (written by make_prompts.py) next to domains.json. If --repo is a subdirectory of a larger
git repository, the patterns are prefixed with that subdirectory and the domain's files sit below it in <dir>.
Run the per-domain analysis with -p <dir>; its ATXDocumentation stays inside that worktree.

Exit codes: 0 OK, 2 bad arguments, 3 Windows, 4 Python < 3.8, 5 unsafe domain id,
6 git older than 2.35 (needed for sparse-checkout --no-cone), 7 branch or target directory already exists.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from check_platform import require_supported_os, require_safe_ids  # noqa: E402
require_supported_os()  # not on Windows: exit 3 with a clear message there
import argparse, json, os, re, subprocess, sys

MIN_GIT = (2, 35)

ap = argparse.ArgumentParser()
ap.add_argument('--repo', required=True); ap.add_argument('--domains', required=True)
ap.add_argument('--id', required=True); ap.add_argument('--out', required=True); ap.add_argument('--ref', default='HEAD')
ap.add_argument('--force', action='store_true', help='reset an existing domain-<id> branch and replace a worktree at --out')
a = ap.parse_args()

with open(a.domains) as fh:
    ids = [d['id'] for d in json.load(fh)['domains']]
require_safe_ids([a.id])  # the id becomes a branch name and a file name
if a.id not in ids:
    sys.exit(f'unknown domain id {a.id}')
pat = os.path.join(os.path.dirname(os.path.abspath(a.domains)), 'sparse', f'{a.id}.txt')
if not os.path.exists(pat):
    sys.exit(f'missing {pat}; run make_prompts.py first')
with open(pat) as fh:
    lines = [l for l in fh.read().splitlines() if l.strip()]


def git(*args, **kw):
    return subprocess.run(['git', *args], capture_output=True, text=True, **kw)


ver = git('--version').stdout
m = re.search(r'(\d+)\.(\d+)', ver)
if not m or (int(m.group(1)), int(m.group(2))) < MIN_GIT:
    print(f"ERROR: git {'.'.join(map(str, MIN_GIT))} or later is needed for 'git sparse-checkout set --no-cone'; "
          f"found {ver.strip() or 'no git'}. Nothing was created. Upgrade git and run this script again.")
    sys.exit(6)

repo = os.path.realpath(a.repo)
out = os.path.abspath(a.out)
real_out = os.path.realpath(out)
if real_out == repo or real_out.startswith(repo + os.sep):
    sys.exit(f'--out {a.out} is inside the repository; choose a directory outside {repo}')

branch = f'domain-{a.id}'
branch_exists = git('rev-parse', '--verify', '--quiet', f'refs/heads/{branch}', cwd=repo).returncode == 0
worktrees = [l[len('worktree '):] for l in git('worktree', 'list', '--porcelain', cwd=repo).stdout.splitlines()
             if l.startswith('worktree ')]
out_is_worktree = any(os.path.realpath(w) == real_out for w in worktrees)
if not a.force and (branch_exists or os.path.lexists(out)):
    found, fix = [], []
    if os.path.lexists(out):
        found.append(f'directory {out}')
        fix.append(f'git worktree remove {out}' if out_is_worktree else f'choose another --out than {out}')
    if branch_exists:
        found.append(f'branch {branch}')
        fix.append(f'git branch -D {branch}')
    print(f"ERROR: {' and '.join(found)} already {'exist' if len(found) > 1 else 'exists'}; nothing was changed. "
          f"Remove it ({'; '.join(fix)}) or pass --force to reset the branch and replace that worktree.")
    sys.exit(7)
if a.force and os.path.lexists(out):
    if not out_is_worktree:
        print(f'ERROR: {out} exists and is not a worktree of {repo}; refusing to replace it, even with --force.')
        sys.exit(7)
    git('worktree', 'remove', '--force', out, cwd=repo, check=True)

# F21: sparse patterns are anchored at the worktree root; prefix them when --repo is a subdirectory.
prefix = git('rev-parse', '--show-prefix', cwd=repo, check=True).stdout.strip()
if prefix:
    esc_prefix = re.sub(r'([\\\[\]?*!#])', r'\\\1', prefix)
    lines = [('!' if l.startswith('!') else '') + '/' + esc_prefix + l.lstrip('!').lstrip('/') for l in lines]

subprocess.run(['git', 'worktree', 'add', '--no-checkout', '-B' if a.force else '-b', branch, out, a.ref],
               cwd=repo, check=True)
subprocess.run(['git', 'sparse-checkout', 'set', '--no-cone', '--stdin'], cwd=out, input='\n'.join(lines) + '\n',
               text=True, check=True)
subprocess.run(['git', 'checkout'], cwd=out, check=True)
files = git('ls-files', '-t', cwd=out, check=True).stdout.splitlines()
print(json.dumps({'worktree': out, 'branch': branch, 'subdir': prefix or None,
                  'files_on_disk': sum(f.startswith('H ') for f in files), 'files_in_repo': len(files)}, indent=1))
