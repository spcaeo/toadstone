"""Trust for a certificate no public root signed, scoped to named keys.

Point a crawl at a staging site served over https with a certificate from a
throwaway private CA and today it fails completely: `requests` raises
SSLError, and Chromium raises ERR_CERT_AUTHORITY_INVALID. Both are correct -
nothing in a public root store signed that certificate - and both leave the
crawl with nothing to report.

The fix is *not* `verify=False` and *not* Playwright's `ignore_https_errors`.
Both are blanket bypasses: they accept every certificate for the rest of the
crawl, including the wrong one, which is precisely the situation an internal
origin is most likely to be in. Trust here is scoped to specific keys, so a
different certificate - a man-in-the-middle, or just a misconfigured vhost
answering instead of the one you meant - still fails.

Two stores, because the crawl has two HTTP stacks and neither can use the
other's trust:

* `requests` takes a CA certificate file in `session.verify`, and then
  verifies the chain and the hostname as usual against that one CA.
* Chromium takes `--ignore-certificate-errors-spki-list=<pin>[,<pin>]`, where
  each pin is base64 of the SHA-256 of the DER-encoded SubjectPublicKeyInfo -
  the same string an HPKP pin used. Chromium waives certificate errors *only*
  for a chain containing a key with one of those digests.

The pin encoding is the trap worth knowing about: Chromium accepts a hex
digest on the command line without complaint and then rejects every
certificate, because it compares the decoded bytes of what it was given. A
hex pin therefore looks exactly like a crawler bug. `check_pins` refuses one.

Both settings default to empty, which is this module returning "no change":
`session_verify('')` is True (verify as before), `chromium_launch_args([])` is
no arguments. Nothing about an ordinary crawl changes.
"""

import base64
import os
import re


# 44 base64 characters for a 32-byte digest: 43 of payload and one '=' pad.
_PIN_SHAPE = re.compile(r'^[A-Za-z0-9+/]{43}=$')

# The flag only exists in Chromium. Firefox and WebKit are selectable through
# js_browser, and on either of them a pin does nothing at all.
PIN_FLAG = '--ignore-certificate-errors-spki-list'


def check_ca_file(value):
    """Why this CA file cannot be used, or '' if it can (or is empty)."""
    path = str(value or '').strip()
    if not path:
        return ''
    if not os.path.exists(path):
        return f'The trusted CA file does not exist: {path}'
    if os.path.isdir(path):
        return (f'The trusted CA file is a directory, not a certificate file: '
                f'{path}')
    if not os.access(path, os.R_OK):
        return f'The trusted CA file cannot be read: {path}'
    return ''


def ca_file(value):
    """The CA path to trust, or '' for none. Validate with check_ca_file."""
    return str(value or '').strip()


def check_pins(value):
    """Parse a comma-separated pin list into (pins, problem).

    A malformed pin is reported rather than dropped. Dropping it would leave
    the crawl with pinning switched on in the settings and off in the browser,
    and the only visible symptom would be a TLS error on every page.
    """
    pins = [pin.strip() for pin in str(value or '').replace('\n', ',').split(',')
            if pin.strip()]
    for pin in pins:
        if _PIN_SHAPE.match(pin):
            try:
                if len(base64.b64decode(pin, validate=True)) == 32:
                    continue
            except Exception:
                pass
        hint = ''
        if re.match(r'^[0-9a-fA-F]{64}$', pin):
            hint = (' That looks like the hex digest. Chromium needs the '
                    'base64 form, and accepts a hex pin silently and then '
                    'rejects every certificate.')
        return [], (f'Not a certificate pin: {pin!r}. A pin is base64 of the '
                    f'SHA-256 of the DER SubjectPublicKeyInfo - 44 characters '
                    f'ending in "=".{hint}')
    return pins, ''


def session_verify(value):
    """What to put in `requests` `session.verify` for this CA setting.

    True when nothing is configured - the public root store, unchanged. Never
    False: this module cannot be used to switch verification off.
    """
    path = ca_file(value)
    return path or True


def chromium_launch_args(pins):
    """The launch arguments carrying these pins, or [] for none."""
    return [f'{PIN_FLAG}={",".join(pins)}'] if pins else []


def unsupported_browser_warning(browser, pins):
    """Why these pins will not apply to this browser, or '' if they will."""
    engine = str(browser or 'chromium').lower()
    if not pins or engine in ('', 'chromium', 'chrome'):
        return ''
    return (f'Certificate pinning is a Chromium feature and the renderer is '
            f'set to {engine}. The {len(pins)} configured pin'
            f'{"s" if len(pins) != 1 else ""} will not apply, so a private-CA '
            f'origin will fail with a TLS error on every rendered page. '
            f'Switch the browser engine to chromium, or clear the pins.')


def config_problem(config):
    """The first problem with a crawler config's TLS trust keys, or ''."""
    return (check_ca_file(config.get('trusted_ca_file'))
            or check_pins(config.get('pinned_spki_list'))[1])


def settings_problem(settings):
    """The same, for the UI-facing settings keys."""
    return (check_ca_file(settings.get('trustedCaFile'))
            or check_pins(settings.get('pinnedSpkiList'))[1])
