"""The guard's decision: may a task start? (docs/design.md §4)

Pure functions: no I/O. Unknown values (None) on the critical sensors make the condition NOT
satisfied (fail safe), except Low Power Mode (None = ok).
"""
from __future__ import annotations

from datetime import datetime

from idle_agent.config import Config
from idle_agent.presence import Sensors


def _away(s: Sensors, cfg: Config, now: datetime) -> tuple[bool, str | None]:
    """User away: idle long enough, or night with its shorter threshold."""
    if getattr(cfg, "rehearsal_ignore_presence", False):
        return True, None
    if s.idle_s is None:
        return False, "user idle time unknown"
    day_threshold = cfg.idle_min * 60
    night = cfg.is_night(now.hour)
    night_threshold = cfg.idle_night_min * 60
    if s.idle_s >= day_threshold or (night and s.idle_s >= night_threshold):
        return True, None
    minutes = int(s.idle_s // 60)
    if night:
        return False, (f"user active: last input {minutes} min ago "
                       f"(night: {cfg.idle_night_min} min needed)")
    return False, (f"user active: last input {minutes} min ago "
                   f"({cfg.idle_min} min needed)")


def can_start(s: Sensors, cfg: Config, now: datetime, dont_start: bool,
              our_server_running: bool = False) -> tuple[bool, list[str]]:
    """(ok, reasons why a task cannot start). ok is True only when reasons is empty."""
    reasons: list[str] = []

    ok_away, reason = _away(s, cfg, now)
    if not ok_away:
        reasons.append(reason)

    if s.on_ac_power is None:
        reasons.append("power source unknown")
    elif not s.on_ac_power:
        reasons.append("on battery power")

    if s.low_power_mode:
        reasons.append("Low Power Mode is on")

    # The lid does not matter: a Mac that stays awake with the lid closed (clamshell mode, or an app
    # such as Amphetamine) was set up that way on purpose, and one that sleeps never gets here.
    # Heat is covered by the thermal check below.

    if s.thermal_alarm is None:
        reasons.append("thermal state unknown")
    elif s.thermal_alarm:
        reasons.append("thermal alarm active")

    if s.swap_mb is None:
        reasons.append("swap unknown")
    elif s.swap_mb > cfg.swap_max_mb:
        reasons.append(f"swap too high ({s.swap_mb} MB, maximum {cfg.swap_max_mb} MB)")

    if s.llama_running and not our_server_running:
        reasons.append("another llama-server is already running")

    if dont_start:
        reasons.append("'don't start tonight' is active")

    return (not reasons), reasons


def user_back(s: Sensors, threshold_s: float = 5, cfg: Config | None = None) -> bool:
    """True when the user gave input recently (idle below the threshold). Unknown idle → False."""
    if cfg is not None and getattr(cfg, "rehearsal_ignore_presence", False):
        return False
    return s.idle_s is not None and s.idle_s < threshold_s
