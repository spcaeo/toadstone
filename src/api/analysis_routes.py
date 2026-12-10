"""N-gram analysis and the comparison of two saved crawls.

Both came from upstream LibreCrawl (v2.6x), which added them to main.py.
They live here so main.py stays under this project's 1,000-line limit.
"""

import csv
from io import StringIO

from flask import Blueprint, Response, jsonify, request

from src.api.crawl_access import can_access_crawl
from src.api.legacy_exports import issue_matches_exclusion, ngram_rows

# Most changed rows sent back as JSON; the CSV download has all of them
COMPARE_MAX_ROWS = 50000


def create_blueprint(login_required, get_or_create_crawler, get_exclusion_patterns):
    """Build the blueprint. The callables belong to main.py."""
    api = Blueprint('analysis_routes', __name__)

    @api.route('/api/ngrams')
    @login_required
    def get_ngrams():
        """Aggregate n-gram frequency across crawled pages and inlinks."""
        try:
            n, selected, rows = ngram_rows(get_or_create_crawler(), request.args)
            return jsonify({
                'success': True,
                'n': max(1, min(6, n)),
                'url_count': len(selected),
                'ngrams': rows
            })
        except Exception as e:
            print(f"Error generating n-grams: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    @api.route('/api/crawls/compare')
    @login_required
    def compare_crawls_endpoint():
        """Diff two saved crawls: ?previous=<id>&current=<id>.

        current defaults to the crawl loaded in this session. format=csv streams
        every change; JSON returns the summary plus up to COMPARE_MAX_ROWS rows.
        """
        from src.crawl_db import get_crawl_by_id, load_compare_rows, load_issue_names
        from src.core.crawl_compare import compare_crawls, CHANGE_KINDS

        try:
            previous_id = request.args.get('previous', type=int)
            current_id = request.args.get('current', type=int)
            if current_id is None:
                crawler = get_or_create_crawler()
                current_id = crawler.loaded_crawl_id or crawler.crawl_id
            if not previous_id or not current_id:
                return jsonify({'success': False,
                                'error': 'Pick a saved crawl to compare against the current one'}), 400
            if previous_id == current_id:
                return jsonify({'success': False, 'error': 'Pick two different crawls'}), 400

            previous, current = get_crawl_by_id(previous_id), get_crawl_by_id(current_id)
            # Someone else's crawl reads as missing (src/api/crawl_access.py)
            if not can_access_crawl(previous) or not can_access_crawl(current):
                return jsonify({'success': False, 'error': 'Crawl not found'}), 404

            # Issues hidden by the exclusion patterns stay hidden here too
            exclusion_patterns = get_exclusion_patterns()

            def issues_for(crawl_id):
                issues = load_issue_names(crawl_id)
                if not exclusion_patterns:
                    return issues
                return [i for i in issues
                        if not issue_matches_exclusion({'url': i[0]}, exclusion_patterns)]

            diff = compare_crawls(load_compare_rows(previous_id), load_compare_rows(current_id),
                                  issues_for(previous_id), issues_for(current_id))

            def describe(crawl):
                return {'id': crawl['id'], 'base_url': crawl.get('base_url'),
                        'started_at': crawl.get('started_at'), 'status': crawl.get('status'),
                        'urls_crawled': crawl.get('urls_crawled')}

            if request.args.get('format') == 'csv':
                labels = dict(CHANGE_KINDS)

                def generate():
                    out = StringIO()
                    writer = csv.writer(out)
                    writer.writerow(['url', 'change', 'previous', 'current'])
                    for change in diff['changes']:
                        writer.writerow([change['url'], labels.get(change['change'], change['change']),
                                         change['previous'], change['current']])
                        if out.tell() > 65536:
                            yield out.getvalue()
                            out.seek(0)
                            out.truncate()
                    yield out.getvalue()

                filename = f'toadstone_compare_{previous_id}_vs_{current_id}.csv'
                return Response(generate(), mimetype='text/csv',
                                headers={'Content-Disposition': f'attachment; filename={filename}'})

            changes = diff['changes']
            return jsonify({
                'success': True,
                'previous': describe(previous),
                'current': describe(current),
                'summary': diff['summary'],
                'issue_changes': diff['issue_changes'],
                'change_kinds': [{'key': k, 'label': label} for k, label in CHANGE_KINDS],
                'changes': changes[:COMPARE_MAX_ROWS],
                'truncated': len(changes) > COMPARE_MAX_ROWS,
                'total_changes': len(changes),
            })
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': str(e)}), 500

    return api
