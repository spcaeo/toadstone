#!/usr/bin/env python3
"""A redirect must not take the crawl off the host it was pointed at.

`requests` follows a Location header wherever it points, and every fetch here
went out with allow_redirects set from `follow_redirects`, which defaults to
True. The scope filter could not help: it decides which URLs are *queued*, not
where a redirect already in flight may land.

This is the second door of the same fault as the sitemap one. Canonicalising
the host is the most ordinary thing a production server config does -
http->https, apex->www - so pointing a crawl at a staging copy served by that
config sends the first redirect to the live site.

The suite runs real servers over real sockets rather than mocking requests,
because the thing being tested is what `requests` does with a Location header,
and a mock would only prove what I believe it does.

Port A is the site being crawled. Port B stands in for production: a test
fails if anything at all arrives there.
"""

import http.server
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.scoped_session import ScopedSession, host_of          # noqa: E402

PASSED, FAILED = [], []

# Bound on port 0 and read back, rather than fixed: tests/coverage_site.py
# serves the coverage fixture on 8971 and this suite used to collide with it
# whenever the sweep was running.
PORT_A = 0
PORT_B = 0


def result(name, ok, detail=''):
    (PASSED if ok else FAILED).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail and not ok else ''}")


class Recorder:
    """Two servers and a record of everything that reached the second one."""

    def __init__(self):
        self.b_hits = []
        self.servers = []

    def start(self):
        global PORT_A, PORT_B
        outer = self

        class SiteA(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *args):
                pass

            def _redirect(self, location, code=301):
                self.send_response(code)
                self.send_header('Location', location)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def do_GET(self):
                if self.path == '/offsite/':
                    self._redirect(f'http://127.0.0.1:{PORT_B}/landed/')
                elif self.path == '/onsite/':
                    self._redirect(f'http://127.0.0.1:{PORT_A}/')
                elif self.path == '/relative/':
                    self._redirect('/')
                else:
                    body = (b'<html><head><title>home</title></head><body>'
                            b'<a href="/offsite/">off</a> <a href="/onsite/">on</a>'
                            b'</body></html>')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            do_HEAD = do_GET

        class SiteB(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.b_hits.append((self.command, self.path))
                body = b'<html><head><title>PRODUCTION</title></head><body>no</body></html>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_HEAD = do_GET

        for handler in (SiteA, SiteB):
            srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.servers.append(srv)
        PORT_A = self.servers[0].server_address[1]
        PORT_B = self.servers[1].server_address[1]
        return self

    def stop(self):
        for srv in self.servers:
            srv.shutdown()
            srv.server_close()


def session_scoped_to_a():
    session = ScopedSession()
    session.scope_to(f'http://127.0.0.1:{PORT_A}/')
    return session


# ---------------------------------------------------------------- the session

def test_an_offsite_redirect_is_not_followed(rec):
    rec.b_hits.clear()
    session = session_scoped_to_a()
    resp = session.get(f'http://127.0.0.1:{PORT_A}/offsite/', timeout=10)
    ok = not rec.b_hits and resp.status_code == 301
    result(test_an_offsite_redirect_is_not_followed.__name__, ok,
           f'status {resp.status_code}, reached B: {rec.b_hits}')


def test_the_refusal_is_recorded(rec):
    session = session_scoped_to_a()
    session.get(f'http://127.0.0.1:{PORT_A}/offsite/', timeout=10)
    ok = len(session.refused_redirects) == 1 and str(PORT_B) in session.refused_redirects[0][1]
    result(test_the_refusal_is_recorded.__name__, ok, f'{session.refused_redirects}')


def test_a_same_host_redirect_is_still_followed(rec):
    """The guard must not break ordinary redirects, which is most of them."""
    session = session_scoped_to_a()
    resp = session.get(f'http://127.0.0.1:{PORT_A}/onsite/', timeout=10)
    ok = resp.status_code == 200 and not session.refused_redirects
    result(test_a_same_host_redirect_is_still_followed.__name__, ok,
           f'status {resp.status_code}, refused {session.refused_redirects}')


def test_a_relative_redirect_is_still_followed(rec):
    """A Location header may be relative, and only its absolute form can be judged."""
    session = session_scoped_to_a()
    resp = session.get(f'http://127.0.0.1:{PORT_A}/relative/', timeout=10)
    ok = resp.status_code == 200 and not session.refused_redirects
    result(test_a_relative_redirect_is_still_followed.__name__, ok,
           f'status {resp.status_code}, refused {session.refused_redirects}')


def test_a_head_request_is_guarded_too(rec):
    """The size probe and the image checks use HEAD, and both leaked."""
    rec.b_hits.clear()
    session = session_scoped_to_a()
    session.head(f'http://127.0.0.1:{PORT_A}/offsite/', timeout=10,
                 allow_redirects=True)
    result(test_a_head_request_is_guarded_too.__name__, not rec.b_hits,
           f'reached B: {rec.b_hits}')


def test_an_unscoped_session_behaves_like_requests(rec):
    """Anything building a session for its own purposes must be unaffected."""
    rec.b_hits.clear()
    session = ScopedSession()          # no scope_to call
    resp = session.get(f'http://127.0.0.1:{PORT_A}/offsite/', timeout=10)
    ok = resp.status_code == 200 and rec.b_hits
    result(test_an_unscoped_session_behaves_like_requests.__name__, ok,
           f'status {resp.status_code}, reached B: {rec.b_hits}')


def test_crawling_external_links_opens_the_gate(rec):
    """Asking to leave the site on purpose has to still work."""
    rec.b_hits.clear()
    session = session_scoped_to_a()
    session.allow_offsite_redirects = True
    resp = session.get(f'http://127.0.0.1:{PORT_A}/offsite/', timeout=10)
    ok = resp.status_code == 200 and rec.b_hits
    result(test_crawling_external_links_opens_the_gate.__name__, ok,
           f'status {resp.status_code}, reached B: {rec.b_hits}')


def test_www_is_the_same_host(rec):
    session = ScopedSession()
    session.scope_to('https://www.example.com/')
    ok = session.in_scope('https://example.com/a') and session.in_scope('https://www.example.com/a')
    ok = ok and not session.in_scope('https://other.test/a')
    result(test_www_is_the_same_host.__name__, ok, f'scope {session.scope_hosts}')


def test_host_of_is_not_fooled_by_a_userinfo_trick(rec):
    """http://crawled.test@evil.test/ is a URL whose host is evil.test."""
    ok = host_of('http://crawled.test@evil.test/') == 'evil.test'
    result(test_host_of_is_not_fooled_by_a_userinfo_trick.__name__, ok,
           host_of('http://crawled.test@evil.test/'))


# ------------------------------------------------------------------ the crawl

def test_a_whole_crawl_stays_on_its_host(rec):
    """The end-to-end case: the crawl that found this, in miniature.

    Containment is opt-in, through `follow_offsite_redirects: False`. The
    default stays True because following the hop once is how the destination
    of an off-site redirect gets recorded at all, which is deliberate and
    pinned by tests/fixture_tests.py::test_cross_domain_redirect. The two
    wants are genuinely in tension: that behaviour is useful on a live site
    and dangerous on a staging copy whose server canonicalises to the live
    one.
    """
    rec.b_hits.clear()
    from src.crawler import WebCrawler

    crawler = WebCrawler()
    crawler.update_config({'max_urls': 10, 'delay': 0, 'max_depth': 3,
                           'concurrency': 1, 'crawl_external': False,
                           'respect_robots': False, 'enable_javascript': False,
                           'audit_sitemaps': False, 'analyse_link_graph': False,
                           'crawl_images': False, 'technical_checks': False,
                           'header_checks': False, 'spell_check': False,
                           'follow_offsite_redirects': False})
    crawler.start_crawl(f'http://127.0.0.1:{PORT_A}/')
    for _ in range(150):
        if not crawler.is_running:
            break
        time.sleep(0.2)

    statuses = {row.get('url'): row.get('status_code') for row in crawler.crawl_results}
    offsite = statuses.get(f'http://127.0.0.1:{PORT_A}/offsite/')
    issues = [i for i in (crawler.issue_detector.detected_issues or [])
              if i.get('check_slug') == 'redirect_left_the_crawl'
              or i.get('check') == 'redirect_left_the_crawl']

    checks = {
        'nothing reached the other host': not rec.b_hits,
        'the redirect is recorded as a 301, not the target\'s 200': offsite == 301,
        'the refusal is reported as a finding': bool(issues),
    }
    failures = [why for why, passed in checks.items() if not passed]
    result(test_a_whole_crawl_stays_on_its_host.__name__, not failures,
           '; '.join(failures) + f' | B: {rec.b_hits}, /offsite/: {offsite}, '
           f'issues: {len(issues)}')


# ----------------------------------------------------------------- the setting

def test_the_setting_reaches_the_crawler(rec):
    """Containment has to be reachable from the app, not just from a script.

    `follow_offsite_redirects` is a crawler config key; without a settings key
    mapped onto it there is no way to turn it off through the UI or the API,
    which makes it a feature only its author can use.
    """
    from src.settings_manager import SettingsManager

    manager = SettingsManager(tier='user')
    try:
        default = manager.get_crawler_config().get('follow_offsite_redirects')
        saved, _ = manager.save_settings({'followOffsiteRedirects': False})
        off = manager.get_crawler_config().get('follow_offsite_redirects')
        checks = {
            'the default is unchanged (True)': default is True,
            'the setting saves': bool(saved),
            'and reaches the crawler config as False': off is False,
        }
    finally:
        manager.save_settings({'followOffsiteRedirects': True})
    failures = [why for why, passed in checks.items() if not passed]
    result(test_the_setting_reaches_the_crawler.__name__, not failures,
           '; '.join(failures))


def test_a_guest_cannot_change_it(rec):
    """The tier gate applies to this key like every other crawler setting."""
    from src.settings_manager import SettingsManager

    guest = SettingsManager(tier='guest')
    guest.save_settings({'followOffsiteRedirects': False})
    result(test_a_guest_cannot_change_it.__name__,
           guest.get_crawler_config().get('follow_offsite_redirects') is True,
           'a guest changed a crawler setting')


TESTS = (
    test_an_offsite_redirect_is_not_followed,
    test_the_refusal_is_recorded,
    test_a_same_host_redirect_is_still_followed,
    test_a_relative_redirect_is_still_followed,
    test_a_head_request_is_guarded_too,
    test_an_unscoped_session_behaves_like_requests,
    test_crawling_external_links_opens_the_gate,
    test_www_is_the_same_host,
    test_host_of_is_not_fooled_by_a_userinfo_trick,
    test_a_whole_crawl_stays_on_its_host,
    test_the_setting_reaches_the_crawler,
    test_a_guest_cannot_change_it,
)


def main():
    rec = Recorder().start()
    try:
        for test in TESTS:
            print(f'\n{test.__name__}:')
            try:
                test(rec)
            except Exception as exc:
                result(test.__name__, False, f'raised {type(exc).__name__}: {exc}')
    finally:
        rec.stop()
    print('\n' + '=' * 64)
    print(f'  {len(PASSED)} passed, {len(FAILED)} failed')
    if FAILED:
        print('  failed: ' + ', '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    sys.exit(main())
