"""The release this install is running, shown in the status bar.

release.json at the repository root holds three things: a semantic version
bumped on purpose, a build number that only goes up, and the UTC time the
release was stamped. tools/release.py is the only thing that writes it, and
every upload of changed code goes out under a new build number.

The line reads `v1.1.0 · build 11 · Dec 9, 2026 7:45 PM EST`, the time shown
in America/Toronto (EST or EDT as the date falls).
"""

import json
import os
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE_FILE = os.path.join(ROOT, 'release.json')
DISPLAY_ZONE = 'America/Toronto'


def load(path=RELEASE_FILE):
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get('version'):
        return None
    return data


def _toronto(moment):
    try:
        from zoneinfo import ZoneInfo
        return moment.astimezone(ZoneInfo(DISPLAY_ZONE))
    except Exception:
        # No tz database (a slim image without tzdata): apply the North
        # American rule by hand - EDT from the second Sunday in March, 2 AM
        # local, to the first Sunday in November, 2 AM local.
        year = moment.year
        march = datetime(year, 3, 8, 7, tzinfo=timezone.utc)
        start = march + timedelta(days=(6 - march.weekday()) % 7)
        november = datetime(year, 11, 1, 6, tzinfo=timezone.utc)
        end = november + timedelta(days=(6 - november.weekday()) % 7)
        offset, name = (-4, 'EDT') if start <= moment < end else (-5, 'EST')
        return moment.astimezone(timezone(timedelta(hours=offset), name))


def line(info):
    if not info:
        return ''
    parts = [f"v{info['version']}"]
    if info.get('build') is not None:
        parts.append(f"build {info['build']}")
    stamped = info.get('built_at')
    if stamped:
        try:
            moment = datetime.fromisoformat(str(stamped).replace('Z', '+00:00'))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            local = _toronto(moment)
            hour = local.strftime('%I').lstrip('0') or '12'
            parts.append(f"{local.strftime('%b')} {local.day}, {local.year} "
                         f"{hour}:{local.strftime('%M %p')} {local.tzname()}")
        except ValueError:
            pass
    return ' · '.join(parts)


def register(app):
    """Serve the release at /api/release and to every template as release_line."""
    from flask import jsonify

    @app.context_processor
    def _release_context():
        return {'release_line': line(load())}

    @app.route('/api/release')
    def api_release():
        info = load() or {}
        return jsonify({**info, 'line': line(info or None)})
