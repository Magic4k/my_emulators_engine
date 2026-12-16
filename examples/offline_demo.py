"""
Offline demo showing parallel multi-emulator QA orchestration, rule-based
XML screen detection, and isolated device/port leasing without live emulators.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import emulator_core as ec


class _FakeDevice:
    """Minimal simulated uiautomator2 device for offline demonstration."""

    def __init__(self, serial: str, screen_xml: str) -> None:
        self.serial = serial
        self._xml = screen_xml
        self.info = {"displayWidth": 1080, "displayHeight": 1920}

    def app_current(self) -> dict:
        return {"package": "com.example.demoapp"}

    def dump_hierarchy(self) -> str:
        return self._xml

    def screenshot(self, path: str) -> None:
        Path(path).write_bytes(b"FAKE_PNG_DATA")

    def __call__(self, **kwargs):
        return []


def main() -> None:
    signatures = [
        ec.ScreenSignature(state="LOGIN", all_of=("Sign in", "Password")),
        ec.ScreenSignature(state="HOME", any_of=("Welcome back", "Dashboard")),
        ec.ScreenSignature(state="OTP_PROMPT", all_of=("Verification code",)),
    ]

    pool = ec.DevicePool(
        ["emulator-5554", "emulator-5556", "emulator-5558"],
        port_allocator=ec.PortAllocator(8200, 8220),
    )

    with tempfile.TemporaryDirectory() as tmp:
        def run_qa_flow(lease: ec.DeviceLease, case_name: str) -> dict:
            xml = (
                "<hierarchy><node text='Sign in'/><node text='Password'/></hierarchy>"
                if "login" in case_name
                else "<hierarchy><node text='Dashboard'/></hierarchy>"
            )
            fake_dev = _FakeDevice(lease.serial, xml)
            detector = ec.ScreenDetector(
                fake_dev,
                package_name="com.example.demoapp",
                signatures=signatures,
                screenshots_dir=str(Path(tmp) / "screenshots"),
                error_log_path=str(Path(tmp) / "error.log"),
            )
            state = detector.detect_screen()
            time.sleep(0.02)
            return {"case": case_name, "state": state, "serial": lease.serial, "port": lease.system_port}

        orchestrator = ec.EmulatorOrchestrator(
            device_pool=pool,
            task_fn=run_qa_flow,
            config=ec.OrchestratorConfig(max_workers=3, max_retries=1, retry_delay=0.01),
        )
        cases = ["login_valid", "login_invalid", "home_feed", "home_search", "login_empty", "home_profile"]
        summary = orchestrator.run(cases)
        print(
            f"Demo completed: succeeded={summary.succeeded}/{summary.total}, "
            f"retries={summary.retries}, active_devices={pool.active_count()}"
        )


if __name__ == "__main__":
    main()
