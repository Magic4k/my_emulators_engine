"""Unit tests for PortAllocator, DevicePool, and EmulatorOrchestrator."""

from __future__ import annotations

import threading
import time
import unittest
from typing import Dict, Set

import emulator_core as ec


class TestOrchestrator(unittest.TestCase):
    def test_port_allocator_concurrency_and_release(self):
        alloc = ec.PortAllocator(8200, 8204)
        acquired: Set[int] = set()
        lock = threading.Lock()

        def worker():
            p = alloc.acquire()
            with lock:
                self.assertNotIn(p, acquired)
                acquired.add(p)
            time.sleep(0.02)
            alloc.release(p)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(acquired), 5)
        self.assertEqual(alloc.active_count(), 0)

    def test_orchestrator_parallel_isolation_and_retry_recovery(self):
        pool = ec.DevicePool(
            ["emulator-5554", "emulator-5556", "emulator-5558"],
            port_allocator=ec.PortAllocator(8300, 8310),
        )
        attempts_by_item: Dict[str, int] = {}
        recovery_calls: list[str] = []
        active_serials: Set[str] = set()
        overlap_detected = False
        lock = threading.Lock()

        def task_fn(lease: ec.DeviceLease, item: str) -> str:
            nonlocal overlap_detected
            with lock:
                if lease.serial in active_serials:
                    overlap_detected = True
                active_serials.add(lease.serial)
                attempts_by_item[item] = attempts_by_item.get(item, 0) + 1
                attempt_num = attempts_by_item[item]

            try:
                time.sleep(0.02)
                if item == "flaky_case" and attempt_num == 1:
                    raise RuntimeError("Transient UI timeout")
                if item == "always_fail":
                    raise RuntimeError("Permanent failure")
                return f"ok:{item}:{lease.serial}"
            finally:
                with lock:
                    active_serials.discard(lease.serial)

        orch = ec.EmulatorOrchestrator(
            device_pool=pool,
            task_fn=task_fn,
            config=ec.OrchestratorConfig(max_workers=3, max_retries=1, retry_delay=0.01),
            on_retry=lambda lease, item, exc: recovery_calls.append(f"{item}@{lease.serial}"),
        )

        items = ["case_1", "case_2", "flaky_case", "case_3", "always_fail", "case_4"]
        summary = orch.run(items)

        self.assertFalse(overlap_detected)
        self.assertEqual(summary.total, 6)
        self.assertEqual(summary.succeeded, 5)
        self.assertEqual(summary.failed, 1)
        self.assertEqual(summary.retries, 2)  # flaky_case (1 retry) + always_fail (1 retry)
        self.assertEqual(len(recovery_calls), 2)
        self.assertEqual(pool.active_count(), 0)
        self.assertEqual(pool.available_count(), 3)


if __name__ == "__main__":
    unittest.main()
