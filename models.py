"""
Data models for Video Soundboard.

A `Show` is a folder under `shows/` containing a `clips/` subfolder (media
files) and a `board.json` config (button layout + per-button settings).
A `ButtonCue` is one slot on the grid.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional


# ---------- Constants shared across the app ----------
APP_NAME = "Video Soundboard"
APP_VERSION = "1.0"
SHOWS_DIRNAME = "shows"

# Matches the mockup: 8 columns x 4 rows = 32 buttons (mockup shows ~30).
DEFAULT_GRID_COLS = 8
DEFAULT_GRID_ROWS = 4
# Limits for visibility: cards always fill the window width, so too few columns
# makes them absurdly wide and too many makes them unreadably narrow.
MIN_GRID_COLS = 2
MAX_GRID_COLS = 12
MIN_GRID_ROWS = 1
MAX_GRID_ROWS = 20
DEFAULT_GLOBAL_FADE = 1.0   # seconds — default fade for newly-edited buttons

# ---------- Sections ----------
# The board is split into two independent grids: the Clip Section (videos and
# images, displayed on the projector) and the SFX Section (audio cues that
# overlay on top of whatever's on the projector). Each section has its own
# grid dimensions, button list, and Stop / Fade Out controls.
SECTION_CLIP = "clip"
SECTION_SFX = "sfx"
SECTION_ORDER = (SECTION_CLIP, SECTION_SFX)  # rendering / iteration order

SECTION_LABELS = {
    SECTION_CLIP: "Visuals",
    SECTION_SFX: "SFX",
}

# Allowed cue types per section (the dialog enforces this via file filters).
SECTION_ALLOWED_TYPES = {
    SECTION_CLIP: {"video", "image"},
    SECTION_SFX: {"audio"},
}

# Section-specific defaults.
DEFAULT_CLIP_ROWS = DEFAULT_GRID_ROWS   # 4
DEFAULT_CLIP_COLS = DEFAULT_GRID_COLS   # 8
DEFAULT_SFX_ROWS = 2
DEFAULT_SFX_COLS = 8

SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v", ".webm"}
SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif"}
SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".wma"}


def infer_cue_type(filename: str) -> str:
    """Return 'video', 'image', 'audio', or 'empty' based on file extension."""
    if not filename:
        return "empty"
    ext = Path(filename).suffix.lower()
    if ext in SUPPORTED_VIDEO_EXTS:
        return "video"
    if ext in SUPPORTED_IMAGE_EXTS:
        return "image"
    if ext in SUPPORTED_AUDIO_EXTS:
        return "audio"
    return "empty"


def section_for_cue_type(cue_type: str) -> str:
    """Which section a cue type belongs in. Empty cues are clip-section by
    default (the type isn't decided until a file is picked)."""
    return SECTION_SFX if cue_type == "audio" else SECTION_CLIP


class ButtonCue:
    """A single button on the soundboard."""

    def __init__(self, data: Optional[dict] = None):
        self.label: str = ""
        self.file: str = ""              # filename only, relative to show's clips/
        self.cue_type: str = "empty"     # "video" | "image" | "empty"
        self.loop: bool = False
        self.fade_in: float = DEFAULT_GLOBAL_FADE
        self.fade_out: float = DEFAULT_GLOBAL_FADE
        # When True, a video cue plays with its own audio track silenced (the
        # picture still shows and crossfades normally). Only meaningful for
        # video cues in the Visuals section — images have no audio and SFX cues
        # never expose this option. Defaults False so existing boards are
        # unchanged.
        self.mute: bool = False
        if data:
            self.from_dict(data)

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "file": self.file,
            "type": self.cue_type,
            "loop": self.loop,
            "fade_in": self.fade_in,
            "fade_out": self.fade_out,
            "mute": self.mute,
        }

    def from_dict(self, data: dict) -> None:
        self.label = str(data.get("label", ""))
        self.file = str(data.get("file", ""))
        self.cue_type = data.get("type", "empty")
        self.loop = bool(data.get("loop", False))
        self.fade_in = _coerce_float(data.get("fade_in", DEFAULT_GLOBAL_FADE),
                                     DEFAULT_GLOBAL_FADE)
        self.fade_out = _coerce_float(data.get("fade_out", DEFAULT_GLOBAL_FADE),
                                      DEFAULT_GLOBAL_FADE)
        self.mute = bool(data.get("mute", False))

    def is_empty(self) -> bool:
        return self.cue_type == "empty" or not self.file


def _coerce_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class _Section:
    """One of the two grids on a show's board.

    Each section keeps its own rows × cols and its own list of buttons. The
    code paths that build, persist, and trigger cues are parameterized by the
    section name so the two grids share one implementation.
    """

    def __init__(self, name: str, rows: int, cols: int):
        self.name = name
        self.rows = rows
        self.cols = cols
        self.buttons: list[ButtonCue] = []

    def total(self) -> int:
        return self.rows * self.cols

    def pad_to_size(self) -> None:
        """Pad with empty cues or trim to fit ``rows × cols``."""
        target = self.total()
        while len(self.buttons) < target:
            self.buttons.append(ButtonCue())
        self.buttons = self.buttons[:target]

    def set_grid(self, rows: int, cols: int) -> None:
        self.rows = _clamp(int(rows), MIN_GRID_ROWS, MAX_GRID_ROWS)
        self.cols = _clamp(int(cols), MIN_GRID_COLS, MAX_GRID_COLS)
        self.pad_to_size()

    def add_row(self) -> None:
        self.set_grid(self.rows + 1, self.cols)

    def to_dict(self) -> dict:
        return {
            "rows": self.rows,
            "cols": self.cols,
            "buttons": [b.to_dict() for b in self.buttons],
        }

    def load_from_dict(self, data: dict) -> None:
        self.rows = _clamp(int(data.get("rows", self.rows)),
                           MIN_GRID_ROWS, MAX_GRID_ROWS)
        self.cols = _clamp(int(data.get("cols", self.cols)),
                           MIN_GRID_COLS, MAX_GRID_COLS)
        self.buttons = [ButtonCue(d) for d in data.get("buttons", [])]
        self.pad_to_size()


class Show:
    """A saved 'board' — its own clips folder, its own per-section layout."""

    def __init__(self, name: str, base_path: Path):
        self.name = name
        self.base_path = Path(base_path)
        self.clips_folder = self.base_path / "clips"
        self.config_file = self.base_path / "board.json"
        self.global_fade = DEFAULT_GLOBAL_FADE
        # Each section is fully self-contained — its own rows/cols/buttons.
        self.sections: dict[str, _Section] = {
            SECTION_CLIP: _Section(SECTION_CLIP, DEFAULT_CLIP_ROWS, DEFAULT_CLIP_COLS),
            SECTION_SFX:  _Section(SECTION_SFX,  DEFAULT_SFX_ROWS,  DEFAULT_SFX_COLS),
        }
        self._ensure_folders()
        self.load()

    # ---- Section accessors ------------------------------------------------
    def section(self, name: str) -> _Section:
        return self.sections[name]

    def clip(self) -> _Section:
        return self.sections[SECTION_CLIP]

    def sfx(self) -> _Section:
        return self.sections[SECTION_SFX]

    # ---- Folders / files --------------------------------------------------
    def _ensure_folders(self) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.clips_folder.mkdir(parents=True, exist_ok=True)

    def file_path_for(self, relative: str) -> Optional[Path]:
        if not relative:
            return None
        return self.clips_folder / relative

    # ---- Persistence ------------------------------------------------------
    def load(self) -> None:
        if not self.config_file.exists():
            for sec in self.sections.values():
                sec.pad_to_size()
            return
        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            print(f"[show] failed to read {self.config_file}: {exc}")
            for sec in self.sections.values():
                sec.pad_to_size()
            return

        self.global_fade = _coerce_float(
            data.get("global_fade", DEFAULT_GLOBAL_FADE), DEFAULT_GLOBAL_FADE
        )

        if "sections" in data and isinstance(data["sections"], dict):
            # New schema — each section persisted explicitly.
            for name, sec in self.sections.items():
                sec_data = data["sections"].get(name, {})
                sec.load_from_dict(sec_data)
        else:
            # Old schema (single flat grid). Migrate: clip section keeps the
            # original positions with audio cues replaced by empty slots; SFX
            # section collects the audio cues at a default size.
            self._migrate_from_flat(data)

    def _migrate_from_flat(self, data: dict) -> None:
        old_rows = _clamp(int(data.get("grid_rows", DEFAULT_CLIP_ROWS)),
                          MIN_GRID_ROWS, MAX_GRID_ROWS)
        old_cols = _clamp(int(data.get("grid_cols", DEFAULT_CLIP_COLS)),
                          MIN_GRID_COLS, MAX_GRID_COLS)
        old_buttons = [ButtonCue(d) for d in data.get("buttons", [])]

        clip = self.sections[SECTION_CLIP]
        clip.rows, clip.cols = old_rows, old_cols
        # Preserve every clip-section button's original position. Where an
        # audio cue used to sit, leave an empty slot — the audio cue itself
        # is moved to the SFX section.
        clip.buttons = [
            (b if b.cue_type != "audio" else ButtonCue()) for b in old_buttons
        ]
        clip.pad_to_size()

        sfx = self.sections[SECTION_SFX]
        sfx.rows, sfx.cols = DEFAULT_SFX_ROWS, DEFAULT_SFX_COLS
        sfx.buttons = [b for b in old_buttons if b.cue_type == "audio"]
        sfx.pad_to_size()

    def save(self) -> None:
        data = {
            "name": self.name,
            "schema": 2,  # 1 = flat (legacy), 2 = sectioned
            "global_fade": self.global_fade,
            "sections": {
                name: sec.to_dict() for name, sec in self.sections.items()
            },
        }
        # Atomic write: serialize to a temp file in the same folder, flush it to
        # disk, then replace the real board.json in a single step. If anything
        # interrupts the write (crash, power loss, full disk), the previous
        # board.json is left fully intact rather than half-written and
        # unreadable — so a save never destroys a show's layout. os.replace is
        # atomic when source and destination are on the same filesystem, which
        # they are (the temp sits beside the target).
        self._ensure_folders()
        tmp = self.config_file.with_name(self.config_file.name + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.config_file)
        except Exception:
            # Don't leave a stray temp file behind; re-raise so the caller
            # (ControlWindow._safe_save) can surface the failure to the operator.
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            raise
