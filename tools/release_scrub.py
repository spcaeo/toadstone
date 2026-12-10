"""Scrub a public release copy, and refuse it if anything private is left.

    python tools/release_scrub.py <dir>            rewrite, then verify
    python tools/release_scrub.py <dir> --check    verify only

The private branch keeps its full working record: the build log names the
sites a check was proven against. A public release is a snapshot of that
tree, so before it is committed this rewrites the names an owner keeps out
of public view and then fails if any of them, or anything shaped like a
secret, is still in a tracked text file.

The names themselves are not in this repository - a list of what must not
be published cannot be published. They live one per line in
~/.toadstone/release-scrub.txt (or $TOADSTONE_SCRUB_FILE) as

    regex => replacement

matched case-insensitively. The built-in checks below need no list.
"""

import os
import re
import sys

BUILT_IN = [
    (r'\b192\.168\.\d{1,3}\.\d{1,3}\b', 'a private LAN address'),
    (r'\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b', 'a private LAN address'),
    (r'/Users/[A-Za-z0-9._-]+/', 'a local home folder path'),
    (r'sk-ant-[A-Za-z0-9_-]{10,}', 'an Anthropic key'),
    (r'AIza[0-9A-Za-z_-]{30,}', 'a Google API key'),
    (r'GOCSPX-[0-9A-Za-z_-]{10,}', 'a Google OAuth client secret'),
    (r'gh[pousr]_[0-9A-Za-z]{30,}', 'a GitHub token'),
    (r'-----BEGIN [A-Z ]*PRIVATE KEY-----', 'a private key'),
]

SKIP_DIRS = {'.git', '__pycache__', 'node_modules'}
SKIP_FILES = {os.path.join('tools', 'release_scrub.py'), os.path.join('tests', 'release_scrub_tests.py')}


def rules_file():
    return os.environ.get('TOADSTONE_SCRUB_FILE') or os.path.expanduser('~/.toadstone/release-scrub.txt')


def load_rules(path=None):
    path = path or rules_file()
    rules = []
    if not os.path.exists(path):
        return rules
    for raw in open(path, encoding='utf-8'):
        raw = raw.strip()
        if not raw or raw.startswith('#') or '=>' not in raw:
            continue
        pattern, replacement = (part.strip() for part in raw.split('=>', 1))
        rules.append((re.compile(pattern, re.IGNORECASE), replacement))
    return rules


def text_files(root):
    for here, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if name == '.git':  # a worktree's pointer file, not part of the release
                continue
            path = os.path.join(here, name)
            if os.path.relpath(path, root) in SKIP_FILES:
                continue
            try:
                data = open(path, 'rb').read()
            except OSError:
                continue
            if b'\0' in data[:8192]:
                continue
            try:
                yield path, data.decode('utf-8')
            except UnicodeDecodeError:
                continue


def scrub(root, rules):
    changed = []
    for path, text in text_files(root):
        new = text
        for pattern, replacement in rules:
            new = pattern.sub(replacement, new)
        if new != text:
            open(path, 'wb').write(new.encode('utf-8'))
            changed.append(os.path.relpath(path, root))
    return changed


def leaks(root, rules):
    found = []
    checks = [(re.compile(p), why) for p, why in BUILT_IN]
    checks += [(pattern, 'a name on the private list') for pattern, _ in rules]
    for path, text in text_files(root):
        for pattern, why in checks:
            for match in pattern.finditer(text):
                line = text.count('\n', 0, match.start()) + 1
                found.append(f'{os.path.relpath(path, root)}:{line}: {why}')
    return found


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__)
        return 0
    root = argv[0]
    rules = load_rules()
    if not rules:
        print(f'note: no private list at {rules_file()} - only the built-in checks run')
    if '--check' not in argv:
        for rel in scrub(root, rules):
            print(f'scrubbed {rel}')
    problems = leaks(root, rules)
    if problems:
        print('REFUSED - private content is still in the release copy:')
        for p in problems:
            print('  ' + p)
        return 1
    print(f'OK: no private names, LAN addresses, home paths or key shapes in {root}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
