"""Shared detection of local ports that are already used by another program.

Every listener the logger opens (UDP logging, the built-in WaveLogGate
replacement, the rigctld/rotctld it spawns) reports a busy port the same way,
so the startup notice and the per-feature messages agree on what "busy" means.
"""
from __future__ import annotations

import errno
import socket
from dataclasses import dataclass

# EADDRINUSE on macOS/BSD (48), Linux (98) and Windows (WSAEADDRINUSE 10048).
ADDRESS_IN_USE_ERRNOS = frozenset({errno.EADDRINUSE, 48, 98, 10048})
# Windows reports WSAEACCES (winerror 10013) when another process holds the
# port with SO_EXCLUSIVEADDRUSE, but also when the port lies in a range the
# system reserved (Hyper-V/WSL2/Docker, ``netsh int ipv4 show
# excludedportrange``).  Python maps 10013 to errno 13 (EACCES), so only
# ``winerror`` identifies it.  On POSIX, EACCES means "privileged port" and is
# NOT a busy port.
WINDOWS_ACCESS_DENIED = 10013
WINDOWS_ADDRESS_IN_USE = 10048


def _winerrors(exc: BaseException | None) -> set[int]:
    codes: set[int] = set()
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        winerror = getattr(exc, "winerror", None)
        if isinstance(exc, OSError) and isinstance(winerror, int):
            codes.add(winerror)
        exc = exc.__cause__ or exc.__context__
    return codes


def is_address_in_use(exc: BaseException | None) -> bool:
    """True when ``exc`` (or the OSError it wraps) means "port already in use"."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, OSError):
            winerror = getattr(exc, "winerror", None)
            if winerror in (WINDOWS_ADDRESS_IN_USE, WINDOWS_ACCESS_DENIED):
                return True
            if exc.errno in ADDRESS_IN_USE_ERRNOS:
                return True
        exc = exc.__cause__ or exc.__context__
    return False


def local_tcp_port_answers(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    """True when something already accepts TCP connections on ``host:port``.

    Used before spawning rigctld/rotctld: if the port answers before our
    process exists, another program owns it, and a later "connected" would
    talk to that foreign program instead of our own rigctld.
    """
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass(frozen=True)
class PortConflict:
    """One local port that a feature could not open.

    ``function`` is the German UI name (translated for display), ``feature``
    names the starter that a retry calls ("udp" or "gate").
    """

    port: int
    protocol: str
    function: str
    feature: str
    # "busy" (another program holds it, a retry can help) or "reserved"
    # (Windows excluded port range: only another port helps).
    reason: str = "busy"


def busy_ports_of(exc: BaseException | None) -> tuple[PortConflict, ...]:
    """Busy ports a feature attached to its start error (empty for other errors)."""
    return tuple(getattr(exc, "busy_ports", ()) or ())


def tcp_port_conflict(
    exc: BaseException | None, port: int, function: str, feature: str, host: str = "127.0.0.1",
) -> PortConflict | None:
    """PortConflict for a failed TCP bind (None when the error is not a busy port).

    WSAEACCES without anything answering on the port is a Windows-reserved
    port (Hyper-V/WSL2/Docker reserve ranges that often include 54321/54322):
    closing programs never frees it, so it gets its own reason and text.
    """
    if not is_address_in_use(exc):
        return None
    winerrors = _winerrors(exc)
    reason = "busy"
    if WINDOWS_ACCESS_DENIED in winerrors and WINDOWS_ADDRESS_IN_USE not in winerrors:
        if not local_tcp_port_answers(port, host):
            reason = "reserved"
    return PortConflict(int(port), "TCP", function, feature, reason)
