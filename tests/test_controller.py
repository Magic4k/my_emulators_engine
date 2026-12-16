"""Unit tests for EmulatorController using mocked ADB and uiautomator2 handles."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, List, Tuple

import emulator_core as ec


class _FakeShellResult:
    def __init__(self, output: str = "") -> None:
        self.output = output


class _FakeElement:
    def __init__(self, *, exists: bool = True, text: str = "OK") -> None:
        self.exists = exists
        self._text = text
        self.clicked = 0
        self.long_clicked = 0
        self.cleared = 0
        self.typed: List[str] = []

    def wait(self, timeout: float = 0.0) -> bool:
        return self.exists

    def wait_gone(self, timeout: float = 0.0) -> bool:
        return not self.exists

    def click(self) -> None:
        self.clicked += 1

    def long_click(self, duration: float = 1.0) -> None:
        self.long_clicked += 1

    def clear_text(self) -> None:
        self.cleared += 1

    def set_text(self, value: str) -> None:
        self.typed.append(value)

    def get_text(self) -> str:
        return self._text


class _FakeWatcherChain:
    def __init__(self, rules: List[Tuple[str, ...]], current: List[str]) -> None:
        self._rules = rules
        self._current = current

    def when(self, text: str) -> "_FakeWatcherChain":
        self._current.append(text)
        return self

    def click(self) -> None:
        self._rules.append(tuple(self._current))


class _FakeWatcher:
    def __init__(self) -> None:
        self.rules: List[Tuple[str, ...]] = []
        self.started = False
        self.stopped = False
        self.interval = 0.0

    def when(self, text: str) -> _FakeWatcherChain:
        return _FakeWatcherChain(self.rules, [text])

    def start(self, interval: float = 1.5) -> None:
        self.started = True
        self.interval = interval

    def stop(self) -> None:
        self.stopped = True


class _FakeU2Device:
    def __init__(self, serial: str) -> None:
        self.serial = serial
        self.info = {"displayWidth": 1080, "displayHeight": 1920}
        self.shell_commands: List[str] = []
        self.fastinput: bool = False
        self.app_actions: List[Tuple[str, str]] = []
        self.watcher = _FakeWatcher()
        self.elements: dict[Any, _FakeElement] = {}
        self.pressed_keys: List[str] = []
        self.clipboard = ""
        self.swipes: List[str] = []

    def shell(self, cmd: str) -> _FakeShellResult:
        self.shell_commands.append(cmd)
        return _FakeShellResult("ok")

    def set_fastinput_ime(self, enable: bool) -> None:
        self.fastinput = enable

    def app_start(self, pkg: str) -> None:
        self.app_actions.append(("start", pkg))

    def app_stop(self, pkg: str) -> None:
        self.app_actions.append(("stop", pkg))

    def app_clear(self, pkg: str) -> None:
        self.app_actions.append(("clear", pkg))

    def press(self, key: str) -> None:
        self.pressed_keys.append(key)

    def set_clipboard(self, text: str) -> None:
        self.clipboard = text

    def swipe_ext(self, direction: str, scale: float = 0.8, steps: int = 10) -> None:
        self.swipes.append(direction)

    def screenshot(self, path: str) -> None:
        Path(path).write_bytes(b"PNG")

    def dump_hierarchy(self) -> str:
        return "<hierarchy><node text='Login'/></hierarchy>"

    def xpath(self, expr: str) -> _FakeElement:
        return self.elements.setdefault(("xpath", expr), _FakeElement(exists=True, text="XPathText"))

    def __call__(self, *args: Any, **kwargs: Any) -> _FakeElement:
        key = tuple(sorted(kwargs.items())) if kwargs else args
        return self.elements.setdefault(key, _FakeElement(exists=True, text="ElemText"))


class _FakeAdbDeviceEntry:
    def __init__(self, serial: str) -> None:
        self.serial = serial


class _FakeAdbClient:
    def __init__(self, serials: List[str]) -> None:
        self._serials = serials
        self.connected_tcp: List[str] = []

    def device_list(self) -> List[_FakeAdbDeviceEntry]:
        return [_FakeAdbDeviceEntry(s) for s in self._serials]

    def connect(self, target: str) -> None:
        self.connected_tcp.append(target)

    def device(self, serial: str) -> _FakeAdbDeviceEntry:
        return _FakeAdbDeviceEntry(serial)


class TestEmulatorController(unittest.TestCase):
    def test_connect_auto_discover_and_tuning(self):
        fake_u2 = _FakeU2Device("127.0.0.1:16416")
        fake_adb = _FakeAdbClient(["127.0.0.1:16416"])
        cfg = ec.ControllerConfig(
            target_package="com.example.app",
            action_delay_range=(0.0, 0.0),
        )
        ctrl = ec.EmulatorController(
            config=cfg,
            u2_connector=lambda s: fake_u2,
            adb_client=fake_adb,
        )

        with ctrl:
            self.assertTrue(ctrl.is_connected())
            self.assertEqual(ctrl.serial, "127.0.0.1:16416")
            self.assertIn("127.0.0.1:16416", fake_adb.connected_tcp)
            self.assertTrue(fake_u2.fastinput)
            self.assertIn("settings put global window_animation_scale 0", fake_u2.shell_commands)

            ctrl.set_proxy("10.0.0.1", 8080)
            ctrl.clear_proxy()
            self.assertIn("settings put global http_proxy 10.0.0.1:8080", fake_u2.shell_commands)
            self.assertIn("settings put global http_proxy :0", fake_u2.shell_commands)

            ctrl.register_popup_rule("Allow notifications", "Don't allow")
            ctrl.start_watchers(interval=0.5)
            self.assertTrue(fake_u2.watcher.started)
            self.assertEqual(len(fake_u2.watcher.rules), 2)

        self.assertTrue(fake_u2.watcher.stopped)
        self.assertFalse(ctrl.is_connected())

    def test_selectors_interactions_and_diagnostics(self):
        fake_u2 = _FakeU2Device("emulator-5554")
        fake_adb = _FakeAdbClient(["emulator-5554"])

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ec.ControllerConfig(
                target_package="com.example.app",
                action_delay_range=(0.0, 0.0),
                screenshots_dir=tmp,
            )
            ctrl = ec.EmulatorController(
                serial="emulator-5554",
                config=cfg,
                u2_connector=lambda s: fake_u2,
                adb_client=fake_adb,
            )
            with ctrl:
                ctrl.restart_app()
                ctrl.clear_app_data()
                self.assertEqual(
                    fake_u2.app_actions,
                    [("stop", "com.example.app"), ("start", "com.example.app"), ("clear", "com.example.app")],
                )

                # Text, dict, and XPath selectors
                self.assertTrue(ctrl.click("Sign in"))
                self.assertEqual(ctrl.get_text("//android.widget.TextView[@text='Hello']"), "XPathText")
                ctrl.type_text({"resourceId": "com.example:id/email"}, "qa@example.com")
                elem = fake_u2.elements[(("resourceId", "com.example:id/email"),)]
                self.assertEqual(elem.cleared, 1)
                self.assertEqual(elem.typed, ["qa@example.com"])

                # Missing element raises TimeoutError on wait_for, returns False on click_if_exists
                fake_u2.elements[(("text", "Missing"),)] = _FakeElement(exists=False)
                self.assertFalse(ctrl.click_if_exists("Missing", timeout=0.01))
                with self.assertRaises(TimeoutError):
                    ctrl.wait_for("Missing", timeout=0.01)

                # Clipboard, key press, screenshot, hierarchy
                ctrl.set_clipboard("OTP-4829")
                self.assertEqual(ctrl.get_clipboard(), "OTP-4829")
                ctrl.press_key("enter")
                self.assertIn("enter", fake_u2.pressed_keys)
                shot_path = ctrl.take_screenshot("check.png")
                self.assertTrue(Path(shot_path).exists())
                self.assertIn("Login", ctrl.dump_hierarchy())


if __name__ == "__main__":
    unittest.main()
