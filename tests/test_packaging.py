import re
import struct

from PySide6.QtGui import QIcon

from foodbank import __version__, paths
from tools.make_icon import SIZES, ico_bytes


def test_version_looks_like_a_version():
	assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_lock_file_is_in_the_data_folder(data_dir):
	assert paths.lock_path() == data_dir / "inventory.lock"


def test_resources_live_inside_the_program_not_the_data_folder(data_dir):
	assert paths.resource_path("icon.ico").parent == paths.app_dir() / "foodbank" / "resources"


def test_icon_exists_and_has_every_size(qapp):
	path = paths.resource_path("icon.ico")
	assert path.is_file(), "run: python tools/make_icon.py"
	sizes = sorted(size.width() for size in QIcon(str(path)).availableSizes())
	assert sizes == sorted(SIZES)


def test_ico_bytes_directory():
	data = ico_bytes({16: b"sixteen", 256: b"big"})
	assert struct.unpack_from("<HHH", data, 0) == (0, 1, 2)
	first = struct.unpack_from("<BBBBHHII", data, 6)
	second = struct.unpack_from("<BBBBHHII", data, 22)
	assert first == (16, 16, 0, 0, 1, 32, 7, 38)
	assert second == (0, 0, 0, 0, 1, 32, 3, 45)  # 256 is stored as 0
	assert data[38:45] == b"sixteen" and data[45:] == b"big"
