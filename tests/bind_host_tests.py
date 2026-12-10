"""Which address the server listens on (src/bind_host.py).

Local mode has no sign-in and makes every visitor an admin, so outside
Docker it must not listen on every network interface.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.bind_host import choose_bind_host  # noqa: E402

CASES = [
    ('local mode on a Mac listens on this machine only',
     choose_bind_host(True, environ={}, in_docker=False), '127.0.0.1'),
    ('local mode in Docker listens inside the container',
     choose_bind_host(True, environ={}, in_docker=True), '0.0.0.0'),
    ('signed-in mode keeps listening on the network',
     choose_bind_host(False, environ={}, in_docker=False), '0.0.0.0'),
    ('BIND_HOST overrides local mode',
     choose_bind_host(True, environ={'BIND_HOST': '0.0.0.0'}, in_docker=False), '0.0.0.0'),
    ('BIND_HOST overrides signed-in mode',
     choose_bind_host(False, environ={'BIND_HOST': '127.0.0.1'}, in_docker=True), '127.0.0.1'),
    ('a blank BIND_HOST is ignored',
     choose_bind_host(True, environ={'BIND_HOST': '  '}, in_docker=False), '127.0.0.1'),
]

failed = 0
for name, got, want in CASES:
    ok = got == want
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name} - {got}" + ('' if ok else f' (want {want})'))
print(f"\n  {len(CASES) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
