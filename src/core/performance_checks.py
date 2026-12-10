"""Performance signals the crawl has already measured.

Three facts every page carries home - how long the server took to answer,
what its `Cache-Control` says, and how much it weighs - read back as
findings. Nothing here makes a request; it reports what the fetch recorded.

Split out of `technical_checks.py` when that file crossed 1,000 lines. These
checks share nothing with the rest of it except `emit`, which is passed in,
so the seam is where the coupling already was. `_item` is a three-line
constructor and is copied rather than imported, because importing it would
make the dependency circular - the same reason `sitemap_audit`,
`duplication` and this module each keep their own `_is_noindex`.

The Cache-Control reading is the part to read twice. `no-store` is the only
value that forbids caching outright. `no-cache` and `max-age=0` both ALLOW
caching and ask for a revalidation first, which is the recommended way to
serve HTML that changes - and paired with `must-revalidate` it is a
deliberate policy, not a fault. Treating a bare `max-age=0` as uncacheable
reported all 464 pages of a correctly configured nginx
(`public, max-age=0, must-revalidate`) as unable to be cached.
"""

CATEGORY = 'Technical'

# The only Cache-Control value that stops a page being reused at all.
UNCACHEABLE = ('no-store',)

# Cacheable, but revalidated on every use. Reported only when nothing else in
# the header asks for revalidation, because a bare `max-age=0` is less
# explicit than saying `must-revalidate`.
REVALIDATE_ALWAYS = ('no-cache', 'max-age=0')
REVALIDATE_INTENT = ('must-revalidate', 'proxy-revalidate', 's-maxage')


def _item(url, offending, details, evidence=None, category=CATEGORY):
    return {'url': url, 'offending': str(offending or ''), 'details': details,
            'evidence': evidence or {}, 'category': category}


def _performance_checks(pages, cfg, emit):
    slow_ttfb, uncacheable, heavy_pages, revalidating = [], [], [], []

    for page in pages:
        ttfb = page.get('ttfb')
        if isinstance(ttfb, (int, float)) and ttfb >= cfg['ttfb_warn_ms']:
            severity_note = 'very slow' if ttfb >= cfg['ttfb_error_ms'] else 'slow'
            slow_ttfb.append(_item(
                page['url'], str(int(ttfb)),
                f'The server took {int(ttfb)}ms to send the first byte ({severity_note}).',
                {'found': f'{int(ttfb)}ms', 'expected': f'under {cfg["ttfb_warn_ms"]}ms'}))

        cache = (page.get('cache_control') or '').lower()
        if cache and any(token in cache for token in UNCACHEABLE):
            uncacheable.append(_item(
                page['url'], cache[:80],
                f'This content page cannot be cached at all: Cache-Control: {cache}.',
                {'found': cache[:200],
                 'expected': 'a positive max-age, or revalidation rather than no-store'}))
        elif (cache and any(token in cache for token in REVALIDATE_ALWAYS)
              and not any(token in cache for token in REVALIDATE_INTENT)):
            # Cacheable, but revalidated on every use and without saying so
            # deliberately. Worth a note, not the uncacheable verdict.
            revalidating.append(_item(
                page['url'], cache[:80],
                f'This content page is revalidated on every request: '
                f'Cache-Control: {cache}.',
                {'found': cache[:200],
                 'expected': 'a positive max-age, or must-revalidate to say it is deliberate'}))

        size = page.get('content_length') or page.get('size')
        if isinstance(size, int) and size > cfg['page_weight_warn_bytes']:
            heavy_pages.append(_item(
                page['url'], str(size),
                f'The page weighs {size // 1024} KB.',
                {'found': f'{size // 1024} KB',
                 'expected': f'under {cfg["page_weight_warn_bytes"] // 1024} KB'}))

    emit('slow_ttfb', 'warning', 'Slow Time to First Byte', slow_ttfb,
         '{count} pages are slow to send their first byte.',
         'Cache the response or speed up the server; nothing renders before the first byte.')
    emit('revalidated_every_request', 'info', 'Content Page Revalidated Every Request',
         revalidating,
         '{count} content pages are revalidated on every request.',
         'Give content pages a positive max-age, or say must-revalidate so the '
         'policy reads as deliberate.')
    emit('uncacheable_content', 'info', 'Content Page Cannot Be Cached', uncacheable,
         '{count} content pages forbid caching.',
         'Allow caching for pages that do not change per visitor.')
    emit('page_too_heavy', 'warning', 'Heavy Page', heavy_pages,
         '{count} pages are heavier than the budget.',
         'Trim the payload: images, embedded fonts and scripts dominate page weight.')
