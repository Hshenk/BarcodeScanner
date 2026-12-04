"""Build the program into dist/FoodBankInventory, check that it starts, and zip it.

Run from the project folder with the venv active:  python build.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import PyInstaller.__main__

from foodbank import __version__

ROOT = Path(__file__).resolve().parent
NAME = "FoodBankInventory"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
PROGRAM = DIST / NAME
EXE = PROGRAM / f"{NAME}.exe"
ICON = ROOT / "foodbank" / "resources" / "icon.ico"
STARTUP_SECONDS = 60
STAY_OPEN_SECONDS = 3


def run_tests() -> None:
	print("Running the tests...", flush=True)
	if subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT).returncode != 0:
		sys.exit("The tests failed, so nothing was built.")


def build() -> None:
	print("Building...", flush=True)
	shutil.rmtree(BUILD, ignore_errors=True)
	shutil.rmtree(DIST, ignore_errors=True)
	PyInstaller.__main__.run([
		str(ROOT / "run.py"),
		"--name", NAME,
		"--windowed",
		"--icon", str(ICON),
		"--add-data", f"{ICON}{os.pathsep}foodbank/resources",
		"--workpath", str(BUILD),
		"--specpath", str(BUILD),
		"--distpath", str(DIST),
		"--noconfirm",
		"--clean",
		"--log-level", "WARN",
	])


def check_it_starts() -> None:
	"""Start the built program with a throwaway data folder and check that it gets going without errors."""
	print("Checking that the built program starts...", flush=True)
	with tempfile.TemporaryDirectory() as folder:
		data = Path(folder) / "data"
		problem = run_briefly(data)
		log = data / "logs" / "foodbank.log"
		log_lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
	if problem:
		sys.exit(problem + "\n\nThe end of its log:\n" + "\n".join(log_lines[-20:]))
	errors = [line for line in log_lines if " ERROR " in line or " CRITICAL " in line]
	if errors:
		sys.exit("The built program logged problems:\n" + "\n".join(errors))


def run_briefly(data: Path) -> str:
	"""Run the built program until it has made its first daily backup. Returns what went wrong, or "".

	The backup is made while the main window is being built, so once it exists every
	screen has been created and every module has been imported.
	"""
	env = dict(os.environ, FOODBANK_DATA_DIR=str(data), QT_QPA_PLATFORM="offscreen")
	process = subprocess.Popen([str(EXE)], env=env)
	try:
		deadline = time.monotonic() + STARTUP_SECONDS
		while not list((data / "backups").glob("inventory-*.db")):
			if process.poll() is not None:
				return f"The built program closed by itself (exit code {process.returncode})."
			if time.monotonic() > deadline:
				return f"The built program didn't finish starting within {STARTUP_SECONDS} seconds."
			time.sleep(0.5)
		time.sleep(STAY_OPEN_SECONDS)
		if process.poll() is not None:
			return f"The built program closed by itself (exit code {process.returncode})."
		return ""
	finally:
		process.kill()
		process.wait()


def make_zip() -> Path:
	archive = shutil.make_archive(str(DIST / f"{NAME}-{__version__}"), "zip", root_dir=DIST, base_dir=NAME)
	return Path(archive)


def folder_size_mb(folder: Path) -> float:
	return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file()) / 1_000_000


def main() -> None:
	run_tests()
	build()
	check_it_starts()
	archive = make_zip()
	print()
	print(f"Built version {__version__}: {EXE} ({folder_size_mb(PROGRAM):.0f} MB)")
	print(f"Zipped for the flash drive: {archive} ({archive.stat().st_size / 1_000_000:.0f} MB)")


if __name__ == "__main__":
	main()
