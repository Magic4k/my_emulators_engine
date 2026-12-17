# my_emulators_engine (`emulator_core`)

[![CI](https://github.com/Magic4k/my_emulators_engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Magic4k/my_emulators_engine/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

<p align="center">
  <img src="./assets/architecture.gif" alt="my_emulators_engine Bird's-Eye Architecture" width="100%" />
</p>

A modular Python library for running Android emulators (LDPlayer, MuMuPlayer, or Android AVD) in parallel. It wraps LDPlayer CLI commands, ADB and UiAutomator2 UI control, fast single-pass XML screen detection, and isolated device/port leasing so multiple workers never step on each other.

## Why I Built This

When running automated mobile flows across several Android emulators at the same time, basic ADB/UiAutomator2 scripts usually break in four predictable ways:

1. **Port and device collisions:** Two threads grab the same emulator serial or UiAutomator2 `systemPort` at the same time. `DevicePool` + `PortAllocator` hand out exclusive `DeviceLease` context managers so every worker gets its own device and port and returns them automatically on exit.
2. **Slow, flaky waits:** Calling `time.sleep()` or querying 10 elements one by one over ADB is slow and unreliable. `EmulatorController` disables Android animations on connect, enables FastInput IME, and `ScreenDetector` reads a single XML dump (<100ms) to identify the current screen in memory.
3. **Random popups and ANR dialogs:** Android `"isn't responding"` dialogs or permission prompts stall unattended runs. Background `uiautomator2` watchers dismiss them automatically using simple `PopupRule` entries.
4. **Hard-to-debug failures:** When a run hits an unexpected screen, `ScreenDetector.capture_forensic_snapshot()` saves a screenshot and logs every visible `TextView`, `Button`, and `EditText` to `logs/error.log` while automatically masking sensitive keys (`password`, `otp`, `token`, `secret`).

## Screenshots & Live Output

### Parallel Device & Port Isolation
<p align="center">
  <img src="./assets/screenshots/03_parallel_isolation.png" alt="Parallel DeviceLease and PortAllocator Output" width="92%" />
</p>

### Forensic Snapshot on Unexpected Screens (Auto Secret Masking)
<p align="center">
  <img src="./assets/screenshots/02_forensic_snapshot.png" alt="Forensic Snapshot Output with Secret Masking" width="92%" />
</p>

### Offline Unit Tests & Demo (`pytest -v`)
<p align="center">
  <img src="./assets/screenshots/01_tests_and_demo.png" alt="Unit Tests and Offline Parallel Demo Output" width="92%" />
</p>

## How It Fits Together

```mermaid
flowchart LR
    LD["LDPlayerManager (ldconsole + adb)"] --> DP["DevicePool + PortAllocator"]
    DP --> O["EmulatorOrchestrator (ThreadPoolExecutor)"]
    O --> L["DeviceLease (serial + isolated system_port)"]
    L --> C["EmulatorController (uiautomator2 + adbutils)"]
    C --> W["Popup & ANR Watchers"]
    C --> SD["ScreenDetector (Single-Pass XML Signatures)"]
    SD --> FS["Forensic Snapshot (Screenshot + Masked error.log)"]
```

## Modules (`emulator_core/`)

| Module | What It Does |
| --- | --- |
| `config.py` | Typed config classes (`ControllerConfig`, `OrchestratorConfig`, `PopupRule`, `ScreenSignature`). |
| `ldplayer.py` | `LDPlayerManager` wrapping `ldconsole` (`list`, `list2`, `launch`, `quit`, `reboot`, `copy`, `remove`) without `shell=True`, and matching running instances to `adb devices` serials. |
| `controller.py` | Context-managed `EmulatorController` over `uiautomator2` and `adbutils`. Handles auto-discovery, turning off Android animations, FastInput typing, app start/stop/clear, proxy settings, popup watchers, unified selectors (dict, XPath, text), swipes, and clipboard helpers. |
| `screen_detector.py` | Fast `ScreenDetector` that reads one XML dump to tell which screen is open (`detect_screen`, `wait_for_screen`), lists visible `TextView`/`Button`/`EditText` items, and saves a screenshot + masked `error.log` when an unexpected screen shows up. |
| `orchestrator.py` | Thread-safe `PortAllocator`, exclusive `DeviceLease` / `DevicePool`, and `EmulatorOrchestrator` for running tasks across multiple emulators at once with retries, `on_retry` recovery hooks, and clean `stop_event` shutdown. |

## Installation

```bash
git clone https://github.com/Magic4k/my_emulators_engine.git
cd my_emulators_engine
pip install -e .
```

Install the Android drivers when running against live emulators (LDPlayer, MuMuPlayer, or Android AVD):

```bash
pip install -e ".[android]"
```

Install `pytest` for running tests:

```bash
pip install -e ".[dev]"
```

## Quickstart

```python
import emulator_core as ec

pool = ec.DevicePool(
    ["emulator-5554", "emulator-5556"],
    port_allocator=ec.PortAllocator(8200, 8250),
)

signatures = [
    ec.ScreenSignature(state="LOGIN", all_of=("Sign in", "Password")),
    ec.ScreenSignature(state="HOME", any_of=("Welcome", "Dashboard")),
]

def run_mobile_case(lease: ec.DeviceLease, test_case: str) -> str:
    cfg = ec.ControllerConfig(target_package="com.example.app", serial=lease.serial)
    with ec.EmulatorController(config=cfg) as ctrl:
        ctrl.start_watchers()
        ctrl.restart_app()
        detector = ec.ScreenDetector(ctrl.d, package_name=cfg.target_package, signatures=signatures)
        state = detector.wait_for_screen(["LOGIN", "HOME"], timeout=10.0)
        return f"{test_case}:{state}"

summary = ec.EmulatorOrchestrator(
    device_pool=pool,
    task_fn=run_mobile_case,
    config=ec.OrchestratorConfig(max_workers=2, max_retries=1),
).run(["smoke_login", "smoke_checkout"])

print(f"Passed: {summary.succeeded}/{summary.total}")
```

## Offline Demo & Tests

All tests and the offline demo use mocked ADB and UiAutomator2 handles, so CI runs fast without needing a live emulator:

```bash
python examples/offline_demo.py
pytest -v
# or with unittest:
python -m unittest discover -s tests -v
```

## License

MIT
