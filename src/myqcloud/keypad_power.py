"""Battery and power mode samples reported by a Video Keypad."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass

POWER_MAX_AGE = 12 * 60 * 60


@dataclass(frozen=True, slots=True)
class KeypadPower:
    """A reported battery level and power mode with its retrieval timestamp."""

    sampled_at: float
    battery_percent: float | None
    sleep_mode: str | None

    @classmethod
    def from_device(cls, device: Mapping[str, object]) -> KeypadPower:
        """Validate a device power report and timestamp its retrieval."""
        status = device.get("status")
        power = status.get("pwr") if isinstance(status, dict) else None
        if not isinstance(power, dict):
            raise ValueError("Keypad response contains no power report")
        battery = power.get("battLv")
        level = (
            float(battery)
            if isinstance(battery, int | float)
            and not isinstance(battery, bool)
            and 0 <= battery <= 100
            and math.isfinite(battery)
            else None
        )
        mode = power.get("sleepMode")
        return cls(
            time.time(),
            level,
            mode if isinstance(mode, str) and mode in {"FP", "LPDS"} else None,
        )

    @classmethod
    def from_storage(cls, data: Mapping[str, object]) -> KeypadPower | None:
        """Restore a valid cached sample while preserving its original age."""
        sampled = data.get("sampled_at")
        if (
            not isinstance(sampled, int | float)
            or isinstance(sampled, bool)
            or sampled <= 0
            or sampled > time.time() + 60
            or not math.isfinite(sampled)
        ):
            return None
        value = cls.from_device(
            {
                "status": {
                    "pwr": {
                        "battLv": data.get("battery_percent"),
                        "sleepMode": data.get("sleep_mode"),
                    }
                }
            }
        )
        return cls(float(sampled), value.battery_percent, value.sleep_mode)

    @property
    def fresh(self) -> bool:
        """Return whether the sample remains within the cache lifetime."""
        return 0 <= time.time() - self.sampled_at < POWER_MAX_AGE

    def as_dict(self) -> dict[str, float | str | None]:
        """Serialize the sample for the private power cache."""
        return asdict(self)
