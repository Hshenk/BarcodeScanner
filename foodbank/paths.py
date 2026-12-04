"""Where the program keeps its files.

Everything the program writes lives under one data folder that sits next to the
program, so moving to a new laptop is just copying the program folder.

- Running from source:          <project folder>/data
- Running as the packaged .exe: <folder containing the .exe>/data
- Override (tests/experiments): the FOODBANK_DATA_DIR environment variable
"""

import os
import sys
from pathlib import Path

DATA_DIR_ENV_VAR = "FOODBANK_DATA_DIR"

def is_frozen() -> bool:
	return getattr(sys, "frozen", False)

def app_dir() -> Path:
	if is_frozen():
		return Path(sys.executable).resolve().parent
	# foodbank/paths.py -> foodbank/ -> project folder
	return Path(__file__).resolve().parent.parent

def data_dir() -> Path:
	override = os.environ.get(DATA_DIR_ENV_VAR)
	path =  Path(override) if override else app_dir() / "data"
	path.mkdir(parents=True, exist_ok=True)
	return path

def db_path() -> Path:
	return data_dir() / "inventory.db"

def backups_dir() -> Path:
	path = data_dir() / "backups"
	path.mkdir(exist_ok=True)
	return path

def logs_dir() -> Path:
	path = data_dir() / "logs"
	path.mkdir(exist_ok=True)
	return path

def lock_path() -> Path:
	return data_dir() / "inventory.lock"

def resource_path(name: str) -> Path:
	"""A file shipped with the program, such as the icon. These live inside the program, not in the data folder."""
	return Path(__file__).resolve().parent / "resources" / name
