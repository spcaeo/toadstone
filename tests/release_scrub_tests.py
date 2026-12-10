"""tools/release_scrub.py rewrites private names and refuses what it cannot.

Every case uses made-up names and a throwaway rules file, so the test says
nothing about which names a real install keeps private.
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import release_scrub  # noqa: E402

failed = 0
count = 0


def check(name, got, want):
    global failed, count
    count += 1
    ok = got == want
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name} - {got!r}" + ('' if ok else f' (want {want!r})'))


with tempfile.TemporaryDirectory() as tmp:
    rules_path = os.path.join(tmp, 'rules.txt')
    open(rules_path, 'w').write('# comment\nwww\\.acme-client\\.test => www.client-site.example\n'
                                'acme-client => client-site\n')
    rules = release_scrub.load_rules(rules_path)
    check('rules load, comments skipped', len(rules), 2)

    copy = os.path.join(tmp, 'copy')
    os.makedirs(os.path.join(copy, 'src'))
    open(os.path.join(copy, 'LOG.md'), 'w').write('Crawled www.ACME-client.test and acme-client again.\n')
    open(os.path.join(copy, 'src', 'ok.py'), 'w').write('print("nothing private")\n')
    open(os.path.join(copy, 'blob.bin'), 'wb').write(b'\0acme-client')

    check('only the file holding a name is rewritten', release_scrub.scrub(copy, rules), ['LOG.md'])
    check('names are replaced whatever their case',
          open(os.path.join(copy, 'LOG.md')).read(),
          'Crawled www.client-site.example and client-site again.\n')
    check('a scrubbed copy passes', release_scrub.leaks(copy, rules), [])

    open(os.path.join(copy, 'notes.md'), 'w').write('server at 192.168.1.20\nfrom /Users/someone/x\n')
    found = release_scrub.leaks(copy, rules)
    check('a LAN address and a home path are refused without any list',
          sorted(f.split(': ', 1)[1] for f in found), ['a local home folder path', 'a private LAN address'])
    check('the refusal names the file and line', sorted(f.split(': ')[0] for f in found),
          ['notes.md:1', 'notes.md:2'])

    os.remove(os.path.join(copy, 'notes.md'))
    open(os.path.join(copy, 'k.txt'), 'w').write('key=sk-ant-' + 'a' * 24 + '\n')
    check('a key shape is refused', [f.split(': ', 1)[1] for f in release_scrub.leaks(copy, rules)],
          ['an Anthropic key'])
    os.remove(os.path.join(copy, 'k.txt'))

    open(os.path.join(copy, 'late.md'), 'w').write('acme-client\n')
    check('a name added after the scrub is caught by the check',
          [f.split(': ', 1)[1] for f in release_scrub.leaks(copy, rules)], ['a name on the private list'])

    open(os.path.join(copy, '.git'), 'w').write('gitdir: /Users/someone/repo/.git/worktrees/copy\n')
    check('a worktree\'s .git pointer file is not part of the release',
          [f for f in release_scrub.leaks(copy, rules) if f.startswith('.git')], [])

    check('binary files are left alone', open(os.path.join(copy, 'blob.bin'), 'rb').read(), b'\0acme-client')

print(f"\n  {count - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
