# inkToText

Desktop handwritten note-taking app. Python 3.11+, PySide6, Linux.
Wacom pen input via `QTabletEvent` (pressure + eraser end), with mouse fallback.

## Run

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e .          # or just: pip install "PySide6>=6.5"
python main.py
```

## Test

```sh
pip install pytest
python -m pytest -q       # model / lasso / JSON — no display needed
```

## Use

| Tool | Shortcut | Notes |
|---|---|---|
| Pen | `P` | Line width follows pen pressure (mouse = mid pressure) |
| Eraser | `E` | Removes whole strokes touched. Also: the tablet's eraser end (if your pen has one), or hold the pen's barrel/side button while drawing to erase temporarily (button must be mapped to Right Click in your Wacom settings) |
| Lasso | `L` | Loop around strokes; those with >50% of points inside get selected |
| Pan | `H` | Or middle-drag, or hold Space and drag, in any tool |

- **Ctrl+wheel** zooms at the cursor. **Ctrl+0** fits the page.
- **Ctrl+Z / Ctrl+Y** undo/redo (add stroke, erase, delete selection).
- **Del** deletes the lasso selection.
- **Ctrl+S** saves JSON (multi-page document), **Ctrl+E** exports PNG (2× page size, white background).
- **Page menu** (`Ctrl+Shift+N`, `PgUp`/`PgDn`): add/delete/switch pages; the toolbar shows `Page x / y`. Undo history is per page. Old single-page JSON files still open.
- **Pen color:** toolbar swatch button with a fixed writing palette (ink black, midnight blue, royal blue, crimson, bordeaux, forest green, plum, warm brown, slate gray) plus a custom color picker; the last-used color is remembered.
- **Help → Keyboard Shortcuts** lists all shortcuts.
- **File → Recent Files** reopens one of the last 5 saved/opened pages (persisted across restarts).
- **Edit → Preferences (Ctrl+,)** tunes input smoothing (Off / EMA / One Euro + parameters), render smoothing, stroke widths, and the pen pointer shape/size (dot+circle by default; the Eraser tool shows a brush-sized circle). Settings persist across restarts. If handwriting feels laggy ("drag"), try EMA or a higher One Euro `min_cutoff`. `INKTOTEXT_DEBUG=1` enables per-stroke point/spacing logging.

## Layout

- `inktotext/model/` — `Page`/`Stroke`/`Point` dataclasses + geometry. Pure Python, no Qt.
- `inktotext/ui/` — canvas (input → model points), stroke rendering, undo commands, main window.
- `inktotext/io/` — JSON save/load, PNG export.
- `tests/` — headless pytest suite for the model, lasso hit-testing, JSON round-trip.

No OCR yet (by design for v1).
