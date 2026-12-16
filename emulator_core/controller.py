"""
Android Emulator Controller built around uiautomator2 and adbutils.

Provides connection auto-discovery, performance tuning (disabling animations and
enabling FastInput IME), app lifecycle operations, configurable background popup
watchers, unified selector resolution, gestures, clipboard helpers, and diagnostics.
"""

from __future__ import annotations

import logging
import os
import random
import time
from typing import Any, Callable, Dict, List, Optional, Union

from .config import ControllerConfig, PopupRule

try:
    import uiautomator2 as _u2  # type: ignore
except ImportError:  # pragma: no cover - optional runtime dependency
    _u2 = None

try:
    import adbutils as _adbutils  # type: ignore
except ImportError:  # pragma: no cover - optional runtime dependency
    _adbutils = None

logger = logging.getLogger(__name__)

Selector = Union[str, Dict[str, Any]]


class EmulatorController:
    """
    Context-managed Android emulator controller for UI and ADB automation.

    Accepts optional `u2_connector` and `adb_client` callables so the full
    controller lifecycle can be unit-tested offline without a live emulator.
    """

    def __init__(
        self,
        serial: Optional[str] = None,
        config: Optional[ControllerConfig] = None,
        *,
        u2_connector: Optional[Callable[[str], Any]] = None,
        adb_client: Optional[Any] = None,
    ) -> None:
        self.config = config or ControllerConfig()
        self.serial: Optional[str] = serial or self.config.serial
        self.target_package: str = self.config.target_package
        self._u2_connector = u2_connector
        self._adb_client = adb_client
        self.d: Optional[Any] = None
        self.adb_device: Optional[Any] = None
        self._watchers_running: bool = False
        self._popup_rules: List[PopupRule] = list(self.config.popup_rules)

    def __enter__(self) -> "EmulatorController":
        if not self.is_connected():
            if not self.connect():
                raise ConnectionError(f"Failed to connect to Android emulator ({self.serial or 'auto'})")
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _delay(self, low: Optional[float] = None, high: Optional[float] = None) -> None:
        lo, hi = self.config.action_delay_range
        lo = lo if low is None else low
        hi = hi if high is None else high
        if hi > 0:
            time.sleep(random.uniform(max(0.0, lo), max(lo, hi)))

    def _get_adb(self) -> Any:
        if self._adb_client is not None:
            return self._adb_client
        if _adbutils is None:
            raise RuntimeError("adbutils is not installed. Install with: pip install -e '.[android]'")
        return _adbutils.adb

    def _connect_u2(self, serial: str) -> Any:
        if self._u2_connector is not None:
            return self._u2_connector(serial)
        if _u2 is None:
            raise RuntimeError("uiautomator2 is not installed. Install with: pip install -e '.[android]'")
        return _u2.connect(serial)

    # ------------------------------------------------------------------
    # 1. Connection & Device Lifecycle
    # ------------------------------------------------------------------

    def auto_discover_device(self) -> Optional[str]:
        """Return the first connected ADB device serial, or None if none found."""
        try:
            devices = self._get_adb().device_list()
            if devices:
                found = devices[0].serial
                logger.info("Auto-discovered ADB device: %s", found)
                return found
        except Exception as exc:
            logger.debug("ADB auto-discovery failed: %s", exc)
        return None

    def connect(self, serial: Optional[str] = None) -> bool:
        """Connect to the target emulator via ADB and uiautomator2."""
        target = serial or self.serial or self.auto_discover_device()
        if not target:
            logger.error("No active Android emulator found.")
            return False

        adb = self._get_adb()
        if ":" in target:
            try:
                adb.connect(target)
            except Exception as exc:
                logger.debug("adb connect(%s) notice: %s", target, exc)

        try:
            self.serial = target
            self.d = self._connect_u2(target)
            self.adb_device = adb.device(target)

            info = getattr(self.d, "info", {}) or {}
            logger.info(
                "Connected to %s (%sx%s)",
                target,
                info.get("displayWidth", "?"),
                info.get("displayHeight", "?"),
            )

            if self.config.disable_animations:
                self.disable_animations()
            if self.config.fast_input:
                self.enable_fast_input(True)
            return True
        except Exception as exc:
            logger.error("Connection error on %s: %s", target, exc)
            self.d = None
            self.adb_device = None
            return False

    def is_connected(self) -> bool:
        if not self.d:
            return False
        try:
            return bool(getattr(self.d, "serial", self.serial))
        except Exception:
            return False

    def close(self) -> None:
        """Stop active watchers and clear device handles."""
        self.stop_watchers()
        self.d = None
        self.adb_device = None

    def disable_animations(self) -> None:
        """Set Android window/transition/animator scales to 0 for faster, deterministic QA runs."""
        for key in (
            "window_animation_scale",
            "transition_animation_scale",
            "animator_duration_scale",
        ):
            try:
                self.shell(f"settings put global {key} 0")
            except Exception as exc:
                logger.warning("Could not disable %s: %s", key, exc)

    def enable_fast_input(self, enable: bool = True) -> None:
        """Toggle uiautomator2 FastInput IME for reliable text entry."""
        if self.d and hasattr(self.d, "set_fastinput_ime"):
            self.d.set_fastinput_ime(enable)

    def shell(self, command: str) -> str:
        """Execute an ADB shell command on the connected device."""
        if not self.d:
            raise ConnectionError("Emulator is not connected.")
        result = self.d.shell(command)
        output = getattr(result, "output", result)
        return str(output).strip()

    # ------------------------------------------------------------------
    # 2. App Lifecycle & Network Proxy
    # ------------------------------------------------------------------

    def _require_device(self) -> Any:
        if not self.d:
            raise ConnectionError("Emulator is not connected.")
        return self.d

    def _resolve_package(self, package_name: Optional[str]) -> str:
        pkg = package_name or self.target_package
        if not pkg:
            raise ValueError("No target package_name configured or provided.")
        return pkg

    def open_app(self, package_name: Optional[str] = None) -> None:
        pkg = self._resolve_package(package_name)
        self._require_device().app_start(pkg)
        self._delay()

    def close_app(self, package_name: Optional[str] = None) -> None:
        pkg = self._resolve_package(package_name)
        self._require_device().app_stop(pkg)
        self._delay()

    def clear_app_data(self, package_name: Optional[str] = None) -> None:
        """Reset application state (cache + user data) for isolated test runs."""
        pkg = self._resolve_package(package_name)
        self._require_device().app_clear(pkg)
        self._delay()

    def restart_app(self, package_name: Optional[str] = None) -> None:
        self.close_app(package_name)
        self.open_app(package_name)

    def set_proxy(self, host: str, port: int) -> None:
        """Configure a global HTTP proxy on the emulator via ADB settings."""
        self.shell(f"settings put global http_proxy {host}:{port}")

    def clear_proxy(self) -> None:
        """Remove any global HTTP proxy configured on the emulator."""
        self.shell("settings put global http_proxy :0")

    # ------------------------------------------------------------------
    # 3. Background Popup & ANR Watchers
    # ------------------------------------------------------------------

    def register_popup_rule(self, trigger_text: str, action_text: str, name: Optional[str] = None) -> None:
        self._popup_rules.append(PopupRule(trigger_text=trigger_text, action_text=action_text, name=name))

    def start_watchers(self, interval: Optional[float] = None) -> None:
        """Register configured popup rules and start the background watcher thread."""
        d = self._require_device()
        if self._watchers_running:
            return
        watcher = d.watcher
        for rule in self._popup_rules:
            watcher.when(rule.trigger_text).when(rule.action_text).click()
        watcher.start(interval=interval if interval is not None else self.config.watcher_interval)
        self._watchers_running = True

    def stop_watchers(self) -> None:
        if self.d and self._watchers_running:
            try:
                self.d.watcher.stop()
            finally:
                self._watchers_running = False

    # ------------------------------------------------------------------
    # 4. Selector Resolution & Waits
    # ------------------------------------------------------------------

    def _resolve_selector(self, selector: Selector) -> Any:
        """
        Convert a dict, XPath string (`//...` or `(...`), or plain text string
        into a uiautomator2 element handle.
        """
        d = self._require_device()
        if isinstance(selector, dict):
            return d(**selector)
        if isinstance(selector, str):
            if selector.startswith("//") or selector.startswith("("):
                return d.xpath(selector)
            return d(text=selector)
        return d(selector)

    def wait_for(self, selector: Selector, timeout: float = 10.0) -> Any:
        elem = self._resolve_selector(selector)
        if elem.wait(timeout=timeout):
            return elem
        raise TimeoutError(f"Element {selector!r} did not appear within {timeout}s")

    def wait_until_gone(self, selector: Selector, timeout: float = 10.0) -> bool:
        elem = self._resolve_selector(selector)
        return bool(elem.wait_gone(timeout=timeout))

    def exists(self, selector: Selector, timeout: float = 0.0) -> bool:
        try:
            elem = self._resolve_selector(selector)
            if timeout > 0:
                return bool(elem.wait(timeout=timeout))
            return bool(elem.exists)
        except Exception:
            return False

    def get_text(self, selector: Selector, timeout: float = 5.0) -> str:
        elem = self.wait_for(selector, timeout=timeout)
        return str(elem.get_text())

    # ------------------------------------------------------------------
    # 5. Interactions, Input, Clipboard & Gestures
    # ------------------------------------------------------------------

    def click(self, selector: Selector, timeout: float = 10.0) -> bool:
        elem = self.wait_for(selector, timeout=timeout)
        elem.click()
        self._delay()
        return True

    def click_if_exists(self, selector: Selector, timeout: float = 2.0) -> bool:
        try:
            elem = self._resolve_selector(selector)
            if elem.wait(timeout=timeout):
                elem.click()
                self._delay()
                return True
        except Exception:
            pass
        return False

    def click_at(self, x: int, y: int) -> None:
        self._require_device().click(x, y)
        self._delay()

    def long_click(self, selector: Selector, duration: float = 1.0, timeout: float = 10.0) -> None:
        elem = self.wait_for(selector, timeout=timeout)
        elem.long_click(duration=duration)
        self._delay()

    def type_text(self, selector: Selector, text: str, clear: bool = True, timeout: float = 10.0) -> None:
        elem = self.wait_for(selector, timeout=timeout)
        if clear:
            elem.clear_text()
        elem.set_text(text)
        self._delay()

    def clear_text(self, selector: Selector, timeout: float = 5.0) -> None:
        elem = self.wait_for(selector, timeout=timeout)
        elem.clear_text()
        self._delay()

    def press_key(self, key: str) -> None:
        self._require_device().press(key)
        self._delay()

    def hide_keyboard(self) -> None:
        try:
            self.press_key("back")
        except Exception:
            pass

    def get_clipboard(self) -> str:
        return str(self._require_device().clipboard)

    def set_clipboard(self, text: str) -> None:
        self._require_device().set_clipboard(text)
        self._delay()

    def swipe(self, direction: str = "up", scale: float = 0.8, steps: int = 10) -> None:
        self._require_device().swipe_ext(direction, scale=scale, steps=steps)
        self._delay()

    def scroll_to(self, selector: Selector, direction: str = "down", max_swipes: int = 5) -> bool:
        for _ in range(max_swipes):
            if self.exists(selector, timeout=0.2):
                return True
            self.swipe(direction=direction, scale=0.6)
        return self.exists(selector, timeout=0.5)

    # ------------------------------------------------------------------
    # 6. Diagnostics
    # ------------------------------------------------------------------

    def take_screenshot(self, filename: Optional[str] = None) -> str:
        os.makedirs(self.config.screenshots_dir, exist_ok=True)
        fname = filename or f"screenshot_{int(time.time())}.png"
        path = os.path.join(self.config.screenshots_dir, fname)
        self._require_device().screenshot(path)
        return path

    def dump_hierarchy(self) -> str:
        return str(self._require_device().dump_hierarchy())
