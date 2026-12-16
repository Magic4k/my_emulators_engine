"""Unit tests for rule-based ScreenDetector and forensic snapshots."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, List

import emulator_core as ec


class _FakeWidget:
    def __init__(self, text: str = "", info: dict | None = None) -> None:
        self._text = text
        self.info = info or {}

    def get_text(self) -> str:
        return self._text


class _FakeScreenDevice:
    def __init__(self, package: str, xml_sequence: List[str]) -> None:
        self.package = package
        self._xmls = list(xml_sequence)
        self._idx = 0

    def app_current(self) -> dict:
        return {"package": self.package}

    def dump_hierarchy(self) -> str:
        val = self._xmls[min(self._idx, len(self._xmls) - 1)]
        self._idx += 1
        return val

    def screenshot(self, path: str) -> None:
        Path(path).write_bytes(b"FAKE_SCREENSHOT")

    def __call__(self, **kwargs: Any) -> List[_FakeWidget]:
        cls = kwargs.get("className")
        if cls == "android.widget.TextView":
            return [_FakeWidget("Unexpected Error"), _FakeWidget("Try again later")]
        if cls == "android.widget.Button":
            return [_FakeWidget("Retry", {"contentDescription": "retry_btn"})]
        if cls == "android.widget.EditText":
            return [_FakeWidget("", {"resourceName": "com.example:id/code", "hint": "Enter code"})]
        return []


class TestScreenDetector(unittest.TestCase):
    def test_single_pass_detection_and_wait_for_screen(self):
        signatures = [
            ec.ScreenSignature(state="OTP", all_of=("Verification", "Resend")),
            ec.ScreenSignature(state="LOGIN", any_of=("Sign in", "Log in"), none_of=("Verification",)),
            ec.ScreenSignature(state="HOME", any_of=("Dashboard",), case_sensitive=False),
        ]

        dev = _FakeScreenDevice(
            package="com.example.app",
            xml_sequence=[
                "<hierarchy><node text='Loading...'/></hierarchy>",
                "<hierarchy><node text='Sign in'/><node text='Password'/></hierarchy>",
                "<hierarchy><node text='Verification'/><node text='Resend'/></hierarchy>",
                "<hierarchy><node text='dashboard'/></hierarchy>",
            ],
        )
        detector = ec.ScreenDetector(dev, package_name="com.example.app", signatures=signatures)

        self.assertEqual(detector.detect_screen(), "UNKNOWN")
        self.assertEqual(detector.wait_for_screen(["LOGIN", "HOME"], timeout=1.0, poll_interval=0.01), "LOGIN")
        self.assertEqual(detector.detect_screen(), "OTP")
        self.assertEqual(detector.detect_screen(), "HOME")

        # Backgrounded / different package returns LAUNCHER
        dev.package = "com.android.launcher"
        self.assertEqual(detector.detect_screen(), "LAUNCHER")

    def test_forensic_snapshot_masks_secrets_and_writes_artifacts(self):
        dev = _FakeScreenDevice(
            package="com.example.app",
            xml_sequence=["<hierarchy><node text='Unexpected Error'/></hierarchy>"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            shots = str(Path(tmp) / "shots")
            log_file = str(Path(tmp) / "error.log")
            detector = ec.ScreenDetector(
                dev,
                package_name="com.example.app",
                screenshots_dir=shots,
                error_log_path=log_file,
            )
            report = detector.capture_forensic_snapshot(
                step_name="checkout_submit",
                context={"user": "qa_user_1", "password": "super-secret-value", "otp_code": "123456"},
                reason="Unhandled modal dialog",
            )
            self.assertIn("checkout_submit", report)
            self.assertIn("Unexpected Error", report)
            self.assertIn("retry_btn", report)
            self.assertIn("com.example:id/code", report)
            self.assertNotIn("super-secret-value", report)
            self.assertNotIn("123456", report)
            self.assertIn("***", report)
            self.assertTrue(Path(log_file).exists())
            self.assertEqual(len(list(Path(shots).glob("*.png"))), 1)


if __name__ == "__main__":
    unittest.main()
