# my_emulators_engine (`emulator_core`)

[![CI](https://github.com/Magic4k/my_emulators_engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Magic4k/my_emulators_engine/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A modular Python framework for Android emulator lifecycle management, ADB / UiAutomator2 UI control, single-pass XML screen detection, and parallel multi-device QA orchestration.

## Architecture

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

| Module | Responsibility |
| --- | --- |
| `config.py` | Typed dataclasses (`ControllerConfig`, `OrchestratorConfig`, `PopupRule`, `ScreenSignature`). |
| `ldplayer.py` | Injection-safe `LDPlayerManager` wrapping `ldconsole` (`list`, `list2`, `launch`, `quit`, `reboot`, `copy`, `remove`) and mapping running instances to `adb devices` serials. |
| `controller.py` | Context-managed `EmulatorController` over `uiautomator2` + `adbutils` with auto-discovery, animation disabling, FastInput IME, app lifecycle, proxy configuration, popup watchers, unified selector resolution (dict, XPath, text), gestures, and clipboard helpers. |
| `screen_detector.py` | Declarative, single-pass XML `ScreenDetector` (`detect_screen`, `wait_for_screen`), live widget inspector (`TextView`, `Button`, `EditText`), and `capture_forensic_snapshot` with automatic secret masking. |
| `orchestrator.py` | Thread-safe `PortAllocator`, exclusive `DeviceLease` / `DevicePool`, and `EmulatorOrchestrator` for parallel multi-device execution with retries, `on_retry` recovery hooks, and cooperative `stop_event`. |

## Installation

```bash
git clone https://github.com/Magic4k/my_emulators_engine.git
cd my_emulators_engine
pip install -e .
```

Install Android runtime drivers when controlling live emulators (LDPlayer, MuMuPlayer, Android AVD):

```bash
pip install -e ".[android]"
```

Install `pytest` for development:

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

All unit tests and the offline demo use mocked ADB / UiAutomator2 handles so CI runs cleanly without a live emulator:

```bash
python examples/offline_demo.py
pytest -v
# or using unittest:
python -m unittest discover -s tests -v
```

## License

MIT
