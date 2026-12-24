import ctypes
import os
import sys
from pathlib import Path

import studio_launcher

if __name__ == "__main__":
    try:
        home = Path(os.environ["LOCALAPPDATA"]) / "ContentCreator"
        home.mkdir(exist_ok=True)
        os.chdir(home)
        if sys.argv[1:2] == ["stop"]:
            studio_launcher.stop(8000)
            ctypes.windll.user32.MessageBoxW(0, "Студия остановлена.", "Content Creator", 64)
        else:
            studio_launcher.start(8000, True)
    except (KeyError, OSError, RuntimeError) as exc:
        ctypes.windll.user32.MessageBoxW(0, str(exc), "Content Creator", 16)
        sys.exit(1)
