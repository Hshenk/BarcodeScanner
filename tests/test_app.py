import subprocess
import sys

from foodbank.app import claim_single_instance


def test_first_copy_gets_the_lock(tmp_path):
	lock = claim_single_instance(tmp_path / "inventory.lock")
	assert lock is not None
	assert lock.isLocked()
	lock.unlock()


def test_second_copy_is_turned_away_until_the_first_closes(tmp_path):
	path = tmp_path / "inventory.lock"
	first = claim_single_instance(path)
	assert claim_single_instance(path) is None
	first.unlock()
	again = claim_single_instance(path)
	assert again is not None
	again.unlock()


def test_lock_left_by_a_crashed_copy_is_taken_over(tmp_path):
	# A power cut or a killed program leaves the lock file behind. It mustn't keep the program closed forever.
	path = tmp_path / "inventory.lock"
	script = (
		"import os, sys\n"
		"from PySide6.QtCore import QLockFile\n"
		"lock = QLockFile(sys.argv[1])\n"
		"assert lock.tryLock(100)\n"
		"os._exit(0)  # exit without unlocking, like a crash\n"
	)
	subprocess.run([sys.executable, "-c", script, str(path)], check=True, timeout=60)
	assert path.exists()
	lock = claim_single_instance(path)
	assert lock is not None
	lock.unlock()
