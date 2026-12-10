"""Which address the server listens on.

Local mode turns sign-in off and makes every visitor an admin. Listening on
0.0.0.0 then hands that admin to anyone on the same network, so a local-mode
run outside Docker listens on 127.0.0.1 only. Inside a container the server
must listen on 0.0.0.0 for the port mapping to reach it; docker-compose.yml
limits who can reach the mapped port with HOST_BINDING.

BIND_HOST overrides the choice either way.
"""

import os


def choose_bind_host(local_mode, environ=None, in_docker=None):
    environ = os.environ if environ is None else environ
    explicit = (environ.get('BIND_HOST') or '').strip()
    if explicit:
        return explicit
    if in_docker is None:
        in_docker = os.path.exists('/.dockerenv')
    if local_mode and not in_docker:
        return '127.0.0.1'
    return '0.0.0.0'
