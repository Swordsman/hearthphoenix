"""Shared test helpers."""

from __future__ import annotations

import socket


def free_port() -> int:
    """Return a port the kernel chose for 127.0.0.1 (small reuse race accepted)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
