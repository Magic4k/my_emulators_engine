"""
Rule-based single-pass XML Screen Detector & Forensic Snapshot Inspector.

Identifies the active UI screen in a single XML hierarchy dump (<100ms) without
polling loops, and records structured forensic diagnostics (visible TextViews,
Buttons, EditTexts, and a timestamped screenshot) whenever an unexpected screen
appears during automated QA runs.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import ScreenSignature

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS = frozenset({"password", "pass", "passwd", "secret", "token", "api_key", "otp", "pin"})


def _mask_context(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not context:
        return {}
    masked: Dict[str, Any] = {}
    for k, v in context.items():
        if any(s in str(k).lower() for s in _SENSITIVE_KEYS):
            masked[k] = "***"
        else:
            masked[k] = v
    return masked


class ScreenDetector:
    """
    Declarative screen state fingerprinter and forensic UI inspector.
    """

    LAUNCHER_STATE = "LAUNCHER"
    UNKNOWN_STATE = "UNKNOWN"

    def __init__(
        self,
        device: Any,
        *,
        package_name: Optional[str] = None,
        signatures: Optional[Sequence[ScreenSignature]] = None,
        screenshots_dir: str = "logs/screenshots",
        error_log_path: str = "logs/error.log",
    ) -> None:
        self.d = device
        self.package_name = package_name
        self.signatures: List[ScreenSignature] = list(signatures or [])
        self.screenshots_dir = screenshots_dir
        self.error_log_path = error_log_path

    def register(self, signature: ScreenSignature) -> None:
        """Append a screen signature rule (evaluated in registration order)."""
        self.signatures.append(signature)

    def detect_screen(self) -> str:
        """
        Capture a single XML hierarchy dump and return the first matching state name.
        Returns `LAUNCHER` if the foreground package does not match `package_name`,
        or `UNKNOWN` if no signature matches.
        """
        try:
            if self.package_name:
                curr_app = self.d.app_current() or {}
                if curr_app.get("package") != self.package_name:
                    return self.LAUNCHER_STATE
            xml = str(self.d.dump_hierarchy())
        except Exception as exc:
            logger.warning("Failed to dump UI hierarchy: %s", exc)
            return self.UNKNOWN_STATE

        for sig in self.signatures:
            if sig.matches(xml):
                return sig.state
        return self.UNKNOWN_STATE

    def wait_for_screen(
        self,
        expected: Iterable[str],
        *,
        timeout: float = 10.0,
        poll_interval: float = 0.25,
    ) -> str:
        """Poll `detect_screen()` until one of `expected` states appears or timeout expires."""
        targets = set(expected)
        deadline = time.monotonic() + max(0.0, timeout)
        last_state = self.UNKNOWN_STATE
        while True:
            last_state = self.detect_screen()
            if last_state in targets:
                return last_state
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for screen in {sorted(targets)}; last detected: {last_state}"
                )
            time.sleep(poll_interval)

    def inspect_current_screen(self) -> Dict[str, List[Dict[str, str]]]:
        """Collect visible TextView, Button, and EditText metadata for debugging."""
        inspection: Dict[str, List[Dict[str, str]]] = {
            "text_views": [],
            "buttons": [],
            "edit_texts": [],
        }
        try:
            for elem in self.d(className="android.widget.TextView"):
                txt = elem.get_text()
                if txt and str(txt).strip():
                    inspection["text_views"].append({"text": str(txt).strip()})

            for elem in self.d(className="android.widget.Button"):
                txt = elem.get_text() or ""
                info = getattr(elem, "info", {}) or {}
                desc = info.get("contentDescription") or ""
                inspection["buttons"].append({"text": str(txt).strip(), "desc": str(desc).strip()})

            for elem in self.d(className="android.widget.EditText"):
                info = getattr(elem, "info", {}) or {}
                res_id = info.get("resourceName") or ""
                hint = info.get("hint") or ""
                inspection["edit_texts"].append({"resourceId": str(res_id), "hint": str(hint)})
        except Exception as exc:
            logger.debug("Screen inspection error: %s", exc)
        return inspection

    def capture_forensic_snapshot(
        self,
        step_name: str,
        *,
        context: Optional[Dict[str, Any]] = None,
        reason: str = "Unexpected screen or transition failure",
    ) -> str:
        """
        Record a full diagnostic snapshot on failure:
        - Saves a timestamped screenshot
        - Captures detected state + visible TextViews, Buttons, and EditTexts
        - Appends a masked, human-readable entry to `error_log_path`
        """
        os.makedirs(self.screenshots_dir, exist_ok=True)
        log_dir = os.path.dirname(self.error_log_path)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)

        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        epoch = int(time.time())
        safe_step = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in step_name)
        screenshot_path = os.path.join(self.screenshots_dir, f"error_{safe_step}_{epoch}.png")

        try:
            self.d.screenshot(screenshot_path)
        except Exception as exc:
            screenshot_path = f"Screenshot failed: {exc}"

        elements = self.inspect_current_screen()
        state = self.detect_screen()
        safe_ctx = _mask_context(context)

        lines = [
            "=" * 80,
            f"[{timestamp}] UNEXPECTED SCREEN / STEP FAILURE",
            f"Step: {step_name} | Detected State: {state} | Reason: {reason}",
            f"Context: {safe_ctx}",
            f"Screenshot: {screenshot_path}",
            "--- Visible TextViews ---",
        ]
        if elements["text_views"]:
            lines.extend(f"  - Text: '{tv['text']}'" for tv in elements["text_views"])
        else:
            lines.append("  (none)")

        lines.append("--- Visible Buttons ---")
        if elements["buttons"]:
            lines.extend(
                f"  - Button: text='{b['text']}', desc='{b['desc']}'" for b in elements["buttons"]
            )
        else:
            lines.append("  (none)")

        lines.append("--- Visible EditTexts ---")
        if elements["edit_texts"]:
            lines.extend(
                f"  - Input: resourceId='{et['resourceId']}', hint='{et['hint']}'"
                for et in elements["edit_texts"]
            )
        else:
            lines.append("  (none)")

        lines.append("=" * 80 + "\n")
        report = "\n".join(lines)

        with open(self.error_log_path, "a", encoding="utf-8") as fh:
            fh.write(report)

        return report
