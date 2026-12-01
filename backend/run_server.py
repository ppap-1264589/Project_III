"""Start Uvicorn with color support in the Windows console."""
import argparse
import json
import sys
from pathlib import Path

import uvicorn


def enable_console_colors():
    if sys.platform != "win32":
        return sys.stdout.isatty() and sys.stderr.isatty()

    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.GetConsoleMode.restype = wintypes.BOOL
    kernel.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.SetConsoleMode.restype = wintypes.BOOL

    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            return False
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = wintypes.DWORD()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # Preserve existing flags and enable Windows' ANSI escape processing.
        if not kernel.SetConsoleMode(handle, mode.value | 0x0001 | 0x0004):
            return False
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-reload", action="store_true", help="Disable automatic reload.")
    args = parser.parse_args()

    # Console mode is shared with the reload worker.
    config = json.loads(Path(__file__).with_name("uvicorn-log.json").read_text(encoding="utf-8"))
    uvicorn.run("app.main:app", reload=not args.no_reload, log_config=config,
                use_colors=enable_console_colors())
