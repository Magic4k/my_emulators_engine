"""Unit tests for LDPlayerManager (mocked ldconsole and adb runner)."""

from __future__ import annotations

import subprocess
import unittest
from typing import List, Sequence

import emulator_core as ec


class TestLDPlayerManager(unittest.TestCase):
    def test_list_detailed_and_index_lookup(self):
        list2_output = (
            "0,LDPlayer,1001,2001,1,4500,4501\n"
            "1,worker_alpha,1002,2002,1,4600,4601\n"
            "2,worker_beta,0,0,0,-1,-1\n"
        )
        calls: List[List[str]] = []

        def fake_runner(args: Sequence[str], timeout: float) -> ec.CommandResult:
            calls.append(list(args))
            if args[-1] == "list2":
                return ec.CommandResult(0, list2_output, "")
            if args[-1] == "list":
                return ec.CommandResult(0, "LDPlayer\nworker_alpha\nworker_beta\n", "")
            return ec.CommandResult(0, "", "")

        mgr = ec.LDPlayerManager("ldconsole.exe", runner=fake_runner)
        detailed = mgr.list_detailed()
        self.assertEqual(len(detailed), 3)
        self.assertEqual(detailed[0].name, "LDPlayer")
        self.assertTrue(detailed[0].is_running)
        self.assertEqual(detailed[1].pid, 4600)
        self.assertFalse(detailed[2].is_running)
        self.assertEqual(mgr.get_index_by_name("worker_alpha"), 1)
        self.assertIsNone(mgr.get_index_by_name("missing"))
        self.assertEqual(mgr.list_instances(), ["LDPlayer", "worker_alpha", "worker_beta"])

    def test_adb_device_parsing_and_instance_mapping(self):
        list2_output = (
            "0,LDPlayer,1,2,1,100,101\n"
            "1,worker_one,3,4,1,200,201\n"
            "2,worker_stopped,0,0,0,-1,-1\n"
        )
        adb_output = (
            "List of devices attached\n"
            "emulator-5554\tdevice\n"
            "emulator-5556\tdevice\n"
            "emulator-5558\toffline\n"
        )

        def fake_runner(args: Sequence[str], timeout: float) -> ec.CommandResult:
            if args[0] == "adb" and args[1] == "devices":
                return ec.CommandResult(0, adb_output, "")
            if args[-1] == "list2":
                return ec.CommandResult(0, list2_output, "")
            return ec.CommandResult(0, "", "")

        mgr = ec.LDPlayerManager("ldconsole.exe", adb_path="adb", runner=fake_runner)
        self.assertEqual(mgr.get_adb_devices(online_only=True), ["emulator-5554", "emulator-5556"])
        self.assertEqual(
            mgr.get_adb_devices(online_only=False),
            ["emulator-5554", "emulator-5556", "emulator-5558"],
        )

        mapping = mgr.map_instances_to_adb()
        self.assertEqual(mapping, {"emulator-5554": "LDPlayer", "emulator-5556": "worker_one"})
        self.assertEqual(mgr.get_serial_by_instance("worker_one"), "emulator-5556")
        self.assertIsNone(mgr.get_serial_by_instance("worker_stopped"))

    def test_lifecycle_commands_and_timeout_handling(self):
        recorded: List[List[str]] = []

        def fake_runner(args: Sequence[str], timeout: float) -> ec.CommandResult:
            recorded.append(list(args))
            if "reboot" in args:
                raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)
            return ec.CommandResult(0, "ok", "")

        mgr = ec.LDPlayerManager("ldconsole.exe", runner=fake_runner)
        self.assertTrue(mgr.launch_instance("worker_1"))
        self.assertTrue(mgr.copy_instance("base", "worker_2"))
        self.assertTrue(mgr.quit_instance("worker_1"))
        self.assertTrue(mgr.remove_instance(name="worker_2"))
        self.assertTrue(mgr.remove_instance(index=3))
        self.assertFalse(mgr.reboot_instance("worker_1"))
        with self.assertRaises(ValueError):
            mgr.remove_instance()

        self.assertIn(["ldconsole.exe", "launch", "--name", "worker_1"], recorded)
        self.assertIn(["ldconsole.exe", "copy", "--name", "worker_2", "--from", "base"], recorded)
        name = mgr.generate_instance_name(prefix="qa", length=8)
        self.assertTrue(name.startswith("qa_"))
        self.assertEqual(len(name), 11)


if __name__ == "__main__":
    unittest.main()
