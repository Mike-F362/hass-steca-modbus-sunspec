"""Optional PyCharm remote debugger attachment.

PyCharm and VS Code use different debug protocols. PyCharm's "Python Remote
Debug" run configuration speaks **pydevd**, VS Code speaks the Debug Adapter
Protocol via **debugpy**. They are not interchangeable, and wrapping Home
Assistant in `python -m debugpy` therefore makes it unreachable for PyCharm
no matter which port is published.

The direction is also reversed between the two:

* debugpy  - the container listens, the IDE connects in.
  Needs the port published in docker-compose.
* pydevd   - the IDE listens, the container connects out.
  Needs no published port, but the container must be able to reach the host
  (docker-compose provides `host.docker.internal` via `extra_hosts`).

This module implements the pydevd direction. It is a no-op unless the
environment variable STECA_PYDEVD is set, so production installs are
completely unaffected.

Usage
-----
1. In PyCharm: Run -> Edit Configurations -> "Python Remote Debug".
   Port 5678, and set the path mappings:
       <project>/custom_components/steca_modbus_integration/custom_components
           ->  /config/custom_components
2. Start that run configuration first - it has to be listening before the
   container tries to connect.
3. `docker compose up`. The container reads STECA_PYDEVD and connects back.

The pydevd-pycharm version in the Dockerfile must match the PyCharm build.
"""
from __future__ import annotations

import logging
import os

_LOGGER = logging.getLogger(__name__)

ENV_VAR = "STECA_PYDEVD"

# Set once we are attached, so a reload of the config entry does not try to
# open a second debugger session.
_attached = False


def _parse(value: str) -> tuple[str, int]:
    """Parse "host:port". A bare host defaults to port 5678."""
    host, _, port = value.strip().partition(":")
    return host or "host.docker.internal", int(port or 5678)


def maybe_attach() -> bool:
    """Connect to a listening PyCharm debugger if STECA_PYDEVD is set.

    Returns True if a debugger is attached. Never raises: a debugger that
    cannot be reached must not stop Home Assistant from starting.
    """
    global _attached

    target = os.environ.get(ENV_VAR)
    if not target:
        return False
    if _attached:
        return True

    try:
        host, port = _parse(target)
    except ValueError:
        _LOGGER.warning(
            "%s=%r is not a valid host:port - debugger not attached",
            ENV_VAR,
            target,
        )
        return False

    try:
        import pydevd_pycharm
    except ImportError:
        _LOGGER.warning(
            "%s is set but pydevd-pycharm is not installed. Add it to the "
            "Dockerfile in the version PyCharm asks for and rebuild the image.",
            ENV_VAR,
        )
        return False

    # suspend=False: attach and keep running. With suspend=True Home Assistant
    # would freeze here until you hit Resume in the IDE, which usually trips
    # the setup timeout.
    #
    # The stdout/stderr keywords were renamed to snake_case somewhere around
    # the 262 builds (PyCharm 2026.2); older builds only know the camelCase
    # spelling. Try the new names first and fall back, so the same code works
    # against both.
    try:
        try:
            pydevd_pycharm.settrace(
                host,
                port=port,
                stdout_to_server=True,
                stderr_to_server=True,
                suspend=False,
            )
        except TypeError:
            pydevd_pycharm.settrace(
                host,
                port=port,
                stdoutToServer=True,
                stderrToServer=True,
                suspend=False,
            )
    except Exception as err:  # noqa: BLE001 - never break startup
        _LOGGER.warning(
            "Could not attach to the PyCharm debugger at %s:%s - is the "
            "'Python Remote Debug' run configuration started, and does the "
            "pydevd-pycharm version match your PyCharm build? (%s)",
            host,
            port,
            err,
        )
        return False

    _attached = True
    _LOGGER.info("Attached to the PyCharm debugger at %s:%s", host, port)
    return True
