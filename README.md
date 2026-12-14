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
- **Ctrl+S** saves JSON, **Ctrl+E** exports PNG (2× page size, white background).

## Layout

- `inktotext/model/` — `Page`/`Stroke`/`Point` dataclasses + geometry. Pure Python, no Qt.
- `inktotext/ui/` — canvas (input → model points), stroke rendering, undo commands, main window.
- `inktotext/io/` — JSON save/load, PNG export.
- `tests/` — headless pytest suite for the model, lasso hit-testing, JSON round-trip.

No OCR yet (by design for v1).
