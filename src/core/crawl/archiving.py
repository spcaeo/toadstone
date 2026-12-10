"""Saving a crawl as a web archive (WARC), when the setting asks for it.

Upstream LibreCrawl's archiving, kept in its own mixin: one gzipped WARC
file per crawl, holding every page, every redirect hop and the stylesheets,
scripts, images and fonts a page needs to render.
"""

import os
import time

from src.core.page_requisites import RequisiteArchiver
from src.core.warc_archiver import WarcArchiver, warc_path_for_crawl


class ArchivingMixin:
    """The crawl's web archive."""

    def _create_warc_archiver(self):
        """One archive per crawl, named after its database id when it has one."""
        # Read from src.crawler at call time, so a test (or a deployment)
        # that points src.crawler.ARCHIVES_DIR elsewhere is obeyed
        from src import crawler as crawler_module
        archives_dir = crawler_module.ARCHIVES_DIR
        if self.crawl_id:
            path = warc_path_for_crawl(self.crawl_id, archives_dir)
        else:
            path = os.path.join(archives_dir, f'crawl-unsaved-{int(time.time())}.warc.gz')
        return WarcArchiver(path, warcinfo={
            'software': 'Toadstone',
            'format': 'WARC File Format 1.1',
            'isPartOf': self.start_url or self.base_url or '',
        })

    def _start_archiving(self):
        """Open the archive for this crawl, or close it when archiving is off."""
        self.warc_archiver = None
        self.requisite_archiver = None
        if self.config.get('archive_warc'):
            self.warc_archiver = self._create_warc_archiver()
            self.requisite_archiver = RequisiteArchiver(
                self.session, self.warc_archiver,
                fetch_allowed=lambda url: not self.config.get('respect_robots', True) or self._check_robots_txt(url),
                wait_turn=self.rate_limiter.acquire,
                timeout=self.config['timeout'],
                max_bytes=self.config.get('max_file_size') or None,
            )
        if self.js_renderer:
            self.js_renderer.archiver = self.warc_archiver

    def _archive_requests_response(self, response):
        """Write a requests response, and each redirect hop before it, to the archive."""
        if not self.warc_archiver:
            return
        try:
            self.warc_archiver.write_requests_response(response, response.content)
        except Exception as e:
            self._stop_archiving(e)

    def _archive_page_requisites(self, soup, page_url):
        """Archive the stylesheets, scripts, images and fonts the page needs to render."""
        if not self.warc_archiver:
            return
        try:
            self.requisite_archiver.archive_for_page(soup, page_url)
        except OSError as e:
            self._stop_archiving(e)

    def _stop_archiving(self, error):
        print(f"Web archive disabled for this crawl, writing failed: {error}")
        self.warc_archiver = None
        if self.js_renderer:
            self.js_renderer.archiver = None
