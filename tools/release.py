"""Stamp a release, or check that a running install shows the one on disk.

    python tools/release.py bump patch|minor|major   new version, next build, now
    python tools/release.py build                    same version, next build, now
    python tools/release.py show                     print the line
    python tools/release.py check http://127.0.0.1:5057

The build number only goes up and the version moves only when asked. Every
upload of changed code gets a new build number in the same step, before it
goes up, so the status bar always says which upload is running. `check`
exits 1 when the served release differs from release.json - the sign of a
server still running code from before the last stamp.
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src import release_info  # noqa: E402


def next_version(version, part):
    major, minor, patch = (int(x) for x in str(version).split('.'))
    if part == 'major':
        return f'{major + 1}.0.0'
    if part == 'minor':
        return f'{major}.{minor + 1}.0'
    if part == 'patch':
        return f'{major}.{minor}.{patch + 1}'
    raise ValueError(f'unknown part {part!r}: use major, minor or patch')


def stamp(info, part=None, now=None):
    info = dict(info or {'version': '0.0.0', 'build': 0})
    if part:
        info['version'] = next_version(info['version'], part)
    info['build'] = int(info.get('build') or 0) + 1
    moment = now or datetime.now(timezone.utc)
    info['built_at'] = moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return info


def write(info, path=release_info.RELEASE_FILE):
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump({k: info[k] for k in ('version', 'build', 'built_at')}, fh, indent=2)
        fh.write('\n')


def served(base_url, opener=urllib.request.urlopen):
    with opener(base_url.rstrip('/') + '/api/release', timeout=10) as resp:
        return json.loads(resp.read().decode('utf-8'))


def compare(disk, live):
    """Differences between the release on disk and the one a server reports."""
    return [f'{key}: disk {disk.get(key)!r}, served {live.get(key)!r}'
            for key in ('version', 'build', 'built_at')
            if (disk or {}).get(key) != (live or {}).get(key)]


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__)
        return 0
    command = argv[0]
    if command in ('bump', 'build'):
        part = argv[1] if command == 'bump' and len(argv) > 1 else None
        if command == 'bump' and not part:
            print('bump needs major, minor or patch')
            return 2
        info = stamp(release_info.load(), part)
        write(info)
        print(release_info.line(info))
        return 0
    if command == 'show':
        print(release_info.line(release_info.load()) or 'no release.json')
        return 0
    if command == 'check':
        if len(argv) < 2:
            print('check needs the base URL of a running install')
            return 2
        diffs = compare(release_info.load(), served(argv[1]))
        if diffs:
            print('MISMATCH - the server is not running the release on disk:')
            for d in diffs:
                print('  ' + d)
            return 1
        print('OK: served ' + release_info.line(release_info.load()))
        return 0
    print(f'unknown command {command!r}')
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
