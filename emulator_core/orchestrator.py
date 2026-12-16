"""
Parallel Android Emulator Orchestrator with Device Leasing & Port Isolation.

Manages concurrent execution across multiple Android emulator serials using
isolated system ports (for Appium/UiAutomator2), thread-safe device leasing,
automatic retry/recovery hooks, and cooperative cancellation.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, Generic, Iterable, List, Optional, Set, TypeVar

from .config import OrchestratorConfig

logger = logging.getLogger(__name__)

T = TypeVar("T")


class PortAllocator:
    """Thread-safe port pool ensuring isolated Appium/UiAutomator2 ports per worker."""

    def __init__(self, start_port: int = 8200, end_port: int = 8299) -> None:
        if end_port < start_port:
            raise ValueError("end_port must be >= start_port")
        self._lock = threading.Lock()
        self._available: Deque[int] = deque(range(start_port, end_port + 1))
        self._in_use: Set[int] = set()

    def acquire(self) -> int:
        with self._lock:
            if not self._available:
                raise RuntimeError("No free system ports remaining in PortAllocator")
            port = self._available.popleft()
            self._in_use.add(port)
            return port

    def release(self, port: int) -> None:
        with self._lock:
            if port in self._in_use:
                self._in_use.remove(port)
                self._available.append(port)

    def active_count(self) -> int:
        with self._lock:
            return len(self._in_use)


@dataclass
class DeviceLease:
    """Exclusive lease of an Android emulator serial paired with an isolated system port."""

    serial: str
    system_port: int
    _release_fn: Callable[["DeviceLease"], None] = field(repr=False)
    _released: bool = field(default=False, init=False, repr=False)

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._release_fn(self)

    def __enter__(self) -> "DeviceLease":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


class DevicePool:
    """Thread-safe pool of emulator serials that issues exclusive `DeviceLease` objects."""

    def __init__(
        self,
        serials: Iterable[str],
        *,
        port_allocator: Optional[PortAllocator] = None,
    ) -> None:
        unique_serials = list(dict.fromkeys(s.strip() for s in serials if s and s.strip()))
        if not unique_serials:
            raise ValueError("DevicePool requires at least one emulator serial")
        self._cond = threading.Condition()
        self._available: Deque[str] = deque(unique_serials)
        self._in_use: Set[str] = set()
        self._ports = port_allocator or PortAllocator()

    def acquire(self, timeout: Optional[float] = None, stop_event: Optional[threading.Event] = None) -> DeviceLease:
        deadline = None if timeout is None else (time.monotonic() + timeout)
        with self._cond:
            while not self._available:
                if stop_event is not None and stop_event.is_set():
                    raise InterruptedError("DevicePool.acquire interrupted via stop_event")
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                if remaining is not None and remaining <= 0.0:
                    raise TimeoutError("Timed out waiting for an available emulator device")
                self._cond.wait(timeout=min(remaining, 0.2) if remaining is not None else 0.2)

            serial = self._available.popleft()
            self._in_use.add(serial)

        try:
            port = self._ports.acquire()
        except Exception:
            with self._cond:
                self._in_use.discard(serial)
                self._available.appendleft(serial)
                self._cond.notify()
            raise

        return DeviceLease(serial=serial, system_port=port, _release_fn=self._release_lease)

    def _release_lease(self, lease: DeviceLease) -> None:
        self._ports.release(lease.system_port)
        with self._cond:
            if lease.serial in self._in_use:
                self._in_use.remove(lease.serial)
                self._available.append(lease.serial)
                self._cond.notify()

    def active_count(self) -> int:
        with self._cond:
            return len(self._in_use)

    def available_count(self) -> int:
        with self._cond:
            return len(self._available)


@dataclass
class TaskResult(Generic[T]):
    """Outcome of a single orchestrated mobile task."""

    item: T
    success: bool
    device_serial: str
    system_port: int
    attempts: int
    duration_sec: float
    data: Any = None
    error: Optional[str] = None


@dataclass
class OrchestratorSummary(Generic[T]):
    """Aggregated metrics across a completed `EmulatorOrchestrator.run()` batch."""

    total: int
    succeeded: int
    failed: int
    retries: int
    duration_sec: float
    results: List[TaskResult[T]] = field(default_factory=list)


class EmulatorOrchestrator(Generic[T]):
    """
    Executes tasks in parallel across a `DevicePool` with per-task isolation,
    automatic retry/recovery hooks, and cooperative cancellation.
    """

    def __init__(
        self,
        device_pool: DevicePool,
        task_fn: Callable[[DeviceLease, T], Any],
        *,
        config: Optional[OrchestratorConfig] = None,
        on_retry: Optional[Callable[[DeviceLease, T, Exception], None]] = None,
    ) -> None:
        self.pool = device_pool
        self.task_fn = task_fn
        self.config = config or OrchestratorConfig()
        self.on_retry = on_retry
        self.stop_event = threading.Event()

    def stop(self) -> None:
        """Signal workers to stop picking up new tasks or sleeping on retries."""
        self.stop_event.set()

    def _run_single(self, item: T, worker_index: int) -> TaskResult[T]:
        if self.config.ramp_up_delay > 0 and worker_index > 0:
            self.stop_event.wait(timeout=self.config.ramp_up_delay * worker_index)

        start = time.monotonic()
        attempts = 0
        last_error: Optional[str] = None
        last_serial = ""
        last_port = 0

        max_attempts = max(1, self.config.max_retries + 1)
        for attempt in range(1, max_attempts + 1):
            if self.stop_event.is_set():
                return TaskResult(
                    item=item,
                    success=False,
                    device_serial=last_serial,
                    system_port=last_port,
                    attempts=attempts,
                    duration_sec=round(time.monotonic() - start, 4),
                    error="Stopped via stop_event",
                )

            attempts = attempt
            with self.pool.acquire(stop_event=self.stop_event) as lease:
                last_serial = lease.serial
                last_port = lease.system_port
                try:
                    data = self.task_fn(lease, item)
                    return TaskResult(
                        item=item,
                        success=True,
                        device_serial=lease.serial,
                        system_port=lease.system_port,
                        attempts=attempts,
                        duration_sec=round(time.monotonic() - start, 4),
                        data=data,
                    )
                except Exception as exc:
                    last_error = str(exc)
                    logger.warning(
                        "Task %r failed on %s (attempt %s/%s): %s",
                        item,
                        lease.serial,
                        attempt,
                        max_attempts,
                        exc,
                    )
                    if attempt < max_attempts:
                        if self.on_retry is not None:
                            try:
                                self.on_retry(lease, item, exc)
                            except Exception as hook_exc:
                                logger.debug("on_retry hook error: %s", hook_exc)
                        if self.config.retry_delay > 0:
                            self.stop_event.wait(timeout=self.config.retry_delay)

        return TaskResult(
            item=item,
            success=False,
            device_serial=last_serial,
            system_port=last_port,
            attempts=attempts,
            duration_sec=round(time.monotonic() - start, 4),
            error=last_error,
        )

    def run(self, items: Iterable[T]) -> OrchestratorSummary[T]:
        item_list = list(items)
        t0 = time.monotonic()
        results: List[TaskResult[T]] = []

        max_workers = max(1, min(self.config.max_workers, len(item_list) or 1))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self._run_single, item, idx): item
                for idx, item in enumerate(item_list)
            }
            for fut in as_completed(futures):
                results.append(fut.result())

        succeeded = sum(1 for r in results if r.success)
        failed = len(results) - succeeded
        retries = sum(max(0, r.attempts - 1) for r in results)
        return OrchestratorSummary(
            total=len(results),
            succeeded=succeeded,
            failed=failed,
            retries=retries,
            duration_sec=round(time.monotonic() - t0, 4),
            results=results,
        )
