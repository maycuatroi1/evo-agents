"""Keep the machine awake while the daemon holds runs, and notice when it slept all the same."""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys
import time
from collections.abc import Callable
from typing import Protocol

from evo_agents.worker import platform as platforms

log = logging.getLogger("evo_agents.worker")

ASSERTION_TYPES = ("PreventUserIdleSystemSleep", "PreventSystemSleep")
ASSERTION_NAME = "evo-agents worker"
MAX_NAME_CHARS = 128
LEVEL_ON = 255
UTF8 = 0x08000100
IOKIT = "/System/Library/Frameworks/IOKit.framework/IOKit"
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"

WAKE_SLACK_SECONDS = 30.0
WAKE_HOLD_SECONDS = 120.0


def _through_sleep_id(platform: str) -> int | None:
    return platforms.of(platform).clock_through_sleep()


_THROUGH_SLEEP = _through_sleep_id(sys.platform)


def clock_through_sleep() -> float:
    if _THROUGH_SLEEP is None:
        return time.time()
    return time.clock_gettime(_THROUGH_SLEEP)


class PowerUnavailable(Exception):
    pass


class Power(Protocol):
    def hold(self, name: str) -> list[int]: ...

    def release(self, held: list[int]) -> None: ...


class MacPower:
    def __init__(self):
        try:
            iokit = ctypes.CDLL(ctypes.util.find_library("IOKit") or IOKIT)
            cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation") or CORE_FOUNDATION)
        except OSError as exc:
            raise PowerUnavailable(f"IOKit could not be loaded: {exc}") from exc
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFRelease.restype = None
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        create = iokit.IOPMAssertionCreateWithName
        create.restype = ctypes.c_int32
        create.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        iokit.IOPMAssertionRelease.restype = ctypes.c_int32
        iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        self._cf, self._iokit = cf, iokit

    def _string(self, text: str) -> int:
        made = self._cf.CFStringCreateWithCString(None, text.encode("utf-8"), UTF8)
        if not made:
            raise PowerUnavailable(f"CoreFoundation could not make the string {text!r}")
        return made

    def hold(self, name: str) -> list[int]:
        held: list[int] = []
        try:
            for kind in ASSERTION_TYPES:
                kind_ref = self._string(kind)
                try:
                    name_ref = self._string(name[:MAX_NAME_CHARS])
                    try:
                        found = ctypes.c_uint32(0)
                        status = self._iokit.IOPMAssertionCreateWithName(
                            kind_ref, LEVEL_ON, name_ref, ctypes.byref(found)
                        )
                    finally:
                        self._cf.CFRelease(name_ref)
                finally:
                    self._cf.CFRelease(kind_ref)
                if status != 0:
                    raise PowerUnavailable(f"IOPMAssertionCreateWithName({kind}) returned {status & 0xFFFFFFFF:#010x}")
                held.append(found.value)
        except BaseException:
            self.release(held)
            raise
        return held

    def release(self, held: list[int]) -> None:
        failed = [f"{ident}: {status & 0xFFFFFFFF:#010x}" for ident in held if (status := self._release(ident))]
        if failed:
            raise PowerUnavailable(f"IOPMAssertionRelease failed for {', '.join(failed)}")

    def _release(self, ident: int) -> int:
        return self._iokit.IOPMAssertionRelease(ident)


def power_for(platform: str | None = None) -> Power:
    return platforms.of(platform or None).power()


class KeepAwake:
    def __init__(self, name: str, power: Callable[[], Power] = power_for):
        self.name = f"{ASSERTION_NAME} {name}: holding runs"[:MAX_NAME_CHARS]
        self._power_for = power
        self._power: Power | None = None
        self._held: list[int] | None = None
        self._said_unavailable = False

    @property
    def holding(self) -> bool:
        return self._held is not None

    def update(self, runs: int) -> None:
        try:
            if runs > 0 and self._held is None:
                self._hold()
            elif runs <= 0 and self._held is not None:
                self._release()
        except Exception:
            log.exception("keeping the machine awake failed")

    def close(self) -> None:
        self.update(0)

    def _hold(self) -> None:
        try:
            if self._power is None:
                self._power = self._power_for()
            self._held = self._power.hold(self.name)
        except Exception as exc:
            if not self._said_unavailable:
                self._said_unavailable = True
                log.warning(
                    "no power assertion: the machine may sleep while the worker holds runs",
                    extra={"reason": str(exc) or type(exc).__name__},
                )
            return
        log.info(
            "power assertion held: the machine stays awake while the worker holds runs",
            extra={"assertions": list(ASSERTION_TYPES), "assertion_name": self.name},
        )

    def _release(self) -> None:
        held, self._held = self._held, None
        try:
            self._power.release(held)
        except Exception as exc:
            log.warning("a power assertion was not released", extra={"error": str(exc) or type(exc).__name__})
            return
        log.info("power assertion released: the worker holds no run")


class WakeWatch:
    def __init__(
        self,
        *,
        wall: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        slack: float = WAKE_SLACK_SECONDS,
        hold: float = WAKE_HOLD_SECONDS,
    ):
        self.wall, self.monotonic = wall, monotonic
        self.slack, self.hold = slack, hold
        self.wakes = 0
        self._turns: dict[str, tuple[float, float]] = {}
        self._hold_until = float("-inf")
        self._slept_until = float("-inf")

    def turn(self, loop: str) -> float | None:
        wall, monotonic = self.wall(), self.monotonic()
        previous = self._turns.get(loop)
        self._turns[loop] = (wall, monotonic)
        if previous is None:
            return None
        gap, expected = wall - previous[0], monotonic - previous[1]
        slept = gap - expected
        if slept <= self.slack:
            return None
        self._hold_until = max(self._hold_until, monotonic + self.hold)
        if previous[0] >= self._slept_until:
            self.wakes += 1
            log.warning(
                "wake detected",
                extra={
                    "loop": loop,
                    "gap_s": round(gap, 1),
                    "expected_s": round(expected, 1),
                    "slept_s": round(slept, 1),
                    "no_claims_for_s": self.hold,
                },
            )
        self._slept_until = max(self._slept_until, wall)
        return slept

    def hold_left(self) -> float:
        return max(0.0, self._hold_until - self.monotonic())
