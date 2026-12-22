"""Test-suite-wide guard against accidental external network calls."""

from __future__ import annotations

import socket

import pytest

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _check_host(host: object) -> None:
    if host not in _LOOPBACK_HOSTS:
        raise RuntimeError(f"blocked non-loopback socket connection to {host!r}")


@pytest.fixture(autouse=True)
def _block_non_loopback_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect

    def guarded_connect(self: socket.socket, address: object) -> object:
        host = address[0] if isinstance(address, tuple) else address
        _check_host(host)
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)

    real_create_connection = socket.create_connection

    def guarded_create_connection(address: object, *args: object, **kwargs: object) -> object:
        host = address[0] if isinstance(address, tuple) else address
        _check_host(host)
        return real_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
