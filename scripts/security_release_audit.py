"""Read-only Git filename hygiene gate; does not inspect file contents or history."""
from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath

PROBES = ('.env', '.env.local', 'data/shopify.db', 'data/test.db-wal',
          'data/test.sqlite3', 'data/test.sqlite-shm', 'logs/a.log', 'private.key',
          'private.pem', 'private.pfx', 'private.p12')


def sensitive_path(name: str) -> bool:
    path = PurePosixPath(name.lower())
    base = path.name
    return (
        base == '.env' or (base.startswith('.env.') and base != '.env.example')
        or 'logs' in path.parts[:-1]
        or base.endswith(('.db', '.sqlite', '.sqlite3', '.log', '.pem', '.key', '.pfx', '.p12'))
        or any(marker in base for marker in ('.db-', '.sqlite-', '.sqlite3-'))
    )


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(['git', *args], cwd=root, capture_output=True, check=False)


def audit(root: Path) -> tuple[int, int]:
    tracked = git(root, 'ls-files', '--cached', '-z')
    if tracked.returncode != 0:
        raise RuntimeError('Git tracked-path inspection failed.')
    names = tracked.stdout.decode('utf-8', errors='surrogateescape').split('\0')
    sensitive = sum(sensitive_path(name) for name in set(names) if name)
    missing = 0
    for name in PROBES:
        result = git(root, 'check-ignore', '--no-index', '-q', '--', name)
        if result.returncode not in (0, 1):
            raise RuntimeError('Git ignore-policy inspection failed.')
        missing += result.returncode == 1
    # A sanitized example is meant to remain trackable.
    example = git(root, 'check-ignore', '--no-index', '-q', '--', '.env.example')
    if example.returncode not in (0, 1):
        raise RuntimeError('Git example-policy inspection failed.')
    missing += example.returncode == 0
    return sensitive, missing


def main() -> int:
    print('V2.9 SECURITY RELEASE AUDIT | GIT PATHS ONLY | NO NETWORK')
    try:
        sensitive, missing = audit(Path(__file__).resolve().parents[1])
    except (OSError, RuntimeError):
        print('STATUS: BLOCKED — Git inspection unavailable')
        return 2
    print(f'Tracked sensitive-path matches: {sensitive}')
    print(f'Ignore-policy mismatches: {missing}')
    print('STATUS: ' + ('REVIEW REQUIRED' if sensitive or missing else 'PATH HYGIENE PASS'))
    print('Scope: filenames and ignore rules only; not a secret-content/history or dependency scan.')
    return int(bool(sensitive or missing))


if __name__ == '__main__':
    raise SystemExit(main())
