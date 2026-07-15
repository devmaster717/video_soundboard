"""
The operator window — modern dark layout matching the mockup:

  +---------------------+--------------------------------------------+
  |  SIDEBAR            |  TOP BAR: name | buttons  STOP  FADE  ...  |
  |  - Brand            |  +--------------------------------------+  |
  |  - Shows list       |  | grid of cue buttons                  |  |
  |  - Show Folder      |  |                                      |  |
  |  - Fade Transition  |  +--------------------------------------+  |
  |  - Projection       |          [+ Add Row]                       |
  |  - Grid             |                                            |
  +---------------------+--------------------------------------------+

Key behavior:
  * The projection window is NOT shown at startup. The operator clicks
    "Open Projection" (sidebar or top bar) to put it on the projector.
  * Triggering a cue while the projection is closed auto-opens it.
  * F11 (anywhere in the app) opens the projection / toggles fullscreen.
  * The sidebar's "Fade Transition" slider sets the DEFAULT used when
    creating new buttons. Per-button fades still override (in Edit dialog).
"""

from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QSize, Signal, QSettings
from PySide6.QtGui import (QGuiApplication, QAction, QIcon, QPixmap, QPainter,
                            QColor, QFont, QKeySequence)
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton,
    QLabel, QComboBox, QListWidget, QListWidgetItem, QInputDialog, QMessageBox,
    QDialog, QMenu, QFrame, QSizePolicy, QSlider, QScrollArea, QStatusBar,
    QToolButton,
)

from models import (
    APP_NAME,
    SHOWS_DIRNAME,
    ButtonCue,
    Show,
    SECTION_CLIP,
    SECTION_SFX,
    SECTION_ORDER,
    SECTION_LABELS,
    SECTION_ALLOWED_TYPES,
)
from playback import ProjectionWindow, VideoPlayer
from dialogs import ButtonEditDialog, GridSizeDialog


# =============================================================================
# Theme — one QSS string applied at the top of the window
# =============================================================================
APP_QSS = """
/* ====================================================================
   Color tokens (slate palette, matches the mockup)
   bg-app     #0f172a      body and sidebar background
   bg-card    #1e293b      cue cards, secondary buttons, combo backgrounds
   bg-hover   #283449      hover background on cards / buttons
   bg-darker  #172033      slightly recessed background
   border     #1e293b      mostly invisible against bg-card
   border-2   #334155      hover borders / dividers
   text       #e2e8f0      primary text
   text-mute  #94a3b8      section labels, secondary text
   text-dim   #64748b      helper text, subtitle on cards
   accent     #3b82f6      primary blue
   accent-h   #2563eb      primary blue hover
   accent-l   #60a5fa      lighter blue (active outline)
   danger     #dc2626      stop red
   ==================================================================== */

/* ---- Base ---- */
QMainWindow, QWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Segoe UI", "Inter", Arial, sans-serif;
    font-size: 13px;
}

QStatusBar {
    background-color: #0f172a;
    color: #64748b;
    border-top: 1px solid #1e293b;
    padding: 2px 8px;
}

/* ---- Sidebar (no separator line, same bg as main area) ---- */
QFrame#sidebar {
    background-color: #0f172a;
    border: none;
}

/* Section labels — clearly visible per the mockup */
QLabel#sectionLabel {
    color: #94a3b8;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.5px;
    padding: 6px 0 4px 0;
    min-height: 15px;
}

QLabel#helper {
    color: #64748b;
    font-size: 11px;
    min-height: 14px;
}

QLabel#brand {
    color: #f1f5f9;
    font-size: 14px;
    font-weight: 700;
    min-height: 20px;
}

/* ---- Shows dropdown (button that opens a floating popup) ---- */
QToolButton#showDropdown {
    background-color: #1e293b;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 9px 12px;
    font-size: 13px;
    font-weight: 600;
    text-align: left;
    min-height: 20px;
}
QToolButton#showDropdown:hover {
    background-color: #283449;
    border-color: #3b82f6;
}
QToolButton#showDropdown:pressed { background-color: #334155; }
QToolButton#showDropdown:disabled {
    background-color: #172033;
    color: #475569;
    border-color: #1e293b;
}

/* The floating overlay list. It's a top-level popup, sized to its contents,
   so it is never squeezed by the sidebar width or the window height. */
QListWidget#showPopup {
    background-color: #0f172a;
    border: 1px solid #3b82f6;
    border-radius: 8px;
    outline: 0;
    padding: 4px;
}
QListWidget#showPopup::item {
    padding: 9px 14px;
    border-radius: 6px;
    margin: 1px 0;
    color: #cbd5e1;
}
QListWidget#showPopup::item:hover {
    background-color: #1e293b;
    color: #f1f5f9;
}
QListWidget#showPopup::item:selected {
    background-color: #3b82f6;
    color: #ffffff;
    font-weight: 600;
}

/* ---- Buttons: secondary (default) ---- */
QPushButton {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 8px 12px;
    font-size: 12px;
    min-height: 18px;
}
QPushButton:hover {
    background-color: #283449;
    border-color: #334155;
}
QPushButton:pressed { background-color: #334155; }
QPushButton:disabled {
    background-color: #172033;
    color: #475569;
    border-color: #1e293b;
}

/* ---- Buttons: primary blue (Open Projection) ---- */
QPushButton#primary {
    background-color: #3b82f6;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 10px 14px;
    font-weight: 600;
    font-size: 13px;
}
QPushButton#primary:hover   { background-color: #2563eb; }
QPushButton#primary:pressed { background-color: #1d4ed8; }

/* ---- Buttons: danger / stop ---- */
QPushButton#danger {
    background-color: #dc2626;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton#danger:hover   { background-color: #ef4444; }
QPushButton#danger:pressed { background-color: #b91c1c; }

/* ---- Buttons: subtle / outlined (ghost) ---- */
QPushButton#ghost {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 8px 12px;
}
QPushButton#ghost:hover {
    color: #f1f5f9;
    background-color: #1e293b;
    border-color: #475569;
}

/* ---- Cue cards (each cue button is a QFrame#cueCard with two labels inside) ---- */
QFrame#cueCard {
    background-color: #1e293b;
    border: 1px solid #1e293b;
    border-radius: 8px;
}
QFrame#cueCard:hover {
    background-color: #283449;
    border-color: #334155;
}
QFrame#cueCardEmpty {
    background-color: #172033;
    border: 1px dashed #2a3441;
    border-radius: 8px;
}
QFrame#cueCardEmpty:hover {
    background-color: #1e293b;
    border-color: #475569;
}
QFrame#cueCardActive {
    background-color: #3b82f6;
    border: 2px solid #60a5fa;
    border-radius: 8px;
}

/* Cue card text — two tones */
QLabel#cueTitle {
    color: #f1f5f9;
    background: transparent;
    font-size: 14px;
    font-weight: 600;
    border: none;
}
QLabel#cueSubtitle {
    color: #64748b;
    background: transparent;
    font-size: 11px;
    border: none;
}
QFrame#cueCardEmpty QLabel#cueTitle    { color: #64748b; font-weight: 500; }
QFrame#cueCardEmpty QLabel#cueSubtitle { color: #475569; }
QFrame#cueCardActive QLabel#cueTitle    { color: #ffffff; }
QFrame#cueCardActive QLabel#cueSubtitle { color: rgba(255, 255, 255, 0.75); }
/* "Currently playing" indicator dot on the cue card */
QWidget#playingDot {
    background-color: #22c55e;
    border: 2px solid #0f172a;
    border-radius: 6px;
}

/* ---- ComboBox ---- */
QComboBox {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 7px 10px;
    min-width: 80px;
    min-height: 20px;
}
QComboBox:hover { background-color: #283449; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background-color: #1e293b;
    color: #e2e8f0;
    selection-background-color: #3b82f6;
    selection-color: #ffffff;
    border: 1px solid #334155;
    padding: 4px;
}
QComboBox QAbstractItemView::item { min-height: 26px; padding: 2px 6px; }

/* The Shows picker: a touch more prominent than the plain display combo. */
QComboBox#showCombo {
    font-size: 13px;
    font-weight: 600;
    color: #f1f5f9;
}
QComboBox#showCombo:disabled {
    background-color: #172033;
    color: #475569;
    border-color: #1e293b;
}

/* ---- Top bar titles ---- */
QLabel#showTitle {
    color: #f1f5f9;
    font-size: 16px;
    font-weight: 700;
}
QLabel#showSubtitle {
    color: #94a3b8;
    font-size: 13px;
}
QLabel#sectionTitle {
    color: #cbd5e1;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}

/* ---- Slider ---- */
QSlider::groove:horizontal {
    height: 4px;
    background: #1e293b;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #3b82f6;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 7px;
    border: 2px solid #0f172a;
}
QSlider::handle:horizontal:hover { background: #60a5fa; }
QSlider::sub-page:horizontal {
    background: #3b82f6;
    border-radius: 2px;
}

/* ---- ScrollArea ---- */
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical {
    background: #334155; border-radius: 5px; min-height: 24px;
}
QScrollBar::handle:vertical:hover { background: #475569; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }

/* ---- Dialogs ---- */
QDialog { background-color: #0f172a; }
QLineEdit, QDoubleSpinBox, QSpinBox {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 6px 9px;
}
QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus {
    border-color: #3b82f6;
}
QCheckBox { color: #e2e8f0; }
QMenu {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    padding: 4px;
}
QMenu::item { padding: 6px 18px; border-radius: 4px; }
QMenu::item:selected { background-color: #3b82f6; color: white; }
QMenu::separator { height: 1px; background: #334155; margin: 4px 6px; }
"""


# =============================================================================
# Brand logo (small blue "V" square next to the app name in the sidebar)
# =============================================================================
def _make_brand_icon(px: int = 28) -> QIcon:
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#3b82f6"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, px, px, 6, 6)
    p.setPen(QColor("white"))
    f = p.font()
    f.setBold(True)
    f.setPointSize(int(px * 0.55))
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "V")
    p.end()
    return QIcon(pm)




# =============================================================================
# CueButton — a cue card with two text rows (title + subtitle), styled via QSS
# =============================================================================
class CueButton(QFrame):
    """A clickable card with two stacked labels.

    QPushButton can't render two text colors in one button, so we use a
    QFrame + child QLabels. The QFrame itself receives clicks; the child
    labels are mouse-transparent so they don't eat them.
    """

    clicked = Signal()
    contextRequested = Signal(object)  # local QPoint of the click

    def __init__(self):
        super().__init__()
        # Make hover work even though we're not a QAbstractButton
        self.setAttribute(Qt.WA_Hover, True)
        # Honor the QSS background-color on a QFrame
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("cueCard")
        # Fill the width (Expanding) but keep a uniform card height (Fixed) so
        # the grid looks consistent across shows regardless of column count.
        self.setFixedHeight(104)
        self.setMinimumWidth(88)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 14, 10, 14)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignCenter)

        self.title_label = QLabel()
        self.title_label.setObjectName("cueTitle")
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title_label.setWordWrap(True)
        lay.addWidget(self.title_label)

        self.sub_label = QLabel()
        self.sub_label.setObjectName("cueSubtitle")
        self.sub_label.setAlignment(Qt.AlignCenter)
        self.sub_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.sub_label.setWordWrap(True)
        lay.addWidget(self.sub_label)

        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.contextRequested.emit)

        # Small green dot in the top-right corner, shown only when this cue is
        # the one currently playing. Positioned manually (resizeEvent) so it
        # sits on top of the card without affecting the text layout.
        self.playing_dot = QWidget(self)
        self.playing_dot.setObjectName("playingDot")
        self.playing_dot.setAttribute(Qt.WA_StyledBackground, True)
        self.playing_dot.setFixedSize(12, 12)
        self.playing_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.playing_dot.hide()
        self._is_playing = False

        # Small type-indicator glyph in the top-LEFT corner: ▶ for video,
        # ▣ for image, ♪ for audio (each in its own colour). Hidden for empty
        # cues. Mirrors the playing dot's positioning.
        self.type_icon = QLabel(self)
        self.type_icon.setObjectName("typeIcon")
        self.type_icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.type_icon.setFixedSize(16, 16)
        self.type_icon.setAlignment(Qt.AlignCenter)
        self.type_icon.hide()
        self._cue_type = "empty"

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        # Anchor the dot 8px from the top-right, the type icon 8px from the
        # top-left.
        self.playing_dot.move(self.width() - self.playing_dot.width() - 8, 8)
        self.type_icon.move(8, 8)

    def set_playing(self, playing: bool) -> None:
        """Toggle the green 'currently playing' dot."""
        if playing == self._is_playing:
            return
        self._is_playing = playing
        self.playing_dot.setVisible(playing)
        if playing:
            self.playing_dot.raise_()

    # Glyph + colour per cue type. Colours are distinct enough to read at a
    # glance and none collide with the green "playing" dot.
    _TYPE_GLYPHS = {
        "video": ("\u25B6", "#60a5fa"),   # ▶  soft blue
        "image": ("\u25A3", "#fbbf24"),   # ▣  amber
        "audio": ("\u266A", "#a78bfa"),   # ♪  violet
    }

    def set_type_indicator(self, cue_type: str) -> None:
        """Show the ▶ / ▣ / ♪ marker (or hide it for empty cues)."""
        if cue_type == self._cue_type:
            return
        self._cue_type = cue_type
        info = self._TYPE_GLYPHS.get(cue_type)
        if info is None:
            self.type_icon.hide()
            return
        glyph, colour = info
        self.type_icon.setText(glyph)
        # Apply the per-type colour via inline style — QSS attribute selectors
        # on dynamic properties are clunkier and we'd have to repolish.
        self.type_icon.setStyleSheet(
            f"color: {colour}; font-size: 14px; font-weight: bold; "
            "background: transparent;"
        )
        self.type_icon.show()
        self.type_icon.raise_()

    def set_content(self, title: str, subtitle: str, state: str) -> None:
        """state in {"normal", "empty", "active"}."""
        self.title_label.setText(title)
        self.sub_label.setText(subtitle)
        name = {"normal": "cueCard",
                "empty":  "cueCardEmpty",
                "active": "cueCardActive"}.get(state, "cueCard")
        if self.objectName() != name:
            self.setObjectName(name)
            # Re-poll so the new selector applies.
            self.style().unpolish(self)
            self.style().polish(self)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()
            ev.accept()
            return
        super().mousePressEvent(ev)

# =============================================================================
# Show selector — a standard combo box for choosing the active show
# =============================================================================
class ShowSelector(QWidget):
    """Compact control for choosing the active show.

    A plain QComboBox: clicking it drops down an overlay list of every show and
    picking one closes it — ordinary combo-box behaviour. The popup is its own
    top-level overlay, so it is never squished by the sidebar width or the
    window height. Right-clicking offers Rename / Open Folder / Delete for the
    currently selected show.
    """

    activated = Signal(str)             # a show was chosen by the user
    rename_requested = Signal(str)
    open_folder_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._names: list[str] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.combo = QComboBox(self)
        self.combo.setObjectName("showCombo")
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo.setContextMenuPolicy(Qt.CustomContextMenu)
        self.combo.customContextMenuRequested.connect(self._on_context_menu)
        # textActivated fires only on USER selection from the popup, not on
        # programmatic index changes — so swapping the list or syncing the
        # current item (set_shows / set_current) never triggers a reload.
        self.combo.textActivated.connect(self._on_text_activated)
        lay.addWidget(self.combo)

    # ---- Public API -------------------------------------------------------
    def set_shows(self, names: list[str], current: Optional[str]) -> None:
        """Replace the list of shows and highlight ``current``. Does NOT emit
        ``activated`` — callers drive loading themselves."""
        self._names = list(names)
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(self._names)
        if current in self._names:
            self.combo.setCurrentIndex(self._names.index(current))
        elif self._names:
            self.combo.setCurrentIndex(0)
        self.combo.blockSignals(False)
        self.combo.setEnabled(bool(self._names))

    def set_current(self, name: Optional[str]) -> None:
        if name in self._names:
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(self._names.index(name))
            self.combo.blockSignals(False)

    def current_name(self) -> Optional[str]:
        text = self.combo.currentText()
        return text or None

    # ---- Internals --------------------------------------------------------
    def _on_text_activated(self, name: str) -> None:
        if name:
            self.activated.emit(name)

    def _on_context_menu(self, pos) -> None:
        name = self.current_name()
        if not name:
            return
        menu = QMenu(self)
        rename_act = menu.addAction("Rename\u2026")
        open_act = menu.addAction("Open Folder")
        delete_act = menu.addAction("Delete")
        chosen = menu.exec(self.combo.mapToGlobal(pos))
        if chosen == rename_act:
            self.rename_requested.emit(name)
        elif chosen == open_act:
            self.open_folder_requested.emit(name)
        elif chosen == delete_act:
            self.delete_requested.emit(name)


# =============================================================================
# Main window
# =============================================================================
class ControlWindow(QMainWindow):
    SIDEBAR_WIDTH = 260

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1400, 820)
        self.setStyleSheet(APP_QSS)
        self.setWindowIcon(_make_brand_icon(32))

        self.shows_dir = self._resolve_shows_dir()
        self.shows_dir.mkdir(parents=True, exist_ok=True)

        # Persisted preferences (Windows: per-user registry). Used to remember
        # the operator's chosen projection display across sessions.
        self._settings = QSettings("VideoSoundboard", "VideoSoundboard")

        self.current_show: Optional[Show] = None

        # Create projection + player up-front, but DO NOT show projection.
        self.projection = ProjectionWindow()
        self.projection.fullscreen_changed.connect(self._on_proj_fullscreen_changed)
        self.projection.closed.connect(self._on_proj_closed_externally)
        self.player = VideoPlayer(self.projection)
        self.player.state_changed.connect(self._on_player_state)
        self.player.cue_started.connect(self._on_cue_started)
        self.player.media_ended.connect(self._on_media_ended)
        # Parallel audio (sound-effect) cues — each running SFX lights up its
        # own button while it plays and clears it on stop / fade-out / end.
        self.player.sfx.sfx_started.connect(self._on_sfx_started)
        self.player.sfx.sfx_ended.connect(self._on_sfx_ended)

        self.edit_mode = False
        # Per-section playing-state. Clip section is single-active (one video
        # at a time); SFX section is multi-active (each running SFX lights up
        # its own button).
        self._clip_active_idx: Optional[int] = None
        self._sfx_active_idxs: set[int] = set()

        self._build_ui()
        self._install_shortcuts()
        self._post_init()

    # ---- Paths ------------------------------------------------------------
    def _resolve_shows_dir(self) -> Path:
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path(__file__).resolve().parent
        return base / SHOWS_DIRNAME

    # =========================================================================
    # UI build
    # =========================================================================
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_sidebar())
        root_layout.addWidget(self._build_main_area(), 1)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")

    # ---- Sidebar ----------------------------------------------------------
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        # Brand
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_icon = QLabel()
        brand_icon.setPixmap(_make_brand_icon(28).pixmap(28, 28))
        brand_row.addWidget(brand_icon)
        brand_text = QLabel("Video Soundboard")
        brand_text.setObjectName("brand")
        brand_row.addWidget(brand_text)
        brand_row.addStretch()
        layout.addLayout(brand_row)
        layout.addSpacing(16)

        # --- SHOWS section ---
        layout.addWidget(self._section_label("SHOWS"))

        self.show_selector = ShowSelector()
        self.show_selector.activated.connect(self._on_show_chosen)
        self.show_selector.rename_requested.connect(lambda _n: self._rename_show())
        self.show_selector.open_folder_requested.connect(
            lambda _n: self._open_current_clips_folder()
        )
        self.show_selector.delete_requested.connect(lambda _n: self._delete_show())
        layout.addWidget(self.show_selector)

        new_show_btn = QPushButton("+ New Show")
        new_show_btn.setObjectName("ghost")
        new_show_btn.clicked.connect(self._new_show)
        layout.addWidget(new_show_btn)

        layout.addSpacing(16)

        # --- SHOW FOLDER section ---
        layout.addWidget(self._section_label("SHOW FOLDER"))
        self.clips_folder_btn = QPushButton("\U0001F4C2  Open Clips Folder")
        self.clips_folder_btn.clicked.connect(self._open_current_clips_folder)
        layout.addWidget(self.clips_folder_btn)
        layout.addWidget(self._helper(
            "Drop your videos and images into this folder, then assign them "
            "from Edit Mode."
        ))
        layout.addSpacing(16)

        # --- FADE TRANSITION section ---
        layout.addWidget(self._section_label("DEFAULT FADE"))
        fade_row = QHBoxLayout()
        self.fade_slider = QSlider(Qt.Horizontal)
        self.fade_slider.setRange(0, 100)  # 0.0 to 10.0 sec, x10
        self.fade_slider.setValue(10)       # 1.0s default
        self.fade_slider.valueChanged.connect(self._on_fade_slider)
        fade_row.addWidget(self.fade_slider, 1)
        self.fade_value_label = QLabel("1.0s")
        self.fade_value_label.setMinimumWidth(36)
        self.fade_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        fade_row.addWidget(self.fade_value_label)
        layout.addLayout(fade_row)
        layout.addWidget(self._helper(
            "Default fade-in / fade-out for new buttons. Override per button "
            "in Edit Mode."
        ))
        layout.addSpacing(16)

        # --- PROJECTION section ---
        layout.addWidget(self._section_label("PROJECTION"))

        # True once the operator explicitly chooses a display; until then the
        # app is free to auto-pick a sensible default (and re-pick it when
        # monitors are plugged/unplugged).
        self._user_picked_screen = False

        display_label = QLabel("Projection display")
        display_label.setStyleSheet("color:#94a3b8; font-size:11px;")
        layout.addWidget(display_label)

        display_row = QHBoxLayout()
        display_row.setSpacing(6)
        self.screen_combo = QComboBox()
        self.screen_combo.setToolTip(
            "Which monitor the fullscreen projection opens on.\n"
            "The display currently showing this control window is marked, so "
            "pick the other one for the projector. Changing this while the "
            "projection is open moves it immediately."
        )
        self.screen_combo.currentIndexChanged.connect(self._on_screen_changed)
        display_row.addWidget(self.screen_combo, 1)
        self.identify_btn = QPushButton("Identify")
        self.identify_btn.setToolTip(
            "Briefly flash each display's number on the physical screen, so you "
            "can tell which dropdown entry is the projector."
        )
        self.identify_btn.clicked.connect(self._identify_displays)
        display_row.addWidget(self.identify_btn)
        layout.addLayout(display_row)

        self.proj_btn_sidebar = QPushButton("\u25B6  Open Projection")
        self.proj_btn_sidebar.setObjectName("primary")
        self.proj_btn_sidebar.clicked.connect(self._toggle_projection)
        layout.addWidget(self.proj_btn_sidebar)

        layout.addWidget(self._helper(
            "Pick the projection display above (the projector is the one NOT "
            "showing this window). Press F11 in the projection to toggle "
            "fullscreen."
        ))
        layout.addSpacing(16)

        # --- LAYOUT section (per-section grid controls) ---
        layout.addWidget(self._section_label("LAYOUT"))
        self.layout_count_label = QLabel("")
        self.layout_count_label.setStyleSheet("color:#9ca3af;")
        layout.addWidget(self.layout_count_label)

        # Two small sub-blocks, one per section.
        for sect in SECTION_ORDER:
            sub_label = QLabel(SECTION_LABELS[sect])
            sub_label.setStyleSheet(
                "color:#cbd5e1; font-weight: 600; margin-top: 6px;"
            )
            layout.addWidget(sub_label)

            add_row_btn = QPushButton("+ Add Row")
            add_row_btn.setObjectName("ghost")
            add_row_btn.clicked.connect(
                lambda _checked=False, s=sect: self._add_row(s)
            )
            layout.addWidget(add_row_btn)

            grid_size_btn = QPushButton("Grid Size\u2026")
            grid_size_btn.setObjectName("ghost")
            grid_size_btn.clicked.connect(
                lambda _checked=False, s=sect: self._configure_grid(s)
            )
            layout.addWidget(grid_size_btn)

        layout.addStretch(1)

        # Wrap the sidebar in a scroll area pinned to the fixed sidebar width.
        # Without this, when the window is short the QVBoxLayout would shrink
        # widgets below their natural height to fit, clipping the bottoms of
        # buttons and wrapped helper labels. With it, every widget keeps its
        # full height and a scrollbar appears only when needed.
        scroll = QScrollArea()
        scroll.setObjectName("sidebarScroll")
        scroll.setWidget(sidebar)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(self.SIDEBAR_WIDTH)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        return scroll

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("sectionLabel")
        return lbl

    @staticmethod
    def _helper(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("helper")
        lbl.setWordWrap(True)
        return lbl

    # ---- Main area --------------------------------------------------------
    def _build_main_area(self) -> QWidget:
        main = QWidget()
        layout = QVBoxLayout(main)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # ---- Top bar (show title + global controls only) ----
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        self.show_title_label = QLabel("(no show)")
        self.show_title_label.setObjectName("showTitle")
        top_bar.addWidget(self.show_title_label)

        self.show_subtitle_label = QLabel("")
        self.show_subtitle_label.setObjectName("showSubtitle")
        top_bar.addWidget(self.show_subtitle_label)

        top_bar.addStretch()

        self.edit_btn = QPushButton("\u270E  Edit Mode")
        self.edit_btn.setCheckable(True)
        self.edit_btn.toggled.connect(self._toggle_edit_mode)
        top_bar.addWidget(self.edit_btn)

        self.proj_btn_top = QPushButton("\u25B6  Open Projection")
        self.proj_btn_top.setObjectName("primary")
        self.proj_btn_top.clicked.connect(self._toggle_projection)
        top_bar.addWidget(self.proj_btn_top)

        layout.addLayout(top_bar)

        # ---- Sections (stacked, in a single scroll area) ----
        # Per-section state lives in plain dicts keyed by section name so the
        # same parameterized methods drive both grids.
        self._section_containers: dict[str, QWidget] = {}
        self._section_grids: dict[str, QGridLayout] = {}
        self._section_buttons: dict[str, list["CueButton"]] = {
            SECTION_CLIP: [],
            SECTION_SFX: [],
        }
        self._section_count_labels: dict[str, QLabel] = {}

        sections_host = QWidget()
        sections_v = QVBoxLayout(sections_host)
        sections_v.setContentsMargins(0, 0, 0, 0)
        sections_v.setSpacing(16)

        for sect in SECTION_ORDER:
            sections_v.addWidget(self._build_section_block(sect))

        sections_v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(sections_host)
        layout.addWidget(scroll, 1)

        return main

    def _build_section_block(self, section: str) -> QWidget:
        """One section: header row (title + Stop + Fade Out) and its grid."""
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        # Section header row
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel(SECTION_LABELS[section].upper())
        title.setObjectName("sectionTitle")
        header.addWidget(title)

        count_label = QLabel("")
        count_label.setStyleSheet("color:#94a3b8; margin-left: 8px;")
        header.addWidget(count_label)
        self._section_count_labels[section] = count_label

        header.addStretch()

        if section == SECTION_CLIP:
            stop_tip = "Stop video instantly  (Esc)"
        else:
            stop_tip = "Stop all sound effects  (Shift+Esc)"

        stop_btn = QPushButton("\u23F9  Stop")
        stop_btn.setObjectName("danger")
        stop_btn.setToolTip(stop_tip)
        stop_btn.clicked.connect(
            lambda _checked=False, s=section: self._on_stop(s)
        )
        header.addWidget(stop_btn)

        # Only the Visuals section has a Fade Out button. Sound effects don't
        # fade — each SFX button toggles play/stop, and the section Stop button
        # is the "stop everything" control.
        if section == SECTION_CLIP:
            fade_btn = QPushButton("\u23EC  Fade Out")
            fade_btn.setToolTip("Fade out the current cue  (Space)")
            fade_btn.clicked.connect(
                lambda _checked=False, s=section: self._on_fade(s)
            )
            header.addWidget(fade_btn)

        v.addLayout(header)

        # Grid container for this section
        container = QWidget()
        grid = QGridLayout(container)
        grid.setSpacing(12)
        grid.setContentsMargins(0, 4, 0, 4)
        self._section_containers[section] = container
        self._section_grids[section] = grid
        v.addWidget(container)

        return block

    # ---- Shortcuts --------------------------------------------------------
    def _install_shortcuts(self) -> None:
        # WindowShortcut context: these only fire when the CONTROL window is
        # the active window. When a projection layer is focused, that layer's
        # own keyPressEvent handles F11 instead — so F11 can never fire twice.

        # Clip section (the "main" section): bare Esc / Space.
        esc = QAction(self); esc.setShortcut(Qt.Key_Escape)
        esc.setShortcutContext(Qt.WindowShortcut)
        esc.triggered.connect(lambda: self._on_stop(SECTION_CLIP))
        self.addAction(esc)

        space = QAction(self); space.setShortcut(Qt.Key_Space)
        space.setShortcutContext(Qt.WindowShortcut)
        space.triggered.connect(lambda: self._on_fade(SECTION_CLIP))
        self.addAction(space)

        # SFX section: Shift + Esc stops all sound effects. (No fade shortcut —
        # sounds don't fade; individual SFX buttons toggle play/stop.)
        sfx_esc = QAction(self)
        sfx_esc.setShortcut(QKeySequence("Shift+Escape"))
        sfx_esc.setShortcutContext(Qt.WindowShortcut)
        sfx_esc.triggered.connect(lambda: self._on_stop(SECTION_SFX))
        self.addAction(sfx_esc)

        f11 = QAction(self); f11.setShortcut(Qt.Key_F11)
        f11.setShortcutContext(Qt.WindowShortcut)
        f11.triggered.connect(self._f11_pressed); self.addAction(f11)

    def _f11_pressed(self) -> None:
        if not self.projection.is_visible():
            self._toggle_projection()
        else:
            self.projection.toggle_fullscreen()

    # =========================================================================
    # Post-init: populate screens + shows, load first show
    # =========================================================================
    def _post_init(self) -> None:
        self._populate_screens()
        # React to a projector being plugged in or pulled out mid-session.
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda _s: self._populate_screens())
            app.screenRemoved.connect(lambda _s: self._populate_screens())
        existing = [d for d in self.shows_dir.iterdir() if d.is_dir()]
        if not existing:
            default = self.shows_dir / "Default Show"
            default.mkdir(parents=True, exist_ok=True)
            (default / "clips").mkdir(exist_ok=True)
        self._refresh_show_list()

    # =========================================================================
    # Screens
    # =========================================================================
    def _control_screen(self):
        """Best-effort: the QScreen currently showing this control window.

        Before the window is shown this isn't known yet, so we fall back to the
        primary screen; ``showEvent`` re-runs population once the real placement
        is available.
        """
        try:
            handle = self.windowHandle()
            if handle is not None and handle.screen() is not None:
                return handle.screen()
        except Exception:
            pass
        try:
            s = self.screen()
            if s is not None:
                return s
        except Exception:
            pass
        return QGuiApplication.primaryScreen()

    def _default_projection_index(self, screens, ctrl_screen) -> int:
        """The display the projection should default to: the first one that is
        NOT showing the control window. This is robust no matter how Qt orders
        the screens or which one Windows marks primary (the old 'last display'
        guess broke when the projector was the primary display)."""
        for i, s in enumerate(screens):
            if s is not ctrl_screen:
                return i
        return 0  # single display: projection necessarily shares it

    @staticmethod
    def _screen_key(screen) -> str:
        """A stable identifier for a physical display, so a saved choice can be
        matched back to the right monitor even if Qt reorders the screen list
        between sessions. Prefers serial number, then manufacturer/model, then
        the OS device name as a last resort."""
        if screen is None:
            return ""
        try:
            serial = (screen.serialNumber() or "").strip()
        except Exception:
            serial = ""
        if serial:
            return "sn:" + serial
        try:
            man = (screen.manufacturer() or "").strip()
            model = (screen.model() or "").strip()
        except Exception:
            man = model = ""
        if man or model:
            return f"mm:{man}|{model}"
        try:
            name = (screen.name() or "").strip()
        except Exception:
            name = ""
        # Only a non-empty device name is a usable identifier; otherwise there's
        # nothing stable to key on, so report no key (caller won't persist it).
        return ("nm:" + name) if name else ""

    def _save_screen_choice(self, idx: int) -> None:
        screens = QGuiApplication.screens()
        if 0 <= idx < len(screens):
            key = self._screen_key(screens[idx])
            if key:
                self._settings.setValue("projection/screen_key", key)

    def _saved_screen_index(self, screens):
        """Index of the screen matching the saved choice, or None if there's no
        saved choice or its display isn't currently connected."""
        try:
            key = self._settings.value("projection/screen_key", "", type=str)
        except Exception:
            key = ""
        if not key:
            return None
        for i, s in enumerate(screens):
            if self._screen_key(s) == key:
                return i
        return None

    def _populate_screens(self) -> None:
        self.screen_combo.blockSignals(True)
        prev = self.screen_combo.currentIndex()
        self.screen_combo.clear()
        screens = QGuiApplication.screens()
        primary = QGuiApplication.primaryScreen()
        ctrl_screen = self._control_screen()
        for i, s in enumerate(screens):
            geo = s.geometry()
            tags = []
            if s is ctrl_screen:
                tags.append("control window here")
            if s is primary:
                tags.append("primary")
            label = f"Display {i+1}: {geo.width()}\u00d7{geo.height()}"
            if tags:
                label += "  \u2014  " + ", ".join(tags)
            self.screen_combo.addItem(label)
        # Selection priority:
        #   1. the operator's explicit choice already made this session;
        #   2. a saved choice from a previous session, matched by physical
        #      display (so it survives index reshuffles) and only if that
        #      display is currently connected;
        #   3. auto-default: the first display not showing the control window.
        if getattr(self, "_user_picked_screen", False) and 0 <= prev < len(screens):
            self.screen_combo.setCurrentIndex(prev)
        else:
            saved_idx = self._saved_screen_index(screens)
            if saved_idx is not None:
                self.screen_combo.setCurrentIndex(saved_idx)
                # Honor the restored choice like an explicit pick so the
                # auto-default (and the post-show refine) won't override it.
                self._user_picked_screen = True
            else:
                self.screen_combo.setCurrentIndex(
                    self._default_projection_index(screens, ctrl_screen)
                )
        self.screen_combo.blockSignals(False)

    def _on_screen_changed(self, idx: int) -> None:
        if idx < 0:
            return
        # An explicit operator choice — remember it and stop auto-picking.
        self._user_picked_screen = True
        self._save_screen_choice(idx)
        # Only re-position if the projection is already open.
        if self.projection.is_visible():
            self.projection.open_on_screen(idx, fullscreen=True)
            # Restore focus to the control window so shortcuts still work.
            QTimer.singleShot(50, self.activateWindow)

    def _identify_displays(self) -> None:
        """Flash a big number on each physical display, matching the dropdown's
        "Display N" entries. The decisive aid when there are several external
        screens and the text labels can't say which one is the projector.

        Each overlay is bound to its target screen, shown without taking focus
        (so the operator's shortcuts keep working), and auto-dismissed.
        """
        # Clear any overlays still up from a previous press.
        self._dismiss_identify_overlays()
        overlays = []
        for i, s in enumerate(QGuiApplication.screens()):
            geo = s.geometry()
            lbl = QLabel(str(i + 1))
            lbl.setWindowFlags(
                Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            )
            lbl.setAttribute(Qt.WA_ShowWithoutActivating, True)
            lbl.setAttribute(Qt.WA_DeleteOnClose, True)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(
                "background-color: rgba(15,23,42,235); color: #38bdf8;"
                "font-size: 200px; font-weight: 800;"
                "border: 4px solid #38bdf8; border-radius: 18px;"
            )
            side = min(360, geo.width() - 40, geo.height() - 40)
            side = max(120, side)
            try:
                lbl.winId()  # realize the native handle so setScreen applies
                handle = lbl.windowHandle()
                if handle is not None:
                    handle.setScreen(s)
            except Exception:
                pass
            lbl.setGeometry(
                geo.center().x() - side // 2,
                geo.center().y() - side // 2,
                side, side,
            )
            lbl.show()
            overlays.append(lbl)
        self._identify_overlays = overlays
        QTimer.singleShot(1800, self._dismiss_identify_overlays)

    def _dismiss_identify_overlays(self) -> None:
        for lbl in getattr(self, "_identify_overlays", []):
            try:
                lbl.close()
            except Exception:
                pass
        self._identify_overlays = []

    # =========================================================================
    # Projection toggle
    # =========================================================================
    def _toggle_projection(self) -> None:
        if self.projection.is_visible():
            self.player.blackout()
            self.projection.close_projection()
            self._set_projection_btn_state(False)
            self.status_bar.showMessage("Projection closed")
        else:
            idx = self.screen_combo.currentIndex()
            if idx < 0:
                idx = 0
            self.projection.open_on_screen(idx, fullscreen=True)
            self._set_projection_btn_state(True)
            self.status_bar.showMessage(
                f"Projection open on Display {idx + 1}  \u2014  F11 to toggle fullscreen"
            )
            # Make sure operator can still use keyboard shortcuts.
            QTimer.singleShot(50, self.activateWindow)

    def _set_projection_btn_state(self, open_: bool) -> None:
        if open_:
            self.proj_btn_sidebar.setText("\u25A0  Close Projection")
            self.proj_btn_top.setText("\u25A0  Close Projection")
        else:
            self.proj_btn_sidebar.setText("\u25B6  Open Projection")
            self.proj_btn_top.setText("\u25B6  Open Projection")

    def _on_proj_fullscreen_changed(self, is_fs: bool) -> None:
        if self.projection.is_visible():
            mode = "fullscreen" if is_fs else "windowed"
            self.status_bar.showMessage(f"Projection: {mode}")

    def _on_proj_closed_externally(self) -> None:
        self._set_projection_btn_state(False)
        self.player.blackout()

    # =========================================================================
    # Shows
    # =========================================================================
    def _refresh_show_list(self) -> None:
        """Rescan the shows folder and repopulate the dropdown, then load the
        appropriate show. Keeps the currently-loaded show selected when it still
        exists; otherwise falls back to the first show (or no show at all)."""
        remember = (self.current_show.name if self.current_show
                    else self.show_selector.current_name())
        names = sorted(d.name for d in self.shows_dir.iterdir() if d.is_dir())

        if not names:
            self.show_selector.set_shows([], None)
            self.current_show = None
            self._rebuild_grid()
            self._update_show_titles()
            return

        target = remember if remember in names else names[0]
        # Populate the dropdown with the new list and highlight the target.
        # set_shows does NOT emit activated, so we drive the actual load below.
        self.show_selector.set_shows(names, target)
        self._load_show(target)

    def _on_show_chosen(self, name: str) -> None:
        """Slot for the dropdown's ``activated`` signal — the operator picked a
        show from the floating popup. Load it if it isn't already active."""
        if name and (not self.current_show or self.current_show.name != name):
            self._load_show(name)

    def _load_show(self, name: str) -> None:
        # Switching shows must stop ALL playback — video and SFX both.
        self.player.stop_all()
        self._clip_active_idx = None
        self._sfx_active_idxs.clear()
        self.current_show = Show(name, self.shows_dir / name)
        # Keep the dropdown button's label in sync with the loaded show (e.g.
        # when load is triggered programmatically after a rename).
        self.show_selector.set_current(name)
        # Sync sidebar fade slider to the show's global fade
        self.fade_slider.blockSignals(True)
        self.fade_slider.setValue(int(round(self.current_show.global_fade * 10)))
        self.fade_value_label.setText(f"{self.current_show.global_fade:.1f}s")
        self.fade_slider.blockSignals(False)
        self._rebuild_grid()
        self._update_show_titles()
        self.status_bar.showMessage(f"Loaded show: {name}")

    def _update_show_titles(self) -> None:
        if self.current_show:
            self.show_title_label.setText(self.current_show.name)
            self.show_subtitle_label.setText("")
            self.layout_count_label.setText("")
            # Per-section count labels (next to each section title) carry the
            # at-a-glance grid info — no need to duplicate it elsewhere.
            for sect in SECTION_ORDER:
                sec = self.current_show.section(sect)
                self._section_count_labels[sect].setText(
                    f"\u00B7 {sec.rows} \u00D7 {sec.cols} ({sec.total()})"
                )
            self.setWindowTitle(f"{APP_NAME} \u2014 {self.current_show.name}")
        else:
            self.show_title_label.setText("(no show)")
            self.show_subtitle_label.setText("")
            self.layout_count_label.setText("")
            for sect in SECTION_ORDER:
                self._section_count_labels[sect].setText("")
            self.setWindowTitle(APP_NAME)

    def _new_show(self) -> None:
        name, ok = QInputDialog.getText(self, "New Show", "Show name:")
        if not ok or not (name := name.strip()):
            return
        if any(c in name for c in '\\/:*?"<>|'):
            QMessageBox.warning(self, "Invalid name",
                                "Show names cannot contain: \\ / : * ? \" < > |")
            return
        path = self.shows_dir / name
        if path.exists():
            QMessageBox.warning(self, "Exists", f"A show named '{name}' already exists.")
            return
        try:
            path.mkdir(parents=True)
            (path / "clips").mkdir()
        except OSError as e:
            QMessageBox.critical(self, "Error creating show", str(e))
            return
        # Refresh the dropdown, then make the brand-new show the active one.
        self._refresh_show_list()
        self.show_selector.set_current(name)
        self._load_show(name)

    def _rename_show(self) -> None:
        if not self.current_show:
            return
        old_name = self.current_show.name
        new_name, ok = QInputDialog.getText(
            self, "Rename Show", "New name:", text=old_name
        )
        if not ok:
            return
        new_name = new_name.strip()
        if not new_name or new_name == old_name:
            return
        if any(c in new_name for c in '\\/:*?"<>|'):
            QMessageBox.warning(self, "Invalid name",
                                "Show names cannot contain: \\ / : * ? \" < > |")
            return
        new_path = self.shows_dir / new_name
        if new_path.exists():
            QMessageBox.warning(self, "Exists",
                                f"A show named '{new_name}' already exists.")
            return
        try:
            self.player.blackout()
            old_path = self.current_show.base_path
            self.current_show = None
            old_path.rename(new_path)
        except OSError as e:
            QMessageBox.critical(self, "Rename failed", str(e))
            return
        # Refresh the dropdown, then select the renamed show. current_show was
        # cleared above, so tell the refresh which name to land on explicitly.
        self._refresh_show_list()
        self.show_selector.set_current(new_name)
        self._load_show(new_name)

    def _delete_show(self) -> None:
        if not self.current_show:
            return
        name = self.current_show.name
        ok = QMessageBox.question(
            self, "Delete Show",
            f"Delete show '{name}' and ALL its files (including clips)?\n\n"
            f"This cannot be undone.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if ok != QMessageBox.Yes:
            return
        try:
            self.player.blackout()
            path = self.current_show.base_path
            self.current_show = None
            shutil.rmtree(path)
        except OSError as e:
            QMessageBox.critical(self, "Delete failed", str(e))
            return
        self._refresh_show_list()

    def _open_current_clips_folder(self) -> None:
        if not self.current_show:
            return
        path = str(self.current_show.clips_folder)
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')

    # =========================================================================
    # Grid
    # =========================================================================
    def _safe_save(self) -> None:
        """Persist the current show, surviving disk/permission failures so a
        save error never crashes the app mid-show."""
        if not self.current_show:
            return
        try:
            self.current_show.save()
        except Exception as exc:
            self.status_bar.showMessage(
                f"Could not save show \u2014 check disk/permissions ({exc})", 8000
            )

    def _configure_grid(self, section: str) -> None:
        if not self.current_show:
            return
        sec = self.current_show.section(section)
        dlg = GridSizeDialog(self, sec.rows, sec.cols)
        if dlg.exec() == QDialog.Accepted:
            rows, cols = dlg.values()
            sec.set_grid(rows, cols)
            self._safe_save()
            self._rebuild_section(section)
            self._update_show_titles()

    def _add_row(self, section: str) -> None:
        if not self.current_show:
            return
        self.current_show.section(section).add_row()
        self._safe_save()
        self._rebuild_section(section)
        self._update_show_titles()

    def _rebuild_section(self, section: str) -> None:
        grid = self._section_grids[section]
        widgets = self._section_buttons[section]
        for w in widgets:
            grid.removeWidget(w)
            w.deleteLater()
        self._section_buttons[section] = []
        if not self.current_show:
            return

        sec = self.current_show.section(section)
        rows, cols = sec.rows, sec.cols
        for i in range(rows * cols):
            cue = sec.buttons[i]
            btn = self._make_button(section, i, cue)
            grid.addWidget(btn, i // cols, i % cols)
            self._section_buttons[section].append(btn)

        # Reset stretches left over from a previous (differently sized) layout.
        for i in range(26):
            grid.setRowStretch(i, 0)
            grid.setColumnStretch(i, 0)
        # Columns stretch equally so cards fill the window width.
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        # Phantom row below content soaks up extra vertical space.
        grid.setRowStretch(rows, 1)

    def _rebuild_grid(self) -> None:
        """Rebuild both sections. Kept as a convenience for paths that don't
        know which section changed."""
        for sect in SECTION_ORDER:
            self._rebuild_section(sect)

    def _make_button(self, section: str, index: int, cue: ButtonCue) -> "CueButton":
        btn = CueButton()
        is_active = self._is_index_active(section, index)
        title, subtitle, state = self._cue_view(index, cue, active=is_active)
        btn.set_content(title, subtitle, state)
        btn.set_playing(is_active)
        btn.set_type_indicator(cue.cue_type)

        if self.edit_mode:
            btn.clicked.connect(
                lambda s=section, i=index: self._edit_button(s, i)
            )
        else:
            btn.clicked.connect(
                lambda s=section, i=index: self._trigger_cue(s, i)
            )
        btn.contextRequested.connect(
            lambda pos, s=section, i=index: self._show_button_menu(s, pos, i)
        )
        return btn

    def _is_index_active(self, section: str, index: int) -> bool:
        """A card lights up if its index is the current video cue (clip
        section) or it's one of the actively playing SFX (sfx section)."""
        if section == SECTION_CLIP:
            return index == self._clip_active_idx
        return index in self._sfx_active_idxs

    @staticmethod
    def _cue_view(index: int, cue: ButtonCue, active: bool) -> tuple[str, str, str]:
        """Return (title, subtitle, state) for the given cue. The corner icon
        on the card conveys the cue type, so the subtitle just shows the
        filename — no need for a 'VID·' / 'IMG·' / 'SFX·' prefix."""
        if cue.cue_type == "empty":
            return (f"Button {index + 1}", "Empty", "empty")
        # The loop glyph applies to anything that can loop — video and audio.
        loop = " \u27F2" if (cue.loop and cue.cue_type in ("video", "audio")) else ""
        title = (cue.label or f"Cue {index + 1}") + loop
        subtitle = cue.file
        state = "active" if active else "normal"
        return (title, subtitle, state)

    def _update_active_highlight(self) -> None:
        if not self.current_show:
            return
        for sect in SECTION_ORDER:
            sec = self.current_show.section(sect)
            for i, btn in enumerate(self._section_buttons[sect]):
                cue = sec.buttons[i]
                is_active = self._is_index_active(sect, i)
                title, subtitle, state = self._cue_view(i, cue, active=is_active)
                btn.set_content(title, subtitle, state)
                btn.set_playing(is_active)
                btn.set_type_indicator(cue.cue_type)

    def _show_button_menu(self, section: str, pos, index: int) -> None:
        menu = QMenu(self)
        edit_act = menu.addAction("Edit\u2026")
        clear_act = menu.addAction("Clear")
        menu.addSeparator()
        trigger_act = menu.addAction("Trigger now")
        chosen = menu.exec(self._section_buttons[section][index].mapToGlobal(pos))
        if chosen == edit_act:
            self._edit_button(section, index)
        elif chosen == clear_act:
            self._clear_button(section, index)
        elif chosen == trigger_act:
            self._trigger_cue(section, index)

    def _edit_button(self, section: str, index: int) -> None:
        if not self.current_show:
            return
        cue = self.current_show.section(section).buttons[index]
        # Seed defaults from the sidebar slider for previously-empty buttons.
        if cue.cue_type == "empty":
            cue.fade_in = self.current_show.global_fade
            cue.fade_out = self.current_show.global_fade
        dlg = ButtonEditDialog(
            self, cue, self.current_show.clips_folder, section=section
        )
        if dlg.exec() == QDialog.Accepted:
            dlg.apply_changes()
            self._safe_save()
            self._rebuild_section(section)

    def _clear_button(self, section: str, index: int) -> None:
        if not self.current_show:
            return
        cue = self.current_show.section(section).buttons[index]
        cue.label = ""
        cue.file = ""
        cue.cue_type = "empty"
        cue.loop = False
        self._safe_save()
        self._rebuild_section(section)

    def _trigger_cue(self, section: str, index: int) -> None:
        if not self.current_show:
            return
        cue = self.current_show.section(section).buttons[index]
        if cue.cue_type == "empty":
            return
        # Two intentionally different re-click behaviors:
        #   * VISUAL cues (clip section): re-clicking the clip that's already
        #     playing REPLAYS it from the top. That happens inside
        #     player.play_cue() (it restarts the active clip in place), so the
        #     clip path below just calls play_cue unconditionally.
        #   * AUDIO cues (SFX): re-clicking a sound that's still playing STOPS
        #     it (toggle), handled right here. (The early-cutoff once blamed on
        #     this toggle turned out to be a libVLC audio-backend bug, fixed
        #     separately in playback.py, so the toggle is safe.) To re-fire a
        #     sound, let it finish (or press Stop) and press again.
        if section == SECTION_SFX and self.player.sfx.is_playing(index):
            self.player.sfx.stop_one(index)
            self.status_bar.showMessage(f"\u23F9 {cue.label or cue.file}")
            return
        file_path = self.current_show.file_path_for(cue.file)
        if not file_path or not file_path.exists():
            QMessageBox.warning(
                self, "File not found",
                f"Could not find:\n{cue.file}\n\n"
                f"Expected in:\n{self.current_show.clips_folder}"
            )
            return
        # SFX cues never touch the projection — they overlay audio only. Open
        # the projection automatically only for clip-section cues that need it.
        if section == SECTION_CLIP and not self.projection.is_visible():
            idx = self.screen_combo.currentIndex()
            if idx < 0:
                idx = 0
            self.projection.open_on_screen(idx, fullscreen=True)
            self._set_projection_btn_state(True)
            QTimer.singleShot(50, self.activateWindow)
        self.player.play_cue(cue, file_path, index)
        self.status_bar.showMessage(f"\u25B6 {cue.label or cue.file}")

    # =========================================================================
    # Edit mode + fade slider + player events
    # =========================================================================
    def _toggle_edit_mode(self, on: bool) -> None:
        self.edit_mode = on
        self.edit_btn.setText("\u270E  Edit Mode: ON" if on else "\u270E  Edit Mode")
        if on:
            self.edit_btn.setStyleSheet(
                "QPushButton { background-color: #f59e0b; color: black; "
                "font-weight: 600; border: none; }"
            )
        else:
            self.edit_btn.setStyleSheet("")
        self._rebuild_grid()

    def _on_fade_slider(self, raw: int) -> None:
        seconds = raw / 10.0
        self.fade_value_label.setText(f"{seconds:.1f}s")
        if self.current_show:
            self.current_show.global_fade = seconds
            self._safe_save()

    def _on_player_state(self, state: str) -> None:
        if state == "stopped":
            self._clip_active_idx = None
            self._update_active_highlight()
            self.status_bar.showMessage("\u23F9  Stopped")
        elif state == "fading":
            self.status_bar.showMessage("\u23EC  Fading out\u2026")
        elif state == "transition":
            self.status_bar.showMessage("Transitioning\u2026")

    def _on_cue_started(self, index: int) -> None:
        self._clip_active_idx = index
        self._update_active_highlight()

    def _on_media_ended(self) -> None:
        """A non-looping video reached its natural end — clear the green dot
        (and the card highlight) without touching the projection screen."""
        self._clip_active_idx = None
        self._update_active_highlight()
        self.status_bar.showMessage("\u2713 Cue finished", 4000)

    def _on_sfx_started(self, index: int) -> None:
        self._sfx_active_idxs.add(index)
        self._update_active_highlight()

    def _on_sfx_ended(self, index: int) -> None:
        self._sfx_active_idxs.discard(index)
        self._update_active_highlight()

    def _on_stop(self, section: str) -> None:
        """Stop the given section's playback instantly. Clip section stops the
        video layers; SFX section stops every active sound effect."""
        if section == SECTION_CLIP:
            self.player.blackout()
        else:
            self.player.sfx.stop_all()

    def _on_fade(self, section: str) -> None:
        """Fade out the given section. Clip section fades the video; SFX
        section fades every active sound effect.

        For the clip section, the visual fade follows the ACTIVE CUE'S OWN
        ``fade_out`` (decided inside ``fade_out_current``); ``default_fade``
        here is the show's Default Fade and is only the fallback used when no
        cue is active. SFX have no per-cue fade, so they use ``default_fade``.
        """
        default_fade = self.current_show.global_fade if self.current_show else 1.0
        if section == SECTION_CLIP:
            self.player.fade_out_current(default_fade)
        else:
            self.player.sfx.fade_out_all(default_fade)

    # =========================================================================
    # Close
    # =========================================================================
    def showEvent(self, event) -> None:
        super().showEvent(event)
        # _post_init runs before the window is shown, so the control window's
        # actual display isn't known yet then. Once it's shown, re-run screen
        # population a single time to (a) mark which display this window is on
        # and (b) default the projection to the OTHER display. Respects an
        # explicit operator choice and only auto-refines once.
        if not getattr(self, "_screens_refined", False):
            self._screens_refined = True
            QTimer.singleShot(0, self._populate_screens)

    def closeEvent(self, event) -> None:
        # Order matters here. shutdown() RELEASES the layers' VLC players, so it
        # must run LAST: clearing/hiding the projection afterwards would call
        # stop() on freed players (a native call that can crash rather than
        # raise). So: halt -> stop listening for the close signal -> clear/hide
        # the (still-live) projection -> release everything.
        try:
            self.player.stop_all()
        except Exception:
            pass
        try:
            # Stop reacting to the projection's own close signal during teardown.
            self.projection.closed.disconnect()
        except Exception:
            pass
        try:
            self.projection.close_projection()
        except Exception:
            pass
        try:
            self.player.shutdown()
        except Exception:
            pass
        event.accept()
