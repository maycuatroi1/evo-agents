import os
import sys
import threading
import time

from evo_agents.infra import lock as file_lock
from evo_agents.infra.lock import FileLock


def test_a_lock_is_held_against_every_other_descriptor_until_it_is_released(tmp_path):
    path = tmp_path / "x.lock"
    first = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    second = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        assert file_lock.try_lock(first) is True
        assert file_lock.try_lock(second) is False
        file_lock.unlock(first)
        assert file_lock.try_lock(second) is True
        assert file_lock.try_lock(first) is False
    finally:
        os.close(first)
        os.close(second)
    third = os.open(path, os.O_RDWR)
    try:
        assert file_lock.try_lock(third) is True
    finally:
        os.close(third)


def test_lock_waits_for_the_holder(tmp_path):
    path = tmp_path / "x.lock"
    held = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    waiter = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        assert file_lock.try_lock(held)
        threading.Timer(0.3, file_lock.unlock, (held,)).start()
        started = time.monotonic()
        file_lock.lock(waiter)
        assert time.monotonic() - started >= 0.2
        file_lock.unlock(waiter)
    finally:
        os.close(held)
        os.close(waiter)


def test_a_file_lock_makes_its_directory_and_is_held_for_the_block(tmp_path):
    lock = FileLock(tmp_path / "locks" / "x.lock")
    with lock.held() as got:
        assert got
        with lock.held(wait=0.1, poll=0.02) as again:
            assert again is False
    with lock.held() as got:
        assert got
    assert (tmp_path / "locks" / "x.lock").stat().st_mode & 0o777 == 0o600 or sys.platform == "win32"


def test_wait_lock_gets_the_lock_once_the_holder_lets_it_go(tmp_path):
    path = tmp_path / "x.lock"
    held = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    waiter = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        assert file_lock.try_lock(held)
        assert file_lock.wait_lock(waiter, 0.05, 0.01) is False
        threading.Timer(0.2, file_lock.unlock, (held,)).start()
        assert file_lock.wait_lock(waiter, 5.0, 0.02) is True
    finally:
        os.close(held)
        os.close(waiter)
