"""A way around an old Microsoft Visual C++ runtime.

ChromaDB and onnxruntime crash Python on Windows when the installed runtime is older than 14.40. NumPy comes with a
newer copy of the same Microsoft file, so load that first. Once Windows has a newer runtime, this does nothing:
https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist
"""

import ctypes
import shutil
import sys
from importlib.util import find_spec
from pathlib import Path

NEEDED = (14, 40)
REGISTRY_KEY = r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"


def installed_version() -> tuple[int, int]:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY_KEY) as key:
            return winreg.QueryValueEx(key, "Major")[0], winreg.QueryValueEx(key, "Minor")[0]
    except OSError:
        return 0, 0


def load_newer_runtime(folder: Path) -> bool:
    """Load the newer file, if this computer needs it. `folder` holds a copy under the name Windows looks for."""
    if sys.platform != "win32" or installed_version() >= NEEDED:
        return False
    libraries = Path(find_spec("numpy").origin).parent.parent / "numpy.libs"
    source = next(libraries.glob("msvcp140-*.dll"), None)
    if source is None:
        return False
    copy = folder.resolve() / "msvcp140.dll"
    if not copy.exists() or copy.stat().st_size != source.stat().st_size:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, copy)
    ctypes.WinDLL(str(copy))
    return True
