import socket
from types import SimpleNamespace

import pytest


@pytest.fixture
def public_test_dns(monkeypatch):
    """Keep mocked browser/HTTP requests independent of the local DNS proxy."""
    from app import ssrf_guard

    def resolve(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(ssrf_guard, "socket", SimpleNamespace(getaddrinfo=resolve, gaierror=socket.gaierror))
