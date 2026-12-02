#!/usr/bin/env python3
"""Refuse to run on Windows. Prints one clear error line and exits 3 there; Linux and macOS are allowed.

On Windows the path handling (backslash separators) produces wrong dependencies and wrong sparse-checkout
scopes without raising any error, so the TD must not run there. WSL reports Linux and is allowed.
Git Bash, MSYS2 and Cygwin run on Windows and are refused.
"""
import platform
import sys

MESSAGE = ("ERROR: monolith-domain-split does not support Windows; detected Windows. "
           "Nothing was analysed or changed. Run this transformation on Linux or macOS, "
           "for example in WSL 2, a Linux VM, a container or a cloud instance.")
WINDOWS_PLATFORMS = ('win32', 'cygwin', 'msys')
WINDOWS_SYSTEM_PREFIXES = ('WINDOWS', 'CYGWIN', 'MINGW', 'MSYS')


def is_windows():
    system = (platform.system() or '').upper()
    return sys.platform.startswith(WINDOWS_PLATFORMS) or system.startswith(WINDOWS_SYSTEM_PREFIXES)


def main(argv=None):
    if is_windows():
        print(MESSAGE)  # exactly the text SKILL.md step 0a reports
        print('detail: %s (%s)' % (platform.system() or 'unknown', sys.platform), file=sys.stderr)
        return 3
    if sys.version_info < (3, 8):
        print('ERROR: monolith-domain-split needs Python 3.8 or later (python3). Nothing was analysed or changed. '
              'Install Python 3 and run the transformation again.')
        return 4
    print('OK: %s (%s), Python %s' % (platform.system(), platform.release(), platform.python_version()))
    return 0


def require_supported_os():
    """Guard for the other scripts: silent on Linux and macOS, same message and exit 3 on Windows."""
    if is_windows():
        sys.exit(main())


require_linux = require_supported_os  # kept so older imports keep working

if __name__ == '__main__':
    sys.exit(main())
