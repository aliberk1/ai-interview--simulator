"""Offline defaults and an outbound-network guard for the full pytest suite."""

import ipaddress
import os
import socket

import pytest


# Set these before test modules import the cached application settings.
_TEST_ENV = {
    "APP_ENV": "test",
    "LLM_PROVIDER": "mock",
    "EMBEDDING_PROVIDER": "local",
    "TTS_PROVIDER": "mock",
    "STT_PROVIDER": "mock",
    "EMAIL_PROVIDER": "mock",
    "LLM_FALLBACK_ORDER": "",
    "GROQ_API_KEY": "",
    "TAVILY_API_KEY": "",
    "OPENAI_API_KEY": "",
    "GEMINI_API_KEY": "",
    "DEEPGRAM_API_KEY": "",
    "ELEVENLABS_API_KEY": "",
    "SIMLI_API_KEY": "",
    "LIVEAVATAR_API_KEY": "",
    **{f"LIVEAVATAR_API_KEY_{i}": "" for i in range(2, 9)},
    "HEYGEN_API_KEY": "",
}
os.environ.update(_TEST_ENV)


def _local_address(address: object) -> bool:
    if isinstance(address, str):
        return True  # Unix-domain sockets are local.
    if not isinstance(address, tuple) or not address:
        return False
    host = address[0]
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


@pytest.fixture(autouse=True)
def offline_providers(monkeypatch: pytest.MonkeyPatch):
    """Give each test mock providers and reject accidental external connections."""
    from config import settings

    for name, value in _TEST_ENV.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", False)

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def checked_connect(sock: socket.socket, address: object):
        if not _local_address(address):
            raise AssertionError(f"External network call in test: {address!r}")
        return original_connect(sock, address)

    def checked_connect_ex(sock: socket.socket, address: object):
        if not _local_address(address):
            raise AssertionError(f"External network call in test: {address!r}")
        return original_connect_ex(sock, address)

    def checked_getaddrinfo(host, *args, **kwargs):
        if host is not None and not _local_address((host, 0)):
            raise AssertionError(f"External DNS lookup in test: {host!r}")
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", checked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", checked_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", checked_getaddrinfo)
