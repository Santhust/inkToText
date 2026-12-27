"""JSON save/load for a Page/Document. Pure Python — no Qt.

Writes are atomic (temp file in the same directory + fsync + os.replace)
and keep the previous version as ``<path>.bak``, so a crash mid-save can
destroy neither the document nor its last good state. Reads of corrupt
files raise CorruptDocumentError with a message naming the file.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from inktotext.model.types import Document, Page


class CorruptDocumentError(ValueError):
    """A document file exists but cannot be parsed/validated."""


def backup_path(path: str | Path) -> Path:
    return Path(str(path) + ".bak")


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _atomic_write_text(text: str, path: str | Path, *, backup: bool = True) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    bak_tmp: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                        dir=path.parent)
        tmp = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if backup and path.exists():
            bak = backup_path(path)
            fd, bak_name = tempfile.mkstemp(prefix=bak.name + ".", suffix=".tmp",
                                            dir=path.parent)
            bak_tmp = Path(bak_name)
            with os.fdopen(fd, "wb") as dst, path.open("rb") as src:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(bak_tmp, bak)
            bak_tmp = None
        os.replace(tmp, path)
        tmp = None
        _fsync_dir(path.parent)
    finally:
        for leftover in (tmp, bak_tmp):
            if leftover is not None:
                leftover.unlink(missing_ok=True)


def _write_json(data: dict, path: str | Path, *, backup: bool = True) -> None:
    _atomic_write_text(json.dumps(data, separators=(",", ":")), path, backup=backup)


def _corrupt(path: Path, detail: str) -> CorruptDocumentError:
    hint = ""
    if backup_path(path).exists():
        hint = f" A backup is available at {backup_path(path)}."
    return CorruptDocumentError(f"Could not read {path}: {detail}.{hint}")


def _read_dict(path: str | Path) -> dict:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise _corrupt(path, f"not valid UTF-8 text ({exc})") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _corrupt(path, f"invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise _corrupt(path, "top level is not a JSON object")
    return data


def _load(path: str | Path, loader):
    p = Path(path)
    data = _read_dict(p)
    try:
        return loader(data)
    except CorruptDocumentError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise _corrupt(p, str(exc)) from exc


def save_page(page: Page, path: str | Path) -> None:
    _write_json(page.to_dict(), path)


def load_page(path: str | Path) -> Page:
    return _load(path, Page.from_dict)


def save_document(document: Document, path: str | Path) -> None:
    _write_json(document.to_dict(), path)


def load_document(path: str | Path) -> Document:
    """Loads multi-page documents and legacy single-page files alike."""
    return _load(path, Document.from_dict)


# ------------------------------------------------------------------ recovery
def recovery_file(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return base / "inkToText" / "recovery.json"


def save_recovery(document: Document, source_path: str | Path | None = None,
                  path: str | Path | None = None) -> None:
    """Atomically snapshot unsaved work (no .bak of the snapshot itself)."""
    source = None
    if source_path is not None and Path(source_path).name != "Untitled":
        source = str(source_path)
    _write_json({
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "source_path": source,
        "document": document.to_dict(),
    }, recovery_file(path), backup=False)


def load_recovery(path: str | Path | None = None):
    """Return (Document, source_path|None, saved_at) or None if absent."""
    p = recovery_file(path)
    if not p.exists():
        return None
    data = _read_dict(p)
    try:
        doc = Document.from_dict(data["document"])
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise _corrupt(p, str(exc)) from exc
    src = data.get("source_path")
    return doc, (str(src) if src else None), data.get("saved_at")


def clear_recovery(path: str | Path | None = None) -> None:
    recovery_file(path).unlink(missing_ok=True)
