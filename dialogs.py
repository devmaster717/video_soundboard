"""
Dialog windows: the per-button editor and the grid-size picker.
"""

from __future__ import annotations

import os
import sys
import shutil
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QObject, Signal
from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QComboBox, QPushButton, QDoubleSpinBox, QCheckBox,
    QFileDialog, QMessageBox, QDialogButtonBox, QToolButton, QSpinBox,
    QProgressDialog,
)

from models import (
    ButtonCue,
    SUPPORTED_VIDEO_EXTS,
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_AUDIO_EXTS,
    SECTION_CLIP,
    SECTION_SFX,
    SECTION_LABELS,
    infer_cue_type,
)


def _allowed_exts_for_section(section: str) -> set[str]:
    """Which file extensions are valid for a given board section."""
    if section == SECTION_SFX:
        return set(SUPPORTED_AUDIO_EXTS)
    # Clip section accepts video and image — audio cues go in the SFX section.
    return SUPPORTED_VIDEO_EXTS | SUPPORTED_IMAGE_EXTS


# Files at or above this size are copied on a background thread with a progress
# dialog. Smaller ones copy instantly inline, so a tiny file doesn't flash a
# dialog on screen.
_ASYNC_COPY_THRESHOLD = 8 * 1024 * 1024  # 8 MB
_COPY_CHUNK = 1024 * 1024                # 1 MB read/write blocks


class _FileCopyWorker(QObject):
    """Copies one file in chunks on a worker thread, reporting progress.

    Writes to a ``<dest>.part`` temp file and atomically renames it into place
    only on success, so a cancelled or failed copy never leaves a half-written
    file (and never destroys an existing file of the same name)."""

    progress = Signal(int)          # 0..100
    finished = Signal(bool, str)    # (ok, error_message)

    def __init__(self, src: Path, dest: Path, total_bytes: int):
        super().__init__()
        self.src = Path(src)
        self.dest = Path(dest)
        self.total = max(1, int(total_bytes))
        # threading.Event so the GUI thread can request cancel directly (a plain
        # method call), while run() reads it on the worker thread — both safe.
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        tmp = self.dest.with_name(self.dest.name + ".part")
        try:
            copied = 0
            last_pct = -1
            with open(self.src, "rb") as fin, open(tmp, "wb") as fout:
                while True:
                    if self._cancel.is_set():
                        fout.close()
                        self._cleanup(tmp)
                        self.finished.emit(False, "")  # cancelled, no error
                        return
                    chunk = fin.read(_COPY_CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    copied += len(chunk)
                    pct = int(copied * 100 / self.total)
                    if pct != last_pct:
                        last_pct = pct
                        self.progress.emit(pct)
            try:
                shutil.copystat(self.src, tmp)
            except Exception:
                pass  # timestamps are nice-to-have, not essential
            os.replace(tmp, self.dest)
            self.progress.emit(100)
            self.finished.emit(True, "")
        except Exception as e:
            self._cleanup(tmp)
            self.finished.emit(False, str(e))

    @staticmethod
    def _cleanup(tmp: Path) -> None:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


# =============================================================================
# Per-button edit dialog
# =============================================================================
class ButtonEditDialog(QDialog):
    """Edit a single button: label, assigned file, loop, fade in/out."""

    def __init__(self, parent: QWidget, cue: ButtonCue, clips_folder: Path,
                 section: str = SECTION_CLIP):
        super().__init__(parent)
        self.cue = cue
        self.clips_folder = Path(clips_folder)
        self.section = section
        self._allowed_exts = _allowed_exts_for_section(section)
        self.setWindowTitle(f"Edit Button \u2014 {SECTION_LABELS[section]}")
        self.setMinimumWidth(500)
        self._cleared = False
        # Background-copy state (set while a large import is in flight).
        self._copy_thread = None
        self._copy_worker = None
        self._copy_dlg = None
        self._copy_target_name = None

        outer = QVBoxLayout(self)
        outer.setSpacing(12)
        form = QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)

        self.label_edit = QLineEdit(cue.label)
        self.label_edit.setPlaceholderText("e.g. Opening Storm")
        form.addRow("Label", self.label_edit)

        # File picker row: combo + refresh + browse
        file_row_widget = QWidget()
        file_row = QHBoxLayout(file_row_widget)
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.setSpacing(6)

        self.file_combo = QComboBox()
        self.file_combo.currentTextChanged.connect(self._on_file_changed)
        file_row.addWidget(self.file_combo, 1)

        refresh_btn = QToolButton()
        refresh_btn.setText("\u21bb")
        refresh_btn.setToolTip(
            "Refresh — use after dropping new files into the clips folder"
        )
        refresh_btn.clicked.connect(self._populate_files)
        file_row.addWidget(refresh_btn)

        browse_btn = QPushButton("Browse / Import\u2026")
        browse_btn.clicked.connect(self._browse_file)
        file_row.addWidget(browse_btn)

        form.addRow("Media File", file_row_widget)

        open_folder_btn = QPushButton("Open Clips Folder")
        open_folder_btn.clicked.connect(self._open_clips_folder)
        form.addRow("", open_folder_btn)

        # Loop is meaningful for video and audio but not images. The row is
        # hidden for image cues (handled in _refresh_loop_visibility).
        self.loop_check = QCheckBox("Loop")
        self.loop_check.setChecked(cue.loop)
        self.loop_row_label = QLabel("")
        form.addRow(self.loop_row_label, self.loop_check)

        # Mute Audio — only offered for Visuals (clip) cues, and only relevant
        # for video. Lets the operator silence a clip's built-in soundtrack
        # without having to re-edit the video file. SFX cues never get this
        # (they exist to *be* the audio), and images have no audio, so the row
        # is hidden for images alongside Loop. Defaults to the cue's saved
        # value (False for new buttons), so existing boards keep their sound.
        self.mute_check = None
        if section == SECTION_CLIP:
            self.mute_check = QCheckBox("Mute audio (play this clip silently)")
            self.mute_check.setChecked(cue.mute)
            self.mute_row_label = QLabel("")
            form.addRow(self.mute_row_label, self.mute_check)

        self.fade_in_spin = self._make_fade_spin(cue.fade_in)
        self.fade_out_spin = self._make_fade_spin(cue.fade_out)
        if section == SECTION_CLIP:
            form.addRow("Fade In", self.fade_in_spin)
            form.addRow("Fade Out", self.fade_out_spin)

        if section == SECTION_CLIP:
            note_text = "Fades apply to video cues. Images snap on and off."
        else:
            note_text = (
                "Sound effects play at full volume from the moment you press "
                "the button \u2014 no fade-in (short SFX would get cut off). "
                "The Fade Out SFX button uses the show's Default Fade."
            )
        note = QLabel(note_text)
        note.setWordWrap(True)
        note.setStyleSheet("color:#9ca3af; font-style: italic;")
        outer.addWidget(note)

        # Bottom row: Clear / OK / Cancel
        button_row = QHBoxLayout()
        clear_btn = QPushButton("Clear Button")
        clear_btn.clicked.connect(self._clear_and_accept)
        button_row.addWidget(clear_btn)
        button_row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        button_row.addWidget(bb)
        outer.addLayout(button_row)

        self._populate_files()
        self._refresh_loop_visibility()

    # ---- Loop visibility ---------------------------------------------------
    def _on_file_changed(self, _text: str) -> None:
        self._refresh_loop_visibility()

    def _refresh_loop_visibility(self) -> None:
        """Hide the Loop control for image cues; show it for video / audio.
        The Mute Audio control (clip section only) follows the same rule:
        images have no audio, so it's hidden for them."""
        filename = self.file_combo.currentText()
        if filename and filename != "(none)":
            inferred = infer_cue_type(filename)
        else:
            inferred = self.cue.cue_type
        is_image = (inferred == "image")
        self.loop_check.setVisible(not is_image)
        self.loop_row_label.setVisible(not is_image)
        if self.mute_check is not None:
            self.mute_check.setVisible(not is_image)
            self.mute_row_label.setVisible(not is_image)

    @staticmethod
    def _make_fade_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 10.0)
        spin.setSingleStep(0.1)
        spin.setDecimals(1)
        spin.setSuffix(" sec")
        spin.setValue(value)
        return spin

    # ---- File handling ----------------------------------------------------
    def _populate_files(self) -> None:
        current = (self.file_combo.currentText()
                   if self.file_combo.count() else self.cue.file)
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        self.file_combo.addItem("(none)")
        if self.clips_folder.exists():
            files = sorted(self.clips_folder.iterdir(), key=lambda p: p.name.lower())
            for f in files:
                if f.is_file() and f.suffix.lower() in self._allowed_exts:
                    self.file_combo.addItem(f.name)
        target = current if current and current != "(none)" else self.cue.file
        if target:
            idx = self.file_combo.findText(target)
            if idx >= 0:
                self.file_combo.setCurrentIndex(idx)
        self.file_combo.blockSignals(False)

    def _browse_file(self) -> None:
        all_exts = sorted(self._allowed_exts)
        exts_pattern = " ".join(f"*{e}" for e in all_exts)
        kind = ("Audio files" if self.section == SECTION_SFX
                else "Video / image files")
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Media File", str(self.clips_folder),
            f"{kind} ({exts_pattern})"
        )
        if not path:
            return
        src = Path(path)
        if src.parent.resolve() == self.clips_folder.resolve():
            self._populate_files()
            self._select_in_combo(src.name)
            return
        self._import_external_file(src)

    def _import_external_file(self, src: Path) -> None:
        dest = self.clips_folder / src.name
        msg = (f"Copy '{src.name}' into this show's clips folder?\n\n"
               f"{self.clips_folder}\n\n"
               f"Recommended so the show stays portable.")
        reply = QMessageBox.question(
            self, "Import File", msg,
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Cancel:
            return
        if reply == QMessageBox.No:
            QMessageBox.information(
                self, "Not copied",
                "Only files inside the show's clips folder can be triggered. "
                "Please copy the file there manually and press Refresh."
            )
            return
        try:
            if dest.exists():
                overwrite = QMessageBox.question(
                    self, "Replace?",
                    f"'{src.name}' already exists in the clips folder. Replace it?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                )
                if overwrite != QMessageBox.Yes:
                    return
            try:
                size = src.stat().st_size
            except OSError:
                size = 0
            if size >= _ASYNC_COPY_THRESHOLD:
                # Large file: hand the copy to a background thread and show a
                # progress dialog. This returns immediately; the post-copy work
                # (refresh the file list, select the file, or report an error)
                # happens in _on_copy_finished once the worker is done.
                self._begin_async_copy(src, dest, size)
                return
            # Small file: instant, no need for a progress dialog.
            shutil.copy2(src, dest)
        except Exception as e:
            QMessageBox.warning(self, "Copy failed", str(e))
            return
        self._populate_files()
        self._select_in_combo(src.name)

    # ---- Background copy (UI/IO separation) -------------------------------
    def _begin_async_copy(self, src: Path, dest: Path, size: int) -> None:
        """Start copying ``src`` -> ``dest`` on a worker thread, with a
        cancelable progress dialog. Non-blocking: the GUI keeps running on the
        main event loop.

        Threading correctness: the worker's ``progress`` / ``finished`` signals
        are connected to BOUND METHODS OF THIS DIALOG (a GUI-thread QObject), so
        Qt delivers them as queued calls that execute on the GUI thread — the
        only thread allowed to touch widgets. Cancellation goes the other way as
        a direct thread-safe flag set, not a queued call (the worker's event
        loop is busy copying and couldn't service one)."""
        self._copy_target_name = src.name
        self._copy_thread = QThread()           # no parent; kept alive via self
        self._copy_worker = _FileCopyWorker(src, dest, size)
        self._copy_worker.moveToThread(self._copy_thread)

        dlg = QProgressDialog(
            f"Copying \u201c{src.name}\u201d into the show folder\u2026",
            "Cancel", 0, 100, self
        )
        dlg.setWindowTitle("Importing media")
        dlg.setWindowModality(Qt.WindowModal)   # blocks the editor, not the app
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        self._copy_dlg = dlg

        # Worker -> GUI: queued (receivers are bound methods of this GUI object).
        self._copy_worker.progress.connect(self._on_copy_progress)
        self._copy_worker.finished.connect(self._on_copy_finished)
        # GUI -> worker cancel: bound method of this GUI object, so it runs on
        # the GUI thread and sets the worker's Event directly (no queueing).
        dlg.canceled.connect(self._on_copy_cancel)
        self._copy_thread.started.connect(self._copy_worker.run)

        self._copy_thread.start()
        dlg.show()

    def _on_copy_progress(self, pct: int) -> None:
        if self._copy_dlg is not None and not self._copy_dlg.wasCanceled():
            self._copy_dlg.setValue(pct)

    def _on_copy_cancel(self) -> None:
        if self._copy_worker is not None:
            self._copy_worker.cancel()

    def _on_copy_finished(self, ok: bool, err: str) -> None:
        # Runs on the GUI thread (queued). The worker's run() has already
        # returned by now, so stopping the thread joins immediately.
        thread = self._copy_thread
        dlg = self._copy_dlg
        name = self._copy_target_name
        # Null the references first so any re-entrant signal (e.g. a stray
        # canceled() emitted while we close the dialog) is a harmless no-op.
        self._copy_thread = None
        self._copy_worker = None
        self._copy_dlg = None
        self._copy_target_name = None

        if thread is not None:
            thread.quit()
            thread.wait()
        if dlg is not None:
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            dlg.reset()
            dlg.close()
            dlg.deleteLater()

        cancelled = (not ok and not err)
        if cancelled:
            return
        if not ok:
            QMessageBox.warning(self, "Copy failed", err or "Unknown error.")
            return
        self._populate_files()
        if name:
            self._select_in_combo(name)

    def _select_in_combo(self, name: str) -> None:
        idx = self.file_combo.findText(name)
        if idx >= 0:
            self.file_combo.setCurrentIndex(idx)

    def _open_clips_folder(self) -> None:
        path = str(self.clips_folder)
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')

    # ---- Result handling --------------------------------------------------
    def _clear_and_accept(self) -> None:
        self._cleared = True
        self.accept()

    def apply_changes(self) -> None:
        """Write the dialog's values back into self.cue."""
        if self._cleared:
            self.cue.label = ""
            self.cue.file = ""
            self.cue.cue_type = "empty"
            self.cue.loop = False
            self.cue.mute = False
            return
        self.cue.label = self.label_edit.text().strip()
        filename = self.file_combo.currentText()
        if filename and filename != "(none)":
            self.cue.file = filename
            self.cue.cue_type = infer_cue_type(filename)
        else:
            self.cue.file = ""
            self.cue.cue_type = "empty"
        # Loop is meaningless for images — normalize so it doesn't linger from
        # a previous edit where a different file was selected.
        if self.cue.cue_type == "image":
            self.cue.loop = False
        else:
            self.cue.loop = self.loop_check.isChecked()
        # Mute applies only to video cues in the Visuals section. Normalize it
        # off for anything else (images have no audio; SFX cues never expose
        # the control) so a stale True can't carry over from a previous edit.
        if self.mute_check is not None and self.cue.cue_type == "video":
            self.cue.mute = self.mute_check.isChecked()
        else:
            self.cue.mute = False
        # Fades only meaningful in the Visuals (Clip) section. Sound effects
        # always trigger at full volume; persist zeros so existing SFX cues
        # don't carry stale fade values from when they were created with the
        # previous defaults.
        if self.section == SECTION_SFX:
            self.cue.fade_in = 0.0
            self.cue.fade_out = 0.0
        else:
            self.cue.fade_in = self.fade_in_spin.value()
            self.cue.fade_out = self.fade_out_spin.value()


# =============================================================================
# Grid-size dialog
# =============================================================================
class GridSizeDialog(QDialog):
    """Configure how many rows / columns of buttons the current show has."""

    def __init__(self, parent: QWidget, rows: int, cols: int):
        super().__init__(parent)
        self.setWindowTitle("Grid Size")
        form = QFormLayout(self)
        form.setSpacing(10)

        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(1, 20)
        self.rows_spin.setValue(rows)
        self.cols_spin = QSpinBox()
        # Columns clamped 2-12: fewer makes cards absurdly wide, more makes them
        # too narrow to read. Cards always stretch to fill the window width.
        self.cols_spin.setRange(2, 12)
        self.cols_spin.setValue(cols)

        form.addRow("Rows", self.rows_spin)
        form.addRow("Columns (2\u201312)", self.cols_spin)

        note = QLabel("Cards always fill the window width. Shrinking the grid "
                      "discards buttons beyond the new size.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9ca3af;")
        form.addRow(note)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> tuple[int, int]:
        return self.rows_spin.value(), self.cols_spin.value()
