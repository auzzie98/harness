"""Native image launch splash for Harness CLI.

Displays the actual full-resolution `assets/harness-splash.jpg` artwork in a
clean centered window (press Enter, Space, Esc, or click to launch straight into
the CLI). Skips cleanly on headless/SSH sessions with zero terminal ASCII art.

Backends tried in order (zero extra pip installs required):
  1. PySide6 (if already installed in current Python)
  2. GTK 3 via PyGObject (`gi`, built into Ubuntu Desktop)
  3. Windows native WinForms (PowerShell, built into Windows 10/11)
  4. `uv run --with PySide6-Essentials` (if `uv` is available)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SPLASH_IMAGE = Path(__file__).resolve().parent.parent / "assets" / "harness-splash.jpg"
DEFAULT_WIN_W = 1040
DEFAULT_WIN_H = 680


def _has_display() -> bool:
    if os.name == "nt" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _show_pyside6(img_path: Path):
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
    except Exception:
        return False

    app = QApplication.instance() or QApplication(sys.argv[:1])

    class _SplashWindow(QWidget):
        def __init__(self) -> None:
            super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            self.setWindowTitle("Harness")
            self.setStyleSheet("background-color: #09091A;")
            self.setCursor(Qt.PointingHandCursor)

            pix = QPixmap(str(img_path))
            screen = app.primaryScreen().availableGeometry() if app.primaryScreen() else None
            win_w = min(DEFAULT_WIN_W, int(screen.width() * 0.90)) if screen else DEFAULT_WIN_W
            win_h = min(DEFAULT_WIN_H, int(screen.height() * 0.90)) if screen else DEFAULT_WIN_H
            if not pix.isNull():
                pix = pix.scaled(win_w, win_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)

            lbl = QLabel()
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setPixmap(pix)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(lbl)
            self.resize(win_w, win_h)
            if screen:
                self.move(
                    screen.x() + (screen.width() - self.width()) // 2,
                    screen.y() + (screen.height() - self.height()) // 2,
                )

        def keyPressEvent(self, event) -> None:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape):
                self.close()
                return
            super().keyPressEvent(event)

        def mousePressEvent(self, _event) -> None:
            self.close()

    win = _SplashWindow()
    win.show()
    win.raise_()
    win.activateWindow()
    geo = (win.x(), win.y(), win.width(), win.height())
    try:
        app.exec()
    finally:
        win.hide()
        win.deleteLater()
        app.processEvents()
    return geo


def _show_gtk3(img_path: Path):
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf, Gtk
    except Exception:
        return False

    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_title("Harness")
    win.set_decorated(False)
    win.set_keep_above(True)
    win.set_position(Gtk.WindowPosition.CENTER)

    css = Gtk.CssProvider()
    css.load_from_data(b"window { background-color: #09091A; }")
    win.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    win_w, win_h = DEFAULT_WIN_W, DEFAULT_WIN_H
    scr_x, scr_y, scr_w, scr_h = 0, 0, 1920, 1080
    display = Gdk.Display.get_default()
    if display is not None:
        mon = display.get_primary_monitor() or display.get_monitor(0)
        if mon is not None:
            geo = mon.get_geometry()
            scr_x, scr_y, scr_w, scr_h = geo.x, geo.y, geo.width, geo.height
            win_w = min(DEFAULT_WIN_W, max(480, int(scr_w * 0.90)))
            win_h = min(DEFAULT_WIN_H, max(320, int(scr_h * 0.90)))

    win_x = scr_x + max(0, (scr_w - win_w) // 2)
    win_y = scr_y + max(0, (scr_h - win_h) // 2)
    win.set_default_size(win_w, win_h)
    win.set_size_request(win_w, win_h)
    win.move(win_x, win_y)

    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(img_path), win_w, win_h, True)
    image = Gtk.Image.new_from_pixbuf(pixbuf)
    image.set_halign(Gtk.Align.CENTER)
    image.set_valign(Gtk.Align.CENTER)
    ebox = Gtk.EventBox()
    ebox.add(image)
    win.add(ebox)

    def _quit_loop() -> None:
        if Gtk.main_level() > 0:
            Gtk.main_quit()

    def _dismiss(*_args) -> bool:
        _quit_loop()
        return True

    def _on_key(_widget, event) -> bool:
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space, Gdk.KEY_Escape):
            _quit_loop()
            return True
        if (event.state & Gdk.ModifierType.CONTROL_MASK) and event.keyval in (Gdk.KEY_c, Gdk.KEY_C):
            _quit_loop()
            raise KeyboardInterrupt
        return False

    win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    win.connect("destroy", lambda *_a: _quit_loop())
    win.connect("key-press-event", _on_key)
    win.connect("button-press-event", _dismiss)
    ebox.connect("button-press-event", _dismiss)

    win.show_all()
    win.move(win_x, win_y)
    win.present()
    try:
        Gtk.main()
    finally:
        win.hide()
        win.destroy()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if display is not None:
            display.sync()
    return (win_x, win_y, win_w, win_h)


def _splash_env() -> dict[str, str]:
    allowed = {
        "PATH", "HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "TEMP", "TMP",
        "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
        "LOCALAPPDATA", "APPDATA", "SYSTEMROOT", "WINDIR", "COMSPEC",
        "PSMODULEPATH", "USERPROFILE",
    }
    prefixes = ("LC_", "XDG_", "QT_", "GTK_", "GDK_", "FONTCONFIG_")
    return {
        k: v for k, v in os.environ.items()
        if k.upper() in allowed or k.upper().startswith(prefixes)
    }


def _show_windows_winforms(img_path: Path) -> bool:
    if os.name != "nt":
        return False
    ps = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        return False
    escaped = str(img_path).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        f"$img = [System.Drawing.Image]::FromFile('{escaped}'); "
        "$scr = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea; "
        "$scale = [Math]::Min(($scr.Width * 0.72) / $img.Width, ($scr.Height * 0.72) / $img.Height); "
        "$w = [int][Math]::Round($img.Width * $scale); "
        "$h = [int][Math]::Round($img.Height * $scale); "
        "$f = New-Object System.Windows.Forms.Form; "
        "$f.Text = 'Harness'; "
        "$f.FormBorderStyle = 'None'; "
        "$f.StartPosition = 'CenterScreen'; "
        "$f.TopMost = $true; "
        "$f.KeyPreview = $true; "
        "$f.BackColor = [System.Drawing.Color]::FromArgb(9, 9, 26); "
        "$f.ClientSize = New-Object System.Drawing.Size($w, $h); "
        "$pb = New-Object System.Windows.Forms.PictureBox; "
        "$pb.Dock = 'Fill'; "
        "$pb.Image = $img; "
        "$pb.SizeMode = 'Zoom'; "
        "$pb.Cursor = [System.Windows.Forms.Cursors]::Hand; "
        "$pb.Add_Click({ $f.Close() }); "
        "$f.Add_KeyDown({ param($s,$e) if ($e.KeyCode -in 'Return','Enter','Space','Escape') { $f.Close() } }); "
        "$f.Controls.Add($pb); "
        "[void]$f.ShowDialog(); "
        "$img.Dispose()"
    )
    try:
        res = subprocess.run([ps, "-NoProfile", "-STA", "-Command", script], env=_splash_env(), check=False)
        return res.returncode == 0
    except OSError:
        return False


def _show_uv_pyside6(img_path: Path) -> bool:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    if not Path(uv).is_file():
        return False
    try:
        res = subprocess.run(
            [uv, "run", "--no-project", "--no-config", "--with", "PySide6-Essentials==6.12.1",
             "python", str(Path(__file__).resolve()), str(img_path)],
            env=_splash_env(),
            check=False,
        )
        return res.returncode == 0
    except OSError:
        return False


def show_splash(color: bool = True, clear_fn=None, require_tty: bool = True):
    """Show the native full-resolution artwork splash window until Enter or click.

    Returns (x, y, width, height) geometry when available so the caller can open
    the terminal window at the exact same size and position.
    """
    if require_tty and not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    if not SPLASH_IMAGE.is_file() or not _has_display():
        return None

    result = None
    for backend in (_show_pyside6, _show_gtk3, _show_windows_winforms, _show_uv_pyside6):
        try:
            res = backend(SPLASH_IMAGE)
            if res:
                result = res if isinstance(res, tuple) and len(res) == 4 else None
                break
        except KeyboardInterrupt:
            raise
        except Exception:
            continue

    if clear_fn:
        clear_fn()
    return result


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else SPLASH_IMAGE
    if target.is_file():
        _show_pyside6(target)
