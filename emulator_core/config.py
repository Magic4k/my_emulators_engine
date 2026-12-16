"""
Typed configuration dataclasses for emulator_core.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class PopupRule:
    """Declarative background popup dismissal rule (trigger text -> action text)."""

    trigger_text: str
    action_text: str
    name: Optional[str] = None


@dataclass(frozen=True)
class ScreenSignature:
    """
    Single-pass XML screen fingerprint rule.

    A screen matches when:
    - All strings in `all_of` are present in the XML dump (if non-empty), AND
    - At least one string in `any_of` is present in the XML dump (if non-empty), AND
    - None of the strings in `none_of` are present in the XML dump.
    """

    state: str
    all_of: Tuple[str, ...] = ()
    any_of: Tuple[str, ...] = ()
    none_of: Tuple[str, ...] = ()
    case_sensitive: bool = True

    def matches(self, xml: str) -> bool:
        haystack = xml if self.case_sensitive else xml.lower()

        def _norm(s: str) -> str:
            return s if self.case_sensitive else s.lower()

        if self.all_of and not all(_norm(token) in haystack for token in self.all_of):
            return False
        if self.any_of and not any(_norm(token) in haystack for token in self.any_of):
            return False
        if self.none_of and any(_norm(token) in haystack for token in self.none_of):
            return False
        return bool(self.all_of or self.any_of)


@dataclass
class ControllerConfig:
    """Runtime settings for EmulatorController."""

    target_package: str = ""
    serial: Optional[str] = None
    disable_animations: bool = True
    fast_input: bool = True
    action_delay_range: Tuple[float, float] = (0.2, 0.5)
    watcher_interval: float = 1.5
    screenshots_dir: str = "logs/screenshots"
    error_log_path: str = "logs/error.log"
    popup_rules: List[PopupRule] = field(
        default_factory=lambda: [
            PopupRule(trigger_text="isn't responding", action_text="Wait", name="anr_wait"),
        ]
    )


@dataclass
class OrchestratorConfig:
    """Concurrency and retry settings for EmulatorOrchestrator."""

    max_workers: int = 2
    max_retries: int = 1
    retry_delay: float = 0.5
    base_system_port: int = 8200
    max_system_port: int = 8299
    ramp_up_delay: float = 0.0
