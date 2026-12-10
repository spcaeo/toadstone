"""Settings, pausing, and the crawls already on disk.

Two groups that sit together because they are the same thing from a
user's point of view: what this session is configured to do, and what it
has done before. Loading a saved crawl, resuming one, archiving and
deleting all live here, as does the pause/resume pair.

Every one of these is scoped to the signed-in user, or for a guest to its
own browser session (src/api/crawl_access.py). A crawl belonging to
someone else answers 404, exactly like one that does not exist.

Lifted out of main.py, which had grown past this project's 1,000-line
limit. Upstream LibreCrawl's ownership fix (#117, #124), its load-size
limit and the web archive download were ported in with the 2026-12 merge.
"""

import os
import re

from flask import Blueprint, jsonify, request, send_file, session

from src.api.crawl_access import NOT_FOUND, accessible_crawl, can_access_crawl
from src.core import warc_archiver


def create_blueprint(login_required, get_or_create_crawler, get_session_settings,
                     demo_mode=False, load_max_rows=None):
    """Build the blueprint. The callables belong to main.py.

    ``load_max_rows`` returns the most rows a saved crawl may have and still
    be loaded into memory (main.LOAD_MAX_ROWS, read at call time so a test
    or an operator can change it).
    """
    api = Blueprint('session_routes', __name__)
    DEMO_MODE = demo_mode

    def warc_path(crawl_id):
        # Read the module attribute each time: tests point it at a temp folder
        return warc_archiver.warc_path_for_crawl(crawl_id, warc_archiver.ARCHIVES_DIR)

    def too_large_to_load(crawl_id):
        """A 413 when a saved crawl has too many rows to hold in memory, else None.

        Only ever called after the access check, so the size of someone
        else's crawl is never revealed.
        """
        limit = load_max_rows() if load_max_rows else None
        if limit is None:
            return None
        from src.crawl_db import crawl_row_count
        rows = crawl_row_count(crawl_id)
        if rows <= limit:
            return None
        return jsonify({
            'success': False,
            'error': f'This crawl has {rows:,} rows, more than the {limit:,} that can be '
                     f'loaded at once without running out of memory (set LOAD_MAX_ROWS to change it).'
        }), 413

    @api.route('/api/get_settings')
    @login_required
    def get_settings():
        try:
            settings_manager = get_session_settings()
            settings = settings_manager.get_settings()
            return jsonify({'success': True, 'settings': settings})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/save_settings', methods=['POST'])
    @login_required
    def save_settings():
        try:
            data = request.get_json()
            settings_manager = get_session_settings()
            success, message = settings_manager.save_settings(data)
            return jsonify({'success': success, 'message': message})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/reset_settings', methods=['POST'])
    @login_required
    def reset_settings():
        try:
            settings_manager = get_session_settings()
            success, message = settings_manager.reset_settings()
            return jsonify({'success': success, 'message': message})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/update_crawler_settings', methods=['POST'])
    @login_required
    def update_crawler_settings():
        try:
            crawler = get_or_create_crawler()
            settings_manager = get_session_settings()
            # Get current settings and update crawler configuration
            crawler_config = settings_manager.get_crawler_config()
            crawler.update_config(crawler_config)
            return jsonify({'success': True, 'message': 'Crawler settings updated'})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/pause_crawl', methods=['POST'])
    @login_required
    def pause_crawl():
        try:
            crawler = get_or_create_crawler()
            success, message = crawler.pause_crawl()
            return jsonify({'success': success, 'message': message})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/resume_crawl', methods=['POST'])
    @login_required
    def resume_crawl():
        try:
            crawler = get_or_create_crawler()
            success, message = crawler.resume_crawl()
            return jsonify({'success': success, 'message': message})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/crawls/list')
    @login_required
    def list_crawls():
        """Get all crawls for current user"""
        try:
            user_id = session.get('user_id')
            from src.crawl_db import get_user_crawls, get_crawl_count

            limit = request.args.get('limit', 50, type=int)
            offset = request.args.get('offset', 0, type=int)
            status_filter = request.args.get('status')

            crawls = get_user_crawls(user_id, limit=limit, offset=offset, status_filter=status_filter)
            total_count = get_crawl_count(user_id)
            for crawl in crawls:
                crawl['has_warc'] = os.path.isfile(warc_path(crawl['id']))

            return jsonify({
                'success': True,
                'crawls': crawls,
                'total': total_count
            })
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/crawls/<int:crawl_id>')
    @login_required
    def get_crawl(crawl_id):
        """Get complete crawl data by ID"""
        try:
            from src.crawl_db import load_crawled_urls, load_crawl_links, load_crawl_issues

            # Owners only; a guest sees only the crawls of its own session
            crawl, error = accessible_crawl(crawl_id)
            if error:
                return error
            too_large = too_large_to_load(crawl_id)
            if too_large:
                return too_large

            # Load all data
            urls = load_crawled_urls(crawl_id)
            links = load_crawl_links(crawl_id)
            issues = load_crawl_issues(crawl_id)

            return jsonify({
                'success': True,
                'crawl': crawl,
                'urls': urls,
                'links': links,
                'issues': issues
            })
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    @api.route('/api/crawls/<int:crawl_id>/load', methods=['POST'])
    @login_required
    def load_crawl_into_session(crawl_id):
        """Load a historical crawl into the current session"""
        try:
            from src.crawl_db import load_crawled_urls, load_crawl_links, load_crawl_issues

            crawl, error = accessible_crawl(crawl_id)
            if error:
                return error
            too_large = too_large_to_load(crawl_id)
            if too_large:
                return too_large

            # Get current crawler instance
            crawler = get_or_create_crawler()

            # Stop any running crawl
            if crawler.is_running:
                crawler.stop_crawl()

            # Load all data from database
            urls = load_crawled_urls(crawl_id)
            links = load_crawl_links(crawl_id)
            issues = load_crawl_issues(crawl_id)

            # Inject into the session's crawler. This starts a new event-log
            # epoch, so any polling client resets and replays the loaded data.
            crawler.load_data(crawl, urls, links, issues)

            return jsonify({
                'success': True,
                'message': f'Loaded {len(urls)} URLs, {len(links)} links, {len(issues)} issues',
                'urls_count': len(urls),
                'links_count': len(links),
                'issues_count': len(issues),
                'should_refresh_ui': True
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    @api.route('/api/crawls/<int:crawl_id>/resume', methods=['POST'])
    @login_required
    def resume_crawl_endpoint(crawl_id):
        """Resume an interrupted crawl"""
        try:
            user_id = session.get('user_id')
            session_id = session.get('session_id')

            # Ownership first, so a stranger can't learn a crawl's size from the 413
            _, error = accessible_crawl(crawl_id)
            if error:
                return error
            too_large = too_large_to_load(crawl_id)
            if too_large:
                return too_large

            # Get crawler for this session
            crawler = get_or_create_crawler()

            # Enforce demo mode limits on resumed crawls
            if DEMO_MODE:
                crawler.config['demo_mode'] = True
                crawler.config['demo_memory_limit_bytes'] = int(1.5 * 1024 * 1024 * 1024)

            # Resume from database
            success, message = crawler.resume_from_database(crawl_id, user_id=user_id, session_id=session_id)

            if success:
                session['current_crawl_id'] = crawl_id

            return jsonify({'success': success, 'message': message})
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/crawls/<int:crawl_id>/delete', methods=['DELETE'])
    @login_required
    def delete_crawl_endpoint(crawl_id):
        """Delete a crawl and all associated data"""
        try:
            from src.crawl_db import delete_crawl

            _, error = accessible_crawl(crawl_id)
            if error:
                return error

            success = delete_crawl(crawl_id)
            # The web archive goes with the crawl it belongs to
            if success and os.path.isfile(warc_path(crawl_id)):
                os.remove(warc_path(crawl_id))
            return jsonify({'success': success, 'message': 'Crawl deleted successfully' if success else 'Failed to delete crawl'})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/crawls/<int:crawl_id>/archive', methods=['POST'])
    @login_required
    def archive_crawl(crawl_id):
        """Archive crawl (mark as archived but keep data)"""
        try:
            from src.crawl_db import set_crawl_status

            _, error = accessible_crawl(crawl_id)
            if error:
                return error

            success = set_crawl_status(crawl_id, 'archived')
            return jsonify({'success': success, 'message': 'Crawl archived successfully' if success else 'Failed to archive crawl'})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    @api.route('/api/crawls/<int:crawl_id>/warc')
    @login_required
    def download_crawl_warc(crawl_id):
        """Download the web archive saved during a crawl, for its owner only."""
        from src.crawl_db import get_crawl_by_id
        crawl = get_crawl_by_id(crawl_id)
        if not can_access_crawl(crawl):
            return jsonify({'success': False, 'error': NOT_FOUND}), 404

        path = warc_path(crawl_id)
        if not os.path.isfile(path):
            return jsonify({'success': False, 'error': 'This crawl has no web archive'}), 404
        domain = re.sub(r'[^A-Za-z0-9.-]', '_', crawl.get('base_domain') or 'site')
        return send_file(path, mimetype='application/warc', as_attachment=True,
                         download_name=f'toadstone-{domain}-{crawl_id}.warc.gz')

    @api.route('/api/crawls/stats')
    @login_required
    def crawl_stats():
        """Get statistics about user's crawls"""
        try:
            user_id = session.get('user_id')
            from src.crawl_db import get_crawl_count, get_database_size_mb, get_db

            # Get counts by status. This opened "data/users.db" next to this
            # file (src/api/data/users.db) after the move out of main.py, a
            # database that does not exist, so the endpoint always failed.
            with get_db() as conn:
                rows = conn.execute('''
                    SELECT status, COUNT(*) as count
                    FROM crawls
                    WHERE user_id = ?
                    GROUP BY status
                ''', (user_id,)).fetchall()
            status_counts = {row[0]: row[1] for row in rows}

            return jsonify({
                'success': True,
                'total_crawls': get_crawl_count(user_id),
                'by_status': status_counts,
                'database_size_mb': get_database_size_mb()
            })
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})

    return api
