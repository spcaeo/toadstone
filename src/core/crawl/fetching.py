"""Fetching one URL, by plain request or through a browser.

The two paths produce the same result dict, and reading them side by
side is the point: every field one records and the other forgets is a
check that silently stops working on JavaScript-rendered sites. Four
such gaps have been found and fixed here already - response headers,
the redirect chain, image geometry, and the served content type, which
was hardcoded to text/html and so audited images as web pages.

Lifted out of crawler.py unchanged to bring that file under the project's
1,000-line limit.
"""

from src.core.microdata import extract as _other_structured_data
import asyncio
import socket
import ssl
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from src.core import header_checks

# Defined in crawler.py, which imports this module: the import is deferred
# into the functions that need it to avoid a circular import at load time.
def _classify_fetch_error():
    """Imported late: crawler.py defines it and imports this module."""
    from src.crawler import classify_fetch_error
    return classify_fetch_error


def _header_helpers():
    """Upstream's header readers, defined in crawler.py (imported late, as above)."""
    from src.crawler import _apply_header_canonicals, _header_text
    return _apply_header_canonicals, _header_text



# The AMP checks read page['html'], and nothing ever set it, so every one of
# them was dead on a live crawl while passing its unit tests - those pass the
# markup in by hand. The whole document is not kept for every page, because on
# a large crawl that is hundreds of megabytes for a feature most sites do not
# use. It is kept only for pages that say they are AMP, which is the only
# place those checks look.
# `rel="amphtml"` is in here because the pairing checks read the *desktop*
# page's markup to find the link, and that page is not itself AMP - so
# keeping markup only for AMP pages left those three checks just as dead as
# the rest were. Half a fix is its own kind of bug.
_AMP_MARKERS = ('<html amp', '<html \u26a1', 'amp-boilerplate',
                'cdn.ampproject.org', 'rel="amphtml"', "rel='amphtml'")


def _keep_html_if_amp(result, markup):
    """Hold on to the document, but only for pages claiming to be AMP."""
    head = (markup or '')[:8000].lower()
    if any(marker in head for marker in _AMP_MARKERS):
        result['html'] = markup

class FetchingMixin:
    """One URL in, one crawl result out."""


    def _inspect_pdf_if_needed(self, result, url, data=None):
        """Read a PDF as a document, on whichever path fetched it.

        The rendering path sends every URL to Chromium, which wraps a PDF in
        its own viewer document - the same thing that once had .webp images
        audited as web pages. So with JavaScript rendering on, which is a
        common setting, no PDF was ever inspected and every PDF check was
        silently dead. When the bytes are not already in hand they are
        fetched once, for PDFs only.
        """
        if not self.config.get('crawl_pdfs'):
            return
        from src.core.pdf_checks import inspect as _inspect_pdf, looks_like_pdf
        content_type = (result.get('content_type') or '')
        if not (looks_like_pdf(data or b'', content_type)
                or url.lower().split('?')[0].endswith('.pdf')):
            return
        if data is None:
            try:
                response = self.session.get(url, timeout=self.config['timeout'])
                data = response.content
            except Exception:
                return
        if looks_like_pdf(data, content_type) or data[:5] == b'%PDF-':
            result['pdf'] = _inspect_pdf(data, content_type or 'application/pdf')

    def _crawl_url(self, url, depth):
        """Crawl a single URL"""
        # Use JavaScript rendering if enabled
        if self.config.get('enable_javascript', False):
            return asyncio.run(self._crawl_url_with_javascript(url, depth))
        else:
            return self._crawl_url_with_requests(url, depth)

    def _crawl_url_with_requests(self, url, depth, paced=True):
        """Crawl a single URL using traditional HTTP requests.

        ``paced`` is False when the rendering path falls back here: its
        submit loop has already waited its turn for this URL.
        """
        blocked = self._robots_blocked_result(url, depth)
        if blocked:
            return blocked

        apply_header_canonicals, header_text = _header_helpers()
        print(f"Starting crawl of {url}")
        retries = self.config.get('retries', 3)

        # Space out page fetches by the configured delay, as the
        # JavaScript path does in its submit loop. Before this, the plain
        # path never waited at all: only HEAD checks were paced.
        if paced and self.config.get('delay', 0) > 0:
            self.rate_limiter.acquire()
        start_time = time.time()

        try:
            # Check file size if configured
            if self.config.get('max_file_size', 0) > 0:
                try:
                    head_response = self.session.head(
                        url,
                        timeout=self.config['timeout'],
                        allow_redirects=self.config['follow_redirects']
                    )
                    content_length = head_response.headers.get('content-length')
                    if content_length and int(content_length) > self.config['max_file_size']:
                        return self.seo_extractor.create_empty_result(
                            url, depth, 0,
                            f'File too large: {content_length} bytes',
                            error_type='file_too_large'
                        )
                except:
                    pass  # Continue if HEAD request fails

            # Fetch the page with retries
            response = None
            fetch_ms = 0
            for attempt in range(retries + 1):
                try:
                    fetch_started = time.time()
                    response = self.session.get(
                        url,
                        timeout=self.config['timeout'],
                        allow_redirects=self.config['follow_redirects']
                    )
                    # Time the site took to serve the page, measured before any
                    # parsing or extraction: our own work is not the site's
                    # response time (same reasoning as the render wait, #93)
                    fetch_ms = (time.time() - fetch_started) * 1000
                    break
                except Exception as e:
                    if attempt >= retries:
                        raise e
                    time.sleep(1)

            self._archive_requests_response(response)

            # Determine if URL is internal
            is_internal = self.link_manager.is_internal(url)

            # Where the content actually lives after any redirects — relative
            # links in the HTML must resolve against this, not the requested
            # URL (a redirect to another site would otherwise spray that
            # site's relative links across our own domain)
            final_url = str(response.url) if response.url else url
            content_is_internal = self.link_manager.is_internal(final_url)

            # Create result structure
            result = {
                'url': url,
                'status_code': response.status_code,
                'error_type': None,
                'content_type': response.headers.get('content-type', '').split(';')[0],
                'size': len(response.content),
                'is_internal': is_internal,
                'depth': depth,
                'title': '',
                'meta_description': '',
                'h1': '',
                'h2': [],
                'h3': [],
                'word_count': 0,
                'body_text': '',
                'heading_texts': [],
                'meta_tags': {},
                'og_tags': {},
                'twitter_tags': {},
                'canonical_url': '',
                'lang': '',
                'charset': '',
                'viewport': '',
                'robots': '',
                'author': '',
                'keywords': '',
                'generator': '',
                'theme_color': '',
                'json_ld': [],
                'json_ld_raw': [],
                'json_ld_errors': [],
                'analytics': {
                    'google_analytics': False,
                    'gtag': False,
                    'ga4_id': '',
                    'gtm_id': '',
                    'facebook_pixel': False,
                    'hotjar': False,
                    'mixpanel': False
                },
                'images': [],
                'external_links': 0,
                'internal_links': 0,
                'response_time': 0,
                'redirects': [],
                'hreflang': [],
                'schema_org': [],
                'linked_from': []
            }

            # Response headers kept for freshness, caching and weight checks
            result['cache_control'] = response.headers.get('cache-control', '')
            result['last_modified'] = response.headers.get('last-modified', '')
            result['etag'] = response.headers.get('etag', '')
            # The whole header set, for the security checks in
            # src/core/header_checks.py. requests joins repeated headers into one
            # comma-separated string, which is lossy for Set-Cookie, so the
            # originals are kept as a list wherever urllib3 still has them.
            result['response_headers'] = {name.lower(): value
                                          for name, value in response.headers.items()}
            try:
                sent_cookies = response.raw.headers.getlist('Set-Cookie')
                if sent_cookies:
                    result['response_headers']['set-cookie'] = list(sent_cookies)
            except Exception:
                pass
            declared_length = response.headers.get('content-length', '')
            result['content_length'] = int(declared_length) if declared_length.isdigit() else None
            result['ttfb'] = round(response.elapsed.total_seconds() * 1000, 2)

            # Record the redirect chain (previously always left empty)
            if response.history:
                result['redirects'] = [
                    {'url': str(h.url), 'status_code': h.status_code} for h in response.history
                ]
                result['redirected_to'] = final_url

            # Indexing directives can arrive as a header instead of a meta
            # tag (requests joins repeated headers with ", ")
            result['x_robots_tag'] = header_text(response.headers.get('X-Robots-Tag', ''))

            # With redirects not followed, keep the hop so chains and loops
            # can be traced through the crawled rows afterwards. A malformed
            # Location must not turn a fetched page into an error row.
            if 300 <= response.status_code < 400 and response.headers.get('Location'):
                try:
                    result['redirect_target'] = urljoin(
                        url, header_text(response.headers['Location']))
                except ValueError:
                    result['redirect_target'] = header_text(response.headers['Location'])

            # A PDF is read as a document: title, pages, text layer. The
            # report is kept, not the bytes, so a crawl of a documents-heavy
            # site does not hold hundreds of megabytes in memory.
            self._inspect_pdf_if_needed(result, url, response.content)

            # Only parse HTML content
            if 'text/html' in response.headers.get('content-type', ''):
                soup = BeautifulSoup(response.content, 'html.parser')
                # An off-site redirect target is archived, but not its whole asset tree
                if content_is_internal:
                    self._archive_page_requisites(soup, final_url)

                # Extract comprehensive data using SEO extractor
                self.seo_extractor.extract_basic_seo_data(soup, result)
                self.seo_extractor.extract_meta_tags(soup, result)
                self.seo_extractor.extract_opengraph_tags(soup, result)
                self.seo_extractor.extract_twitter_tags(soup, result)
                self.seo_extractor.extract_json_ld(soup, result)
                # Microdata and RDFa too, so a site that marks up in itemprop
                # or typeof is not told it has no structured data at all.
                result.update(_other_structured_data(response.text))
                _keep_html_if_amp(result, response.text)
                self.seo_extractor.extract_analytics_tracking(soup, response.text, result)
                self.seo_extractor.extract_images(soup, final_url, result)
                self.seo_extractor.extract_link_counts(soup, result, self.base_domain)
                self.seo_extractor.extract_hreflang(soup, result)
                self.seo_extractor.extract_schema_org(soup, result)
                self.seo_extractor.extract_main_text(
                    soup, result, self.config.get('main_text_ignore_selectors'))
                self.seo_extractor.extract_headings(soup, result)
                header_checks.extract_page_resources(soup, final_url, result)
                self._keep_page_html(url, response.text)
                self._apply_custom_extraction(soup, response.content, result)

                # Collect all links (returns only the ones new to this crawl)
                new_links = self.link_manager.collect_all_links(soup, url, self.crawl_results,
                                                                base_url=final_url)

                # Track + batch new links
                if new_links:
                    # HEAD-check images (broken image detection) and
                    # uncrawled external links
                    self._head_check_new_links(new_links, result, depth + 1)

                    # (link events were journalled by the link manager)
                    self.user_memory.track_links(new_links)
                    if self.db_save_enabled:
                        self.unsaved_links.extend(new_links)

                # Extract links for further crawling. Gate on where the
                # content actually lives: a page that redirected off-domain
                # is external content and shouldn't seed the queue unless
                # external crawling is enabled. List mode never follows.
                if self._should_follow_links(depth, content_is_internal):
                    self.link_manager.extract_links(soup, url, depth + 1, self._should_crawl_url,
                                                    include_images=self.config.get('crawl_images', False),
                                                    base_url=final_url)

            # Link: <...>; rel="canonical" (any content type, after the HTML
            # tags so the tag stays first when both are present)
            apply_header_canonicals(result, response.headers.get('Link', ''))

            # Populate linked_from after all link collection is complete
            result['linked_from'] = self.link_manager.get_source_pages(url)
            result['response_time'] = round(fetch_ms, 2)
            result['processing_time'] = round((time.time() - start_time) * 1000 - fetch_ms, 2)

            # NB: the DB batch is appended by the worker when it accepts this
            # result into crawl_results, not here. A fetch that finishes after
            # the worker stops (max_urls reached) must not reach the database,
            # or a loaded crawl would show rows the crawl never counted.
            return result

        except Exception as e:
            return self.seo_extractor.create_empty_result(
                url, depth, 0, str(e),
                error_type=_classify_fetch_error()(e)
            )

    async def _crawl_url_with_javascript(self, url, depth):
        """Crawl a single URL using JavaScript rendering"""
        blocked = self._robots_blocked_result(url, depth)
        if blocked:
            return blocked

        start_time = time.time()

        # Chromium cannot render a PDF, a zip or a font. Sending one there
        # returned a row with status 0, no content type and no size - a
        # perfectly healthy file reported as unreachable, and before the
        # no-response fix, ten invented content findings on top. The renderer
        # has always known which URLs it should not take; nothing asked it.
        if not self.js_renderer.should_use_javascript(url):
            # _crawl_url_with_requests, not _crawl_url: the latter dispatches
            # straight back here when JavaScript rendering is on, which is an
            # infinite loop rather than a fallback.
            # paced=False: the submit loop already waited for this URL.
            return await asyncio.get_running_loop().run_in_executor(
                None, lambda: self._crawl_url_with_requests(url, depth, paced=False))

        try:
            # Rendered-mode checks (opt-in): they need the live page, so they
            # ride along with the render rather than re-visiting the URL
            observations = {}
            observations_by_width = []
            console_messages = None
            before_navigate = observe = None
            if (self.config.get('rendered_checks', False)
                    or self.config.get('accessibility_checks', False)):
                from src.core import rendered_checks

                custom_js = (self.config.get('custom_js') or '').strip()

                async def before_navigate(page):
                    nonlocal console_messages
                    console_messages = rendered_checks.attach_console_listener(page)
                    # An operator's own script, run before every navigation:
                    # dismiss a consent wall, set a feature flag, sign in.
                    # The hook existed and nothing could reach it.
                    if custom_js:
                        try:
                            await page.add_init_script(custom_js)
                        except Exception as e:
                            print(f'Custom JavaScript could not be installed: {e}')

                observe_config = {'accessibility': {
                    'enabled': bool(self.config.get('accessibility_checks', False))}}

                extra_widths = [w for w in self.config.get('rendered_widths') or []
                                if isinstance(w, int) and w > 0]

                async def observe(page):
                    # The first pass is the viewport the page was loaded at.
                    first = await rendered_checks.collect(page, observe_config)
                    observations.update(first)
                    observations_by_width.append(first)
                    # Then look again at each extra width. Resizing reflows the
                    # layout without a second fetch, which is what the
                    # width-dependent checks need - a nav that disappears at
                    # phone width, a table that overflows. Accessibility is not
                    # repeated: axe judges the DOM, not the layout.
                    narrow_config = dict(observe_config, accessibility={'enabled': False})
                    height = int(self.config.get('js_viewport_height', 1080) or 1080)
                    for width in extra_widths:
                        try:
                            await page.set_viewport_size({'width': width, 'height': height})
                            observations_by_width.append(
                                await rendered_checks.collect(page, narrow_config))
                        except Exception as e:
                            print(f'Could not observe {url} at {width}px: {e}')

            # Render page with JavaScript
            html_content, status_code, error, final_url, timing = \
                await self.js_renderer.render_page(
                    url, before_navigate=before_navigate, observe=observe)

            if error:
                return self.seo_extractor.create_empty_result(
                    url, depth, status_code, error,
                    error_type=_classify_fetch_error()(error) if status_code == 0 else None
                )

            # Determine if URL is internal
            is_internal = self.link_manager.is_internal(url)

            # Where the content actually lives after any redirects
            final_url = final_url or url
            content_is_internal = self.link_manager.is_internal(final_url)

            # What the server actually served. Assuming text/html here is
            # how a .webp came to be audited as a web page: Chromium wraps a
            # standalone image in its own viewer document, and every page
            # check then fired against that - missing H1, no meta
            # description, no canonical, thin content. 45 junk findings out
            # of 90 on one crawl.
            served_type = ((timing.get('http') or {}).get('headers') or {}).get('content-type', '')
            served_type = served_type.split(';')[0].strip().lower()

            # Create result structure
            result = {
                'url': url,
                'status_code': status_code,
                'error_type': None,
                'content_type': served_type or 'text/html',
                'size': len(html_content.encode('utf-8')),
                'is_internal': is_internal,
                'depth': depth,
                'title': '',
                'meta_description': '',
                'h1': '',
                'h2': [],
                'h3': [],
                'word_count': 0,
                'body_text': '',
                'heading_texts': [],
                'meta_tags': {},
                'og_tags': {},
                'twitter_tags': {},
                'canonical_url': '',
                'lang': '',
                'charset': '',
                'viewport': '',
                'robots': '',
                'author': '',
                'keywords': '',
                'generator': '',
                'theme_color': '',
                'json_ld': [],
                'json_ld_raw': [],
                'json_ld_errors': [],
                'analytics': {
                    'google_analytics': False,
                    'gtag': False,
                    'ga4_id': '',
                    'gtm_id': '',
                    'facebook_pixel': False,
                    'hotjar': False,
                    'mixpanel': False
                },
                'images': [],
                'external_links': 0,
                'internal_links': 0,
                'response_time': 0,
                'redirects': [],
                'hreflang': [],
                'schema_org': [],
                'linked_from': [],
                'javascript_rendered': True,
                'x_robots_tag': _header_helpers()[1](timing.get('x_robots_tag', ''))
            }

            # Parse HTML
            soup = BeautifulSoup(html_content, 'html.parser')

            # Extract comprehensive data
            self.seo_extractor.extract_basic_seo_data(soup, result)
            self.seo_extractor.extract_meta_tags(soup, result)
            self.seo_extractor.extract_opengraph_tags(soup, result)
            self.seo_extractor.extract_twitter_tags(soup, result)
            self.seo_extractor.extract_json_ld(soup, result)
            result.update(_other_structured_data(html_content))
            _keep_html_if_amp(result, html_content)
            self._inspect_pdf_if_needed(result, url)
            self.seo_extractor.extract_analytics_tracking(soup, html_content, result)
            self.seo_extractor.extract_images(soup, final_url, result)
            self.seo_extractor.extract_link_counts(soup, result, self.base_domain)
            self.seo_extractor.extract_hreflang(soup, result)
            self.seo_extractor.extract_schema_org(soup, result)
            self.seo_extractor.extract_main_text(
                soup, result, self.config.get('main_text_ignore_selectors'))
            self.seo_extractor.extract_headings(soup, result)
            header_checks.extract_page_resources(soup, final_url, result)
            self._keep_page_html(url, html_content)
            self._apply_custom_extraction(soup, html_content, result)
            _header_helpers()[0](result, timing.get('link_header', ''))

            # Collect all links (returns only the ones new to this crawl)
            new_links = self.link_manager.collect_all_links(soup, url, self.crawl_results,
                                                            base_url=final_url)

            # Track + batch new links
            if new_links:
                # HEAD-check images and uncrawled external links
                self._head_check_new_links(new_links, result, depth + 1)

                # (link events were journalled by the link manager)
                self.user_memory.track_links(new_links)
                if self.db_save_enabled:
                    self.unsaved_links.extend(new_links)

            # Extract links for further crawling. Gated on
            # where the content lives, as in the HTTP path.
            if self._should_follow_links(depth, content_is_internal):
                self.link_manager.extract_links(soup, url, depth + 1, self._should_crawl_url,
                                                include_images=self.config.get('crawl_images', False),
                                                base_url=final_url)

            if observations:
                self._apply_rendered_geometry(result, observations)
                self._record_rendered_issues(
                    url, observations, console_messages, html_content,
                    observations_by_width)

            # Populate linked_from after all link collection is complete
            result['linked_from'] = self.link_manager.get_source_pages(url)
            # The render wait is a setting, not slowness,
            # so keep it out of response_time (issue #93).
            result['response_time'] = round(timing.get('response_ms') or 0, 2)
            self._apply_rendered_http_metadata(result, timing, url)
            result['render_time'] = round(timing.get('render_ms') or 0, 2)

            # NB: the DB batch is appended by the worker when it accepts this
            # result into crawl_results, not here. A fetch that finishes after
            # the worker stops (max_urls reached) must not reach the database,
            # or a loaded crawl would show rows the crawl never counted.
            return result

        except Exception as e:
            return self.seo_extractor.create_empty_result(
                url, depth, 0, f'JavaScript rendering error: {str(e)}',
                error_type=_classify_fetch_error()(e)
            )

    async def _crawl_async_with_js(self):
        """Async crawling loop for JavaScript rendering"""
        try:
            # Initialize JavaScript renderer
            await self.js_renderer.initialize()

            max_workers = self.config.get('js_max_concurrent_pages', 3)
            active_tasks = set()

            while self.is_running and self.pages_crawled < self.config['max_urls']:
                # Check if paused
                if self.is_paused:
                    await asyncio.sleep(1)
                    continue

                # Submit new tasks - fill ALL available slots
                while len(active_tasks) < max_workers:
                    url_info = self.link_manager.get_next_url()
                    if not url_info:
                        break

                    current_url, depth = url_info

                    if depth <= self.config['max_depth']:
                        # SMOOTH RATE LIMITING: Only apply if delay > 0
                        if self.config.get('delay', 0) > 0:
                            self.rate_limiter.acquire()

                        # Create task
                        task = asyncio.create_task(self._crawl_url_with_javascript(current_url, depth))
                        active_tasks.add(task)

                # Process completed tasks
                if active_tasks:
                    done, active_tasks = await asyncio.wait(active_tasks, timeout=0.01, return_when=asyncio.FIRST_COMPLETED)

                    for task in done:
                        try:
                            result = await task
                            if result:
                                self._accept_result(result, ' (JS)')
                        except Exception as e:
                            print(f"Error in async crawl task: {e}")

                # Demo mode: check per-user memory limit
                if self.config.get('demo_mode') and self.user_memory.total_bytes >= self.config.get('demo_memory_limit_bytes', 0):
                    print(f"DEMO MODE: Per-user memory limit reached ({self.user_memory.total_mb:.0f}MB)")
                    self._demo_limit_reached = True
                    break

                # Check completion (sitemap discovery may still be feeding
                # the queue in the background — don't quit early)
                link_stats = self.link_manager.get_stats()
                if link_stats['pending'] == 0 and len(active_tasks) == 0:
                    if not self._sitemap_discovery_done:
                        await asyncio.sleep(0.2)
                        continue
                    print("No more URLs to crawl")
                    break

                await asyncio.sleep(0.001)

            # Skip post-processing if demo limit was hit
            if not self._demo_limit_reached:
                # Run PageSpeed if enabled
                if self.config.get('enable_pagespeed', False):
                    self.is_running_pagespeed = True
                    self._run_pagespeed_analysis()
                    self.is_running_pagespeed = False

        finally:
            self._finish_crawl()

            # Clean up
            await self.js_renderer.cleanup()
            self.is_running = False
            print(f"Crawl completed. Discovered: {self.stats['discovered']}, Crawled: {self.stats['crawled']}")

