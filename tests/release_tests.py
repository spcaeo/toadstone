"""The release line: its shape, its time zone, and the build number only rising.

src/release_info.py formats release.json for the status bar and
tools/release.py stamps it and checks a running install against it.
"""
import io
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from src import release_info  # noqa: E402
import release  # noqa: E402

failed = 0
count = 0


def check(name, got, want):
    global failed, count
    count += 1
    ok = got == want
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name} - {got!r}" + ('' if ok else f' (want {want!r})'))


winter = {'version': '1.1.0', 'build': 11, 'built_at': '2026-12-10T00:45:00Z'}
summer = {'version': '1.1.0', 'build': 11, 'built_at': '2026-07-01T16:05:00Z'}
check('the line has the owner\'s shape, in EST in winter',
      release_info.line(winter), 'v1.1.0 · build 11 · Dec 9, 2026 7:45 PM EST')
check('summer time reads EDT', release_info.line(summer), 'v1.1.0 · build 11 · Jul 1, 2026 12:05 PM EDT')

# The hand-rolled rule used when a slim image has no tz database must agree
# with zoneinfo on both sides of both changeovers.
for stamp in ('2026-03-08T06:59:00Z', '2026-03-08T07:00:00Z',
              '2026-11-01T05:59:00Z', '2026-11-01T06:00:00Z'):
    moment = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    from zoneinfo import ZoneInfo
    want = moment.astimezone(ZoneInfo('America/Toronto')).strftime('%H:%M %Z')
    real_zoneinfo = sys.modules.get('zoneinfo')
    sys.modules['zoneinfo'] = None  # force the fallback
    try:
        got = release_info._toronto(moment).strftime('%H:%M %Z')
    finally:
        sys.modules['zoneinfo'] = real_zoneinfo
    check(f'fallback zone rule matches zoneinfo at {stamp}', got, want)

check('no release.json gives no line rather than an error', release_info.line(None), '')

now = datetime(2026, 12, 10, 0, 45, tzinfo=timezone.utc)
check('a build stamp keeps the version and adds one to the build',
      release.stamp(winter, None, now), {'version': '1.1.0', 'build': 12, 'built_at': '2026-12-10T00:45:00Z'})
check('a minor bump resets patch and still adds one to the build',
      release.stamp({'version': '1.1.3', 'build': 12}, 'minor', now)['version'] + '/' +
      str(release.stamp({'version': '1.1.3', 'build': 12}, 'minor', now)['build']), '1.2.0/13')
check('a major bump never lowers the build',
      release.stamp({'version': '1.9.9', 'build': 40}, 'major', now)['build'], 41)

check('a server on the stamped release matches', release.compare(winter, dict(winter)), [])
check('a server still on the previous build is caught',
      release.compare(winter, dict(winter, build=10)), ["build: disk 11, served 10"])


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


seen = []


def opener(url, timeout=None):
    seen.append(url)
    return FakeResponse(json.dumps(dict(winter, line='x')).encode())


check('check reads /api/release from the base URL',
      (release.served('http://127.0.0.1:5057/', opener=opener)['build'], seen[-1]),
      (11, 'http://127.0.0.1:5057/api/release'))

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'release.json')
    release.write(dict(winter, extra='dropped'), path)
    check('release.json is written with exactly three keys', json.load(open(path)), winter)

disk = release_info.load()
check('the repository carries a release.json with a version and a build',
      bool(disk and disk.get('version') and isinstance(disk.get('build'), int)), True)

print(f"\n  {count - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
