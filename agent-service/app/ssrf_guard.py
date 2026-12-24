"""SSRF protection — shared validation for URL fetching.

Both ``web_fetch.py`` and ``js_render.py`` use this module to reject URLs
that resolve to private/reserved addresses (loopback, RFC-1918, link-local,
cloud metadata endpoints, etc.).

Consolidating the logic here ensures the blocklist stays consistent across
all code paths that issue outbound HTTP requests.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

# Private and reserved IP ranges that should never be fetched.
PRIVATE_IP_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),       # loopback
    ipaddress.ip_network("10.0.0.0/8"),        # RFC 1918
    ipaddress.ip_network("172.16.0.0/12"),     # RFC 1918
    ipaddress.ip_network("192.168.0.0/16"),    # RFC 1918
    ipaddress.ip_network("169.254.0.0/16"),    # link-local / cloud metadata
    ipaddress.ip_network("100.64.0.0/10"),     # CGNAT (RFC 6598)
    ipaddress.ip_network("198.18.0.0/15"),     # benchmark (RFC 2544)
    ipaddress.ip_network("::1/128"),           # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),          # IPv6 unique-local
    ipaddress.ip_network("fe80::/10"),         # IPv6 link-local
]

PRIVATE_HOSTNAMES = frozenset({
    "localhost",
    "127.0.0.1",
    "::1",
    "0.0.0.0",
    "[::1]",
    "metadata.google.internal",
    "169.254.169.254",
})


def check_ssrf(url: str) -> str | None:
    """Check if *url* points to a private/reserved address.

    Returns an error message string if the URL is blocked, or ``None`` if it is
    safe to fetch.  Both hostname-level (loopback, metadata DNS names) and
    DNS-resolution-level (domain resolved to private IP) checks are performed.
    """
    parsed = urlparse(url)
    hostname = parsed.hostname or ""

    # 1. Fast path — hostname is a known private name
    if hostname.lower() in PRIVATE_HOSTNAMES:
        return f"拒绝访问内网地址：{hostname}"

    # 2. Resolve hostname and check against private networks
    try:
        addrs = socket.getaddrinfo(hostname, None)
    except (socket.gaierror, OSError):
        # DNS resolution failure — let the request proceed; the HTTP layer
        # will surface a clearer error.
        return None

    seen: set[str] = set()
    for _family, _type, _proto, _canonname, sockaddr in addrs:
        ip_str = sockaddr[0]
        if ip_str in seen:
            continue
        seen.add(ip_str)
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        for net in PRIVATE_IP_NETWORKS:
            if addr in net:
                return f"拒绝访问内网地址：{hostname} 解析到私有 IP {ip_str}"

    return None
