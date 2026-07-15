"""
Video Soundboard — entry point.

Boots libVLC (looking for a bundled libvlc.dll next to the .exe first), then
launches the Qt application.
"""

from __future__ import annotations

import os
import sys
import tempfile
import datetime
import traceback
from pathlib import Path


_LOG_NAME = "video-soundboard-errors.log"


def _log_dir() -> Path:
    """A writable directory for the error log: next to the app if possible,
    otherwise the system temp dir (handles installs under Program Files)."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent
    try:
        probe = base / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return base
    except Exception:
        return Path(tempfile.gettempdir())


def _install_crash_guard() -> None:
    """Route every uncaught exception to a log file and, once the GUI is up,
    a non-fatal notice — without exiting.

    In PySide6 a custom ``sys.excepthook`` also keeps an unhandled exception
    raised inside a Qt slot from aborting the whole process, so a stray error
    while a show is running won't take the projection down with it.
    """
    log_path = _log_dir() / _LOG_NAME

    def hook(exc_type, exc_value, exc_tb):
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"\n===== {stamp} =====\n{text}\n")
        except Exception:
            pass
        sys.stderr.write(text)
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is not None:
                QMessageBox.warning(
                    None,
                    "Video Soundboard",
                    "Something went wrong, but the app is still running.\n\n"
                    f"Details were saved to:\n{log_path}\n\n"
                    f"{exc_type.__name__}: {exc_value}",
                )
        except Exception:
            pass

    sys.excepthook = hook


def _ensure_vlc_path() -> None:
    """Make sure libvlc.dll bundled next to the executable can be found
    before the `vlc` Python binding is imported."""
    if sys.platform != "win32":
        return
    if getattr(sys, "frozen", False):
        bundle_dir = Path(sys.executable).parent
    else:
        bundle_dir = Path(__file__).resolve().parent
    libvlc = bundle_dir / "libvlc.dll"
    if libvlc.exists():
        os.environ["PATH"] = str(bundle_dir) + os.pathsep + os.environ.get("PATH", "")
        os.environ["VLC_PLUGIN_PATH"] = str(bundle_dir / "plugins")
        try:
            os.add_dll_directory(str(bundle_dir))
        except (AttributeError, OSError):
            pass


def _show_fatal(msg: str) -> None:
    """Show an error before Qt is available."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "Video Soundboard - Error", 0x10)
    else:
        print(msg, file=sys.stderr)


def main() -> int:
    _install_crash_guard()
    _ensure_vlc_path()

    # libVLC is required — fail loudly with a clear message if it's missing.
    try:
        import vlc  # noqa: F401 — imported here so the error surfaces early
    except (ImportError, OSError) as exc:
        _show_fatal(
            "Failed to load VLC.\n\n"
            "Install VLC Media Player (64-bit) from https://www.videolan.org/vlc/, "
            "or place libvlc.dll, libvlccore.dll, and the plugins\\ folder next "
            "to this executable.\n\n"
            f"Details: {exc}"
        )
        return 1

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPalette, QColor, QFont
    from PySide6.QtWidgets import QApplication

    from models import APP_NAME
    from control_window import ControlWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")

    # Set an explicit base font that matches the sizes the stylesheet paints at.
    # Qt computes a widget's reserved height from its QFont, but paints text at
    # the stylesheet's font-size; if those disagree it can reserve slightly too
    # little vertical space and clip the bottom of button/label text (descenders
    # like g/y/p, and tall emoji/▶/📂 glyphs). Pinning the base font keeps the
    # reserved height in step with the rendered text.
    base_font = QFont("Segoe UI", 10)
    app.setFont(base_font)

    # Dark palette — easier on the eyes in a darkened theater.
    p = QPalette()
    p.setColor(QPalette.Window, QColor(32, 32, 32))
    p.setColor(QPalette.WindowText, Qt.white)
    p.setColor(QPalette.Base, QColor(20, 20, 20))
    p.setColor(QPalette.AlternateBase, QColor(42, 42, 42))
    p.setColor(QPalette.ToolTipBase, Qt.white)
    p.setColor(QPalette.ToolTipText, Qt.white)
    p.setColor(QPalette.Text, Qt.white)
    p.setColor(QPalette.Button, QColor(50, 50, 50))
    p.setColor(QPalette.ButtonText, Qt.white)
    p.setColor(QPalette.BrightText, Qt.red)
    p.setColor(QPalette.Link, QColor(42, 130, 218))
    p.setColor(QPalette.Highlight, QColor(42, 130, 218))
    p.setColor(QPalette.HighlightedText, Qt.black)
    app.setPalette(p)

    win = ControlWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
