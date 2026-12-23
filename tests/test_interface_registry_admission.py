"""Tests for the InterfaceRegistry in-flight admission limit (spec D8)."""

from __future__ import annotations

import threading

from hearthphoenix.wrappers.interface_registry import InterfaceRegistry
from hearthphoenix.wrappers.protocol import Message
from hearthphoenix.wrappers.queue import BoundedQueue


class FakeAdapter:
    def __init__(self, name: str) -> None:
        self.name = name
        self.handler = None

    def set_request_handler(self, h) -> None:
        self.handler = h

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class FakeBackend:
    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class BlockingEngine:
    def __init__(self) -> None:
        self.release = threading.Event()
        self.entered = threading.Semaphore(0)

    def route(self, src, msg):
        self.entered.release()
        self.release.wait(10)
        return Message(action="ok", payload={"handled": True})


def _setup(queue_size: int = 2):
    reg = InterfaceRegistry(FakeBackend())
    eng = BlockingEngine()
    reg.set_translation_engine(eng)
    ad = FakeAdapter("fe")
    reg.register(ad, queue_size=queue_size)
    reg.start_all()
    return reg, eng, ad


def _block(ad, eng, n):
    results: list = []
    threads = [threading.Thread(target=lambda: results.append(ad.handler(Message(action="x")))) for _ in range(n)]
    for t in threads:
        t.start()
    for _ in range(n):
        assert eng.entered.acquire(timeout=5)
    return threads, results


def test_under_capacity_admitted():
    reg, eng, ad = _setup(2)
    threads, results = _block(ad, eng, 1)
    eng.release.set()
    for t in threads:
        t.join(5)
    assert results[0].payload == {"handled": True}
    assert reg.overflow_count("fe") == 0


def test_over_capacity_rejected_then_recovers():
    reg, eng, ad = _setup(2)
    threads, results = _block(ad, eng, 2)
    try:
        reply = ad.handler(Message(action="x"))  # must not block
        assert reply.action == "error"
        assert reply.payload == {"reason": "queue_overflow"}
        assert reply.metadata == {"source": "fe", "error_code": "QUEUE_OVERFLOW"}
        assert reg.overflow_count("fe") == 1
    finally:
        eng.release.set()
        for t in threads:
            t.join(5)
    assert all(r.payload == {"handled": True} for r in results)
    reply = ad.handler(Message(action="x"))
    assert reply.payload == {"handled": True}
    assert reg.overflow_count("fe") == 1


def test_enable_path_uses_admission_handler():
    reg, eng, ad = _setup(1)
    reg.disable("fe")
    ad.handler = None
    reg.enable("fe")
    threads, _ = _block(ad, eng, 1)
    try:
        assert ad.handler(Message(action="x")).payload["reason"] == "queue_overflow"
    finally:
        eng.release.set()
        for t in threads:
            t.join(5)


def test_compat_api_remains():
    reg, _, _ = _setup(1)
    assert isinstance(reg.get_queue("fe"), BoundedQueue)
    assert reg.enqueue_request("fe", Message(action="a")) is None
    assert reg.enqueue_request("fe", Message(action="b")) is not None
