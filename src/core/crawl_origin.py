"""Is this crawl looking at the host the site says it lives on?

A staging copy, a preview deploy or a local build serves the real site's HTML
from a different origin. The HTML does not change with it: canonical,
hreflang, `rel=next` and the sitemap all still name production. So every check
that compares one of those absolute URLs against the URL it was fetched from
reports a fault that exists only because of where the crawl was pointed.

Crawl 138 is the whole argument. A 466-page pre-launch build served at
`127.0.0.1:18263`, canonicalising correctly to `www.client-site.example`:

    canonical_different       466 pages   the canonical host is not the crawl host
    canonical_cross_domain    466 pages   the same fact, as an error
    hreflang_missing_self     464 pages   the self-reference is a production URL
    pagination_broken_chain    66 pages   rel=next names a URL this crawl never fetched
    sitemap_url_not_crawled   157 URLs    the sitemap lists production URLs

Five checks, 1,619 findings, no defects - and all four of the site's canonical
and hreflang tags were verified correct by hand. Saying "not testable on this
host" once is worth more than saying "broken" 1,619 times.

What this deliberately does NOT cover is the security-header checks. Crawling
your own server by an internal hostname or IP while its canonicals name the
public domain is an ordinary self-hosted setup, and in that case the headers
really are the production server's: suppressing them would throw away true
findings. The notice says the headers describe the crawled origin instead, so
a reader knows whether to re-test.

The test has to be narrow, because "the canonical points at another domain" is
also a real and serious fault. The signature of a different origin rather than
a broken canonical is that *the whole site* points at one other host **and the
paths line up**: /about-us/ canonicalising to <other>/about-us/. A site that
canonicalises a handful of pages elsewhere, or points at paths that do not
match, is reported as before.
"""

from urllib.parse import urlsplit

from src.core.scoped_session import host_of

# Checks that compare an absolute URL in the markup against the URL the page
# was fetched from. A host mismatch makes the comparison meaningless rather
# than failed, so these are not evaluated when the origins differ.
HOST_DEPENDENT_CHECKS = frozenset({
    'canonical_different',
    'canonical_cross_domain',
    'hreflang_missing_self',
    'hreflang_no_return_link',
    'pagination_broken_chain',
    'sitemap_url_not_crawled',
})

# Below this many pages carrying a canonical there is not enough evidence to
# call it an origin difference rather than a mistake on a few pages.
MIN_PAGES = 5

# What share of those pages must agree, both that the host is foreign and that
# it is the same foreign host.
MIN_SHARE = 0.9


# Shared with the redirect guard so one definition of "the same host" serves
# both. Its own version read netloc, which does not drop a default port, so
# https://example.com:443/ and https://example.com/ looked like two origins
# and the whole site would have been reported as canonicalising away.
_host = host_of


def _path(url):
    path = urlsplit(url or '').path or '/'
    return path[:-1] if len(path) > 1 and path.endswith('/') else path


def declared_origin(pages, base_url):
    """The host the pages claim to live on, when it is not the crawled one.

    Returns None unless nearly every page carrying a canonical names the same
    other host at its own path - the shape of one site served from two
    origins. Returns a dict when it does:

        {'declared': 'example.com', 'crawled': '127.0.0.1:18263',
         'pages': 466, 'share': 1.0}
    """
    crawled = _host(base_url)
    if not crawled:
        return None

    foreign = {}
    considered = 0
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        canonical = page.get('canonical_url') or page.get('canonical')
        if not isinstance(canonical, str) or not canonical.strip():
            continue
        canonical_host = _host(canonical)
        if not canonical_host:
            continue  # a relative canonical says nothing about the origin
        considered += 1
        if canonical_host == crawled:
            continue
        # The paths must line up, or this is a canonical pointing somewhere
        # else entirely rather than the same page on another origin.
        if _path(canonical) != _path(page.get('url')):
            continue
        foreign[canonical_host] = foreign.get(canonical_host, 0) + 1

    if considered < MIN_PAGES or not foreign:
        return None

    declared, count = max(foreign.items(), key=lambda item: item[1])
    share = count / considered
    if share < MIN_SHARE:
        return None
    return {'declared': declared, 'crawled': crawled,
            'pages': count, 'share': round(share, 3)}


def notice(origin, skipped):
    """The one finding that replaces the checks this crawl cannot answer."""
    checks = ', '.join(sorted(skipped))
    return {
        'details': (
            f"This crawl fetched {origin['crawled']} but the site declares itself at "
            f"{origin['declared']}: {origin['pages']} pages carry a canonical naming that "
            f"host at the same path. Every absolute URL in the markup - canonical, "
            f"hreflang, rel=next, the sitemap - therefore names a host this crawl never "
            f"visited, so {len(skipped)} check(s) were not evaluated rather than failed: "
            f"{checks}. Response-header findings describe {origin['crawled']}, which is "
            f"not the origin that serves the public site."),
        'evidence': {
            'found': f"crawled {origin['crawled']}, declared {origin['declared']}",
            'expected': 'a crawl whose host matches the one the pages name',
            'related_urls': [],
        },
        'how_to_fix': (
            'Nothing, if this was a staging or local build. To make these checks '
            'testable, build the copy with its own origin so its canonical, hreflang, '
            'rel=next and sitemap URLs name the host being crawled.'),
    }
