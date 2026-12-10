#!/usr/bin/env python3
"""False positives found crawling a real pre-launch build, each pinned.

Crawl 138, 2026-10-28: a 466-page Astro site, every URL 200, nothing broken.
Three checks still fired on nearly every page, and none of them had found a
defect:

    faq_answer_not_visible    338 pages. The JSON-LD said board's and the
                              rendered copy said board's. 26 of 26 sampled
                              mismatches were punctuation, nothing else.
    rendered_hidden_text      466 pages. An exit-intent <dialog>, a CTA
                              <dialog> and a sticky CTA held with
                              visibility:hidden until a scroll.
    image_lazy_above_fold     320 pages. Five 72px badges peeking 34px into a
                              1080px viewport, while the real hero was
                              already loading="eager" fetchpriority="high".

And one more, reported by the site's own team before crawl 139:

    rendered_text_js_injected The page displays "&parameter2". The HTML
                              serves "&amp;parameter2", correctly. The check
                              unescaped the *rendered* text a second time,
                              and HTML5 lets an entity drop its semicolon, so
                              "&para" became a pilcrow and the needle
                              "\u00b6meter2" was missing from a haystack that
                              read "&parameter2".

The shared cause is a check answering a narrower question than the one it
reports on: "do these bytes match" instead of "is this text missing", and "is
one pixel over the line" instead of "does this delay the paint".

Every test here must also fail for the right reason, so each one carries its
opposite: a question that really is absent, text that really is hidden, an
image that really does block the paint. A test that only proves the check went
quiet would pass just as well if the check were deleted.

The browser test needs Playwright and is skipped without it.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.rendered_checks import text_missing_from_html       # noqa: E402
from src.core.technical_checks import technical_issues              # noqa: E402
from src.core.issue_detector import IssueDetector, as_standard_issue  # noqa: E402

PASSED, FAILED, SKIPPED = [], [], []

CURLY = '’'


def result(name, ok, detail=''):
    """`detail` says what went wrong, so it is only printed on a failure."""
    (PASSED if ok else FAILED).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail and not ok else ''}")


def skip(name, why):
    SKIPPED.append(name)
    print(f'  SKIP  {name} - {why}')


def page(url, **extra):
    row = {'url': url, 'status_code': 200, 'content_type': 'text/html',
           'title': 'A page about something', 'meta_description': 'x' * 80,
           'h1': 'A page', 'word_count': 400, 'images': [], 'links': [],
           'headings': [], 'main_text': ''}
    row.update(extra)
    return row


def issues_for(pages):
    return technical_issues(pages, [], 'https://site.test') or []


def slugs_for(pages):
    return [i.get('check') for i in issues_for(pages)]


def faq_page(question_in_schema, visible_copy):
    """A page whose FAQPage markup asks one question."""
    return page(
        'https://site.test/faq',
        main_text=visible_copy,
        json_ld=[{'@context': 'https://schema.org', '@type': 'FAQPage',
                  'mainEntity': [{
                      '@type': 'Question',
                      'name': question_in_schema,
                      'acceptedAnswer': {'@type': 'Answer',
                                         'text': 'Yes, through the column menu.'}}]}])


def image(**extra):
    row = {'src': 'https://site.test/i.png', 'loading': 'lazy',
           'has_alt': True, 'alt': 'something', 'above_fold': True,
           'width_attr': '72', 'height_attr': '72'}
    row.update(extra)
    return row


# ------------------------------------------------------------------- schema

def test_a_curly_apostrophe_is_not_a_missing_faq_answer():
    """The schema says board's; the page shows board's. Same question.

    A Markdown pipeline substitutes typographic punctuation in the rendered
    copy while the author's JSON-LD keeps what they typed. Comparing byte for
    byte reported 338 pages of FAQ markup "not in the visible copy".
    """
    straight = "Can I extend a board's column menu?"
    curly = f'Can I extend a board{CURLY}s column menu?'
    slugs = slugs_for([faq_page(straight, f'Some intro. {curly} Yes, through the column menu.')])
    result(test_a_curly_apostrophe_is_not_a_missing_faq_answer.__name__,
           'faq_answer_not_visible' not in slugs,
           f'reported anyway: {[s for s in slugs if "faq" in s]}')


def test_curly_quotes_and_dashes_too():
    """The same substitution happens to quotes, dashes and ellipses."""
    straight = 'What is a "board" - and why does it matter...'
    typographic = ('What is a “board” — and why does it matter…')
    slugs = slugs_for([faq_page(straight, f'Intro. {typographic} Because it holds the work.')])
    result(test_curly_quotes_and_dashes_too.__name__,
           'faq_answer_not_visible' not in slugs,
           f'reported anyway: {[s for s in slugs if "faq" in s]}')


def test_a_question_that_is_really_absent_is_still_reported():
    """The opposite case: markup promising copy the page does not carry.

    Without this, the punctuation fix above could not be told apart from
    deleting the check.
    """
    slugs = slugs_for([faq_page(
        'Do you offer a refund after ninety days?',
        'This page is about column menus and says nothing about refunds.')])
    result(test_a_question_that_is_really_absent_is_still_reported.__name__,
           'faq_answer_not_visible' in slugs,
           f'the check went quiet on a genuine mismatch: {slugs}')


# -------------------------------------------------------------------- images

def test_a_badge_clipping_the_fold_is_not_an_lcp_problem():
    """72px badges 1046px down a 1080px viewport: 34px of them show.

    above_fold is true by geometry the moment one pixel crosses the line.
    Lazy-loading these costs nothing and this fired on 320 pages.
    """
    pages = [page('https://site.test/a', images=[
        image(fold_visible_ratio=0.47, fold_area_share=0.0025)])]
    result(test_a_badge_clipping_the_fold_is_not_an_lcp_problem.__name__,
           'image_lazy_above_fold' not in slugs_for(pages),
           'reported a 34px sliver of a badge as an above-the-fold image')


def test_a_real_hero_is_still_reported():
    """A 638x239 hero fully inside the fold, lazy-loaded. This one costs."""
    pages = [page('https://site.test/a', images=[
        image(fold_visible_ratio=1.0, fold_area_share=0.074)])]
    result(test_a_real_hero_is_still_reported.__name__,
           'image_lazy_above_fold' in slugs_for(pages),
           'the check went quiet on a lazy-loaded hero')


def test_an_unmeasured_crawl_keeps_the_old_behaviour():
    """Crawls recorded before these measurements must not lose the check."""
    pages = [page('https://site.test/a', images=[image()])]
    result(test_an_unmeasured_crawl_keeps_the_old_behaviour.__name__,
           'image_lazy_above_fold' in slugs_for(pages),
           'an older crawl with no fold measurements lost the check')


# ------------------------------------------------------------------- browser

FIXTURE = """<!doctype html>
<html><head><meta charset="utf-8"><title>t</title><style>
  .sticky { position: fixed; bottom: 0; visibility: hidden;
            transition: transform, visibility; }
  .burger { display: none; }
  @media (min-width: 860px) { .burger { display: none; } }
  .orphan { display: none; }
  /* The real pattern from the pre-launch build: one variant per breakpoint,
     so exactly one of the two is on screen at any width and neither is kept
     from a reader. The copy differs only in whitespace, because textContent
     joins words across element boundaries and innerText does not. */
  @media (width >= 861px) { .rv-narrow { display: none; } }
  @media (width <= 860px) { .rv-wide { display: none !important; } }
</style></head><body>
  <main><p>Real copy a reader can see, long enough to be prose and not a
  label, so the walker records it as a visible chunk of text.</p></main>

  <dialog class="exit"><p>WAIT_DIALOG Before you go - do you know we offer a
  free thirty minute consultation? If you have a project in mind we would
  love to talk it through with you, with no obligation at all.</p></dialog>

  <div class="sticky"><p>STICKY_BAR Planning work with us? Talk it through
  with a certified partner on a free thirty minute call, with no obligation
  and a reply inside forty eight hours.</p></div>

  <div class="rv-narrow"><p>Power up your projects with our partner.</p><div>Ready
  to boost your productivity? Try the trial today.</div><span>Try it now</span><em>Partner
  link: we may earn a referral fee on this one.</em></div>

  <div class="rv-wide"><p>Power up your projects with our partner.</p> <div>Ready
  to boost your productivity? Try the trial today.</div> <span>Try it now</span> <em>Partner
  link: we may earn a referral fee on this one.</em></div>

  <div class="orphan"><p>ORPHAN_TEXT This paragraph is hidden with plain
  display:none, sits in no dialog, carries no transition and no animation,
  and nothing on the page will ever reveal it to a reader at all.</p></div>
</body></html>
"""


def test_the_browser_tells_a_closed_dialog_from_buried_text():
    """The real check runs in the page; this drives it there.

    Four blocks over the 120-character threshold: a closed <dialog>, a sticky
    bar held with visibility:hidden and a transition, the narrow half of a
    responsive pair whose wide half is on screen, and one genuinely orphaned
    block. Only the last is content kept from a reader.

    It also pins the traversal order, because the ordering bug is what hid
    the responsive pair: with the parts collected back to front, the block's
    text could not be found in the page's own innerText and the twin went
    unnoticed - so the orphan's text must still START with its marker.
    """
    name = test_the_browser_tells_a_closed_dialog_from_buried_text.__name__
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip(name, 'playwright is not installed')
        return

    import json
    import tempfile
    from src.core.rendered_checks import _VISIBILITY_JS, DEFAULTS

    cfg = dict(DEFAULTS)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'fixture.html')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(FIXTURE)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                pg = browser.new_page(viewport={'width': 1920, 'height': 1080})
                pg.goto('file://' + path)
                observed = pg.evaluate(_VISIBILITY_JS, {
                    'maxElements': cfg['max_elements'],
                    'minHiddenChars': cfg['min_hidden_chars'],
                    'maxHidden': cfg['max_hidden_findings'],
                    'minChunkChars': cfg['min_injected_chars'],
                    'maxChunks': cfg['max_text_chunks'],
                    'maxChunk': cfg['max_snippet_chars'],
                    'maxSnippet': cfg['max_snippet_chars'],
                })
            finally:
                browser.close()

    from src.core.rendered_checks import _hidden_text_findings
    blocks = observed.get('hidden') or []
    findings = _hidden_text_findings({'hidden_text': blocks}, cfg)

    def block_for(marker):
        return next((b for b in blocks if marker in (b.get('text') or '')), None)

    # Assert on the blocks the page reported, not on the finding's JSON: a
    # finding embeds only its first block's snippet, so "the dialog is not in
    # the output" is true even when the dialog was flagged. That mistake made
    # an earlier version of this test pass against the unfixed code.
    dialog = block_for('WAIT_DIALOG')
    sticky = block_for('STICKY_BAR')
    orphan = block_for('ORPHAN_TEXT')
    reported = json.dumps(findings)

    variant = block_for('Power up your projects')
    checks = {
        'a closed <dialog> is not collected at all': dialog is None,
        'the hidden responsive variant is seen to be visible elsewhere':
            variant is None or bool(variant.get('visible_elsewhere')),
        'the responsive variant is not reported':
            'Power up your projects' not in reported,
        # The orphan is no witness for ordering: it holds a single <p>, so
        # reversing the walk cannot change it. The variant has four children,
        # and back to front it starts with "Partner link".
        'prose is read in document order, not back to front':
            variant is not None and (variant.get('text') or '').startswith('Power up'),
        'the sticky bar is marked pending, not hidden':
            sticky is None or str(sticky.get('reason') or '').startswith('pending:'),
        'the orphaned block is still collected': orphan is not None,
        'exactly one block is reported': len(findings) == 1,
        'and it is the orphaned one': 'ORPHAN_TEXT' in reported,
    }
    failures = [why for why, passed in checks.items() if not passed]
    detail = ''
    if failures:
        seen = [f"{(next((m for m in ('WAIT_DIALOG', 'STICKY_BAR', 'ORPHAN_TEXT', 'Power up') if m in (b.get('text') or '')), '?'))}"
                f"={b.get('reason')}/elsewhere={b.get('visible_elsewhere')}" for b in blocks]
        detail = '; '.join(failures) + f' | blocks: {seen}'
    result(name, not failures, detail)


# --------------------------------------------------------------------- scope

def test_a_sitemap_index_cannot_take_the_crawl_off_the_host():
    """The same crawl nearly fetched the live site through its own sitemap.

    A staging build's sitemap carries production URLs. _parse_sitemap followed
    nested <loc> URLs with no host check, and the scope filter never saw them
    because it runs when a URL is queued, not when a sitemap is fetched. The
    owner had asked for the live site to be left alone.
    """
    from src.core.sitemap_parser import SitemapParser

    parser = SitemapParser(session=None, base_domain='127.0.0.1:18263')
    cases = {
        'http://127.0.0.1:18263/sitemap-posts.xml': True,
        'https://127.0.0.1:18263/sitemap-posts.xml': True,   # scheme may differ
        'https://www.client-site.example/sitemap-posts.xml': False,
        'https://client-site.example/sitemap-posts.xml': False,
        '': False,
    }
    wrong = [url for url, allowed in cases.items()
             if parser._same_host(url) is not allowed]

    www = SitemapParser(session=None, base_domain='www.site.test')
    if not www._same_host('https://site.test/sitemap.xml'):
        wrong.append('www and apex should be the same host')

    result(test_a_sitemap_index_cannot_take_the_crawl_off_the_host.__name__,
           not wrong, f'wrong verdict for: {wrong}')


# ------------------------------------------- text that only looks js-injected

SERVED = ('Use the &parameter2 flag when calling the endpoint, and pass it '
          'after the question mark')
SERVED_HTML = ('<html><body><p>Use the &amp;parameter2 flag when calling the '
               'endpoint, and pass it after the question mark</p></body></html>')


def test_an_ampersand_the_page_shows_is_not_injected_text():
    """The rendered chunk comes from the DOM, already decoded once.

    Decoding it again is the whole bug: `&para` is a valid HTML5 entity even
    without its semicolon, so the browser's own `&parameter2` turns into a
    pilcrow that cannot be found in the HTML the server really sent.
    """
    found = text_missing_from_html([SERVED], SERVED_HTML)
    result(test_an_ampersand_the_page_shows_is_not_injected_text.__name__,
           not found, f'reported served text as injected: {found}')


def test_text_that_really_is_injected_is_still_reported():
    """The opposite. Without this, deleting the check would pass the test."""
    injected = ('This whole paragraph was written entirely by JavaScript at '
                'runtime and is nowhere in the served HTML at all')
    found = text_missing_from_html([injected], SERVED_HTML)
    result(test_text_that_really_is_injected_is_still_reported.__name__,
           bool(found), 'missed genuinely injected copy')


def test_the_html_side_is_still_decoded():
    """Only the haystack may be unescaped - and it still must be.

    A page showing a pound sign, an ampersand and an em dash is matching
    rendered characters against `&pound;`, `&amp;` and `&mdash;` in the
    source. Dropping the unescape on both sides would have made every
    entity on the site look like JavaScript wrote it.
    """
    rendered = 'Membership costs \u00a340 & up \u2014 call the number at the bottom of this page'
    html = ('<p>Membership costs &pound;40 &amp; up &mdash; call the number '
            'at the bottom of this page</p>')
    found = text_missing_from_html([rendered], html)
    result(test_the_html_side_is_still_decoded.__name__, not found,
           f'entities in the source no longer match the rendered text: {found}')


def test_an_escaped_tag_is_not_mistaken_for_markup():
    """Tags are stripped before the unescape, never after.

    Unescaping first would turn `&lt;script&gt;` into a real tag and strip
    the words the page was quoting, so a tutorial talking about markup would
    report its own prose as injected.
    """
    rendered = 'Write <script> tags carefully or the parser will quietly eat them for you'
    html = ('<p>Write &lt;script&gt; tags carefully or the parser will quietly '
            'eat them for you</p>')
    found = text_missing_from_html([rendered], html)
    result(test_an_escaped_tag_is_not_mistaken_for_markup.__name__, not found,
           f'escaped tag treated as markup: {found}')


# ------------------------------------------------- crawl 142: de-indexed pages
#
# Crawl 142, 2026-10-29: the same site, frozen and committed. 1108 pages, every
# one a 200, and 78 findings of which 68 described configuration the team had
# got right. Four families, one cause: a page that cannot appear in a search
# result was still being judged as though it would.
#
#     no_structured_data    12 findings, all 12 on noindex pages. f1bcb01 put
#                           the rule in (a de-indexed page is not competing)
#                           and wired it only into the cross-page checks.
#     noindex               16 findings at ERROR. A declared directive is a
#                           fact. The error worth raising is the contradiction
#                           - noindex on a URL the sitemap submits - and
#                           sitemap_url_noindex already raises it.
#     canonical_different   40 findings at WARNING. Author archives
#                           canonicalised to the blog listing, page N to page
#                           N; all 40 targets returned 200 and were
#                           self-canonical. A working consolidation.
#     title_too_short        2 findings, both on noindex pages. Title length is
#                           a search-snippet concern and these have no snippet.

INDEXABLE_SLUGS = ('title_too_short', 'title_too_long', 'meta_description_too_long',
                   'meta_description_too_short', 'no_structured_data')


def detector_issues(row):
    """Every issue_detector finding for one page, as standard issues."""
    detector = IssueDetector()
    detector.detect_issues(row)
    return [as_standard_issue(i) for i in detector.detected_issues]


def detector_slugs(row):
    return [i.get('check') for i in detector_issues(row)]


def severity_of(row, slug):
    for issue in detector_issues(row):
        if issue.get('check') == slug:
            return issue.get('severity') or issue.get('type')
    return None


def listing_page(url='https://site.test/category/product-news/', **extra):
    """A category archive: thin by design, de-indexed on purpose."""
    row = {'url': url, 'status_code': 200, 'content_type': 'text/html',
           'title': 'Product News archive', 'meta_description': 'y' * 140,
           'h1': 'Product News', 'word_count': 400, 'images': [], 'links': [],
           'headings': [], 'main_text': '', 'canonical_url': url}
    row.update(extra)
    return row


def test_a_noindex_page_is_not_asked_for_structured_data():
    """12 of crawl 142's findings. A page out of the index needs no schema."""
    slugs = detector_slugs(listing_page(robots='noindex, follow'))
    result(test_a_noindex_page_is_not_asked_for_structured_data.__name__,
           'no_structured_data' not in slugs,
           f'reported anyway: {[s for s in slugs if "structured" in s]}')


def test_a_page_canonicalising_elsewhere_is_not_asked_either():
    """The other way out of the index: this page has declared itself the copy."""
    slugs = detector_slugs(listing_page(
        'https://site.test/author/rakesh/',
        canonical_url='https://site.test/blog/'))
    result(test_a_page_canonicalising_elsewhere_is_not_asked_either.__name__,
           'no_structured_data' not in slugs,
           f'reported anyway: {[s for s in slugs if "structured" in s]}')


def test_an_indexable_page_still_needs_structured_data():
    """The opposite. Silence here would pass with the check deleted."""
    slugs = detector_slugs(listing_page('https://site.test/blog/post/'))
    result(test_an_indexable_page_still_needs_structured_data.__name__,
           'no_structured_data' in slugs, f'not reported: {slugs}')


def test_robots_none_counts_as_noindex_here_too():
    """`none` is `noindex, nofollow`; a substring test for "noindex" misses it.

    The widened predicate landed in five cross-page modules in f1bcb01 and
    never in issue_detector, so this file alone still read `none` as indexable.
    """
    slugs = detector_slugs(listing_page(robots='none'))
    result(test_robots_none_counts_as_noindex_here_too.__name__,
           'no_structured_data' not in slugs,
           f'reported anyway: {[s for s in slugs if "structured" in s]}')


def test_a_declared_noindex_is_a_fact_not_an_error():
    """16 of crawl 142's findings, at error severity, for working config."""
    severity = severity_of(listing_page(robots='noindex, follow'), 'noindex')
    result(test_a_declared_noindex_is_a_fact_not_an_error.__name__,
           severity == 'info', f'severity is {severity!r}, wanted info')


def test_a_declared_noindex_is_still_reported():
    """The opposite: downgraded, never silenced. An audit must still say so."""
    slugs = detector_slugs(listing_page(robots='noindex, follow'))
    result(test_a_declared_noindex_is_still_reported.__name__,
           'noindex' in slugs, f'silenced: {slugs}')


def test_a_working_consolidation_is_not_a_warning():
    """40 of crawl 142's findings: page N canonicalised to page N, all 200."""
    severity = severity_of(listing_page(
        'https://site.test/author/rakesh/page/10/',
        canonical_url='https://site.test/blog/page/10/'), 'canonical_different')
    result(test_a_working_consolidation_is_not_a_warning.__name__,
           severity == 'info', f'severity is {severity!r}, wanted info')


def test_a_consolidation_is_still_reported():
    """The opposite: still stated, because where a page points is worth knowing."""
    slugs = detector_slugs(listing_page(
        'https://site.test/author/rakesh/page/10/',
        canonical_url='https://site.test/blog/page/10/'))
    result(test_a_consolidation_is_still_reported.__name__,
           'canonical_different' in slugs, f'silenced: {slugs}')


def test_title_length_is_not_judged_without_a_search_result():
    """2 of crawl 142's findings. 23 characters is short only in a snippet."""
    slugs = detector_slugs(listing_page(title='Product News archive',
                                        robots='noindex, follow'))
    result(test_title_length_is_not_judged_without_a_search_result.__name__,
           not [s for s in slugs if s in INDEXABLE_SLUGS],
           f'reported anyway: {[s for s in slugs if s in INDEXABLE_SLUGS]}')


def test_an_indexable_page_still_has_its_title_measured():
    """The opposite, on the same 23-character title."""
    slugs = detector_slugs(listing_page(title='Product News archive'))
    result(test_an_indexable_page_still_has_its_title_measured.__name__,
           'title_too_short' in slugs, f'not reported: {slugs}')


def test_a_noindex_page_with_no_title_is_still_reported():
    """The line between the two kinds of check.

    Length is a snippet concern. A missing title is not: it is the browser tab
    and WCAG 2.4.2, and the page is still served to readers.
    """
    slugs = detector_slugs(listing_page(title='', robots='noindex, follow'))
    result(test_a_noindex_page_with_no_title_is_still_reported.__name__,
           'missing_title' in slugs or 'title_missing' in slugs,
           f'lost the reader-facing fault too: {slugs}')


def test_pixel_width_is_not_measured_on_a_noindex_page():
    """46 description and 12 title info rows, measured against a cut-off
    that a de-indexed page never reaches."""
    wide = 'W' * 120
    slugs = slugs_for([page('https://site.test/category/x/', title=wide,
                            meta_description=wide, robots='noindex, follow')])
    result(test_pixel_width_is_not_measured_on_a_noindex_page.__name__,
           'title_too_wide' not in slugs and 'description_too_wide' not in slugs,
           f'reported anyway: {[s for s in slugs if "wide" in s]}')


def test_pixel_width_is_still_measured_on_an_indexable_page():
    """The opposite, same markup."""
    wide = 'W' * 120
    slugs = slugs_for([page('https://site.test/post/', title=wide,
                            meta_description=wide)])
    result(test_pixel_width_is_still_measured_on_an_indexable_page.__name__,
           'title_too_wide' in slugs and 'description_too_wide' in slugs,
           f'not reported: {[s for s in slugs if "wide" in s]}')


def test_a_canonical_pointing_at_an_error_page_is_an_error():
    """The opposite of downgrading canonical_different.

    canonical_chain, canonical_to_redirect, canonical_to_noindex and
    canonical_cross_domain already cover an unhealthy target. A canonical
    pointing at a 404 was covered by nothing, so the downgrade would have left
    a real fault with no finding at all.
    """
    pages = [page('https://site.test/a/', canonical_url='https://site.test/gone/'),
             page('https://site.test/gone/', status_code=404)]
    slugs = slugs_for(pages)
    result(test_a_canonical_pointing_at_an_error_page_is_an_error.__name__,
           'canonical_to_error' in slugs, f'not reported: {slugs}')


def test_a_canonical_pointing_at_a_healthy_page_is_not():
    """The opposite of that: 200 target, nothing raised."""
    pages = [page('https://site.test/a/', canonical_url='https://site.test/b/'),
             page('https://site.test/b/', canonical_url='https://site.test/b/')]
    slugs = slugs_for(pages)
    result(test_a_canonical_pointing_at_a_healthy_page_is_not.__name__,
           'canonical_to_error' not in slugs, f'reported anyway: {slugs}')


TESTS = (
    test_a_curly_apostrophe_is_not_a_missing_faq_answer,
    test_curly_quotes_and_dashes_too,
    test_a_question_that_is_really_absent_is_still_reported,
    test_a_badge_clipping_the_fold_is_not_an_lcp_problem,
    test_a_real_hero_is_still_reported,
    test_an_unmeasured_crawl_keeps_the_old_behaviour,
    test_the_browser_tells_a_closed_dialog_from_buried_text,
    test_a_sitemap_index_cannot_take_the_crawl_off_the_host,
    test_an_ampersand_the_page_shows_is_not_injected_text,
    test_text_that_really_is_injected_is_still_reported,
    test_the_html_side_is_still_decoded,
    test_an_escaped_tag_is_not_mistaken_for_markup,
    test_a_noindex_page_is_not_asked_for_structured_data,
    test_a_page_canonicalising_elsewhere_is_not_asked_either,
    test_an_indexable_page_still_needs_structured_data,
    test_robots_none_counts_as_noindex_here_too,
    test_a_declared_noindex_is_a_fact_not_an_error,
    test_a_declared_noindex_is_still_reported,
    test_a_working_consolidation_is_not_a_warning,
    test_a_consolidation_is_still_reported,
    test_title_length_is_not_judged_without_a_search_result,
    test_an_indexable_page_still_has_its_title_measured,
    test_a_noindex_page_with_no_title_is_still_reported,
    test_pixel_width_is_not_measured_on_a_noindex_page,
    test_pixel_width_is_still_measured_on_an_indexable_page,
    test_a_canonical_pointing_at_an_error_page_is_an_error,
    test_a_canonical_pointing_at_a_healthy_page_is_not,
)


def main():
    for test in TESTS:
        print(f'\n{test.__name__}:')
        try:
            test()
        except Exception as exc:
            result(test.__name__, False, f'raised {type(exc).__name__}: {exc}')
    print('\n' + '=' * 64)
    print(f'  {len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped')
    if FAILED:
        print('  failed: ' + ', '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    sys.exit(main())
