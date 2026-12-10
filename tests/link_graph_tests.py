"""Deterministic tests for the internal-link graph.

Runs src/core/link_graph.py against hand-built page and link fixtures, so
every check is pinned down without a crawl, a server or a network:

    python tests/link_graph_tests.py

The fixtures are the crawler's own contracts - page dicts (url, title, h1,
status_code, content_type, is_internal) and link records (source_url,
target_url, anchor_text, placement, in_nav, in_main, in_heading, nofollow).
Fixing them here keeps the checks independent of crawler behaviour, exactly
as tests/sitemap_tests.py does for the sitemap audit.

Every check has a positive case (it fires on the defect) and a negative one
(it stays quiet on the same shape without the defect), because a check that
only ever fires is as useless as one that never does. The last test builds a
2,000-page / 100,000-link graph and times the whole pipeline: the module is
linear by design and this is what says so.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import link_graph  # noqa: E402

BASE = 'https://example.com'

PASSED, FAILED = [], []


def result(name, ok, detail=''):
    (PASSED if ok else FAILED).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail else ''}")


# ---------------------------------------------------------------------------
# fixture builders
# ---------------------------------------------------------------------------

def page(path, title='A page', h1='A page', status=200, **extra):
    """One crawled page dict. `path` is appended to BASE ('/' for home)."""
    data = {
        'url': path if path.startswith('http') else BASE + path,
        'status_code': status,
        'title': title,
        'h1': h1,
        'depth': 0,
        'content_type': 'text/html',
        'is_internal': True,
    }
    data.update(extra)
    return data


def link(source, target, anchor='a descriptive anchor', placement='body',
         in_nav=False, in_main=True, in_heading=False, nofollow=False,
         is_internal=True, rel=None):
    """One link record, defaulting to an editorial body link.

    `rel` is the crawler's own shape: the attribute's tokens, lowercased and
    space-joined (src/core/link_manager.py), so 'nofollow noopener' is two
    tokens and not one string to search.
    """
    return {
        'source_url': source if source.startswith('http') else BASE + source,
        'target_url': target if target.startswith('http') else BASE + target,
        'anchor_text': anchor,
        'is_internal': is_internal,
        'target_status': 200,
        'placement': placement,
        'rel': rel if rel is not None else ('nofollow' if nofollow else ''),
        'nofollow': nofollow,
        'link_target': '',
        'in_nav': in_nav,
        'in_main': in_main,
        'in_heading': in_heading,
    }


def nav_link(source, target, anchor='Services'):
    return link(source, target, anchor, placement='navigation',
                in_nav=True, in_main=False)


def footer_link(source, target, anchor='Privacy'):
    return link(source, target, anchor, placement='footer',
                in_nav=False, in_main=False)


def pager_link(source, target, anchor='Next', rel='next'):
    """A pager link: inside <nav> like the numbered links beside it, but
    carrying rel=prev or rel=next, which only it does."""
    return link(source, target, anchor, placement='navigation',
                in_nav=True, in_main=False, rel=rel)


def alternate_pair(path_a, path_b, **extra):
    """Two pages that declare each other as hreflang alternates.

    locales.build() only forms a group from a MUTUAL declaration, so both
    pages carry the same pair of entries. Each also canonicalises to itself,
    which is what a healthy localised page does - and it keeps the two
    anchor excuses apart in the tests below: the group is real, the
    canonical is the page's own.
    """
    hreflang = [{'lang': 'en-us', 'url': BASE + path_a},
                {'lang': 'en-ca', 'url': BASE + path_b}]
    return [page(path_a, hreflang=hreflang, canonical_url=BASE + path_a, **extra),
            page(path_b, hreflang=hreflang, canonical_url=BASE + path_b, **extra)]


def checks(issues):
    """The check slugs in a list of issues."""
    return [issue['check'] for issue in issues]


def by_check(issues, slug):
    return [issue for issue in issues if issue['check'] == slug]


def graph_of(pages, links, cluster_patterns=None):
    return link_graph.build_graph(pages, links, BASE, cluster_patterns)


# ---------------------------------------------------------------------------
# the graph itself
# ---------------------------------------------------------------------------

def test_graph_keeps_only_crawled_internal_html_pages():
    pages = [page('/'), page('/a'),
             page('/feed.xml', content_type='application/xml'),
             page('https://other.test/x', is_internal=False)]
    graph = graph_of(pages, [link('/', '/a')])

    keys = sorted(graph['nodes'])
    result('test_graph_keeps_only_crawled_internal_html_pages',
           keys == ['example.com/', 'example.com/a'],
           f'nodes={keys}')


def test_edges_exclude_images_and_uncrawled_targets():
    pages = [page('/'), page('/a')]
    links = [
        link('/', '/a'),
        link('/', '/logo.png', anchor='logo', placement='image', in_main=False),
        link('/', '/never-crawled'),
        link('/', 'https://other.test/x', is_internal=False),
    ]
    graph = graph_of(pages, links)

    targets = [edge['target_url'] for edge in graph['edges']]
    result('test_edges_exclude_images_and_uncrawled_targets',
           targets == [BASE + '/a'], f'edges={targets}')


def test_edge_keeps_anchor_nofollow_and_context_flags():
    graph = graph_of([page('/'), page('/a')],
                     [link('/', '/a', anchor='Widget guide', nofollow=True,
                           in_heading=True)])
    edge = graph['edges'][0]
    ok = (edge['anchor_text'] == 'Widget guide' and edge['nofollow'] is True
          and edge['in_main'] is True and edge['in_heading'] is True
          and edge['in_nav'] is False and edge['content'] is True)
    result('test_edge_keeps_anchor_nofollow_and_context_flags', ok, str(edge))


def test_repeat_links_count_once_and_boilerplate_is_separated():
    pages = [page('/'), page('/a')]
    links = [link('/', '/a', anchor='one'), link('/', '/a', anchor='two'),
             nav_link('/', '/a'), footer_link('/', '/a')]
    graph = graph_of(pages, links)
    node = graph['nodes']['example.com/a']

    ok = (len(graph['edges']) == 4 and node['inbound'] == 1
          and node['inbound_content'] == 1
          and graph['nodes']['example.com/']['outbound'] == 1)
    result('test_repeat_links_count_once_and_boilerplate_is_separated', ok,
           f"inbound={node['inbound']} content={node['inbound_content']} "
           f"edges={len(graph['edges'])}")


def test_tracking_params_and_trailing_slash_are_one_node():
    pages = [page('/'), page('/a/')]
    links = [link('/', '/a?utm_source=nav'), link('/', 'http://www.example.com/a')]
    graph = graph_of(pages, links)
    node = graph['nodes'].get('example.com/a')

    ok = (len(graph['nodes']) == 2 and node is not None
          and len(graph['edges']) == 2 and node['inbound'] == 1)
    result('test_tracking_params_and_trailing_slash_are_one_node', ok,
           f"nodes={sorted(graph['nodes'])}")


# ---------------------------------------------------------------------------
# clusters
# ---------------------------------------------------------------------------

def test_default_clusters_come_from_the_first_path_segment():
    pages = [page('/'), page('/about'), page('/blog'), page('/blog/one'),
             page('/blog/two')]
    graph = graph_of(pages, [])
    clusters = {key: node['cluster'] for key, node in graph['nodes'].items()}

    # The hub joins its own section; only the homepage is '/'.
    ok = (clusters['example.com/'] == '/'
          and clusters['example.com/about'] == '/about/'
          and clusters['example.com/blog'] == '/blog/'
          and clusters['example.com/blog/one'] == '/blog/'
          and clusters['example.com/blog/two'] == '/blog/')
    result('test_default_clusters_come_from_the_first_path_segment', ok,
           str(clusters))


def test_cluster_patterns_accept_globs_and_prefixes():
    pages = [page('/'), page('/blog'), page('/blog/one'),
             page('/services'), page('/services/seo'), page('/random')]
    graph = graph_of(pages, [], cluster_patterns={'Blog': '/blog/*',
                                                  'Services': '/services/'})
    clusters = {key: node['cluster'] for key, node in graph['nodes'].items()}

    ok = (clusters['example.com/blog'] == 'Blog'
          and clusters['example.com/blog/one'] == 'Blog'
          and clusters['example.com/services'] == 'Services'
          and clusters['example.com/services/seo'] == 'Services'
          and clusters['example.com/random'] == link_graph.NO_CLUSTER)
    result('test_cluster_patterns_accept_globs_and_prefixes', ok, str(clusters))


def test_cluster_summary_counts_pages_links_depth_and_orphans():
    pages = [page('/'), page('/blog/one'), page('/blog/two'), page('/blog/lost')]
    links = [link('/', '/blog/one'), link('/blog/one', '/blog/two'),
             link('/blog/two', '/blog/one'), nav_link('/', '/blog/lost')]
    graph = graph_of(pages, links)
    link_graph.click_depth(graph, BASE)
    summary = {row['cluster']: row for row in link_graph.cluster_summary(graph)}
    blog = summary['/blog/']

    ok = (sorted(summary) == ['/', '/blog/']
          and blog['pages'] == 3 and blog['links_internal'] == 2
          and blog['links_in'] == 2 and blog['links_out'] == 0
          and blog['orphans'] == 1
          and blog['avg_click_depth'] == round((1 + 2 + 1) / 3, 2))
    result('test_cluster_summary_counts_pages_links_depth_and_orphans', ok,
           str(blog))


# ---------------------------------------------------------------------------
# click depth
# ---------------------------------------------------------------------------

def test_click_depth_counts_nav_edges_but_records_depth_without_nav():
    pages = [page('/'), page('/a'), page('/b'), page('/menu-only')]
    links = [link('/', '/a'), link('/a', '/b'), nav_link('/', '/menu-only')]
    graph = graph_of(pages, links)
    depths = link_graph.click_depth(graph, BASE)
    nodes = graph['nodes']

    ok = (depths[BASE + '/a'] == 1 and depths[BASE + '/b'] == 2
          and depths[BASE + '/menu-only'] == 1
          and nodes['example.com/menu-only']['depth_without_nav'] is None
          and nodes['example.com/b']['depth_without_nav'] == 2)
    result('test_click_depth_counts_nav_edges_but_records_depth_without_nav',
           ok, str(depths))


def test_click_depth_leaves_unreachable_pages_out():
    pages = [page('/'), page('/a'), page('/island'), page('/islet')]
    links = [link('/', '/a'), link('/island', '/islet')]
    graph = graph_of(pages, links)
    depths = link_graph.click_depth(graph, BASE)

    ok = (BASE + '/island' not in depths
          and graph['nodes']['example.com/island']['click_depth'] is None
          and depths[BASE + '/'] == 0)
    result('test_click_depth_leaves_unreachable_pages_out', ok, str(depths))


# ---------------------------------------------------------------------------
# inbound checks: sitemap_only_page, orphan_page, weak_page
# ---------------------------------------------------------------------------

def test_orphan_page_fires_only_when_no_content_link_points_at_it():
    pages = [page('/'), page('/nav-only'), page('/linked')]
    links = [nav_link('/', '/nav-only'), link('/', '/linked')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    orphans = by_check(issues, 'orphan_page')

    ok = (len(orphans) == 1 and orphans[0]['url'] == BASE + '/nav-only'
          and orphans[0]['type'] == 'warning'
          and orphans[0]['category'] == 'Links')
    result('test_orphan_page_fires_only_when_no_content_link_points_at_it', ok,
           str(checks(issues)))


def test_orphan_page_stays_quiet_when_a_body_link_exists():
    pages = [page('/'), page('/a')]
    links = [nav_link('/', '/a'), link('/', '/a', anchor='widget guide')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_orphan_page_stays_quiet_when_a_body_link_exists',
           not by_check(issues, 'orphan_page'), str(checks(issues)))


def test_sitemap_only_page_replaces_orphan_when_nothing_links_at_all():
    pages = [page('/'), page('/a'), page('/unlinked')]
    links = [link('/', '/a')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    only = by_check(issues, 'sitemap_only_page')

    ok = (len(only) == 1 and only[0]['url'] == BASE + '/unlinked'
          and not by_check(issues, 'orphan_page'))
    result('test_sitemap_only_page_replaces_orphan_when_nothing_links_at_all',
           ok, str(checks(issues)))


def test_weak_page_uses_the_threshold_on_content_links():
    pages = [page('/'), page('/a'), page('/b'), page('/c')]
    # /c has two content links in, /b has one.
    links = [link('/', '/a'), link('/', '/b'), link('/', '/c'), link('/a', '/c')]
    issues = link_graph.analyse(graph_of(pages, links))
    weak = sorted(issue['url'] for issue in by_check(issues, 'weak_page'))

    relaxed = link_graph.analyse(graph_of(pages, links),
                                 {'weak_inbound_threshold': 1})
    ok = (weak == [BASE + '/a', BASE + '/b']
          and not by_check(relaxed, 'weak_page'))
    result('test_weak_page_uses_the_threshold_on_content_links', ok,
           f'weak={weak}')


def test_non_200_pages_are_not_reported_as_orphans():
    pages = [page('/'), page('/a'), page('/gone', status=404)]
    issues = link_graph.analyse(graph_of(pages, [link('/', '/a')]),
                                {'weak_inbound_threshold': 1})
    urls = [issue['url'] for issue in issues]

    result('test_non_200_pages_are_not_reported_as_orphans',
           BASE + '/gone' not in urls, str(urls))


def test_weak_page_skips_a_url_that_canonicalises_elsewhere():
    """weak_page asks a page to earn its place in the index.

    A ?service= URL correctly canonicalised to /contact-us/ has resigned
    from the index, so there is no place left for it to earn - six of one
    crawl's weak_page rows were exactly that, all pointing at /contact-us/.
    /thin is the same shape with its own canonical and is still a finding,
    because that is the half of this that must not break.
    """
    contact = BASE + '/contact-us/'
    pages = [page('/'), page('/hub'),
             page('/contact-us/', canonical_url=contact),
             page('/contact-us/?service=apps', canonical_url=contact),
             page('/thin', canonical_url=BASE + '/thin')]
    links = [link('/', '/hub', anchor='the hub'),
             link('/', '/thin', anchor='a thin page'),
             link('/', '/contact-us/', anchor='contact us'),
             link('/hub', '/contact-us/', anchor='get in touch'),
             link('/hub', '/contact-us/?service=apps', anchor='talk to us')]
    issues = link_graph.analyse(graph_of(pages, links))
    weak = sorted(issue['url'] for issue in by_check(issues, 'weak_page'))

    result('test_weak_page_skips_a_url_that_canonicalises_elsewhere',
           weak == [BASE + '/hub', BASE + '/thin'], f'weak={weak}')


def test_orphan_page_skips_a_noindex_page_but_reports_its_indexable_twin():
    """Both pages are reached through the menu and nothing else.

    'Add a link from the body copy of a related page' is the same wrong
    advice on a noindex page as on a canonicalised one: it asks for
    internal links on a page that has left the index deliberately. The twin
    beside it has no such directive and is still an orphan.
    """
    pages = [page('/'), page('/nav-only', robots='noindex, follow'),
             page('/also-nav-only')]
    links = [nav_link('/', '/nav-only'), nav_link('/', '/also-nav-only')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    orphans = sorted(issue['url'] for issue in by_check(issues, 'orphan_page'))

    result('test_orphan_page_skips_a_noindex_page_but_reports_its_indexable_twin',
           orphans == [BASE + '/also-nav-only'], f'orphans={orphans}')


def test_sitemap_only_page_still_reports_an_unlinked_de_indexed_url():
    """The rung the indexability skip deliberately leaves alone.

    This one reports a contradiction rather than a shortage of link equity
    - nothing on the site links to a URL the crawl found anyway - and its
    fix, link to it or drop it from the sitemap, is still right for a
    de-indexed page a sitemap lists. Keeping it also stops a canonical tag,
    which may itself be the mistake, hiding a wholly unlinked page.

    And nothing moves down a rung: a page with no inbound link at all was
    never on the two rungs below, so the skip cannot push one onto them.
    """
    pages = [page('/'), page('/a'),
             page('/orphan-alias', canonical_url=BASE + '/a'),
             page('/orphan-noindex', robots='noindex')]
    issues = link_graph.analyse(graph_of(pages, [link('/', '/a')]),
                                {'weak_inbound_threshold': 1})
    only = sorted(issue['url'] for issue in by_check(issues, 'sitemap_only_page'))

    checks_made = {
        'both unlinked URLs are still reported': (
            only == [BASE + '/orphan-alias', BASE + '/orphan-noindex']),
        'neither lower rung picks them up': (
            not by_check(issues, 'orphan_page')
            and not by_check(issues, 'weak_page')),
    }
    failures = [why for why, passed in checks_made.items() if not passed]
    result('test_sitemap_only_page_still_reports_an_unlinked_de_indexed_url',
           not failures, '; '.join(failures) or f'only={only}')


def test_a_relative_self_canonical_is_not_a_page_canonicalising_away():
    """'/a/' written on /a/ names that same page.

    canonical_url is the href as authored, so a relative one is resolved
    against the page URL before the two are compared. Reading it raw would
    make every page on a relative-canonical site non-indexable and silence
    orphan_page and weak_page across the whole crawl - a far worse failure
    than the false positives this skip exists to remove.
    """
    pages = [page('/'), page('/a', canonical_url='/a/'),
             page('/nav-only', canonical_url='/nav-only/')]
    links = [link('/', '/a'), nav_link('/', '/nav-only')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    orphans = [issue['url'] for issue in by_check(issues, 'orphan_page')]

    result('test_a_relative_self_canonical_is_not_a_page_canonicalising_away',
           orphans == [BASE + '/nav-only'], f'orphans={orphans}')


# ---------------------------------------------------------------------------
# pagination: rel=prev/next is not boilerplate
# ---------------------------------------------------------------------------

def _paginated_blog(with_rel):
    """A /blog/ hub and three numbered pages, as a WordPress-style pager.

    Every page of the list carries every page number, in <nav> - that block
    genuinely repeats and must stay boilerplate. `with_rel` adds the one
    pair of links that does not repeat: rel=next to the page after and
    rel=prev to the page before, at most two inbound per page.
    """
    paths = ['/blog/', '/blog/page/2', '/blog/page/3', '/blog/page/4']
    pages = [page('/')] + [page(path) for path in paths]
    links = [link('/', '/blog/', anchor='the blog')]
    for source in paths:
        for number, target in enumerate(paths, start=1):
            if source != target:
                links.append(nav_link(source, target, anchor=str(number)))
    if with_rel:
        for earlier, later in zip(paths, paths[1:]):
            links.append(pager_link(earlier, later, anchor='Next', rel='next'))
            links.append(pager_link(later, earlier, anchor='Previous', rel='prev'))
    return pages, links


def test_rel_next_lifts_an_interior_paginated_page_out_of_weak_and_orphan():
    """66 of one crawl's weak_page rows were /blog/page/N/.

    The module's own rationale for ignoring boilerplate is that those links
    repeat on every page. A rel=next pointing at page 3 exists on page 2
    and nowhere else, so it does not repeat and cannot inflate a score:
    page 3 has exactly two such links in, next from page 2 and prev from
    page 4, which is the default threshold. First and last pages have one
    and may still report, which is honest - they really are reached less.
    """
    pages, links = _paginated_blog(with_rel=True)
    issues = link_graph.analyse(graph_of(pages, links))
    reported = {issue['url'] for issue in by_check(issues, 'weak_page')} \
        | {issue['url'] for issue in by_check(issues, 'orphan_page')}

    ok = (BASE + '/blog/page/2' not in reported
          and BASE + '/blog/page/3' not in reported)
    result('test_rel_next_lifts_an_interior_paginated_page_out_of_weak_and_orphan',
           ok, f'reported={sorted(reported)}')


def test_a_numbered_pager_with_no_rel_stays_boilerplate():
    """The same pager with the rel attributes taken away, and the findings
    must come back.

    This is the half that has to hold. The site owner's pager lists every
    page number, so that block does repeat across a list's pages; counting
    it as reach is precisely the inflation the boilerplate rule exists to
    stop, and a fix that promoted placement or in_nav rather than the two
    rel tokens would make every page of every list look well linked.
    """
    pages, links = _paginated_blog(with_rel=False)
    graph = graph_of(pages, links)
    issues = link_graph.analyse(graph)
    orphans = sorted(issue['url'] for issue in by_check(issues, 'orphan_page'))

    checks_made = {
        'every numbered page is still an orphan': orphans == [
            BASE + '/blog/page/2', BASE + '/blog/page/3', BASE + '/blog/page/4'],
        'no pager edge counts as reach': all(
            graph['nodes'][key]['inbound_content'] == 0
            for key in ('example.com/blog/page/2', 'example.com/blog/page/3',
                        'example.com/blog/page/4')),
    }
    failures = [why for why, passed in checks_made.items() if not passed]
    result('test_a_numbered_pager_with_no_rel_stays_boilerplate', not failures,
           '; '.join(failures) or f'orphans={orphans}')


def test_only_prev_and_next_rels_escape_boilerplate():
    """rel holds space-separated tokens, so this matches tokens.

    'relation' and 'nexted' contain the words and are not pagination; a
    menu entry carrying rel="nofollow noopener" is still a menu entry; and
    'nofollow next' is a pager link that also happens to be nofollowed.
    """
    pages = [page('/')] + [page(f'/{name}') for name in 'abcdef']
    links = [pager_link('/', '/a', rel='next'),
             pager_link('/', '/b', rel='prev'),
             pager_link('/', '/c', rel='relation'),
             pager_link('/', '/d', rel='nexted'),
             pager_link('/', '/e', rel='nofollow noopener'),
             pager_link('/', '/f', rel='nofollow next')]
    content = {edge['target']: edge['content']
               for edge in graph_of(pages, links)['edges']}
    escaped = sorted(key for key, is_content in content.items() if is_content)

    result('test_only_prev_and_next_rels_escape_boilerplate',
           escaped == ['example.com/a', 'example.com/b', 'example.com/f'],
           f'escaped={escaped}')


def test_a_pager_edge_reaches_a_page_without_becoming_editorial_copy():
    """The promotion is about reach, not about anchor text.

    'Next' is the CMS's word for the link, not a phrase anyone chose to
    describe page 3. Every rel=next on the site carries it and each points
    somewhere different, so letting these edges into the anchor grouping
    would report the pager itself as an ambiguous anchor - a false positive
    created while removing another. They stay out of one_way_pair for the
    same reason: a pager's reciprocity is generated, not editorial.
    """
    pages, links = _paginated_blog(with_rel=True)
    issues = link_graph.analyse(graph_of(pages, links))
    noisy = [issue['check'] for issue in issues
             if issue['check'] in ('ambiguous_anchor', 'generic_anchor',
                                   'inconsistent_anchors', 'one_way_pair')]

    result('test_a_pager_edge_reaches_a_page_without_becoming_editorial_copy',
           not noisy, f'noisy={noisy}')


def test_a_pager_page_is_reachable_without_nav_and_deep_page_is_unchanged():
    """What the promotion does and does not do to click depth.

    deep_page keys on click_depth, which already counted nav edges, so
    which pages it reports cannot change - and does not here. The change is
    to depth_without_nav, and it should change: page 3 of a blog IS
    reachable without the menu, by clicking Next twice, so the detail line
    now says how deep instead of claiming the page cannot be reached at
    all. Without the rel pair there is no content route and it is None.
    """
    pages, links = _paginated_blog(with_rel=True)
    graph = graph_of(pages, links)
    issues = link_graph.analyse(graph)
    bare = graph_of(*_paginated_blog(with_rel=False))
    link_graph.click_depth(bare, BASE)
    node = graph['nodes']['example.com/blog/page/3']

    checks_made = {
        'a content route to page 3 now exists': node['depth_without_nav'] == 3,
        'the nav route is unchanged': node['click_depth'] == 2,
        'deep_page reports nothing either way': not by_check(issues, 'deep_page'),
        'without the rel pair there is no content route': (
            bare['nodes']['example.com/blog/page/3']['depth_without_nav'] is None),
    }
    failures = [why for why, passed in checks_made.items() if not passed]
    result('test_a_pager_page_is_reachable_without_nav_and_deep_page_is_unchanged',
           not failures,
           '; '.join(failures) or f"without_nav={node['depth_without_nav']}")


# ---------------------------------------------------------------------------
# missing_parent_link
# ---------------------------------------------------------------------------

def test_missing_parent_link_fires_when_a_child_ignores_its_hub():
    pages = [page('/'), page('/blog'), page('/blog/post')]
    links = [link('/', '/blog'), link('/', '/blog/post'),
             link('/blog', '/blog/post')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = by_check(issues, 'missing_parent_link')

    ok = (len(found) == 1 and found[0]['url'] == BASE + '/blog/post'
          and found[0]['evidence'].get('expected') == BASE + '/blog')
    result('test_missing_parent_link_fires_when_a_child_ignores_its_hub', ok,
           str([(i['url'], i['evidence']) for i in found]))


def test_missing_parent_link_is_quiet_when_the_child_links_back():
    pages = [page('/'), page('/blog'), page('/blog/post')]
    links = [link('/', '/blog'), link('/', '/blog/post'),
             link('/blog', '/blog/post'),
             link('/blog/post', '/blog', anchor='All blog posts')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_missing_parent_link_is_quiet_when_the_child_links_back',
           not by_check(issues, 'missing_parent_link'), str(checks(issues)))


# ---------------------------------------------------------------------------
# anchor-text checks
# ---------------------------------------------------------------------------

def test_ambiguous_anchor_fires_when_one_phrase_points_two_ways():
    pages = [page('/'), page('/a'), page('/b'), page('/c')]
    links = [link('/', '/a', anchor='mobile app development'),
             link('/', '/b', anchor='mobile app development'),
             link('/', '/c', anchor='cloud migration guide')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = by_check(issues, 'ambiguous_anchor')

    ok = (len(found) == 1
          and found[0]['evidence']['found'] == 'mobile app development'
          and sorted(found[0]['evidence']['related_urls'])
          == [BASE + '/a', BASE + '/b'])
    result('test_ambiguous_anchor_fires_when_one_phrase_points_two_ways', ok,
           str([i['evidence'] for i in found]))


def test_ambiguous_anchor_is_quiet_when_each_phrase_owns_one_url():
    pages = [page('/'), page('/a'), page('/b')]
    links = [link('/', '/a', anchor='mobile app development'),
             link('/b', '/a', anchor='mobile app development'),
             link('/', '/b', anchor='cloud migration guide')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_ambiguous_anchor_is_quiet_when_each_phrase_owns_one_url',
           not by_check(issues, 'ambiguous_anchor'), str(checks(issues)))


def test_ambiguous_anchor_resolves_its_targets_through_the_canonical():
    """Ambiguity is about which PAGE a phrase points at.

    The canonical is what says which page a URL is, so two ?service= URLs
    that both canonicalise to /contact-us/ are one target and the call to
    action pointing at them owns one page, not three.
    """
    contact = BASE + '/contact-us/'
    pages = [page('/'), page('/a'), page('/b'),
             page('/contact-us/', canonical_url=contact),
             page('/contact-us/?service=apps', canonical_url=contact),
             page('/contact-us/?service=cloud', canonical_url=contact)]
    links = [link('/', '/a', anchor='the apps page'),
             link('/', '/b', anchor='the cloud page'),
             link('/', '/contact-us/', anchor='contact us'),
             link('/a', '/contact-us/?service=apps', anchor='talk to our team'),
             link('/b', '/contact-us/?service=cloud', anchor='talk to our team'),
             link('/', '/contact-us/?service=apps', anchor='talk to our team')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_ambiguous_anchor_resolves_its_targets_through_the_canonical',
           not by_check(issues, 'ambiguous_anchor'),
           str([i['evidence'] for i in by_check(issues, 'ambiguous_anchor')]))


def test_ambiguous_anchor_ignores_a_locale_switcher():
    """One text with a different target per source page, by design.

    'View the Canadian site' sits on every page and points at that page's
    own hreflang alternate. The targets differ because the sources do,
    which is the switcher working, not a phrase that has lost its meaning.
    """
    switcher = 'view the Canadian site'
    pages = ([page('/')]
             + alternate_pair('/us/pricing', '/ca/pricing')
             + alternate_pair('/us/guides', '/ca/guides'))
    links = [link('/', '/us/pricing', anchor='US pricing'),
             link('/', '/us/guides', anchor='US guides'),
             link('/', '/ca/pricing', anchor='Canadian pricing'),
             link('/', '/ca/guides', anchor='Canadian guides'),
             link('/us/pricing', '/ca/pricing', anchor=switcher),
             link('/us/guides', '/ca/guides', anchor=switcher)]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_ambiguous_anchor_ignores_a_locale_switcher',
           not by_check(issues, 'ambiguous_anchor'),
           str([i['evidence'] for i in by_check(issues, 'ambiguous_anchor')]))


def test_ambiguous_anchor_still_fires_on_two_unrelated_pages():
    """The narrow half of both anchor fixes, on the same fixture.

    Every target here carries a canonical and sits in an alternate group,
    so both new excuses are in play and neither applies: the canonicals are
    the pages' own and the groups are different. 'Our offer' points at two
    unrelated pages from a source in no group at all, which is the finding.
    """
    pages = ([page('/')]
             + alternate_pair('/us/pricing', '/ca/pricing')
             + alternate_pair('/us/guides', '/ca/guides'))
    links = [link('/', '/ca/pricing', anchor='Canadian pricing'),
             link('/', '/ca/guides', anchor='Canadian guides'),
             link('/', '/us/pricing', anchor='our offer'),
             link('/', '/us/guides', anchor='our offer')]
    found = by_check(link_graph.analyse(graph_of(pages, links),
                                        {'weak_inbound_threshold': 1}),
                     'ambiguous_anchor')

    ok = (len(found) == 1 and found[0]['evidence']['found'] == 'our offer'
          and sorted(found[0]['evidence']['related_urls'])
          == [BASE + '/us/guides', BASE + '/us/pricing'])
    result('test_ambiguous_anchor_still_fires_on_two_unrelated_pages', ok,
           str([i['evidence'] for i in found]))


def test_ambiguous_anchor_joins_a_canonical_target_to_its_locale_group():
    """Two locales of one page, each reached through its own ?service= URL.

    /contact-us/?service=apps canonicalises to /contact-us/ and its /en-us/
    twin to /en-us/contact-us/, and those two contact pages declare each
    other as hreflang alternates - one logical page. So a call to action
    naming each locale's own copy owns one page, not two.

    Resolving the target through the canonical was not enough on its own:
    it stopped at the canonical's key, and two keys in one alternate group
    still counted as two targets. Neither excuse reached this shape alone -
    the ?service= URLs are in no group, and their canonicals are different
    pages - which is why it took a third rung.
    """
    pages = ([page('/'), page('/a'), page('/b')]
             + alternate_pair('/contact-us/', '/en-us/contact-us/')
             + [page('/contact-us/?service=apps',
                     canonical_url=BASE + '/contact-us/'),
                page('/en-us/contact-us/?service=apps',
                     canonical_url=BASE + '/en-us/contact-us/')])
    links = [link('/', '/a', anchor='the apps page'),
             link('/', '/b', anchor='the cloud page'),
             link('/a', '/contact-us/?service=apps', anchor='talk to our team'),
             link('/b', '/en-us/contact-us/?service=apps',
                  anchor='talk to our team')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_ambiguous_anchor_joins_a_canonical_target_to_its_locale_group',
           not by_check(issues, 'ambiguous_anchor'),
           str([i['evidence'] for i in by_check(issues, 'ambiguous_anchor')]))


def test_ambiguous_anchor_still_fires_on_canonicals_in_different_groups():
    """The opposite, on the same shape: two genuinely different targets.

    Both ?service= URLs canonicalise, and both canonicals sit in an
    alternate group, so the new excuse is in play on every target here and
    must not apply - the two groups are two different pages. This is the
    test that fails if the fix ever reaches one rung too far and treats any
    two grouped pages as one.
    """
    pages = ([page('/')]
             + alternate_pair('/us/pricing', '/ca/pricing')
             + alternate_pair('/us/guides', '/ca/guides')
             + [page('/us/pricing?service=apps',
                     canonical_url=BASE + '/us/pricing'),
                page('/us/guides?service=apps',
                     canonical_url=BASE + '/us/guides')])
    links = [link('/', '/ca/pricing', anchor='Canadian pricing'),
             link('/', '/ca/guides', anchor='Canadian guides'),
             link('/', '/us/pricing?service=apps', anchor='our offer'),
             link('/', '/us/guides?service=apps', anchor='our offer')]
    found = by_check(link_graph.analyse(graph_of(pages, links),
                                        {'weak_inbound_threshold': 1}),
                     'ambiguous_anchor')

    ok = (len(found) == 1 and found[0]['evidence']['found'] == 'our offer'
          and sorted(found[0]['evidence']['related_urls'])
          == [BASE + '/us/guides?service=apps',
              BASE + '/us/pricing?service=apps'])
    result('test_ambiguous_anchor_still_fires_on_canonicals_in_different_groups',
           ok, str([i['evidence'] for i in found]))


def _localised_pager():
    """Two paginated listings per locale, plus an author archive over each.

    The archives carry no hreflang of their own - the shape that broke the
    switcher exemption - and each canonicalises to its own locale's listing
    page, which does carry it.
    """
    return ([page('/')]
            + alternate_pair('/blog/page/2', '/en-us/blog/page/2')
            + alternate_pair('/blog/page/3', '/en-us/blog/page/3')
            + [page('/author/sam/page/2', canonical_url=BASE + '/blog/page/2'),
               page('/author/sam/page/3', canonical_url=BASE + '/blog/page/3'),
               page('/en-us/author/sam/page/2',
                    canonical_url=BASE + '/en-us/blog/page/2'),
               page('/en-us/author/sam/page/3',
                    canonical_url=BASE + '/en-us/blog/page/3')])


_PAGER_NAV = [link('/', '/blog/page/2', anchor='blog page two'),
              link('/', '/blog/page/3', anchor='blog page three'),
              link('/', '/en-us/blog/page/2', anchor='US blog page two'),
              link('/', '/en-us/blog/page/3', anchor='US blog page three')]


def test_ambiguous_anchor_ignores_a_switcher_on_a_canonicalised_page():
    """The switcher exemption has to resolve through the canonical too.

    It asks whether source and target are hreflang alternates, and an
    author archive declares no hreflang at all - so on every such page the
    switcher looked like one phrase with a different meaning per source,
    which is the exact false positive the exemption exists to prevent. The
    archive stands in for the listing it canonicalises to, and those
    listings ARE alternates, so the two archives are two views of one page.

    Resolving the TARGET through its canonical (the fix above) cannot reach
    this: the targets here are genuinely different pages. It is the source
    side that has to carry the exemption.
    """
    switcher = 'view the Canadian site'
    links = _PAGER_NAV + [
        link('/en-us/author/sam/page/2', '/author/sam/page/2', anchor=switcher),
        link('/en-us/author/sam/page/3', '/author/sam/page/3', anchor=switcher)]
    issues = link_graph.analyse(graph_of(_localised_pager(), links),
                                {'weak_inbound_threshold': 1})

    result('test_ambiguous_anchor_ignores_a_switcher_on_a_canonicalised_page',
           not by_check(issues, 'ambiguous_anchor'),
           str([i['evidence'] for i in by_check(issues, 'ambiguous_anchor')]))


def test_ambiguous_anchor_still_fires_from_a_source_in_no_group():
    """The opposite, on the same pages and the same two targets.

    Only the source changes: the homepage is in no group and names no
    canonical, so it is not a view of either archive and nothing excuses
    one phrase pointing at both. This is what fails if the source-side
    exemption is ever widened into 'any page that canonicalises'.
    """
    links = _PAGER_NAV + [link('/', '/author/sam/page/2', anchor='our posts'),
                          link('/', '/author/sam/page/3', anchor='our posts')]
    found = by_check(link_graph.analyse(graph_of(_localised_pager(), links),
                                        {'weak_inbound_threshold': 1}),
                     'ambiguous_anchor')

    ok = (len(found) == 1 and found[0]['evidence']['found'] == 'our posts'
          and sorted(found[0]['evidence']['related_urls'])
          == [BASE + '/author/sam/page/2', BASE + '/author/sam/page/3'])
    result('test_ambiguous_anchor_still_fires_from_a_source_in_no_group', ok,
           str([i['evidence'] for i in found]))


def test_inconsistent_anchors_reports_off_topic_anchors():
    pages = [page('/'), page('/a', title='Widget guide', h1='Widget guide'),
             page('/s1'), page('/s2'), page('/s3')]
    links = [link('/', '/a', anchor='pricing plans'),
             link('/s1', '/a', anchor='contact the team'),
             link('/s2', '/a', anchor='company news'),
             link('/s3', '/a', anchor='careers page'),
             link('/', '/s1'), link('/', '/s2'), link('/', '/s3')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = by_check(issues, 'inconsistent_anchors')

    ok = (len(found) == 1 and found[0]['url'] == BASE + '/a'
          and found[0]['evidence']['found'] == '4 off-topic anchors'
          and 'pricing plans' in found[0]['evidence']['snippet'])
    result('test_inconsistent_anchors_reports_off_topic_anchors', ok,
           str([i['evidence'] for i in found]))


def test_inconsistent_anchors_is_quiet_for_varied_on_topic_anchors():
    pages = [page('/'), page('/a', title='Widget guide', h1='Widget guide'),
             page('/s1'), page('/s2'), page('/s3')]
    links = [link('/', '/a', anchor='widget guide'),
             link('/s1', '/a', anchor='the widget handbook'),
             link('/s2', '/a', anchor='everything about widgets'),
             link('/s3', '/a', anchor='guides to choosing one'),
             link('/', '/s1'), link('/', '/s2'), link('/', '/s3')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_inconsistent_anchors_is_quiet_for_varied_on_topic_anchors',
           not by_check(issues, 'inconsistent_anchors'), str(checks(issues)))


def test_inconsistent_anchors_is_quiet_below_the_threshold():
    pages = [page('/'), page('/a', title='Widget guide', h1='Widget guide'),
             page('/s1'), page('/s2')]
    links = [link('/', '/a', anchor='pricing plans'),
             link('/s1', '/a', anchor='contact the team'),
             link('/s2', '/a', anchor='widget reference manual'),
             link('/', '/s1'), link('/', '/s2')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_inconsistent_anchors_is_quiet_below_the_threshold',
           not by_check(issues, 'inconsistent_anchors'), str(checks(issues)))


def test_generic_anchor_catches_click_here_and_bare_urls():
    pages = [page('/'), page('/a'), page('/b'), page('/c')]
    links = [link('/', '/a', anchor='Click here'),
             link('/', '/b', anchor='https://example.com/b'),
             link('/', '/c', anchor='Widget sizing guide')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = sorted(issue['evidence']['found']
                   for issue in by_check(issues, 'generic_anchor'))

    result('test_generic_anchor_catches_click_here_and_bare_urls',
           found == ['click here', 'https://example.com/b'], str(found))


def test_generic_anchor_ignores_boilerplate_and_descriptive_text():
    pages = [page('/'), page('/a'), page('/b')]
    links = [nav_link('/', '/a', anchor='More'),
             footer_link('/', '/b', anchor='Read more'),
             link('/', '/a', anchor='Widget sizing guide'),
             link('/', '/b', anchor='Cloud migration checklist')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_generic_anchor_ignores_boilerplate_and_descriptive_text',
           not by_check(issues, 'generic_anchor'), str(checks(issues)))


def test_self_cannibalising_anchor_fires_on_the_pages_own_keyword():
    pages = [page('/'),
             page('/healthcare-app-development', h1='Healthcare App Development'),
             page('/contact', h1='Contact Us')]
    links = [link('/', '/healthcare-app-development', anchor='healthcare work'),
             link('/', '/contact', anchor='talk to the team'),
             link('/healthcare-app-development', '/contact',
                  anchor='Healthcare app development quote')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = by_check(issues, 'self_cannibalising_anchor')

    ok = (len(found) == 1
          and found[0]['url'] == BASE + '/healthcare-app-development'
          and found[0]['evidence']['expected'] == 'healthcare app development'
          and found[0]['evidence']['related_urls'] == [BASE + '/contact'])
    result('test_self_cannibalising_anchor_fires_on_the_pages_own_keyword', ok,
           str([i['evidence'] for i in found]))


def test_self_cannibalising_anchor_is_quiet_for_other_phrases():
    pages = [page('/'),
             page('/healthcare-app-development', h1='Healthcare App Development'),
             page('/contact', h1='Contact Us')]
    links = [link('/', '/healthcare-app-development', anchor='healthcare work'),
             link('/', '/contact', anchor='talk to the team'),
             link('/healthcare-app-development', '/contact',
                  anchor='book a discovery call')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_self_cannibalising_anchor_is_quiet_for_other_phrases',
           not by_check(issues, 'self_cannibalising_anchor'), str(checks(issues)))


def test_main_keyword_uses_h1_then_title_and_rejects_labels_and_sentences():
    from_h1 = link_graph.main_keyword({'h1': 'Healthcare App Development',
                                       'title': 'Ignored | Brand'})
    from_title = link_graph.main_keyword(
        {'h1': '', 'title': 'Custom CRM Software | Space-O Technologies'})
    label = link_graph.main_keyword({'h1': 'Contact', 'title': ''})
    sentence = link_graph.main_keyword(
        {'h1': 'Everything your growing clinic needs to know before choosing '
               'a custom mobile platform', 'title': ''})

    ok = (from_h1 == ('healthcare', 'app', 'development')
          and from_title == ('custom', 'crm', 'software')
          and label == () and sentence == ())
    result('test_main_keyword_uses_h1_then_title_and_rejects_labels_and_sentences',
           ok, f'{from_h1} {from_title} {label} {sentence}')


# ---------------------------------------------------------------------------
# depth and reciprocity
# ---------------------------------------------------------------------------

def test_deep_page_fires_past_the_configured_depth():
    pages = [page('/')] + [page(f'/step{n}') for n in range(1, 6)]
    links = [link('/', '/step1')] + [link(f'/step{n}', f'/step{n + 1}')
                                     for n in range(1, 5)]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    deep = [issue['url'] for issue in by_check(issues, 'deep_page')]

    shallow = link_graph.analyse(graph_of(pages, links),
                                 {'weak_inbound_threshold': 1,
                                  'max_click_depth': 10})
    ok = deep == [BASE + '/step5'] and not by_check(shallow, 'deep_page')
    result('test_deep_page_fires_past_the_configured_depth', ok, str(deep))


def test_one_way_pair_fires_inside_a_cluster_only():
    pages = [page('/'), page('/blog/x'), page('/blog/y'), page('/svc/z')]
    links = [link('/', '/blog/x'), link('/', '/blog/y'), link('/', '/svc/z'),
             link('/blog/x', '/blog/y', anchor='the widget essay'),
             link('/blog/x', '/svc/z', anchor='our widget service')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    found = by_check(issues, 'one_way_pair')

    ok = (len(found) == 1 and found[0]['url'] == BASE + '/blog/x'
          and found[0]['evidence']['related_urls'] == [BASE + '/blog/y'])
    result('test_one_way_pair_fires_inside_a_cluster_only', ok,
           str([(i['url'], i['evidence']) for i in found]))


def test_one_way_pair_is_quiet_when_the_link_is_returned():
    pages = [page('/'), page('/blog/x'), page('/blog/y')]
    links = [link('/', '/blog/x'), link('/', '/blog/y'),
             link('/blog/x', '/blog/y', anchor='the widget essay'),
             link('/blog/y', '/blog/x', anchor='the gadget essay')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})

    result('test_one_way_pair_is_quiet_when_the_link_is_returned',
           not by_check(issues, 'one_way_pair'), str(checks(issues)))


# ---------------------------------------------------------------------------
# grouping, configuration and export
# ---------------------------------------------------------------------------

def test_findings_above_five_urls_collapse_into_one_grouped_issue():
    pages = [page('/')] + [page(f'/nav{n}') for n in range(6)]
    links = [nav_link('/', f'/nav{n}') for n in range(6)]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    orphans = by_check(issues, 'orphan_page')

    ok = (len(orphans) == 1 and orphans[0]['url'] == BASE
          and orphans[0]['evidence']['found'] == '6'
          and len(orphans[0]['evidence']['related_urls']) == 6)
    result('test_findings_above_five_urls_collapse_into_one_grouped_issue', ok,
           str(orphans and orphans[0]['evidence']))


def test_five_urls_stay_as_individual_issues():
    pages = [page('/')] + [page(f'/nav{n}') for n in range(5)]
    links = [nav_link('/', f'/nav{n}') for n in range(5)]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1})
    orphans = by_check(issues, 'orphan_page')

    ok = (len(orphans) == 5
          and sorted(i['url'] for i in orphans)
          == sorted(BASE + f'/nav{n}' for n in range(5)))
    result('test_five_urls_stay_as_individual_issues', ok,
           str(len(orphans)))


def test_the_related_url_cap_is_honoured_and_configurable():
    """A grouped finding names as many URLs as the crawl was configured to keep.

    The cap is the whole of what the user can see: the pages behind a grouped
    finding are not recoverable afterwards, because the crawl's page records
    live only in memory while it runs. 120 orphans with the default cap is a
    finding that names 50 of them and loses 70.

    So this asserts the length both ways. The default half of it is as
    important as the raised half - a default that drifted upward would enlarge
    every stored issue on every existing install.
    """
    pages = [page('/')] + [page(f'/nav{n}') for n in range(120)]
    links = [nav_link('/', f'/nav{n}') for n in range(120)]
    graph = graph_of(pages, links)

    capped = by_check(link_graph.analyse(graph, {'weak_inbound_threshold': 1}),
                      'orphan_page')
    raised = by_check(link_graph.analyse(graph, {'weak_inbound_threshold': 1,
                                                 'max_related_urls': 500}),
                      'orphan_page')

    checks = {
        'the default names 50 of the 120': (
            len(capped) == 1 and len(capped[0]['evidence']['related_urls']) == 50),
        'a raised cap names all 120': (
            len(raised) == 1 and len(raised[0]['evidence']['related_urls']) == 120),
        'the count is 120 either way': (
            capped and raised
            and capped[0]['evidence']['found'] == raised[0]['evidence']['found'] == '120'),
    }
    failures = [why for why, passed in checks.items() if not passed]
    result('test_the_related_url_cap_is_honoured_and_configurable', not failures,
           '; '.join(failures))


def test_skip_checks_leaves_a_check_out():
    pages = [page('/'), page('/nav-only')]
    links = [nav_link('/', '/nav-only')]
    issues = link_graph.analyse(graph_of(pages, links),
                                {'weak_inbound_threshold': 1,
                                 'skip_checks': ['orphan_page']})

    result('test_skip_checks_leaves_a_check_out',
           not by_check(issues, 'orphan_page'), str(checks(issues)))


def test_json_export_carries_nodes_and_edges():
    pages = [page('/', title='Home'), page('/blog/one', title='One')]
    links = [link('/', '/blog/one', anchor='the first post')]
    graph = graph_of(pages, links)
    link_graph.click_depth(graph, BASE)
    data = json.loads(link_graph.export(graph, 'json'))

    node = [n for n in data['nodes'] if n['url'].endswith('/blog/one')][0]
    edge = data['edges'][0]
    ok = (data['base_url'] == BASE and len(data['nodes']) == 2
          and node['title'] == 'One' and node['cluster'] == '/blog/'
          and node['inbound'] == 1 and node['outbound'] == 0
          and node['click_depth'] == 1 and node['status_code'] == 200
          and edge['anchor_text'] == 'the first post'
          and edge['source_url'] == BASE + '/' and edge['nofollow'] is False)
    result('test_json_export_carries_nodes_and_edges', ok,
           json.dumps({'node': node, 'edge': edge}))


def test_csv_export_returns_two_tables_with_headers():
    pages = [page('/', title='Home'), page('/blog/one', title='One')]
    links = [link('/', '/blog/one', anchor='the first post')]
    graph = graph_of(pages, links)
    link_graph.click_depth(graph, BASE)
    nodes_csv, edges_csv = link_graph.export(graph, 'csv')

    node_lines = nodes_csv.strip().split('\n')
    edge_lines = edges_csv.strip().split('\n')
    ok = (node_lines[0] == ','.join(link_graph.NODE_FIELDS)
          and len(node_lines) == 3
          and edge_lines[0] == ','.join(link_graph.EDGE_FIELDS)
          and len(edge_lines) == 2
          and 'the first post' in edge_lines[1]
          and node_lines[1].startswith(BASE + '/,Home,/,'))
    result('test_csv_export_returns_two_tables_with_headers', ok,
           f'{node_lines[:2]} | {edge_lines}')


def test_export_rejects_an_unknown_format():
    graph = graph_of([page('/')], [])
    try:
        link_graph.export(graph, 'graphml')
        ok, detail = False, 'no ValueError raised'
    except ValueError as exc:
        ok, detail = True, str(exc)
    result('test_export_rejects_an_unknown_format', ok, detail)


def test_an_empty_crawl_produces_no_issues_and_empty_exports():
    graph = graph_of([], [])
    issues = link_graph.analyse(graph)
    nodes_csv, edges_csv = link_graph.export(graph, 'csv')

    ok = (issues == [] and link_graph.cluster_summary(graph) == []
          and nodes_csv.strip() == ','.join(link_graph.NODE_FIELDS)
          and edges_csv.strip() == ','.join(link_graph.EDGE_FIELDS))
    result('test_an_empty_crawl_produces_no_issues_and_empty_exports', ok,
           str(issues))


# ---------------------------------------------------------------------------
# performance guard
# ---------------------------------------------------------------------------

def test_a_2000_page_100k_link_graph_is_analysed_in_seconds():
    """The whole pipeline on a mid-size site, timed.

    2,000 pages across 20 clusters, 50 outbound links each = 100,000 links.
    Everything in the module is linear, so this must finish in well under a
    few seconds; a quadratic pass would take minutes here and the crawler
    would appear to hang at the end of every crawl.
    """
    page_count, per_page = 2000, 50
    pages = [page('/', title='Home', h1='Widget Company')]
    for n in range(page_count):
        pages.append(page(f'/c{n % 20}/page-{n}', title=f'Page {n}',
                          h1=f'Widget Model {n}'))

    links = [link('/', f'/c{n % 20}/page-{n}', anchor=f'model {n} overview')
             for n in range(0, page_count, 10)]
    for n in range(page_count):
        source = f'/c{n % 20}/page-{n}'
        for step in range(per_page):
            target = (n * 7 + step * 13 + 1) % page_count
            links.append(link(source, f'/c{target % 20}/page-{target}',
                              anchor=f'topic {step} of model {target}'))

    started = time.perf_counter()
    graph = link_graph.build_graph(pages, links, BASE)
    built = time.perf_counter() - started

    started = time.perf_counter()
    link_graph.click_depth(graph, BASE)
    walked = time.perf_counter() - started

    started = time.perf_counter()
    issues = link_graph.analyse(graph)
    analysed = time.perf_counter() - started

    started = time.perf_counter()
    summary = link_graph.cluster_summary(graph)
    link_graph.export(graph, 'json')
    link_graph.export(graph, 'csv')
    exported = time.perf_counter() - started

    total = built + walked + analysed + exported
    fired = sorted(set(checks(issues)))
    detail = (f'{len(graph["nodes"])} nodes, {len(graph["edges"])} edges, '
              f'{len(issues)} issues {fired}, {len(summary)} clusters | '
              f'build {built:.2f}s, depth {walked:.3f}s, '
              f'analyse {analysed:.2f}s, export {exported:.2f}s, '
              f'total {total:.2f}s')

    # The checks really ran on this graph rather than bailing out early:
    # thousands of in-cluster links are never reciprocated, which collapses
    # into one grouped issue. Every target collects dozens of anchors, but
    # they all name its model, so the anchor check stays quiet.
    ok = (len(graph['nodes']) == page_count + 1
          and len(graph['edges']) == len(links)
          and fired == ['one_way_pair']
          and analysed < 5.0 and total < 20.0)
    result('test_a_2000_page_100k_link_graph_is_analysed_in_seconds', ok, detail)


TESTS = (
    test_graph_keeps_only_crawled_internal_html_pages,
    test_edges_exclude_images_and_uncrawled_targets,
    test_edge_keeps_anchor_nofollow_and_context_flags,
    test_repeat_links_count_once_and_boilerplate_is_separated,
    test_tracking_params_and_trailing_slash_are_one_node,
    test_default_clusters_come_from_the_first_path_segment,
    test_cluster_patterns_accept_globs_and_prefixes,
    test_cluster_summary_counts_pages_links_depth_and_orphans,
    test_click_depth_counts_nav_edges_but_records_depth_without_nav,
    test_click_depth_leaves_unreachable_pages_out,
    test_orphan_page_fires_only_when_no_content_link_points_at_it,
    test_orphan_page_stays_quiet_when_a_body_link_exists,
    test_sitemap_only_page_replaces_orphan_when_nothing_links_at_all,
    test_weak_page_uses_the_threshold_on_content_links,
    test_non_200_pages_are_not_reported_as_orphans,
    test_weak_page_skips_a_url_that_canonicalises_elsewhere,
    test_orphan_page_skips_a_noindex_page_but_reports_its_indexable_twin,
    test_sitemap_only_page_still_reports_an_unlinked_de_indexed_url,
    test_a_relative_self_canonical_is_not_a_page_canonicalising_away,
    test_rel_next_lifts_an_interior_paginated_page_out_of_weak_and_orphan,
    test_a_numbered_pager_with_no_rel_stays_boilerplate,
    test_only_prev_and_next_rels_escape_boilerplate,
    test_a_pager_edge_reaches_a_page_without_becoming_editorial_copy,
    test_a_pager_page_is_reachable_without_nav_and_deep_page_is_unchanged,
    test_missing_parent_link_fires_when_a_child_ignores_its_hub,
    test_missing_parent_link_is_quiet_when_the_child_links_back,
    test_ambiguous_anchor_fires_when_one_phrase_points_two_ways,
    test_ambiguous_anchor_is_quiet_when_each_phrase_owns_one_url,
    test_ambiguous_anchor_resolves_its_targets_through_the_canonical,
    test_ambiguous_anchor_ignores_a_locale_switcher,
    test_ambiguous_anchor_still_fires_on_two_unrelated_pages,
    test_ambiguous_anchor_joins_a_canonical_target_to_its_locale_group,
    test_ambiguous_anchor_still_fires_on_canonicals_in_different_groups,
    test_ambiguous_anchor_ignores_a_switcher_on_a_canonicalised_page,
    test_ambiguous_anchor_still_fires_from_a_source_in_no_group,
    test_inconsistent_anchors_reports_off_topic_anchors,
    test_inconsistent_anchors_is_quiet_for_varied_on_topic_anchors,
    test_inconsistent_anchors_is_quiet_below_the_threshold,
    test_generic_anchor_catches_click_here_and_bare_urls,
    test_generic_anchor_ignores_boilerplate_and_descriptive_text,
    test_self_cannibalising_anchor_fires_on_the_pages_own_keyword,
    test_self_cannibalising_anchor_is_quiet_for_other_phrases,
    test_main_keyword_uses_h1_then_title_and_rejects_labels_and_sentences,
    test_deep_page_fires_past_the_configured_depth,
    test_one_way_pair_fires_inside_a_cluster_only,
    test_one_way_pair_is_quiet_when_the_link_is_returned,
    test_findings_above_five_urls_collapse_into_one_grouped_issue,
    test_five_urls_stay_as_individual_issues,
    test_the_related_url_cap_is_honoured_and_configurable,
    test_skip_checks_leaves_a_check_out,
    test_json_export_carries_nodes_and_edges,
    test_csv_export_returns_two_tables_with_headers,
    test_export_rejects_an_unknown_format,
    test_an_empty_crawl_produces_no_issues_and_empty_exports,
    test_a_2000_page_100k_link_graph_is_analysed_in_seconds,
)


def main():
    for test in TESTS:
        print(f'\n{test.__name__}:')
        try:
            test()
        except Exception as exc:  # a raised test is a failed test
            result(test.__name__, False, f'raised {type(exc).__name__}: {exc}')

    print('\n' + '=' * 64)
    print(f'  {len(PASSED)} passed, {len(FAILED)} failed')
    if FAILED:
        print('  failed: ' + ', '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    sys.exit(main())
