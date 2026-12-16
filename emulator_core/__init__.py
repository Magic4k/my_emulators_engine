"""
emulator_core — Modular Android Emulator Lifecycle, ADB/UiAutomator2 Control,
Rule-Based Screen Detection & Parallel Device Orchestration.
"""

from __future__ import annotations

from .config import (
    ControllerConfig,
    OrchestratorConfig,
    PopupRule,
    ScreenSignature,
)
from .controller import EmulatorController
from .ldplayer import CommandResult, LDInstance, LDPlayerManager
from .orchestrator import (
    DeviceLease,
    DevicePool,
    EmulatorOrchestrator,
    OrchestratorSummary,
    PortAllocator,
    TaskResult,
)
from .screen_detector import ScreenDetector

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "ControllerConfig",
    "OrchestratorConfig",
    "PopupRule",
    "ScreenSignature",
    "CommandResult",
    "LDInstance",
    "LDPlayerManager",
    "EmulatorController",
    "ScreenDetector",
    "PortAllocator",
    "DeviceLease",
    "DevicePool",
    "TaskResult",
    "OrchestratorSummary",
    "EmulatorOrchestrator",
]
