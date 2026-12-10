"""A requests session that will not follow a redirect off the crawl.

`requests` follows redirects wherever they point, and every fetch in this
project went out with `allow_redirects` set from `follow_redirects`, which
defaults to True. So a single `Location` header took the crawl to any host it
named - and nothing in the scope filter could stop it, because that filter
decides which URLs get *queued*, not where a redirect already in flight is
allowed to land.

Reproduced before it was fixed, with two local servers: a crawl scoped to
port 8971 whose `/gone/` answered `301 -> http://127.0.0.1:8972/landed/`
sent that other host **both a HEAD and a GET**, and then recorded the
target's 200 under the original URL - so the escape did not even appear in
the output.

This is not hypothetical and it is not rare. Canonicalising the host is the
most ordinary thing a production nginx config does: `http -> https`,
`apex -> www`. Point a crawl at a staging copy served by that same config and
the first redirect sends you to the live site. It was found while preparing
to crawl a pre-launch build whose owner had asked for their live site to be
left alone, served by the production nginx config for exactly that run.

It is the same fault as the sitemap one fixed earlier the same day: the scope
filter guards the door where URLs are queued, and there was a second door.
This is that door.

`get_redirect_target` is the hook because `resolve_redirects` consults it
*before* sending the next request, so returning None stops the chain without
a request being made. Overriding it leaves every call site unchanged, which
means page fetches, HEAD size probes, image checks, sitemap fetches and the
auth helpers are all covered by the one guard.
"""

from urllib.parse import urljoin, urlsplit

import requests


DEFAULT_PORTS = {'http': 80, 'https': 443, 'ws': 80, 'wss': 443}


def host_of(url):
    """The comparable host of a URL: host and port, lowercased, no www.

    Built from `hostname` and `port` rather than `netloc`, because netloc
    carries any userinfo with it - `http://crawled.test@evil.test/` has a
    netloc of `crawled.test@evil.test` and a host of `evil.test`. Comparing
    netlocs there is wrong in the safe direction (it refuses a redirect it
    should have allowed), but a scope test that can be confused by the part
    of a URL before the @ is not one worth keeping.

    The port is part of the identity, because `127.0.0.1:18263` and
    `127.0.0.1:18264` are two different sites on a developer's machine. A
    port that is the scheme's default is dropped, so `http://example.com`
    and `http://example.com:80` are the same host.
    """
    parts = urlsplit(url or '')
    host = (parts.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    if not host:
        return ''
    try:
        port = parts.port
    except ValueError:      # a malformed port; treat the URL as hostless
        return ''
    if port and port != DEFAULT_PORTS.get((parts.scheme or '').lower()):
        return f'{host}:{port}'
    return host


class ScopedSession(requests.Session):
    """A session that refuses a redirect to a host outside the crawl.

    With no scope set it behaves exactly like `requests.Session`, so anything
    constructing one for its own purposes is unaffected. `scope_to()` is what
    a crawl calls once it knows the host it was pointed at.
    """

    def __init__(self):
        super().__init__()
        self.scope_hosts = set()
        # Every redirect refused, as (from_url, to_url). The crawl reports
        # these: a redirect that was not followed has to be visible, or this
        # guard is just a crawl that mysteriously stops at some pages.
        self.refused_redirects = []
        # Set when the caller means to leave the host on purpose.
        #
        # This defaults to False - contained - while the crawler sets it True
        # from `follow_offsite_redirects`, and the asymmetry is deliberate: a
        # primitive whose whole job is confinement should be safe when nobody
        # has said otherwise, and the crawler has a documented behaviour to
        # keep (it follows the hop once so the destination of an off-site
        # redirect is recorded). Whoever opts out does so in writing.
        self.allow_offsite_redirects = False

    def scope_to(self, *urls_or_hosts):
        """Confine redirects to these hosts. Call with the crawl's base URL."""
        for value in urls_or_hosts:
            if not value:
                continue
            host = host_of(value) or host_of('//' + str(value))
            if host:
                self.scope_hosts.add(host)
        return self.scope_hosts

    def in_scope(self, url):
        if not self.scope_hosts:
            return True
        return host_of(url) in self.scope_hosts

    # An unfollowable Location ("http://[bad/", "javascript:alert(1)") ends
    # the chain rather than failing the fetch. requests parses the next hop
    # even with allow_redirects=False (it fills response.next), so such a
    # header raised and the 3xx response was lost: the URL was reported as a
    # failed fetch. Stopping there keeps the 3xx as the result, which is what
    # it is: a redirect nobody can follow. Network errors on a followable
    # target and too-many-redirects still raise as before. (Upstream
    # LibreCrawl's _CrawlSession; folded in here so one session class
    # carries both guards.)
    _UNFOLLOWABLE = (ValueError, requests.exceptions.InvalidURL,
                     requests.exceptions.InvalidSchema, requests.exceptions.MissingSchema)

    def resolve_redirects(self, resp, req, *args, **kwargs):
        generator = super().resolve_redirects(resp, req, *args, **kwargs)
        while True:
            try:
                yield next(generator)
            except StopIteration:
                return
            except self._UNFOLLOWABLE:
                return

    def get_redirect_target(self, resp):
        target = super().get_redirect_target(resp)
        if target is None or self.allow_offsite_redirects or not self.scope_hosts:
            return target

        # The Location header may be relative, and only the absolute form can
        # be judged against the scope.
        absolute = urljoin(resp.url, target)
        if self.in_scope(absolute):
            return target

        hop = (resp.url, absolute)
        if hop not in self.refused_redirects:
            self.refused_redirects.append(hop)
            print(f'Refused a redirect off the crawl: {resp.url} -> {absolute} '
                  f'(scope: {", ".join(sorted(self.scope_hosts))})')
        return None
