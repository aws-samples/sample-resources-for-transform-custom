#!/usr/bin/env python3
"""Refuse to run on Windows. Prints one clear error line and exits 3 there; Linux and macOS are allowed.

On Windows the path handling (backslash separators) produces wrong dependencies and wrong sparse-checkout
scopes without raising any error, so the TD must not run there. WSL reports Linux and is allowed.
Git Bash, MSYS2 and Cygwin run on Windows and are refused.

Also holds the guards shared by the other scripts. Exit codes used by every script:
  0 OK, 1 validation failed (validate_domains.py only), 2 bad command-line arguments (argparse),
  3 Windows, 4 Python older than 3.8, 5 output path outside ATXDocumentation/domain-split or unsafe domain id,
  6 git older than 2.35 (make_domain_workspace.py only; check_platform.py only warns),
  7 target branch or folder already exists (make_domain_workspace.py only; re-run with --force).
  Note: make_prompts.py also exits 1 when a prompt would reach the 4,096-character atx limit.
"""
import os
import platform
import re
import subprocess
import sys

MESSAGE = ("ERROR: monolith-domain-split does not support Windows; detected {os}. "
           "Nothing was analysed or changed. Run this transformation on Linux or macOS, "
           "for example in WSL 2, a Linux VM, a container or a cloud instance.")
PYTHON_MESSAGE = ("ERROR: monolith-domain-split needs Python 3.8 or later (python3). "
                  "Nothing was analysed or changed. Install Python 3 and run the transformation again.")
WINDOWS_PLATFORMS = ('win32', 'cygwin', 'msys')
WINDOWS_SYSTEM_PREFIXES = ('WINDOWS', 'CYGWIN', 'MINGW', 'MSYS')
OUTPUT_DIR = ('ATXDocumentation', 'domain-split')
MIN_GIT = (2, 35)  # `git sparse-checkout set --no-cone` in a linked worktree
ID_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')  # kebab-case; ids become file and branch names


def is_windows():
    system = (platform.system() or '').upper()
    return sys.platform.startswith(WINDOWS_PLATFORMS) or system.startswith(WINDOWS_SYSTEM_PREFIXES)


def git_version():
    """(major, minor) of `git --version`, or None when git is missing or the output is not understood."""
    try:
        out = subprocess.run(['git', '--version'], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'(\d+)\.(\d+)', out or '')
    return (int(m.group(1)), int(m.group(2))) if m else None


def git_warning():
    """Warning line when git is missing or older than MIN_GIT, else None. Never fails: only the per-domain
    worktrees (make_domain_workspace.py, run by the user later) need git; that script enforces it (exit 6)."""
    v = git_version()
    need = '.'.join(map(str, MIN_GIT))
    if v is None:
        return f'WARN: git not found; make_domain_workspace.py needs git {need} or later (the split itself does not).'
    if v < MIN_GIT:
        return (f'WARN: git {v[0]}.{v[1]} is older than {need}; make_domain_workspace.py will refuse to run '
                f'(exit 6). Upgrade git before creating the per-domain worktrees.')
    return None


def main(argv=None):
    if is_windows():
        print(MESSAGE.format(os=f'{platform.system() or "unknown"} ({sys.platform})'))
        return 3
    if sys.version_info < (3, 8):
        print(PYTHON_MESSAGE)
        return 4
    v = git_version()
    git = f', git {v[0]}.{v[1]}' if v else ''
    print(f'OK: {platform.system()} ({platform.release()}), Python {platform.python_version()}{git}')
    w = git_warning()
    if w:
        print(w)
    return 0


def require_supported_os():
    """Guard for the other scripts: silent on Linux and macOS with Python 3.8+.
    Windows: same message as main() and exit 3 (checked first). Python < 3.8: exit 4."""
    if is_windows() or sys.version_info < (3, 8):
        sys.exit(main())


require_linux = require_supported_os  # kept so older imports keep working


def require_domain_split_path(path, repo=None):
    """Exit 5 unless `path` lies inside an ATXDocumentation/domain-split directory
    (inside <repo>/ATXDocumentation/domain-split when repo is given). Enforces the TD's write scope."""
    p = os.path.realpath(os.path.abspath(path))
    if repo is not None:
        base = os.path.join(os.path.realpath(os.path.abspath(repo)), *OUTPUT_DIR)
        ok = p == base or p.startswith(base + os.sep)
    else:
        parts = p.split(os.sep)
        ok = any(tuple(parts[i:i + 2]) == OUTPUT_DIR for i in range(len(parts) - 1))
    if not ok:
        where = os.path.join(repo, *OUTPUT_DIR) if repo is not None else '/'.join(OUTPUT_DIR)
        print(f'ERROR: refusing to write {path}: this transformation writes only inside {where}/')
        sys.exit(5)


def require_safe_ids(ids):
    """Exit 5 if any domain id is not kebab-case (ids are used in file names and git branch names)."""
    bad = [i for i in ids if not isinstance(i, str) or not ID_RE.match(i)]
    if bad:
        print(f'ERROR: domain ids must be kebab-case ([a-z0-9-]): {bad}')
        sys.exit(5)


if __name__ == '__main__':
    sys.exit(main())
