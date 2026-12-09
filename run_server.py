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


def valid_port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port must be between 1 and 65535.")
    return port


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1).")
    parser.add_argument("--port", type=valid_port, default=8000, help="Port to bind (default: 8000).")
    parser.add_argument("--no-reload", action="store_true", help="Disable automatic reload.")
    args = parser.parse_args()

    # Console mode is shared with the reload worker.
    backend_dir = Path(__file__).resolve().parent / "backend"
    config = json.loads((backend_dir / "uvicorn-log.json").read_text(encoding="utf-8"))
    uvicorn.run(
        "app.main:app",
        app_dir=str(backend_dir),
        host=args.host,
        port=args.port,
        reload=not args.no_reload,
        reload_dirs=[str(backend_dir)] if not args.no_reload else None,
        log_config=config,
        use_colors=enable_console_colors(),
    )
