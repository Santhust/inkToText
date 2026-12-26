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
| Pen | `P` | Line width follows pen pressure (mouse = mid pressure), scaled by the toolbar **Pen size** (`[` / `]` adjust it, 0.5–20 scene units at mid pressure). Each stroke keeps the size it was drawn with, so a fine pen at 100% zoom stays fine on the page |
| Text | `T` | Click the page to type there (Enter = new line; `Esc`/`Ctrl+Enter`/click away finishes). Drag an existing box to move it, click it to edit. Uses the pen color + toolbar text size |
| Eraser | `E` | Removes whole strokes touched. Also: the tablet's eraser end (if your pen has one), or hold the pen's barrel/side button while drawing to erase temporarily (button must be mapped to Right Click in your Wacom settings) |
| Lasso | `L` | Loop around strokes; those with >50% of points inside get selected. Drag inside the selection box to move it (typed text included); drag the handle above the box to rotate the strokes around its centre (Shift snaps to 15°; typed text stays put). `Esc` mid-drag cancels |
| Pan | `H` | Or middle-drag, or hold Space and drag, in any tool |
| Shapes | `Shift+R` / `Shift+C` / `Shift+L` | Toolbar **Shapes** dropdown (or Shift+R/C/L): drag on the page to draw a rectangle, ellipse, or straight line in the pen color/size. Hold `Shift` while dragging for a square/circle or a 45°-snapped line; `Esc` cancels mid-drag. Shapes are ordinary strokes — they save, export, undo, lasso-select, erase, and restyle like hand-drawn ink |

- **Ctrl+wheel** zooms at the cursor. **Ctrl+0** fits the page, **Ctrl+1** zooms to 100%. Plain wheel pans up/down; **Shift+wheel** pans left/right.
- **Ctrl+Z / Ctrl+Y** undo/redo (add stroke, erase, delete selection).
- **Del** deletes the lasso selection (strokes and typed text boxes). Typed text is saved with the page, exported in PNG/PDF, removed by the eraser, and moved/edited with the Text tool; it is skipped by OCR.
- **Ctrl+S** saves JSON (multi-page document), **Ctrl+E** exports PNG (2× page size, white background). **File → Export PDF… (Ctrl+Shift+E)** exports all pages as a vector PDF, and **Export Current Page as PDF…** exports only the visible page.
- **Page menu** (`Ctrl+Shift+N`, `PgUp`/`PgDn`): add/delete/switch pages; the toolbar shows `Page x / y`. Undo history is per page. Old single-page JSON files still open.
- **Pen color:** toolbar swatch button with a fixed writing palette (ink black, midnight blue, royal blue, crimson, bordeaux, forest green, plum, warm brown, slate gray) plus a custom color picker; the last-used color is remembered.
- **Pen size:** toolbar slider/spinbox (or `[` / `]`); the last-used size is remembered and stamped onto each new stroke. The pen cursor ring matches the stroke's on-screen footprint at the current zoom.
- **Help → Keyboard Shortcuts** lists all shortcuts.
- **File → Recent Files** reopens one of the last 5 saved/opened pages (persisted across restarts). On startup the most recent file is reopened automatically (Preferences → Startup, on by default); if it is no longer available the app starts with a new page, drops it from Recents, and says so in the status bar.
- **Edit → Preferences (Ctrl+,)** tunes input smoothing (Off / EMA / One Euro + parameters), render smoothing, stroke width curve shape (light/firm pressure limits, scaled per stroke by its pen size), and the pen pointer shape (dot+circle by default; ring size follows the pen footprint, and the Eraser tool shows a brush-sized circle). Settings persist across restarts. If handwriting feels laggy ("drag"), try EMA or a higher One Euro `min_cutoff`. `INKTOTEXT_DEBUG=1` enables per-stroke point/spacing logging.
- **OCR:** lasso a selection, then **Convert to text** (toolbar, Edit menu, or `Ctrl+T`). The selected strokes are rasterized (black on white, cropped + padding) and sent to the configured provider in a background thread; the result appears in the bottom dock in an editable text box with a Copy button. Two dock checkboxes (also in Preferences → OCR, off by default) extend this: *Copy recognized text to clipboard automatically*, and *Replace selected handwriting with recognized text*, which removes the selected strokes and inserts the result as a text box at the selection's top-left (stroke colour preserved), as a single undo step — Ctrl+Z restores the handwriting exactly. Replacement is skipped if the page or selection changes while the request is in flight, or if no text is recognized; typed text in the same lasso is left untouched. The status bar shows the active provider/model. Providers (Preferences → OCR):
  - **Gemini** (`google-genai`): needs `GEMINI_API_KEY`. Model: `INKTOTEXT_GEMINI_MODEL` env > Preferences > `gemini-3.5-flash-lite`.
  - **OpenAI-compatible** (`openai` SDK, chat-completions image input): needs `OPENAI_API_KEY`; base URL from `OPENAI_BASE_URL` > Preferences > `https://api.openai.com/v1`; model from `OPENAI_MODEL` > Preferences (no default).
  - API keys are read from the environment only, never stored in settings. Enable *Save rasterized PNG sent to the model* in Preferences (or set `INKTOTEXT_OCR_DEBUG_DIR`) to inspect exactly what is sent.

## Known issues

- **Pen cursor shows as a plain arrow (KDE/Wayland):** when the pen enters the window from outside while the mouse pointer is outside the window, the pen may keep showing the default arrow instead of the dot+circle cursor (drawing and pressure are unaffected). Workaround: move the mouse into the window once, or park it inside the window — the pen cursor then appears and stays correct. Cause: Qt's Wayland backend only pushes the widget cursor to the tablet device when the *mouse pointer* enters the window, and compositors without `pointer-warp-v1` (e.g. KWin 6.3) can't be made to do so programmatically. inkToText already attempts the warp on pen entry, so this resolves automatically on compositors that support pointer-warp, or when Qt updates the tablet cursor on surface changes. Set `INKTOTEXT_DEBUG=1` for diagnostic logging of pen-entry/cursor recovery.

## Layout

- `inktotext/model/` — `Page`/`Stroke`/`Point` dataclasses + geometry. Pure Python, no Qt.
- `inktotext/ui/` — canvas (input → model points), stroke rendering, undo commands, main window.
- `inktotext/io/` — JSON save/load, PNG and PDF export.
- `tests/` — headless pytest suite for the model, lasso hit-testing, JSON round-trip.

`inktotext/ocr/` — provider abstraction (`base.py`), Gemini and OpenAI-compatible providers, settings/env resolution, and the Pillow rasterizer; `inktotext/ui/ocr_worker.py` runs calls off the GUI thread.
