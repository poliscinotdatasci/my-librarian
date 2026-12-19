"""Desktop app: the browse UI in a native macOS window (WebKit), with its own local server thread."""

from __future__ import annotations

import threading
from pathlib import Path

ICON = Path(__file__).parent / "ui" / "icon.png"


def _brand_process() -> None:
    """Show 'My Librarian' and its icon in the Dock and menu bar (the process is a Python interpreter)."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle
        info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "My Librarian"
        if ICON.exists():
            NSApplication.sharedApplication().setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(str(ICON)))
    except Exception:
        pass


def main() -> None:
    from .setup import first_start
    first_start()
    try:
        import webview
    except ImportError:
        raise SystemExit("The window needs the 'app' extra (see README). `lit serve` works in any browser.") from None

    from .server import make_server

    httpd = make_server(8765)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # library proxy / Scholar links use the real browser
    webview.settings["ALLOW_DOWNLOADS"] = True
    _brand_process()
    webview.create_window("My Librarian", url, width=1440, height=920, min_size=(900, 600), text_select=True)
    webview.start(private_mode=False)   # keep localStorage (e.g. notes drawer open/closed) between launches
    httpd.shutdown()


if __name__ == "__main__":
    main()
