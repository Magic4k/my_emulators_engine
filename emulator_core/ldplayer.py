"""
LDPlayer CLI & ADB instance lifecycle manager.

Wraps `ldconsole.exe` and `adb devices` using injection-safe argument lists,
typed instance records, and an injectable command runner for offline unit testing.
"""

from __future__ import annotations

import logging
import random
import string
import subprocess
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandResult:
    """Normalized subprocess result."""

    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class LDInstance:
    """Parsed row from `ldconsole list2`."""

    index: int
    name: str
    top_window_handle: int = 0
    bind_window_handle: int = 0
    is_running: bool = False
    pid: int = -1
    vbox_pid: int = -1


CommandRunner = Callable[[Sequence[str], float], CommandResult]


def _default_runner(args: Sequence[str], timeout: float) -> CommandResult:
    proc = subprocess.run(
        list(args),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
    )


class LDPlayerManager:
    """
    Manages LDPlayer virtual Android instances and maps them to ADB serials.
    """

    def __init__(
        self,
        ldconsole_path: str,
        adb_path: str = "adb",
        command_timeout: float = 15.0,
        runner: Optional[CommandRunner] = None,
    ) -> None:
        self.ldconsole_path = ldconsole_path
        self.adb_path = adb_path
        self.command_timeout = command_timeout
        self._runner: CommandRunner = runner or _default_runner
        self.instance_device_map: Dict[str, str] = {}

    def run_ldconsole(self, *args: str, timeout: Optional[float] = None) -> CommandResult:
        cmd = [self.ldconsole_path, *args]
        try:
            res = self._runner(cmd, timeout or self.command_timeout)
            if res.returncode != 0 and res.stderr:
                logger.warning("ldconsole %s failed (%s): %s", args, res.returncode, res.stderr.strip())
            return res
        except subprocess.TimeoutExpired:
            logger.error("ldconsole %s timed out after %ss", args, timeout or self.command_timeout)
            return CommandResult(returncode=-1, stdout="", stderr="Command timed out")
        except Exception as exc:
            logger.error("ldconsole %s raised %s", args, exc)
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    def run_adb(self, *args: str, timeout: Optional[float] = None) -> CommandResult:
        cmd = [self.adb_path, *args]
        try:
            return self._runner(cmd, timeout or self.command_timeout)
        except subprocess.TimeoutExpired:
            return CommandResult(returncode=-1, stdout="", stderr="ADB command timed out")
        except Exception as exc:
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    # ------------------------------------------------------------------
    # Instance Lifecycle
    # ------------------------------------------------------------------

    def list_instances(self) -> List[str]:
        """Return all LDPlayer instance names via `ldconsole list`."""
        res = self.run_ldconsole("list")
        if res.returncode != 0:
            return []
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]

    def list_detailed(self) -> List[LDInstance]:
        """Parse `ldconsole list2` output into typed `LDInstance` objects."""
        res = self.run_ldconsole("list2")
        if res.returncode != 0:
            return []

        instances: List[LDInstance] = []
        for raw_line in res.stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 2:
                continue
            try:
                index = int(parts[0])
            except ValueError:
                continue
            name = parts[1]
            top_hwnd = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
            bind_hwnd = int(parts[3]) if len(parts) > 3 and parts[3].lstrip("-").isdigit() else 0
            running = (parts[4] == "1") if len(parts) > 4 else False
            pid = int(parts[5]) if len(parts) > 5 and parts[5].lstrip("-").isdigit() else -1
            vbox_pid = int(parts[6]) if len(parts) > 6 and parts[6].lstrip("-").isdigit() else -1
            instances.append(
                LDInstance(
                    index=index,
                    name=name,
                    top_window_handle=top_hwnd,
                    bind_window_handle=bind_hwnd,
                    is_running=running,
                    pid=pid,
                    vbox_pid=vbox_pid,
                )
            )
        return instances

    def launch_instance(self, name: str) -> bool:
        return self.run_ldconsole("launch", "--name", name).returncode == 0

    def quit_instance(self, name: str) -> bool:
        return self.run_ldconsole("quit", "--name", name).returncode == 0

    def reboot_instance(self, name: str) -> bool:
        return self.run_ldconsole("reboot", "--name", name).returncode == 0

    def copy_instance(self, source_name: str, new_name: str) -> bool:
        return self.run_ldconsole("copy", "--name", new_name, "--from", source_name).returncode == 0

    def remove_instance(self, *, name: Optional[str] = None, index: Optional[int] = None) -> bool:
        if name:
            return self.run_ldconsole("remove", "--name", name).returncode == 0
        if index is not None:
            return self.run_ldconsole("remove", "--index", str(index)).returncode == 0
        raise ValueError("Provide either 'name' or 'index' to remove_instance()")

    @staticmethod
    def generate_instance_name(prefix: str = "instance", length: int = 6) -> str:
        alphabet = string.ascii_letters + string.digits
        suffix = "".join(random.choice(alphabet) for _ in range(length))
        return f"{prefix}_{suffix}"

    # ------------------------------------------------------------------
    # ADB Mapping & Lookups
    # ------------------------------------------------------------------

    def get_adb_devices(self, online_only: bool = True) -> List[str]:
        """Parse `adb devices` output and return connected device serials."""
        res = self.run_adb("devices")
        if res.returncode != 0:
            return []
        serials: List[str] = []
        for line in res.stdout.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                serial, state = parts[0], parts[1]
                if not online_only or state == "device":
                    serials.append(serial)
        return serials

    def get_index_by_name(self, emulator_name: str) -> Optional[int]:
        """Return the numeric LDPlayer index for a given instance name."""
        for inst in self.list_detailed():
            if inst.name == emulator_name:
                return inst.index
        return None

    def map_instances_to_adb(self) -> Dict[str, str]:
        """
        Map running LDPlayer instances to ADB serials.

        Uses `list2` running instances when available (standard LDPlayer ADB port
        formula: `emulator-(5554 + 2 * index)`), falling back to positional matching
        against `adb devices`.
        """
        online = set(self.get_adb_devices(online_only=True))
        detailed = [inst for inst in self.list_detailed() if inst.is_running]
        mapping: Dict[str, str] = {}

        if detailed:
            for inst in detailed:
                expected_serial = f"emulator-{5554 + 2 * inst.index}"
                if expected_serial in online:
                    mapping[expected_serial] = inst.name
            if mapping:
                self.instance_device_map = mapping
                return mapping

        # Fallback: positional pairing of running/listed instances with online ADB serials
        names = [inst.name for inst in detailed] if detailed else self.list_instances()
        ordered_serials = sorted(online)
        for serial, name in zip(ordered_serials, names):
            mapping[serial] = name
        self.instance_device_map = mapping
        return mapping

    def get_serial_by_instance(self, instance_name: str) -> Optional[str]:
        """Look up the ADB serial for a given LDPlayer instance name."""
        if not self.instance_device_map:
            self.map_instances_to_adb()
        for serial, name in self.instance_device_map.items():
            if name == instance_name:
                return serial
        return None
