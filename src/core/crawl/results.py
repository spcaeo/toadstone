"""Taking a fetched row into the crawl, and finishing the crawl.

Every fetched row goes through `_accept_result`, on both the plain and the
rendering path, so counting, issue detection and batching happen in one
place. `_finish_crawl` is the single end-of-crawl sequence for both paths:
the site-wide checks, the row fields worked out from the whole crawl, and
the final save.

Brought in with upstream LibreCrawl's list mode, custom extraction and
crawl analysis; kept apart from crawler.py, which is already past the
project's 1,000-line limit.
"""

import time

from src.core.crawl_analysis import CrawlAnalyzer, apply_indexability

# Upstream LibreCrawl's site-wide analysis reports some findings this fork
# already reports under its own names, with a stable id and evidence. One
# of these on the same URL means the analyser's copy is dropped, so a
# finding is never listed twice under two names. Anything the fork has no
# equivalent for (a redirect ending in a 404, for one) is kept.
ANALYSIS_EQUIVALENTS = {
    'Duplicate Title': ('Duplicate Title Across Pages',),
    'Duplicate Meta Description': ('Duplicate Meta Description Across Pages',),
    'Duplicate H1': ('Duplicate H1 Across Pages',),
    'Broken Internal Links': ('Page Links to Broken URLs',),
    'Broken External Links': ('Page Links to Broken URLs',),
    'Internal Links to Redirects': ('Internal Links Point at Redirects',),
    'Canonical Points to Non-Indexable URL': ('Canonical Points to an Error Page',
                                              'Canonical Points to a Noindex Page',
                                              'Canonical Points to a Redirect',
                                              'Canonical Blocked by robots.txt'),
    'Orphan Page (Sitemap Only)': ('Page Reachable Only From the Sitemap',),
    'Non-Indexable URL in Sitemap': ('Noindex Page in the Sitemap', 'Sitemap URL Redirects'),
    'Indexable Page Not in Sitemap': ('Crawled Page Missing From Sitemap',),
}


class _PacedSession:
    """The crawl's session, waiting for the rate limiter before each request.

    The end-of-crawl audits (sitemaps, CMS) fetch from the site too, and
    went out unpaced: a crawl set to one request every two seconds still
    sent its last few back to back.
    """

    def __init__(self, session, wait):
        self._session = session
        self._wait = wait

    def get(self, *args, **kwargs):
        self._wait()
        return self._session.get(*args, **kwargs)

    def head(self, *args, **kwargs):
        self._wait()
        return self._session.head(*args, **kwargs)

    def request(self, *args, **kwargs):
        self._wait()
        return self._session.request(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


class ResultsMixin:
    """Accepting rows and closing a crawl."""

    def _paced_session(self):
        """self.session, honouring the crawl delay when one is set."""
        if self.rate_limiter and self.config.get('delay', 0) > 0:
            return _PacedSession(self.session, self.rate_limiter.acquire)
        return self.session

    # Text kept on a row for n-gram analysis and the database, never sent to
    # the browser: it can be the size of the page itself.
    CLIENT_HIDDEN_FIELDS = ('body_text', 'heading_texts')

    def _client_url_data(self, data):
        """Strip crawl-only text fields before sending a URL row to the UI."""
        return {k: v for k, v in data.items() if k not in self.CLIENT_HIDDEN_FIELDS}

    def _kept_result(self, result):
        """The record of a row held in crawl_results.

        Upstream slims rows for a headless crawl. Here every row is kept
        whole, because the site-wide checks that run when the crawl ends
        read fields (main text, headings, images, headers) a slim row
        would not carry.
        """
        return result

    def _accept_result(self, result, label=''):
        """Count a fetched row, detect its issues and batch both for saving"""
        self._finalize_result(result)
        with self.results_lock:
            self.crawl_results.append(self._kept_result(result))
            self.stats['crawled'] += 1
            self.pages_crawled += 1
            self.stats['depth'] = max(self.stats['depth'], result.get('depth', 0))
            print(f"Added URL to results{label}: {result['url']} - Total in results: {len(self.crawl_results)}")
            if not self.headless:
                self.event_log.emit('url', self._client_url_data(result))
            if self.db_save_enabled:
                self.unsaved_urls.append(result)

        # Track per-user memory
        self.user_memory.track_url(result)

        self.issue_detector.detect_issues(result)
        self._take_new_issues()

        if self.db_save_enabled and len(self.unsaved_urls) >= self.batch_save_size:
            self._save_batch_to_db()

    def _take_new_issues(self):
        """Journal, track and batch the issues detected since the last call."""
        detector = self.issue_detector
        with detector.issues_lock:
            new_issues = detector.detected_issues[self._issues_taken:]
            self._issues_taken = len(detector.detected_issues)

        if not new_issues:
            return
        if getattr(self, '_finishing', False):
            for issue in new_issues:
                issue['at_finish'] = True
        if not self.headless:
            self.event_log.emit_many('issue', new_issues)
        self.user_memory.track_issues(new_issues)
        if self.db_save_enabled:
            self.unsaved_issues.extend(new_issues)

    def _finalize_result(self, result):
        """Per-row fields derived from the row itself, set before the row is
        published. Cheap: a few dict lookups, no parsing."""
        apply_indexability(result)
        if self.sitemap_urls:
            result['in_sitemap'] = result.get('url') in self.sitemap_urls

    def _apply_custom_extraction(self, soup, raw_html, result):
        if self.custom_extractor:
            result['custom_extraction'] = self.custom_extractor.extract(soup, raw_html)

    def _robots_blocked_result(self, url, depth):
        """In list mode, a row for a listed URL robots.txt disallows.

        Spider mode filters these before queueing, but a list is seeded
        directly, so the check happens at fetch time and the URL still
        gets a row saying why it was skipped.
        """
        if self.config.get('list_mode') and self.config.get('respect_robots', True):
            if self._check_robots_txt(url):
                return None
            result = self.seo_extractor.create_empty_result(
                url, depth, 0, 'Blocked by robots.txt', error_type='blocked_by_robots')
            result['is_internal'] = self.link_manager.is_internal(url)
            return result
        return None

    def _should_follow_links(self, depth, content_is_internal):
        """Whether a fetched page may seed the queue.

        Gated on where the content lives: a page that redirected
        off-domain is external content. List mode never follows links.
        """
        if self.config.get('list_mode') or depth >= self.config['max_depth']:
            return False
        return content_is_internal or self.config['crawl_external']

    def _finish_crawl(self):
        """End-of-crawl steps, then the final save and status.

        One sequence for the plain and the rendering path alike: they used
        to carry a copy each, and a check added to one copy was a check the
        other path never ran.
        """
        saving = self.db_save_enabled and self.crawl_id
        # Take any per-page issues still pending, so only what the
        # end-of-crawl steps add below is marked at_finish
        if self.issue_detector:
            self._take_new_issues()
        self._finishing = True
        try:
            self._finish_crawl_steps(saving)
        finally:
            self._finishing = False

    def _finish_crawl_steps(self, saving):
        if not self._demo_limit_reached:
            # Update all linked_from fields before completing
            self._update_all_linked_from()

            # Run duplication detection on all crawled content
            if self.issue_detector and self.config.get('enable_duplication_check', True):
                print("Running duplication detection...")
                duplication_threshold = self.config.get('duplication_threshold', 0.85)
                self._detect_duplication_issues(duplication_threshold)
                print(f"Duplication detection complete. Total issues: {len(self.issue_detector.get_issues())}")

            # Indexability, inlinks, Link Score and sitemap membership for
            # every row (the Overview's analysis columns). Its findings are
            # held until the fork's own checks have run (see below).
            self._run_crawl_analysis()

            if self.issue_detector:
                self._detect_tracking_link_issues()
                self._audit_sitemaps()
                self._detect_freshness_issues()
                self._run_amp_checks()
                self._run_pdf_checks()
                self._run_link_metrics()
                self._run_spell_check()
                self._run_google_checks()
                self._run_agent_analysts()
                self._run_technical_checks()
                self._run_header_checks()
                self._report_refused_redirects()
                self._analyse_link_graph()
                self._audit_cms()
                self._run_consistency_rules()
                self._add_analysis_findings()

        # Save final data and set appropriate status
        if saving:
            from src.crawl_db import complete_link_statuses, set_crawl_status
            self._save_batch_to_db(force=True)
            self._detect_content_integrity_issues()
            self._save_batch_to_db(force=True)
            if not self._demo_limit_reached:
                self._persist_analysis()
            # Links saved before their target was fetched kept no status
            complete_link_statuses(self.crawl_id)
            set_crawl_status(self.crawl_id, 'demo_stopped' if self._demo_limit_reached else 'completed')
            self._stamp_first_seen()
            self._prune_old_crawls()
            self._notify_webhook()

    def _run_crawl_analysis(self):
        """Row fields that need the whole crawl (see crawl_analysis).

        Rows are patched in place and journalled as small 'url_patch' events
        carrying only the changed fields, so the end-of-crawl update costs
        a few bytes per URL rather than a second copy of every row.

        The pass also finds issues (duplicate titles, redirect chains,
        broken-link sources, canonical and sitemap findings). They are held
        in _analysis_findings and added once the fork's own checks have run,
        minus any the fork reported itself (ANALYSIS_EQUIVALENTS).
        """
        self._analysis_findings = []
        if not self.issue_detector or not self.link_manager:
            return
        started = time.time()
        print("Running crawl analysis...")
        try:
            with self.results_lock:
                rows = list(self.crawl_results)
            with self.link_manager.links_lock:
                links = list(self.link_manager.all_links)

            analyzer = CrawlAnalyzer(self.issue_detector._should_exclude)
            patches, self._analysis_findings = analyzer.analyze(
                rows, links, sitemap_urls=self.sitemap_urls, start_url=self.start_url)

            if patches and not self.headless:
                self.event_log.emit_many(
                    'url_patch', [{'url': url, **fields} for url, fields in patches.items()])
            print(f"Crawl analysis complete in {time.time() - started:.1f}s: "
                  f"{len(patches)} rows updated")
        except Exception as e:
            print(f"Crawl analysis failed: {e}")
            import traceback
            traceback.print_exc()

    def _add_analysis_findings(self):
        """Add the analysis pass's findings the fork did not report itself."""
        from src.core.issue_detector import as_standard_issue
        findings = getattr(self, '_analysis_findings', None) or []
        self._analysis_findings = []
        if not findings or not self.issue_detector:
            return
        detector = self.issue_detector
        with detector.issues_lock:
            present = {(i.get('url'), i.get('issue')) for i in detector.detected_issues}
            kept = [as_standard_issue(i) for i in findings
                    if not any((i.get('url'), name) in present
                               for name in (i.get('issue'), *ANALYSIS_EQUIVALENTS.get(i.get('issue'), ())))]
            detector.detected_issues.extend(kept)
        self._take_new_issues()
        print(f"Crawl analysis: {len(kept)} of {len(findings)} findings added "
              f"(the rest the fork's own checks already report)")

    def _persist_analysis(self):
        """Write the end-of-crawl fields to rows saved earlier in the crawl.

        Runs after the final batch save, as one executemany over the
        (crawl_id, url) index. linked_from goes with it: rows saved mid-crawl
        otherwise keep the partial list they had when they were saved.
        """
        if not self.db_save_enabled or not self.crawl_id:
            return
        try:
            from src.crawl_db import update_url_analysis
            with self.results_lock:
                rows = list(self.crawl_results)
            update_url_analysis(self.crawl_id, rows)
        except Exception as e:
            print(f"Error saving crawl analysis: {e}")
