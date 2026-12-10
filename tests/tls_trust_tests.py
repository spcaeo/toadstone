#!/usr/bin/env python3
"""Trust a staging certificate without trusting every certificate.

A crawl pointed at an https site whose certificate comes from a throwaway
private CA fails on every URL: `requests` raises SSLError and Chromium raises
ERR_CERT_AUTHORITY_INVALID. Both are right - no public root signed it - and
the result is a crawler that cannot be used on an internal origin at all.

The two ways out that cost nothing are `verify=False` and Playwright's
`ignore_https_errors`, and both are blanket bypasses: for the rest of the
crawl any certificate is accepted, including the wrong one. An internal
staging origin is exactly where a wrong certificate is most likely - a vhost
answering for a name it does not own, a proxy in the middle - so the one
property worth having is the one those two throw away.

So trust here is scoped to named keys: a CA certificate file for the requests
side, and base64 SHA-256 SubjectPublicKeyInfo pins for Chromium. The test
that matters in this file is therefore not that the staging site loads. It is
that with the setting ON, a DIFFERENT certificate still fails - both stacks,
test_requests_still_refuses_a_different_certificate and
test_chromium_still_refuses_a_different_certificate. If either of those ever
passes a page back, a blanket bypass has been implemented and the feature is
worse than the error it replaced.

The second certificate is deliberately self-signed for 127.0.0.1 with the
right SAN, so the ONLY thing wrong with it is who signed it. A certificate
that also failed the hostname check could pass these tests for the wrong
reason.

Real servers on real sockets, because what is being tested is what requests
and Chromium do with a certificate chain, and a mock would only prove what I
believe they do. Both bind port 0 and read the port back: fixed ports have
already broken a suite on this branch by colliding with tests/coverage_site.py
on 8971.
"""

import asyncio
import base64
import contextlib
import datetime
import hashlib
import http.server
import io
import ipaddress
import os
import ssl
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cryptography import x509                                        # noqa: E402
from cryptography.x509.oid import NameOID                            # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization      # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa            # noqa: E402

import requests                                                      # noqa: E402

from src.core import tls_trust                                       # noqa: E402
from src.core.js_renderer import JavaScriptRenderer                  # noqa: E402

PASSED, FAILED, SKIPPED = [], [], []

NOW = datetime.datetime.now(datetime.timezone.utc)


def result(name, ok, detail=''):
    (PASSED if ok else FAILED).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail and not ok else ''}")


def skip(name, why):
    SKIPPED.append(name)
    print(f'  SKIP  {name} - {why}')


# --------------------------------------------------------------- certificates

def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _san():
    return x509.SubjectAlternativeName([
        x509.IPAddress(ipaddress.ip_address('127.0.0.1')),
        x509.DNSName('localhost'),
    ])


def _self_signed(common_name, with_san):
    """A certificate that signs itself: a CA, or a man in the middle."""
    key = _key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    builder = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(NOW - datetime.timedelta(days=1))
               .not_valid_after(NOW + datetime.timedelta(days=2))
               .add_extension(x509.BasicConstraints(ca=True, path_length=None), True))
    if with_san:
        builder = builder.add_extension(_san(), False)
    return key, builder.sign(key, hashes.SHA256())


def _signed_by(ca_key, ca_cert):
    key = _key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, '127.0.0.1')])
    cert = (x509.CertificateBuilder().subject_name(name)
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - datetime.timedelta(days=1))
            .not_valid_after(NOW + datetime.timedelta(days=2))
            .add_extension(_san(), False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def spki_pin(cert):
    """base64 of the SHA-256 of the DER SubjectPublicKeyInfo - the HPKP form."""
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = (b'<html><head><title>staging</title></head>'
                b'<body><h1>staging</h1></body></html>')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_HEAD = do_GET


class Origins:
    """Two https origins: one signed by the engagement's CA, one not.

    `pinned` is the staging site as it really is - a leaf signed by a private
    CA, served with that CA in the chain. `other` is the certificate nobody
    asked for: self-signed, but carrying the right SAN, so the only objection
    to it is its signature.
    """

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix='tls-trust-')
        self.servers = []

        ca_key, ca_cert = _self_signed('Throwaway Engagement CA', with_san=False)
        leaf_key, leaf_cert = _signed_by(ca_key, ca_cert)
        self.ca_path = os.path.join(self.dir, 'ca.pem')
        with open(self.ca_path, 'wb') as handle:
            handle.write(ca_cert.public_bytes(serialization.Encoding.PEM))

        self.pin = spki_pin(leaf_cert)
        self.pin_hex = hashlib.sha256(leaf_cert.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()

        other_key, other_cert = _self_signed('127.0.0.1', with_san=True)

        self.pinned_port = self._serve('pinned', leaf_key, leaf_cert, chain=ca_cert)
        self.other_port = self._serve('other', other_key, other_cert)

    def _serve(self, tag, key, cert, chain=None):
        pem = cert.public_bytes(serialization.Encoding.PEM)
        if chain is not None:
            pem += chain.public_bytes(serialization.Encoding.PEM)
        cert_path = os.path.join(self.dir, f'{tag}-cert.pem')
        key_path = os.path.join(self.dir, f'{tag}-key.pem')
        with open(cert_path, 'wb') as handle:
            handle.write(pem)
        with open(key_path, 'wb') as handle:
            handle.write(key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption()))

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        return server.server_address[1]

    @property
    def pinned_url(self):
        return f'https://127.0.0.1:{self.pinned_port}/'

    @property
    def other_url(self):
        return f'https://127.0.0.1:{self.other_port}/'

    def stop(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()


# ------------------------------------------------------------- the two stacks

def fetch(url, ca_setting):
    """One fetch through the crawl's own session, trusting what it is told.

    Goes through the crawler rather than calling requests directly, so what is
    tested is the wiring - config key to session.verify - and not my memory of
    what requests does with a CA file.
    """
    from src.crawler import WebCrawler

    crawler = WebCrawler()
    crawler.config['trusted_ca_file'] = ca_setting
    problem = crawler._apply_tls_trust()
    if problem:
        return None, problem, crawler.session.verify
    try:
        response = crawler.session.get(url, timeout=15)
        return response, '', crawler.session.verify
    except Exception as exc:
        return None, f'{type(exc).__name__}', crawler.session.verify


def render(url, pins, browser='chromium', headless=True):
    """Render one URL through JavaScriptRenderer with these pins configured."""
    config = {
        'js_browser': browser,
        'js_headless': headless,
        'js_timeout': 20,
        'js_wait_time': 0,
        'js_max_concurrent_pages': 1,
        'js_user_agent': 'Toadstone/1.0 (tls trust tests)',
        'js_viewport_width': 1280,
        'js_viewport_height': 800,
        'pinned_spki_list': pins,
    }

    async def run():
        renderer = JavaScriptRenderer(config)
        await renderer.initialize()
        try:
            return await renderer.render_page(url)
        finally:
            await renderer.cleanup()

    return asyncio.run(run())


def playwright_missing():
    try:
        import playwright.async_api                                  # noqa: F401
    except ImportError:
        return True
    return False


# ------------------------------------------------- a browser that never opens
#
# The launch arguments have to be checked without a browser, because two of
# the three cases cannot be observed with one: a headful launch needs a
# display, and firefox and webkit may not be installed. These stand in for
# Playwright exactly as far as initialize() uses it, and record what it asked
# for.

class FakePage:
    def __init__(self, context):
        self.context = context

    def set_default_timeout(self, _ms):
        pass


class FakeContext:
    async def new_page(self):
        return FakePage(self)

    async def close(self):
        pass


class FakeBrowser:
    async def new_context(self, **_kwargs):
        return FakeContext()

    async def close(self):
        pass


class FakeEngine:
    def __init__(self, name, log):
        self.name = name
        self.log = log

    async def launch(self, headless=True, args=None, proxy=None):
        # proxy: the renderer passes the configured proxy (None when off)
        self.log.append({'browser': self.name, 'headless': headless,
                         'args': list(args or []), 'proxy': proxy})
        return FakeBrowser()


class FakePlaywright:
    def __init__(self, log):
        self.chromium = FakeEngine('chromium', log)
        self.firefox = FakeEngine('firefox', log)
        self.webkit = FakeEngine('webkit', log)

    async def stop(self):
        pass


class FakeAsyncPlaywright:
    def __init__(self, log):
        self.log = log

    async def start(self):
        return FakePlaywright(self.log)


def launch_record(pins, browser='chromium', headless=True):
    """(the launch calls, whatever was printed) for this renderer config."""
    from src.core import js_renderer as module

    log = []
    original = module.async_playwright
    module.async_playwright = lambda: FakeAsyncPlaywright(log)
    out = io.StringIO()
    try:
        config = {'js_browser': browser, 'js_headless': headless,
                  'js_max_concurrent_pages': 1, 'pinned_spki_list': pins}
        renderer = JavaScriptRenderer(config)
        with contextlib.redirect_stdout(out):
            asyncio.run(renderer.initialize())
    finally:
        module.async_playwright = original
    return log, out.getvalue()


# ----------------------------------------------------------- requests, trust

def test_requests_trusts_the_ca_signed_certificate(origins):
    response, problem, verify = fetch(origins.pinned_url, origins.ca_path)
    ok = response is not None and response.status_code == 200
    result(test_requests_trusts_the_ca_signed_certificate.__name__, ok,
           f'{problem or response.status_code}, verify={verify!r}')


def test_requests_still_refuses_a_different_certificate(origins):
    """THE TEST THAT MATTERS. Trust is to one CA, not to anything presented.

    The same session that just loaded the staging site must refuse a
    certificate the engagement's CA did not sign, even though that
    certificate carries the right hostname. A pass here is the whole
    difference between this feature and `verify=False`; a 200 means a blanket
    bypass went in and the setting is a lie.
    """
    response, problem, verify = fetch(origins.other_url, origins.ca_path)
    ok = response is None and problem == 'SSLError'
    result(test_requests_still_refuses_a_different_certificate.__name__, ok,
           f'A DIFFERENT CERTIFICATE WAS ACCEPTED: {problem or response.status_code}, '
           f'verify={verify!r}')


def test_requests_refuses_a_private_ca_origin_by_default(origins):
    """With the setting empty, nothing has changed for anyone else.

    This is the behaviour the feature is opt-in against: the public root store
    and an SSLError. If this ever starts passing, the default has moved.
    """
    response, problem, verify = fetch(origins.pinned_url, '')
    ok = response is None and problem == 'SSLError' and verify is True
    result(test_requests_refuses_a_private_ca_origin_by_default.__name__, ok,
           f'{problem or response.status_code}, verify={verify!r}')


def test_verify_is_never_switched_off(origins):
    """Neither setting may turn verification off; only narrow it.

    Checked at the two ends - the module that decides, and the session the
    crawl actually fetches with - because `verify = False` is a one-character
    mistake that would make every other test in this file pass.
    """
    from src.crawler import WebCrawler

    crawler = WebCrawler()
    crawler.config['trusted_ca_file'] = origins.ca_path
    crawler._apply_tls_trust()
    with_ca = crawler.session.verify
    crawler.config['trusted_ca_file'] = ''
    crawler._apply_tls_trust()
    without = crawler.session.verify

    checks = {
        'a CA file points verify at the file': with_ca == origins.ca_path,
        'an empty setting leaves verify True': without is True,
        'session_verify never returns False': (
            tls_trust.session_verify('') is True
            and tls_trust.session_verify(None) is True),
    }
    failures = [why for why, passed in checks.items() if not passed]
    result(test_verify_is_never_switched_off.__name__, not failures,
           '; '.join(failures) + f' | {with_ca!r}, {without!r}')


# ----------------------------------------------------------- chromium, trust

def test_chromium_renders_the_pinned_certificate(origins):
    name = test_chromium_renders_the_pinned_certificate.__name__
    if playwright_missing():
        skip(name, 'playwright is not installed')
        return
    html, status, error, final_url, _timing = render(origins.pinned_url, origins.pin)
    ok = status == 200 and error is None and 'staging' in (html or '')
    result(name, ok, f'status {status}, error {error}, url {final_url}')


def test_chromium_still_refuses_a_different_certificate(origins):
    """THE OTHER TEST THAT MATTERS, on the stack the crawl in question uses.

    `--ignore-certificate-errors-spki-list` waives certificate errors only
    for a chain holding one of the named keys. The browser launched with the
    staging pin must still refuse the self-signed certificate for the same
    hostname. Had `ignore_https_errors` been used instead, this test would
    report a 200 - which is precisely why the design is a pin.
    """
    name = test_chromium_still_refuses_a_different_certificate.__name__
    if playwright_missing():
        skip(name, 'playwright is not installed')
        return
    html, status, error, _final_url, _timing = render(origins.other_url, origins.pin)
    ok = html is None and status == 0 and 'ERR_CERT' in (error or '')
    result(name, ok,
           f'A DIFFERENT CERTIFICATE WAS RENDERED: status {status}, error {error}')


def test_chromium_refuses_a_private_ca_origin_by_default(origins):
    """No pins configured is the default, and it still fails as it always did."""
    name = test_chromium_refuses_a_private_ca_origin_by_default.__name__
    if playwright_missing():
        skip(name, 'playwright is not installed')
        return
    html, status, error, _final_url, _timing = render(origins.pinned_url, '')
    ok = html is None and status == 0 and 'ERR_CERT' in (error or '')
    result(name, ok, f'status {status}, error {error}')


# ------------------------------------------------- the renderer's launch args

def test_the_pin_is_passed_headful_as_well_as_headless(origins):
    """args was built in the headless branch alone.

    The line read `args = [...] if headless else []`, so a crawl with the
    browser visible - which is how someone debugs a rendering problem on the
    very staging site this feature is for - launched Chromium with no pin and
    failed every page.
    """
    flag = f'{tls_trust.PIN_FLAG}={origins.pin}'
    headless_log, _ = launch_record(origins.pin, headless=True)
    headful_log, _ = launch_record(origins.pin, headless=False)
    checks = {
        'headless carries the pin': flag in headless_log[0]['args'],
        'headless keeps its sandbox flags': '--no-sandbox' in headless_log[0]['args'],
        'headful carries the pin too': flag in headful_log[0]['args'],
        'headful does not gain sandbox flags': '--no-sandbox' not in headful_log[0]['args'],
        'no pin means no flag': not any(
            tls_trust.PIN_FLAG in arg for arg in launch_record('')[0][0]['args']),
    }
    failures = [why for why, passed in checks.items() if not passed]
    result(test_the_pin_is_passed_headful_as_well_as_headless.__name__, not failures,
           '; '.join(failures) + f' | headless {headless_log}, headful {headful_log}')


def test_a_non_chromium_browser_says_the_pin_is_inert(origins):
    """The flag is Chromium's. On firefox or webkit the pin does nothing.

    Left unsaid, the crawl fails with a TLS error on every rendered page and
    nothing connects that to the browser engine setting - it reads as a
    crawler bug. It warns rather than refuses: the pins may be left over from
    another engagement while this crawl needs none of them, and killing a
    crawl over an unused setting is its own fault.
    """
    log, printed = launch_record(origins.pin, browser='firefox')
    checks = {
        'the browser still launched': log and log[0]['browser'] == 'firefox',
        'the warning names the engine': 'firefox' in printed,
        'and says the pin will not apply': 'not apply' in printed,
        'and is marked a warning': 'WARNING' in printed,
        'chromium says nothing': 'WARNING' not in launch_record(origins.pin)[1],
    }
    failures = [why for why, passed in checks.items() if not passed]
    result(test_a_non_chromium_browser_says_the_pin_is_inert.__name__, not failures,
           '; '.join(failures) + f' | printed {printed.strip()!r}')


def test_the_renderer_refuses_a_hex_pin(origins):
    """A pin in the wrong encoding stops the renderer rather than the crawl.

    Chromium takes a hex pin on the command line without complaint and then
    rejects every certificate, so this is the one case that must not be
    quietly ignored: pinning would be on in the settings and off in the
    browser, with a TLS error on every page as the only symptom.
    """
    raised = ''
    try:
        launch_record(origins.pin_hex)
    except Exception as exc:
        raised = str(exc)
    ok = 'Not a certificate pin' in raised and 'hex' in raised
    result(test_the_renderer_refuses_a_hex_pin.__name__, ok,
           f'raised {raised!r}')


# ----------------------------------------------------------------- the settings

def test_a_hex_pin_is_rejected_with_a_reason(origins):
    """The mistake a user actually makes, caught where they can read it."""
    from src.settings_manager import SettingsManager

    manager = SettingsManager(tier='user')
    try:
        saved, message = manager.save_settings({'pinnedSpkiList': origins.pin_hex})
        checks = {
            'the save is refused': saved is False,
            'the message says it is not a pin': 'Not a certificate pin' in message,
            'and names the hex digest as the likely cause': 'hex' in message,
            'and the setting did not change': (
                manager.get_crawler_config()['pinned_spki_list'] == ''),
            'a truncated pin is refused too': manager.save_settings(
                {'pinnedSpkiList': origins.pin[:-1]})[0] is False,
            'a good pin is accepted': manager.save_settings(
                {'pinnedSpkiList': origins.pin})[0] is True,
            'two good pins are accepted': manager.save_settings(
                {'pinnedSpkiList': f'{origins.pin}, {origins.pin}'})[0] is True,
        }
    finally:
        manager.save_settings({'pinnedSpkiList': '', 'trustedCaFile': ''})
    failures = [why for why, passed in checks.items() if not passed]
    result(test_a_hex_pin_is_rejected_with_a_reason.__name__, not failures,
           '; '.join(failures))


def test_a_nonexistent_ca_path_is_reported(origins):
    """Said at configure time, not as an obscure failure on the first fetch."""
    from src.settings_manager import SettingsManager
    from src.crawler import WebCrawler

    missing = os.path.join(origins.dir, 'not-here.pem')
    manager = SettingsManager(tier='user')
    try:
        saved, message = manager.save_settings({'trustedCaFile': missing})
        crawler = WebCrawler()
        crawler.config['trusted_ca_file'] = missing
        at_configure = crawler._apply_tls_trust()
        crawler.config['trusted_ca_file'] = origins.dir
        a_directory = crawler._apply_tls_trust()
        started, start_message = crawler.start_crawl(origins.pinned_url)
        checks = {
            'the save is refused': saved is False,
            'the message names the path': missing in message,
            'the crawl says so before fetching anything': missing in at_configure,
            'a directory is reported as well': 'directory' in a_directory,
            'and start_crawl refuses with that reason': (
                started is False and 'directory' in start_message),
            'the session was left verifying': crawler.session.verify is True,
        }
    finally:
        manager.save_settings({'trustedCaFile': ''})
    failures = [why for why, passed in checks.items() if not passed]
    result(test_a_nonexistent_ca_path_is_reported.__name__, not failures,
           '; '.join(failures) + f' | save {message!r}, configure {at_configure!r}')


def test_the_settings_reach_the_crawler(origins):
    """From the UI keys to the two crawler config keys the trust stores read.

    Without this mapping the feature exists only for whoever edits the config
    in Python, which is not a feature.
    """
    from src.settings_manager import SettingsManager

    manager = SettingsManager(tier='user')
    try:
        default = manager.get_crawler_config()
        saved, message = manager.save_settings({'trustedCaFile': origins.ca_path,
                                                'pinnedSpkiList': origins.pin})
        config = manager.get_crawler_config()
        checks = {
            'the CA default is empty': default['trusted_ca_file'] == '',
            'the pin default is empty': default['pinned_spki_list'] == '',
            'the save succeeds': bool(saved),
            'the CA path reaches the crawler': config['trusted_ca_file'] == origins.ca_path,
            'the pin reaches the crawler': config['pinned_spki_list'] == origins.pin,
            'the pin parses to one pin': tls_trust.check_pins(
                config['pinned_spki_list']) == ([origins.pin], ''),
        }
    finally:
        manager.save_settings({'trustedCaFile': '', 'pinnedSpkiList': ''})
    failures = [why for why, passed in checks.items() if not passed]
    result(test_the_settings_reach_the_crawler.__name__, not failures,
           '; '.join(failures) + f' | {message}')


def test_an_empty_value_is_always_savable(origins):
    """Empty is the default, and a rejection fails the whole save.

    The validator refuses out-of-range values for every key at once, so a
    default that failed validation would make every other setting on the page
    unsavable along with it.
    """
    from src.settings_manager import SettingsManager

    manager = SettingsManager(tier='user')
    saved, message = manager.save_settings({'trustedCaFile': '', 'pinnedSpkiList': '',
                                            'maxDepth': 5})
    config = manager.get_crawler_config()
    checks = {
        'the save succeeds': bool(saved),
        'the empty values survive': (config['trusted_ca_file'] == ''
                                     and config['pinned_spki_list'] == ''),
        'the rest of the page saved with them': config['max_depth'] == 5,
        'whitespace counts as empty': manager.save_settings(
            {'trustedCaFile': '  ', 'pinnedSpkiList': ' , '})[0] is True,
    }
    manager.save_settings({'maxDepth': 3})
    failures = [why for why, passed in checks.items() if not passed]
    result(test_an_empty_value_is_always_savable.__name__, not failures,
           '; '.join(failures) + f' | {message}')


def test_a_guest_cannot_change_them(origins):
    """The tier gate applies to these keys like every other crawler setting."""
    from src.settings_manager import SettingsManager

    guest = SettingsManager(tier='guest')
    guest.save_settings({'trustedCaFile': origins.ca_path,
                         'pinnedSpkiList': origins.pin})
    config = guest.get_crawler_config()
    ok = config['trusted_ca_file'] == '' and config['pinned_spki_list'] == ''
    result(test_a_guest_cannot_change_them.__name__, ok,
           f'a guest set {config["trusted_ca_file"]!r} / {config["pinned_spki_list"]!r}')


TESTS = (
    test_requests_trusts_the_ca_signed_certificate,
    test_requests_still_refuses_a_different_certificate,
    test_requests_refuses_a_private_ca_origin_by_default,
    test_verify_is_never_switched_off,
    test_chromium_renders_the_pinned_certificate,
    test_chromium_still_refuses_a_different_certificate,
    test_chromium_refuses_a_private_ca_origin_by_default,
    test_the_pin_is_passed_headful_as_well_as_headless,
    test_a_non_chromium_browser_says_the_pin_is_inert,
    test_the_renderer_refuses_a_hex_pin,
    test_a_hex_pin_is_rejected_with_a_reason,
    test_a_nonexistent_ca_path_is_reported,
    test_the_settings_reach_the_crawler,
    test_an_empty_value_is_always_savable,
    test_a_guest_cannot_change_them,
)


def main():
    origins = Origins()
    print(f'pinned {origins.pinned_url}  other {origins.other_url}')
    print(f'CA {origins.ca_path}')
    print(f'pin {origins.pin}')
    try:
        for test in TESTS:
            print(f'\n{test.__name__}:')
            try:
                test(origins)
            except Exception as exc:
                result(test.__name__, False, f'raised {type(exc).__name__}: {exc}')
    finally:
        origins.stop()
    print('\n' + '=' * 64)
    print(f'  {len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped')
    if FAILED:
        print('  failed: ' + ', '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    sys.exit(main())
