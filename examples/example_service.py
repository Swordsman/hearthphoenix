#!/usr/bin/env python3
"""Minimal example showing how to derive from HearthPhoenixService."""

import logging
import sys
import time
from pathlib import Path

# Allow running from repo root without installing
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hearthphoenix import HearthPhoenixService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


class CounterService(HearthPhoenixService):
    """A toy service that increments a counter every second.

    Health fails when the counter exceeds 20 (simulating a bug).
    An update can be applied to reset or change the counter logic.
    """

    def __init__(self):
        super().__init__(
            name="counter-service",
            version="1.0.0",
            snapshot_dir=".hearthphoenix/counter_snapshots",
            health_interval=2.0,
            health_failure_threshold=2,
        )
        self.counter = 0
        self.increment = 1  # Mutable via update

    def _run(self) -> None:
        while not self._shutdown_event.is_set():
            self.counter += self.increment
            print(f"  counter = {self.counter}")
            self._shutdown_event.wait(1.0)

    def health_check(self) -> bool:
        # Simulate failure after counter exceeds 20
        return self.counter <= 20

    def _capture_state(self):
        return {"counter": self.counter, "increment": self.increment}

    def _restore_state(self, state):
        self.counter = state.get("counter", 0)
        self.increment = state.get("increment", 1)

    def _apply_update(self, new_code_path: str) -> None:
        """Apply an 'update' by reading a tiny JSON config."""
        import json

        path = Path(new_code_path)
        if not path.exists():
            return
        cfg = json.loads(path.read_text())
        self.increment = cfg.get("increment", self.increment)
        print(f"[UPDATE] Applied new increment: {self.increment}")

    def on_rollback(self) -> None:
        print("[ROLLBACK] Update was bad — rolled back to known-good state")


def main():
    svc = CounterService()

    print("\n=== Phase 1: Start service ===")
    svc.start()
    time.sleep(3)
    print(f"Version info: {svc.get_version()}")

    print("\n=== Phase 2: Snapshot known-good state ===")
    snap_id = svc.snapshot(label="safe")
    print(f"Saved safe snapshot: {snap_id}")

    print("\n=== Phase 3: Apply a bad update (increment=10) ===")
    bad_update = Path(".hearthphoenix/bad_update.json")
    bad_update.parent.mkdir(parents=True, exist_ok=True)
    bad_update.write_text('{"increment": 10}')
    result = svc.update(str(bad_update))
    print(f"Update result: {result}")

    # Wait long enough for health to fail and trigger rollback
    time.sleep(8)
    print(f"Counter after rollback window: {svc.counter}")
    print(f"Version info: {svc.get_version()}")

    print("\n=== Phase 4: Apply a good update (increment=2) ===")
    good_update = Path(".hearthphoenix/good_update.json")
    good_update.write_text('{"increment": 2}')
    result = svc.update(str(good_update))
    print(f"Update result: {result}")
    time.sleep(4)
    print(f"Counter after good update: {svc.counter}")

    print("\n=== Phase 5: Stop ===")
    svc.stop()
    print("Done.")


if __name__ == "__main__":
    main()
