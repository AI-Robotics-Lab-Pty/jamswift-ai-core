"""Network helpers shared by the client and the local API."""

import ipaddress

_LOCALHOST_NAMES = frozenset({"localhost", "localhost.localdomain"})


def is_loopback_host(host: str | None) -> bool:
    """Return True when ``host`` is a loopback name or address (IPv4 or IPv6)."""
    if not host:
        return False
    normalized = host.strip().strip("[]").lower()
    if normalized in _LOCALHOST_NAMES:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False
