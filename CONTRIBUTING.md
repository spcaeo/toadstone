# Contributing

Toadstone has one unusual rule, and it is the reason the project is worth
contributing to: **a check is not finished until it has been seen firing in a
real crawl.** Everything below follows from that.

## The short version

```bash
git clone https://github.com/spcaeo/toadstone
cd toadstone
pip install -r requirements.txt
playwright install chromium
python main.py --local --port 5057       # http://localhost:5057
python tests/fixture_tests.py            # any suite is a plain script
```

No framework, no runner, no config. Every suite in `tests/` is a Python script
that prints `PASS` / `FAIL` per behaviour and exits non-zero if anything failed.

## What makes a change landable

1. **A test that fails before your change and passes after.** Not a test that
   agrees with the code — those are free and prove nothing. See
   `tests/google_tests.py` for the pattern: it drives its assertions from
   Google's published Discovery documents rather than from what we remember the
   API looking like, because code and its tests written from the same memory
   agree with each other and are both wrong.
2. **A new check must fire in `tests/coverage_site.py`.** That harness serves a
   deliberately broken site, crawls it with the real crawler and records which
   check slugs actually appear. A check that cannot be made to fire there is a
   check nobody can trust. If it genuinely cannot fire without a credential,
   stub the *transport only* — leave the parsers and the finding logic running
   as real code — and say so in the pull request.
3. **Prove a safeguard against something known to be broken.** If you add a
   guard, break the thing it guards and show it failing. A safeguard tested
   only against a healthy build is a safeguard nobody has tested.
4. **No new file over 1,000 lines**, Python or JavaScript — split it instead.
   **Eleven files are over it today** and are counted as debt rather than
   quietly exempted:

   | file | lines |
   |---|---|
   | `web/static/js/app.js` | 4,562 |
   | `tests/fixture_tests.py` | 2,357 |
   | `tests/link_graph_tests.py` | 1,318 |
   | `web/static/js/settings.js` | 1,167 |
   | `tests/coverage_site.py` | 1,163 |
   | `src/crawler.py` | 1,144 |
   | `src/core/link_graph.py` | 1,115 |
   | `src/core/rendered_checks.py` | 1,070 |
   | `tests/google_connect_tests.py` | 1,041 |
   | `src/core/technical_checks.py` | 1,035 |
   | `main.py` | 1,008 |

   The three new rows, and most of the growth in the others, came in with
   the LibreCrawl v2.60–v2.72 merge of 2026-12-09, which added upstream's
   features to files that were already near the line.

   `src/core/technical_checks.py` was a ninth entry for about an hour. A
   cache-control fix took it to 1,025, so the three performance checks moved
   to `src/core/performance_checks.py` and it came back to 952 - the first
   change in this run to make one of these files smaller instead of adding a
   row. That is the standard the next change to any of them should meet.

   It is now at **998** after the crawl-142 false-positive work, which is two
   lines of headroom and should be read as none: the next addition to it needs
   to take something out first. `_canonical_checks` and the heading block are
   the two obvious extractions.

   `link_graph.py` then grew by 50 and its suite by 140, for the two anchor
   false positives of 2026-10-29, and that is a debt taken on knowingly
   rather than an exemption: the change had to land before the next audit
   crawl, and the anchor checks (`_check_anchors` and the three helpers
   around page identity, about 180 lines) are the extraction that pays it
   back. Splitting it is the open proposal; growing it again before that is
   not.

   Making one of them smaller is a welcome pull request; making one of them
   bigger needs an argument.

   This list has now gone stale three times in two days, each time because a
   change grew a file and updated the prose around it instead of the number.
   It said four when there were five, then five when there were eight. The
   three newest entries - `link_graph.py`, `link_graph_tests.py` and
   `settings.js` - all crossed the line during the false-positive work of
   2026-10-28/29, which is the honest reason to read this as a standing debt
   rather than a historical note. **Regenerate the numbers, do not retype
   them:**

   ```bash
   for f in $(git ls-files '*.py' '*.js'); do
     l=$(wc -l < "$f"); [ "$l" -gt 1000 ] && printf '%s %s\n' "$l" "$f"
   done | sort -rn
   ```

5. **The full suite passes.** 44 suites; the 42 that need no server carry
   2,159 assertions (counted, not remembered - the figure here was 67 short
   of the real one for long enough to be worth saying so):

   ```bash
   failed=""
   for t in tests/*_tests.py; do
     case "$t" in tests/palette_tests.py|tests/router_tests.py) continue ;; esac
     python "$t" || failed="$failed $t"
   done
   [ -z "$failed" ] || { echo "FAILED:$failed"; exit 1; }
   ```

   The two skipped suites drive a real browser and need the app running, so
   they get their own run — and the loop above exits non-zero rather than
   echoing a failure and returning success, which is what it used to do:

   ```bash
   python main.py --local --port 5057 &
   TOADSTONE_URL=http://127.0.0.1:5057 python tests/palette_tests.py
   TOADSTONE_URL=http://127.0.0.1:5057 python tests/router_tests.py
   ```

## Releasing

Every upload of changed code goes out under a new number, stamped before it
goes up, and the status bar shows it. The public repository is a snapshot of
the working branch, not its history, and never carries private names.

```bash
python tools/release.py bump minor      # or patch / major; `build` for same version
# ... commit release.json and the CHANGELOG entry ...
# copy the tree into the public branch's worktree, then:
python tools/release_scrub.py <public-worktree>   # rewrites, then refuses on any leak
# run the suites there, commit, tag v<version>, push branch and tag
python tools/release.py check http://127.0.0.1:5057   # a running install serves it
```

`release_scrub.py` reads the names to rewrite from
`~/.toadstone/release-scrub.txt`, outside the repository, and always refuses
private LAN addresses, home-folder paths and anything shaped like a key.
Pushing a `v*` tag publishes the Docker image.

## Style

Match the file you are editing. Beyond that: name things after what they are
for rather than what they are made of, comment the *why* and never the *what*,
and prefer a plain function to a clever one. Error messages are read by people
having a bad day — say what happened and what to do next.

## Reporting a bug

The useful ones include the URL or page that triggered it (or the HTML, which
does not change under you), what you expected, what happened, and the crawl
settings. If it is a false positive from a check, the finding's `check` slug and
its `evidence` block is the whole report.

**Do not open a public issue for a security problem** — see
[SECURITY.md](SECURITY.md).

## Pull requests

One thing per pull request. Say what changed and what you did to convince
yourself it works; "the suite passes" is necessary and is not that. If you found
something you did not fix, write it down in the PR rather than leaving it for
someone to rediscover.

## Licensing of contributions

This section used to say "your contribution is licensed on the same terms",
which does not work and is worth explaining rather than quietly fixing. The
Elastic License 2.0 is granted *by a named licensor* — Space-O Technologies.
You cannot grant a licence under which somebody else is the licensor. You can
only license your own copyright **to** someone, and that is what is needed here,
because this project sells a commercial exception and cannot sell what it does
not hold.

So, plainly. **By opening a pull request you grant Space-O Technologies a
perpetual, worldwide, non-exclusive, royalty-free, irrevocable licence to use,
reproduce, modify, distribute and sublicense your contribution, under the
Elastic License 2.0 and under any other terms, including commercial terms.**

In return, and so this is not a one-way street:

- **You keep your copyright.** This is a licence, not an assignment. Nothing
  stops you using your own contribution anywhere else, under any terms.
- **Your contribution ships under ELv2 like everything else**, so every user of
  this project gets it on the same terms you got the rest.
- If the project is ever relicensed, the grant above is what makes that
  possible without hunting down every contributor — which is the honest reason
  it is worded this way.

You also confirm that the contribution is yours to give: that you wrote it, or
have the right to submit it, and that if you are contributing on behalf of an
employer you are permitted to. If you cannot agree to that, say so in the pull
request rather than not contributing — a patch we can only take as a bug report
is still worth having.

## Upstream

Toadstone is a fork of [LibreCrawl](https://librecrawl.com) by Phiality. If your
change is a general crawler improvement rather than something specific to what
this fork adds, upstream will serve more people — send it there first.
