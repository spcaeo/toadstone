# Changelog

Dated entries, newest first. The day-by-day engineering record — including the
wrong turns, which this file leaves out — is [BUILD-LOG.md](BUILD-LOG.md).

## 2026-12-09 — v1.1.0 (build 11)

The first numbered release. It brings in LibreCrawl v2.60–v2.72, closes two
security holes, and removes a long list of false positives found by auditing
real pre-launch builds. Toadstone now shows its release in the status bar,
for example `v1.1.0 · build 11 · Dec 9, 2026 9:56 AM EST`.

**Security**
- **Crawls were readable by people who did not own them.** A guest, or another
  signed-in user, could read, load, archive, resume and delete any crawl, and a
  resume revealed a crawl's size (LibreCrawl #117, #124). One access rule now
  guards every route that takes a crawl id, and a refusal is a plain 404 that
  reveals nothing. The same gap is closed in Toadstone's own fixer, server-log
  and schedule routes.
- **Local mode listened on every network interface.** Local mode turns sign-in
  off and makes every visitor an admin, so anyone on the same network could
  run crawls, delete them and change settings. Run outside Docker, local mode
  now listens on `127.0.0.1` only. Docker is unchanged (`HOST_BINDING` still
  limits the mapped port), and `BIND_HOST` overrides either way.

**Added**
- From LibreCrawl v2.60–v2.72: **WARC web archives** of a crawl (setting,
  download, cleanup), **custom extraction** with CSS or XPath, **n-gram
  analysis**, **crawl comparison**, **list mode**, indexability, link score
  and in-sitemap columns, an **Indexability** filter, table column visibility
  and sorting, optional **Zoho sign-in**, `manage.py`, and a Docker image
  published on every version tag. List mode, extraction results, n-grams and
  comparison are in the API and exports; their screens are not ported yet.
- **Crawl a staging copy without touching the live site.** Three settings,
  each defaulting to the old behaviour, so nothing changes unless you ask:
  - *Follow off-site redirects* (Crawler tab). Off confines the crawl to the
    host it was given; a refused hop is reported as `redirect_left_the_crawl`.
  - *Check External Link Status*. Off sends nothing to other hosts: external
    links are still recorded, without a request.
  - *Trusted CA file* and *Pinned certificate keys* reach an https staging
    server behind a private CA, for both plain fetches and browser rendering.
    Verification is never switched off: a different certificate is refused.
- **Staging-crawl detection.** When nearly every page's canonical names one
  other host at its own path, the six checks that compare those URLs with the
  crawl host are replaced by one info finding, `crawl_host_not_declared_host`,
  instead of thousands of false faults.
- `canonical_to_error` (a canonical pointing at a 4xx or 5xx page) and
  `revalidated_every_request` (`no-cache` / `max-age=0`, described as what it
  is rather than as uncacheable).
- *Max related URLs* setting: a finding that says "304 pages" can now list all
  304, not the first 50.
- The release line, `/api/release`, and `tools/release.py` to stamp a release
  and check that a running install serves the one on disk.

**Fixed: false positives**
- `faq_answer_not_visible` on curly quotes, dashes and ellipses.
- `rendered_hidden_text` on closed `<dialog>` elements, `visibility:hidden`
  transitions, and a block shown at one breakpoint while its twin is shown at
  the other. Its snippets were also printed back to front.
- `image_lazy_above_fold` when a sliver of a small image crossed the fold.
- `modified_date_mismatch` comparing HTTP `Last-Modified` (when the files were
  written, or when a CDN cached them) with the page's own dates, and reading a
  date with no time as midnight. This is the likely cause of the CDN noise in
  issue #2.
- `hreflang_missing_self`, `hreflang_no_return_link` and
  `sitemap_missing_crawled_url` on parameter variants that canonicalise to the
  clean URL.
- Duplicate, templated-title, orphan and weak-page checks counting pages that
  are `noindex` or canonicalised elsewhere. `robots: none` is now read as
  `noindex`. `rel=prev/next` links are no longer treated as boilerplate.
- `no_structured_data` and `title_too_short` on pages that cannot appear in
  search results. `noindex` and `canonical_different` are now info, because
  the real contradictions keep their own errors.
- `ambiguous_anchor` counting two language versions of one page as two
  targets.
- `text_missing_from_html` decoding entities twice.
- `uncacheable_content` on `public, max-age=0, must-revalidate`.
- The accessibility engine could not run on pages with a strict
  Content-Security-Policy. It now runs with the policy in force.

**Fixed: other**
- A nested sitemap could be fetched from another host during a crawl scoped to
  one host.
- Word count included scripts, styles and page chrome.
- Relative `Sitemap:` lines in robots.txt.
- Issue exclusions did not apply to external link targets.
- Large crawls ran out of memory; end-of-crawl link completion could run for
  hours; Save Crawl failed on large crawls.
- The proxy and crawl-delay settings were ignored with JavaScript rendering.
- Self-hosted accounts stuck unverified without email.
- The demo page carried two meta descriptions.

## 2026-10-20 — first public release

**Licence.** Relicensed to the [Elastic License 2.0](LICENSE): source-available,
not OSI open source. Self-host it, modify it, use it on your own and your
clients' sites; you may not offer it to third parties as a hosted service
without a commercial licence. Portions inherited from LibreCrawl remain MIT,
and MIT's sublicensing grant is what permits the relicence.

**Added**
- An **About** tab telling the project's story, with a live panel that reports
  how many distinct checks *your* install has actually seen fire.
- `--port` / `PORT`. The server port was hardcoded to 5000, which on macOS
  belongs to AirPlay Receiver — so `python main.py` could not start on a Mac at
  all, and the two browser test suites had never run outside Docker.
- `tools/coverage_sweep.py` — runs every fixture mode and prints how many
  distinct checks fired. **180**, last run.
- `tools/screenshots.py` — regenerates every image in the README, and refuses
  to write a screenshot whose page contains a personal identifier.
- `tools/generate_checks_doc.py` and [docs/checks.md](docs/checks.md) — 222
  checks, generated from the running app's own catalogue.
- `tools/verify_build_log.py` — fails if any entry the build log ever carried
  has gone missing. It found one that had been deleted eight commits earlier.
- [docs/plugins.md](docs/plugins.md), [SECURITY.md](SECURITY.md),
  [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), issue and PR templates, and a CI
  workflow covering the suites, the browser tests, the coverage floor and the
  build log.

**Changed**
- `LIBRECRAWL_*` environment variables are now `TOADSTONE_*`. **The old names
  still work**, with a test that proves it: an agent runtime's config block is
  written once and never read again.
- One Docker image name (`toadstone:latest`), pinned in `docker-compose.yml`
  rather than derived from whatever the containing folder is called.
- `docker-compose.yml` forwards `ANTHROPIC_API_KEY`, without which the `api`
  agent mode could not work in Docker at all.
- The topbar carries this project's own mark instead of the inherited globe.

**Fixed**
- Every dialog had its body text flush against the left edge while its title
  did not: `.modal-body` was `padding: 0` with a single exception restoring it.
- The command palette's *Why "Toadstone"?* opened `/docs/about-the-name`, a
  route that has never existed. There is now a test that fetches every local
  URL any command opens.
- `Loading\u2026` rendered as literal text in two dropdowns.
- The CI coverage floor was 120 while the harness's own default is 160 — the
  default was raised *from* 120 because 120 passed while every PageSpeed check
  was broken.
- `NOTICE` claimed axe-core was the only copyleft component. `certifi` is
  MPL-2.0 and ships in every install and every image.
- Eight `DEBUG:` prints dumping internals on every export request.
- Four tracked Windows shortcut files, each embedding a stranger's hostname and
  a `D:\` path, shadowing the real `.js` files beside them.

**Known**
- `web/static/js/app.js` is 4,548 lines against the project's own 1,000-line
  rule. Three other files sit just over it. Listed as debt rather than
  quietly exempted.
- A race between the two crawl loops, where a URL discovered as the pool shuts
  down is submitted after shutdown and lost. Recorded as open, not fixed.
- `gsc_canonical_overridden` and the paid link-metrics checks are proven
  against stubbed transports; see BUILD-LOG.md for exactly what that does and
  does not establish.
