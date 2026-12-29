r"""Pure-ASCII Midnight Alpine launch splash for Harness.

Matches the two-column carabiner + rope + HARNESS wordmark concept:
  - Left:  3D ASCII-shaded mint/teal carabiner with purple rope loop,
           crisp white '>' and mint '_' prompt glyph inside, and animated
           gate latch (open -> closed).
  - Right: White-to-mint ASCII HARNESS wordmark, subtitle, and bottom
           'press [ENTER] to launch harness' + 'ctrl+c to quit' bar.
  - Full-canvas #09091A midnight background with live resize redraw.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from typing import Optional

RGB = tuple[int, int, int]

# Palette matching the concept screenshots
BG: RGB = (10, 9, 26)           # #0A091A deep midnight canvas
WHITE: RGB = (242, 245, 255)    # #F2F5FF crisp white
MINT: RGB = (92, 236, 192)      # #5CECC0 glacier mint
MINT_BRIGHT: RGB = (128, 252, 212)
MINT_DIM: RGB = (58, 168, 146)
TEAL_SHADOW: RGB = (44, 112, 116)
PURPLE_ROPE: RGB = (146, 118, 255)   # #9276FF rope highlight
PURPLE_DIM: RGB = (92, 74, 178)      # #5C4AB2 rope shadow
SUBTITLE: RGB = (178, 182, 212)      # #B2B6D4 soft lavender-gray
MUTED: RGB = (124, 128, 162)         # #7C80A2 subtle hint

# ---------------------------------------------------------------------------
# Large Carabiner Art (28 rows x 38 cols) — Gate OPEN (frame 0) & CLOSED (frame 1)
# Color tag map per row (same dimensions):
#   R = purple rope, M = mint body, D = dim/shadow body, W = white gate/chevron, U = mint '_'
# ---------------------------------------------------------------------------

CARABINER_LARGE_OPEN = [
    "                /%o/)                 ",
    "                (o/%)                 ",
    "                (/%o/                 ",
    "        ox%#####%/%o/)oo*+            ",
    "     x#@#%xxooooo(o/%)%%%%%xo*=       ",
    "   o#@#x*+--:::--(/%o/++**oxxxx*=     ",
    "  o@#x*=::        /%o/)::::-+*oxxo+   ",
    " *@#x+-:          (o/         -+oxo*= ",
    " %#%*-:                        *xxo+- ",
    " #%x*-:                        =%%x*-:",
    " o#%o+:                         %%x*-:",
    " x#%o=:                 oo     *#%x+- ",
    " ##x*-:                +%x=    ++=-:  ",
    r" *#%x+-     \\\\      xx+:     :    ",
    r" x#%o=:      \\\\     ox*:          ",
    " %#x*-:       ))))    +%o-            ",
    " #%x+-:      ////      %x=            ",
    " o#%o+:     ////  ====== ox*:         ",
    " %#%o=:                 *%o-          ",
    " %%x*-:                  %x=          ",
    " %%x*=:                  xx+:         ",
    " *xxo*=                  %%*:         ",
    " oxxo*+-                @@%o=:        ",
    "  *oxxxoo*++           %@#%*=:        ",
    "   =+*ooxx%%%%%%xxxoooox%#@#%o+-:     ",
    "     :-=+***oooxxxx%%%%%%xo*=-::      ",
    "        :::::----===+++==--::         ",
    "               ::::::                 ",
]

CARABINER_LARGE_CLOSED = [
    "                /%o/)                 ",
    "                (o/%)                 ",
    "                (/%o/                 ",
    "        ox%#####%/%o/)oo*+            ",
    "     x#@#%xxooooo(o/%)%%%%%xo*=       ",
    "   o#@#x*+--:::--(/%o/++**oxxxx*=     ",
    "  o@#x*=::        /%o/)::::-+*oxxo+   ",
    " *@#x+-:          (o/         -+oxo*= ",
    " %#%*-:                        *xxo+- ",
    " #%x*-:                        =%%x*-:",
    " o#%o+:                         %%x*-:",
    " x#%o=:                        *#%x+- ",
    " ##x*-:                         *+=-: ",
    r" *#%x+-     \\\\               #x=  ",
    r" x#%o=:      \\\\             *#o-  ",
    " %#x*-:       ))))             x%*:   ",
    " #%x+-:      ////              %x=:   ",
    " o#%o+:     ////  ======       #o-    ",
    " %#%o=:                       o%*:    ",
    " %%x*-:                       %%+:    ",
    " %%x*=:                       #x=     ",
    " *xxo*=                      %#o-     ",
    " oxxo*+-                    @@%o=:    ",
    "  *oxxxoo*++               %@#%*=:    ",
    "   =+*ooxx%%%%%%xxxoooox%#@#%o+-:     ",
    "     :-=+***oooxxxx%%%%%%xo*=-::      ",
    "        :::::----===+++==--::         ",
    "               ::::::                 ",
]

# Compact Carabiner Art (21 rows x 31 cols) — matches Page 4
CARABINER_COMPACT_OPEN = [
    "            /%o/               ",
    "            (o/)               ",
    "     o%%###%%(/)xoo*+          ",
    "   %@#x*+++++/%)ooxxxxo+       ",
    "  o@%o=-::   :(o/::-=+oxx*-    ",
    "  #%*-:       (/)      -*xo*-  ",
    " x#x=:                   xxo=: ",
    " #%o-:                   x%o=: ",
    " *#%* -             o    %%o-: ",
    " o#x+:             ox=  ==-:   ",
    " %%o=:    \\\\\\      +x+         ",
    " #%*-      )))     %*:         ",
    " o#x+:    /// ==== ox-         ",
    " x#o=:             *x+         ",
    " #%o-:             %*:         ",
    " %%o=:             xo-         ",
    " *xx*=            *#%*         ",
    " +oxoo++         x@%*-:        ",
    "  -+ooxx%%%xxxoooxx%@#x+-:     ",
    "    :-==++**oooxxxxo+=-:       ",
    "         :::::::--:::          ",
]

CARABINER_COMPACT_CLOSED = [
    "            /%o/               ",
    "            (o/)               ",
    "     o%%###%%(/)xoo*+          ",
    "   %@#x*+++++/%)ooxxxxo+       ",
    "  o@%o=-::   :(o/::-=+oxx*-    ",
    "  #%*-:       (/)      -*xo*-  ",
    " x#x=:                   xxo=: ",
    " #%o-:                   x%o=: ",
    " *#%* -                  %%o-: ",
    " o#x+:                   *+=-: ",
    " %%o=:    \\\\\\            #x=   ",
    " #%*-      )))          *%*:   ",
    " o#x+:    /// ====       ox-   ",
    " x#o=:                  *x+    ",
    " #%o-:                  %*:    ",
    " %%o=:                  xo-    ",
    " *xx*=                 *#%*    ",
    " +oxoo++              x@%*-:   ",
    "  -+ooxx%%%xxxoooxx%@#x+-:     ",
    "    :-==++**oooxxxxo+=-:       ",
    "         :::::::--:::          ",
]

# Pure-ASCII HARNESS wordmark (7 rows — Pages 1 & 2)
WORDMARK_LARGE = [
    " HH   HH    AAAAA    RRRRRR    NN   NN  EEEEEEE   SSSSSS    SSSSSS  ",
    " HH   HH   AA   AA   RR   RR   NNN  NN  EE       SS        SS       ",
    " HH   HH   AA   AA   RR   RR   NNNN NN  EE       SS        SS       ",
    " HHHHHHH   AAAAAAA   RRRRRR    NN NNNN  EEEEE     SSSSS     SSSSS   ",
    " HH   HH   AA   AA   RR  RR    NN  NNN  EE            SS        SS  ",
    " HH   HH   AA   AA   RR   RR   NN   NN  EE            SS        SS  ",
    " HH   HH   AA   AA   RR   RR   NN   NN  EEEEEEE  SSSSSS    SSSSSS   ",
]

# Pure-ASCII compact HARNESS wordmark (5 rows — Page 4)
WORDMARK_COMPACT = [
    " H  H   AA   RRR   N  N  EEEE   SSS   SSS ",
    " H  H  A  A  R  R  NN N  E     S     S    ",
    " HHHH  AAAA  RRR   N NN  EEE    SS    SS  ",
    " H  H  A  A  R R   N  N  E        S     S ",
    " H  H  A  A  R  R  N  N  EEEE  SSS   SSS  ",
]


def _lerp(c1: RGB, c2: RGB, t: float) -> RGB:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


class Canvas:
    """Full-terminal character + TrueColor grid."""

    def __init__(self, cols: int, rows: int, bg: RGB = BG) -> None:
        self.cols = max(10, cols)
        self.rows = max(10, rows)
        self.bg = bg
        self.ch = [[" "] * self.cols for _ in range(self.rows)]
        self.fg: list[list[RGB]] = [[WHITE] * self.cols for _ in range(self.rows)]
        self.cell_bg: list[list[RGB]] = [[bg] * self.cols for _ in range(self.rows)]

    def put(self, x: int, y: int, ch: str, fg: RGB, bg: Optional[RGB] = None) -> None:
        if 0 <= x < self.cols and 0 <= y < self.rows:
            self.ch[y][x] = ch
            self.fg[y][x] = fg
            if bg is not None:
                self.cell_bg[y][x] = bg

    def put_text(self, x: int, y: int, text: str, fg: RGB, bg: Optional[RGB] = None) -> None:
        for i, c in enumerate(text):
            self.put(x + i, y, c, fg, bg)

    def render_ansi(self, color: bool = True) -> str:
        if not color:
            return "\n".join("".join(row) for row in self.ch)
        out: list[str] = []
        for y in range(self.rows):
            row_ch = self.ch[y]
            row_fg = self.fg[y]
            row_bg = self.cell_bg[y]
            parts: list[str] = []
            last_fg: Optional[RGB] = None
            last_bg: Optional[RGB] = None
            for x in range(self.cols):
                c = row_ch[x]
                bc = row_bg[x]
                fc = row_fg[x]
                if c == " ":
                    if bc != last_bg:
                        parts.append(f"\033[48;2;{bc[0]};{bc[1]};{bc[2]}m")
                        last_bg = bc
                    parts.append(" ")
                else:
                    if fc != last_fg and bc != last_bg:
                        parts.append(
                            f"\033[38;2;{fc[0]};{fc[1]};{fc[2]};48;2;{bc[0]};{bc[1]};{bc[2]}m"
                        )
                        last_fg = fc
                        last_bg = bc
                    elif fc != last_fg:
                        parts.append(f"\033[38;2;{fc[0]};{fc[1]};{fc[2]}m")
                        last_fg = fc
                    elif bc != last_bg:
                        parts.append(f"\033[48;2;{bc[0]};{bc[1]};{bc[2]}m")
                        last_bg = bc
                    parts.append(c)
            parts.append("\033[0m")
            if y < self.rows - 1:
                parts.append("\n")
            out.append("".join(parts))
        return "".join(out)


def _carabiner_cell_color(ch: str, row_idx: int, col_idx: int, compact: bool, closed: bool) -> RGB:
    """Assign exact concept colors: purple rope, white > chevron, mint _ bar, white gate, shaded mint frame."""
    if not compact:
        # Top rope loop passing through the carabiner
        if row_idx <= 2 or (3 <= row_idx <= 7 and 14 <= col_idx <= 22):
            return PURPLE_ROPE if ch in ("/", "%", "o", ")", "(") else PURPLE_DIM
        # Crisp white '>' chevron inside the hollow loop
        if 13 <= row_idx <= 17 and 11 <= col_idx <= 18 and ch in ("\\", ")", "/"):
            return WHITE
        # Crisp mint '======' prompt underscore
        if row_idx == 17 and 18 <= col_idx <= 25 and ch == "=":
            return MINT_BRIGHT
        # Right-side bright white gate latch
        if not closed and 11 <= row_idx <= 21 and 20 <= col_idx <= 29:
            return WHITE if ch in ("o", "%", "x", "+", "*", "@", "#") else SUBTITLE
        if closed and 13 <= row_idx <= 21 and 25 <= col_idx <= 35:
            return WHITE if ch in ("o", "%", "x", "+", "*", "@", "#") else SUBTITLE
    else:
        if row_idx <= 1 or (2 <= row_idx <= 5 and 11 <= col_idx <= 17):
            return PURPLE_ROPE if ch in ("/", "%", "o", ")", "(") else PURPLE_DIM
        if 10 <= row_idx <= 12 and 9 <= col_idx <= 15 and ch in ("\\", ")", "/"):
            return WHITE
        if row_idx == 12 and 14 <= col_idx <= 19 and ch == "=":
            return MINT_BRIGHT
        if not closed and 8 <= row_idx <= 16 and 16 <= col_idx <= 23:
            return WHITE if ch in ("o", "%", "x", "+", "*", "@", "#") else SUBTITLE
        if closed and 10 <= row_idx <= 16 and 20 <= col_idx <= 28:
            return WHITE if ch in ("o", "%", "x", "+", "*", "@", "#") else SUBTITLE

    # Carabiner metallic mint shading based on ASCII density
    if ch in ("@", "#"):
        return MINT_BRIGHT
    if ch in ("%", "x", "o"):
        return MINT
    if ch in ("*", "+", "="):
        return MINT_DIM
    return TEAL_SHADOW


def _draw_carabiner(canvas: Canvas, x0: int, y0: int, compact: bool, closed: bool) -> None:
    if compact:
        art = CARABINER_COMPACT_CLOSED if closed else CARABINER_COMPACT_OPEN
    else:
        art = CARABINER_LARGE_CLOSED if closed else CARABINER_LARGE_OPEN
    for dy, row in enumerate(art):
        for dx, ch in enumerate(row):
            if ch != " ":
                col = _carabiner_cell_color(ch, dy, dx, compact=compact, closed=closed)
                canvas.put(x0 + dx, y0 + dy, ch, col)


def _draw_wordmark(canvas: Canvas, x0: int, y0: int, compact: bool) -> None:
    art = WORDMARK_COMPACT if compact else WORDMARK_LARGE
    h = len(art)
    for dy, row in enumerate(art):
        # Smooth white -> glacier mint gradient from top row to bottom row
        t = dy / max(1, h - 1)
        col = _lerp(WHITE, MINT, t ** 0.85)
        for dx, ch in enumerate(row):
            if ch != " ":
                canvas.put(x0 + dx, y0 + dy, ch, col)


def compose_canvas(cols: int, rows: int, closed: bool = False) -> Canvas:
    """Compose the 2-column carabiner + HARNESS splash centered on the full terminal canvas."""
    cols = max(24, cols)
    rows = max(12, rows)
    canvas = Canvas(cols, rows, BG)

    large_w = len(CARABINER_LARGE_OPEN[0]) + 6 + len(WORDMARK_LARGE[0])   # ~112 cols
    large_h = len(CARABINER_LARGE_OPEN)                                   # 28 rows
    compact_w = len(CARABINER_COMPACT_OPEN[0]) + 4 + len(WORDMARK_COMPACT[0])  # ~77 cols
    compact_h = len(CARABINER_COMPACT_OPEN)                               # 21 rows

    if cols >= large_w + 4 and rows >= large_h + 2:
        # Wide / Fullscreen 2-column layout (Pages 1 & 2)
        gap = min(10, max(6, (cols - large_w) // 6))
        group_w = len(CARABINER_LARGE_OPEN[0]) + gap + len(WORDMARK_LARGE[0])
        left_x = max(2, (cols - group_w) // 2)
        top_y = max(1, (rows - large_h) // 2)
        right_x = left_x + len(CARABINER_LARGE_OPEN[0]) + gap
        right_w = len(WORDMARK_LARGE[0])

        _draw_carabiner(canvas, left_x, top_y, compact=False, closed=closed)
        _draw_wordmark(canvas, right_x, top_y + 8, compact=False)

        subtitle = "Agentic terminal platform (beta)"
        canvas.put_text(right_x + 1, top_y + 18, subtitle, SUBTITLE)

        # Bottom prompt row: 'press  [ENTER]  to launch harness' ... 'ctrl+c to quit'
        py = top_y + 25
        px = right_x + 1
        canvas.put_text(px, py, "press  ", SUBTITLE)
        px += 7
        canvas.put_text(px, py, " ENTER ", BG, MINT)
        px += 7
        canvas.put_text(px, py, "  to launch harness", SUBTITLE)

        quit_txt = "ctrl+c to quit"
        qx = right_x + right_w - len(quit_txt)
        if qx > px + 22:
            canvas.put_text(qx, py, quit_txt, MUTED)

    elif cols >= compact_w + 2 and rows >= compact_h + 2:
        # Compact 2-column layout (Page 4)
        gap = min(6, max(3, (cols - compact_w) // 4))
        group_w = len(CARABINER_COMPACT_OPEN[0]) + gap + len(WORDMARK_COMPACT[0])
        left_x = max(1, (cols - group_w) // 2)
        top_y = max(1, (rows - compact_h) // 2)
        right_x = left_x + len(CARABINER_COMPACT_OPEN[0]) + gap

        _draw_carabiner(canvas, left_x, top_y, compact=True, closed=closed)
        _draw_wordmark(canvas, right_x, top_y + 6, compact=True)

        subtitle = "Agentic terminal platform (beta)"
        canvas.put_text(right_x + 1, top_y + 13, subtitle, SUBTITLE)

        py = top_y + 18
        px = right_x + 1
        canvas.put_text(px, py, "press ", SUBTITLE)
        px += 6
        canvas.put_text(px, py, " ENTER ", BG, MINT)
        px += 7
        canvas.put_text(px, py, " to launch harness", SUBTITLE)
        canvas.put_text(right_x + 1, py + 1, "ctrl+c to quit", MUTED)

    else:
        # Narrow terminal fallback: clean centered wordmark + prompt
        cy = rows // 2 - 2
        if cols >= len(WORDMARK_COMPACT[0]) + 2 and rows >= 14:
            _draw_wordmark(canvas, (cols - len(WORDMARK_COMPACT[0])) // 2, max(1, cy - 3), compact=True)
            sub_y = max(7, cy + 3)
        else:
            title = ">_  HARNESS"
            canvas.put_text(max(0, (cols - len(title)) // 2), max(1, cy - 1), title, MINT_BRIGHT)
            sub_y = cy + 1
        sub = "Agentic terminal platform (beta)"
        if len(sub) < cols:
            canvas.put_text((cols - len(sub)) // 2, sub_y, sub, SUBTITLE)
        py = min(rows - 3, sub_y + 2)
        prompt_plain = "press  ENTER  to launch harness"
        px = max(0, (cols - len(prompt_plain)) // 2)
        canvas.put_text(px, py, "press ", SUBTITLE)
        canvas.put_text(px + 6, py, " ENTER ", BG, MINT)
        canvas.put_text(px + 13, py, " to launch harness", SUBTITLE)

    return canvas


def render_splash(cols: int, rows: int, color: bool = True, closed: bool = False) -> str:
    """Render full-canvas ANSI splash frame."""
    canvas = compose_canvas(cols, rows, closed=closed)
    prefix = "\033[?25l\033[2J\033[3J\033[H" if color else ""
    return prefix + canvas.render_ansi(color=color)


def show_splash(color: bool = True, clear_fn=None) -> None:
    """Display interactive splash with live resize redraw and subtle gate animation until Enter."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return

    state = {"closed": False, "last_toggle": time.monotonic()}

    def draw() -> tuple[int, int]:
        cols, rows = shutil.get_terminal_size((120, 34))
        sys.stdout.write(render_splash(cols, rows, color=color, closed=state["closed"]))
        sys.stdout.flush()
        return (cols, rows)

    def maybe_animate(last_size: tuple[int, int]) -> tuple[int, int]:
        now = time.monotonic()
        # Subtle gate click: starts open, snaps closed after 1.1s, then gently toggles every 2.4s
        interval = 1.1 if not state["closed"] else 2.4
        if now - state["last_toggle"] >= interval:
            state["closed"] = not state["closed"]
            state["last_toggle"] = now
            return draw()
        return last_size

    if os.name == "nt":
        import msvcrt

        last_size = draw()
        try:
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x03", "\x04"):
                        raise KeyboardInterrupt
                    if ch in ("\r", "\n", " "):
                        break
                cur_size = shutil.get_terminal_size((120, 34))
                if cur_size != last_size:
                    last_size = draw()
                else:
                    last_size = maybe_animate(last_size)
                time.sleep(0.08)
        except EOFError:
            pass
        finally:
            sys.stdout.write("\033[?25h\033[0m")
            sys.stdout.flush()
        if clear_fn:
            clear_fn()
        return

    import select
    import signal
    import termios
    import tty

    resized = [False]
    old_winch = None
    if hasattr(signal, "SIGWINCH"):
        def _on_winch(_signum, _frame) -> None:
            resized[0] = True
        try:
            old_winch = signal.signal(signal.SIGWINCH, _on_winch)
        except ValueError:
            old_winch = None

    fd = sys.stdin.fileno()
    old_term = None
    try:
        old_term = termios.tcgetattr(fd)
        tty.setcbreak(fd)
    except Exception:
        old_term = None

    last_size = draw()
    try:
        while True:
            if resized[0]:
                resized[0] = False
                last_size = draw()
            try:
                ready, _, _ = select.select([fd], [], [], 0.08)
            except InterruptedError:
                continue
            if ready:
                ch = os.read(fd, 1)
                if ch in (b"\x03", b"\x04"):
                    raise KeyboardInterrupt
                if not ch or ch in (b"\r", b"\n", b" "):
                    break
            cur_size = shutil.get_terminal_size((120, 34))
            if cur_size != last_size:
                last_size = draw()
            else:
                last_size = maybe_animate(last_size)
    except EOFError:
        pass
    finally:
        if old_term is not None:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_term)
            except Exception:
                pass
        if old_winch is not None and hasattr(signal, "SIGWINCH"):
            try:
                signal.signal(signal.SIGWINCH, old_winch)
            except ValueError:
                pass
        sys.stdout.write("\033[?25h\033[0m")
        sys.stdout.flush()
    if clear_fn:
        clear_fn()
