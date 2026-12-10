#!/usr/bin/env python3
"""Crawling one origin while the pages name another.

A staging copy, a preview deploy or a local build serves the real site's HTML
from somewhere else, and the absolute URLs inside that HTML do not move with
it. Five checks then compare a production URL against the crawled one and
report a fault that belongs to the crawl, not the site - 1,619 of them on a
466-page build whose canonical and hreflang tags were correct.

The risk in fixing it is losing a real finding, because "the canonical points
at another domain" is also a genuine and serious fault. So the tests that
matter most here are the ones that must still fire: a handful of pages
canonicalising away, a canonical whose path does not match, and a crawl of the
host the site actually names.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import crawl_origin                                   # noqa: E402
from src.core.technical_checks import technical_issues               # noqa: E402

PASSED, FAILED = [], []


def result(name, ok, detail=''):
    (PASSED if ok else FAILED).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail and not ok else ''}")


def page(url, canonical, **extra):
    row = {'url': url, 'status_code': 200, 'content_type': 'text/html',
           'title': 'A page about something', 'meta_description': 'x' * 80,
           'h1': 'A page', 'word_count': 400, 'images': [], 'links': [],
           'headings': [], 'main_text': 'Some copy. ' * 40,
           'canonical_url': canonical}
    row.update(extra)
    return row


SLUGS = ('/', '/about-us', '/pricing', '/contact', '/blog', '/careers', '/terms')


def staging_pages(crawl_origin_host='http://127.0.0.1:18263',
                  declared='https://www.example.com'):
    """The same site, crawled on one origin and declaring another."""
    return [page(f'{crawl_origin_host}{slug}', f'{declared}{slug}') for slug in SLUGS]


def slugs_for(pages, base_url):
    return [i.get('check') for i in (technical_issues(pages, [], base_url) or [])]


# ------------------------------------------------------- the detector itself

def test_a_staging_origin_is_recognised():
    origin = crawl_origin.declared_origin(staging_pages(), 'http://127.0.0.1:18263/')
    ok = bool(origin) and origin['declared'] == 'example.com'
    result(test_a_staging_origin_is_recognised.__name__, ok, f'got {origin}')


def test_www_is_not_a_different_origin():
    """Crawling example.com while the canonicals say www.example.com."""
    pages = staging_pages('https://example.com', 'https://www.example.com')
    origin = crawl_origin.declared_origin(pages, 'https://example.com/')
    result(test_www_is_not_a_different_origin.__name__, origin is None,
           f'treated www as another origin: {origin}')


def test_crawling_the_declared_host_is_not_a_mismatch():
    pages = staging_pages('https://www.example.com', 'https://www.example.com')
    origin = crawl_origin.declared_origin(pages, 'https://www.example.com/')
    result(test_crawling_the_declared_host_is_not_a_mismatch.__name__, origin is None,
           f'got {origin}')


def test_a_few_pages_canonicalising_away_is_not_an_origin():
    """Two of seven pages point elsewhere. That is the real fault this
    check exists for, and it must not look like a staging build."""
    pages = [page(f'https://www.example.com{slug}', f'https://www.example.com{slug}')
             for slug in SLUGS[:5]]
    pages += [page(f'https://www.example.com{slug}', f'https://other.test{slug}')
              for slug in SLUGS[5:]]
    origin = crawl_origin.declared_origin(pages, 'https://www.example.com/')
    result(test_a_few_pages_canonicalising_away_is_not_an_origin.__name__,
           origin is None, f'got {origin}')


def test_a_mismatched_path_is_not_an_origin():
    """Every page canonicalising to one other page is not a second origin."""
    pages = [page(f'http://127.0.0.1:18263{slug}', 'https://other.test/landing')
             for slug in SLUGS]
    origin = crawl_origin.declared_origin(pages, 'http://127.0.0.1:18263/')
    result(test_a_mismatched_path_is_not_an_origin.__name__, origin is None,
           f'got {origin}')


def test_too_few_pages_to_tell():
    pages = staging_pages()[:3]
    origin = crawl_origin.declared_origin(pages, 'http://127.0.0.1:18263/')
    result(test_too_few_pages_to_tell.__name__, origin is None, f'got {origin}')


def test_a_default_port_is_not_a_different_origin():
    """https://example.com:443/ and https://example.com/ are one host.

    The first version of this compared netlocs, which keep the port, so a
    site whose canonicals spell out :443 would have had every page reported
    as canonicalising to another origin - and the host checks silenced across
    the whole crawl on the strength of it.
    """
    pages = [page(f'https://example.com{slug}', f'https://example.com:443{slug}')
             for slug in SLUGS]
    origin = crawl_origin.declared_origin(pages, 'https://example.com/')
    result(test_a_default_port_is_not_a_different_origin.__name__,
           origin is None, f'got {origin}')


def test_a_different_port_is_a_different_origin():
    """A developer's machine runs two sites that differ only by port."""
    pages = [page(f'http://127.0.0.1:18263{slug}', f'http://127.0.0.1:18264{slug}')
             for slug in SLUGS]
    origin = crawl_origin.declared_origin(pages, 'http://127.0.0.1:18263/')
    ok = bool(origin) and origin['declared'] == '127.0.0.1:18264'
    result(test_a_different_port_is_a_different_origin.__name__, ok, f'got {origin}')


def test_a_relative_canonical_says_nothing_about_the_origin():
    pages = [page(f'http://127.0.0.1:18263{slug}', slug or '/') for slug in SLUGS]
    origin = crawl_origin.declared_origin(pages, 'http://127.0.0.1:18263/')
    result(test_a_relative_canonical_says_nothing_about_the_origin.__name__,
           origin is None, f'got {origin}')


# ---------------------------------------------------------- what gets reported

def test_the_host_checks_are_replaced_by_one_notice():
    slugs = slugs_for(staging_pages(), 'http://127.0.0.1:18263/')
    noisy = [s for s in slugs if s in crawl_origin.HOST_DEPENDENT_CHECKS]
    ok = 'crawl_host_not_declared_host' in slugs and not noisy
    result(test_the_host_checks_are_replaced_by_one_notice.__name__, ok,
           f'notice: {"crawl_host_not_declared_host" in slugs}; still firing: {noisy}')


def test_a_genuine_cross_domain_canonical_is_still_an_error():
    """The check this feature could most easily have destroyed."""
    pages = [page(f'https://www.example.com{slug}', f'https://www.example.com{slug}')
             for slug in SLUGS[:5]]
    pages += [page(f'https://www.example.com{slug}', f'https://scraper.test{slug}')
              for slug in SLUGS[5:]]
    slugs = slugs_for(pages, 'https://www.example.com/')
    ok = ('canonical_cross_domain' in slugs
          and 'crawl_host_not_declared_host' not in slugs)
    result(test_a_genuine_cross_domain_canonical_is_still_an_error.__name__, ok,
           f'got {sorted(set(slugs))}')


def test_everything_else_still_runs_on_a_staging_crawl():
    """Suppressing the host checks must not quiet the rest of the pass.

    The check asserted on has to be one this pass owns AND one that fires on
    these pages. missing_meta_description belongs to issue_detector, so an
    earlier version of this test asserted that technical_issues does not emit
    a check it never emits - it would have passed with everything suppressed.
    The duplicate-title family is no good either: those already skip a page
    that canonicalises elsewhere, which every page here does, and they were
    silent on this fixture before this feature existed. A page-local check is
    the honest witness.

    title_too_wide was that witness and can no longer be: it now skips a page
    that canonicalises elsewhere for the same reason the duplicate family
    does - there is no search result to be too wide for - and every page in
    this fixture canonicalises to the declared host. multiple_h1 is a fault in
    the document a reader is served, which no indexability rule gates, so it
    survives exactly the suppression this test is about.
    """
    pages = staging_pages()
    pages[0]['headings'] = [{'level': 1, 'text': 'One'}, {'level': 1, 'text': 'Two'}]
    slugs = slugs_for(pages, 'http://127.0.0.1:18263/')
    ok = 'multiple_h1' in slugs
    result(test_everything_else_still_runs_on_a_staging_crawl.__name__, ok,
           f'got {sorted(set(slugs))}')


def test_an_explicit_skip_is_not_reported_as_newly_skipped():
    """Asking to skip a check already, then crawling a staging origin, must
    not produce a notice claiming it was this feature's doing - and must not
    crash on the set arithmetic."""
    issues = technical_issues(staging_pages(), [], 'http://127.0.0.1:18263/',
                              {'skip_checks': tuple(crawl_origin.HOST_DEPENDENT_CHECKS)})
    slugs = [i.get('check') for i in (issues or [])]
    result(test_an_explicit_skip_is_not_reported_as_newly_skipped.__name__,
           'crawl_host_not_declared_host' not in slugs,
           f'got {sorted(set(slugs))}')


TESTS = (
    test_a_staging_origin_is_recognised,
    test_www_is_not_a_different_origin,
    test_crawling_the_declared_host_is_not_a_mismatch,
    test_a_few_pages_canonicalising_away_is_not_an_origin,
    test_a_mismatched_path_is_not_an_origin,
    test_too_few_pages_to_tell,
    test_a_default_port_is_not_a_different_origin,
    test_a_different_port_is_a_different_origin,
    test_a_relative_canonical_says_nothing_about_the_origin,
    test_the_host_checks_are_replaced_by_one_notice,
    test_a_genuine_cross_domain_canonical_is_still_an_error,
    test_everything_else_still_runs_on_a_staging_crawl,
    test_an_explicit_skip_is_not_reported_as_newly_skipped,
)


def main():
    for test in TESTS:
        print(f'\n{test.__name__}:')
        try:
            test()
        except Exception as exc:
            result(test.__name__, False, f'raised {type(exc).__name__}: {exc}')
    print('\n' + '=' * 64)
    print(f'  {len(PASSED)} passed, {len(FAILED)} failed')
    if FAILED:
        print('  failed: ' + ', '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    sys.exit(main())
