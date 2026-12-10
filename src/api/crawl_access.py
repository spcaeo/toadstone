"""Who may see a saved crawl. One rule, used by every endpoint that takes a crawl id.

A signed-in user sees only their own crawls. A guest (no user id) sees only
the crawls made in its own browser session.

Upstream LibreCrawl fixed this in main.py (issues #117 and #124): guests
have no user id, and every check was written ``if user_id and ...``, so a
guest skipped the check entirely and could read, load, archive, resume or
delete any crawl by guessing its number. The same ``if user_id and``
pattern lived in this fork's own blueprints (reporting, exports, the crawl
progress probe), and there it also let any signed-in user open a crawl that
had no owner. Every caller now asks this module instead.

A crawl you may not see answers 404 "Crawl not found", the same as one that
does not exist, so probing ids reveals nothing - including a crawl's size,
which the too-large-to-load 413 would otherwise give away (upstream 72af5a8).
"""

from flask import jsonify, session

from src import crawl_db

NOT_FOUND = 'Crawl not found'


def can_access_crawl(crawl):
    """True when the current session may see this crawl."""
    if not crawl:
        return False
    user_id = session.get('user_id')
    if user_id:
        return crawl.get('user_id') == user_id
    session_id = session.get('session_id')
    return bool(session_id) and crawl.get('session_id') == session_id


def accessible_crawl(crawl_id):
    """(crawl, None), or (None, a 404 response) when it is missing or not this session's."""
    crawl = crawl_db.get_crawl_by_id(crawl_id)
    if not can_access_crawl(crawl):
        return None, (jsonify({'success': False, 'error': NOT_FOUND}), 404)
    return crawl, None
