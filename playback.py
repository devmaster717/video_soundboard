"""
Playback: a two-layer crossfade pipeline.

Architecture
------------
Two top-level frameless windows live on the projector:

    MediaLayer A   <-- showing whatever is currently active
    MediaLayer B   <-- pre-loaded with the next cue when transitioning

Each layer owns its own VLC instance and can also display a static image
(via a QLabel) inside a QStackedWidget. The layers are positioned and
resized identically.

Crossfade
---------
When a new cue is triggered:
  1. The next cue is loaded into the IDLE layer (the one not currently shown).
  2. That layer's window opacity starts at 0 and is raised on top.
  3. Over `cue.fade_in` seconds, the new layer's opacity ramps 0 -> 1. The
     outgoing layer stays visually at opacity 1 underneath (the DWM compositor
     blends them cleanly).
  4. The OUTGOING video is taken out of the transition the instant the fade
     starts: its current frame is captured to a still image, then its player is
     STOPPED. Stopping releases that player's audio output entirely, so the
     incoming clip is the ONLY VLC audio output open during the fade — which is
     what keeps the audio clean (two live VLC audio outputs at once is what
     garbled it on the bundled libVLC 3.0.12). The captured still stays on
     screen, so it still reads as a cross-fade. (If a frame can't be captured,
     it falls back to merely pausing the player.) Audio: the stopped clip is
     silent, and the incoming clip's sound eases up from silence over the fade
     (raised-cosine, no click), landing with the picture.
  5. When complete, the outgoing layer is stopped and parked at opacity 0.

A per-button "mute" option (video cues only) forces a layer's audio to stay
silent through all of the above, so a clip can play with its picture fading in
normally while its soundtrack is off.

This avoids the "fade out then suddenly the new video appears" effect of
the previous single-player implementation, because the new media is already
fully decoded and being rendered before the crossfade starts.

Manual fade-out
---------------
Pressing the FADE OUT control fades the ACTIVE layer 1 -> 0 over
`cue.fade_out` seconds, then stops its content. Nothing is loaded behind it.

Implementation notes
--------------------
- Each layer is a separate top-level QWidget so that `setWindowOpacity()`
  works (Qt's opacity only applies to top-level windows on Windows DWM).
- The visual fade and the audio handoff are timed independently: the picture
  follows `cue.fade_in`, the audio rides the soft staggered schedule in
  `VideoPlayer._audio_handoff_levels` (sized to land with the picture).
- Both layers stay open while the projection is open. Closing the
  projection hides both layers; it doesn't destroy the VLC bindings, so
  re-opening is fast.
"""

from __future__ import annotations

import sys
import math
from pathlib import Path
from typing import Optional

import vlc

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QRect
from PySide6.QtGui import QPixmap, QPalette, QColor, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QFrame, QStackedWidget,
)

from models import ButtonCue


# =============================================================================
# SFX diagnostic logging
# -----------------------------------------------------------------------------
# Writes a timestamped trace of the SFX lifecycle to a log file next to the app
# (or the temp dir if that isn't writable). This was added to diagnose the
# "sound cuts off" report on real hardware, which can't be reproduced in a
# headless test environment (no audio clock).
#
# It is DISABLED by default so a normal show pays no cost: when SFX_DEBUG is
# False, _sfx_log() returns immediately — no disk I/O on the UI thread, no
# unbounded log growth, no cross-thread file writes. To turn it back on for
# troubleshooting, either flip SFX_DEBUG to True below or launch with the
# environment variable VSB_SFX_DEBUG=1. When enabled, writes are serialized
# with a lock so the main thread and VLC's callback thread can't interleave.
# =============================================================================
import os
import threading
import datetime as _dt
import tempfile as _tempfile

# Off in production. Override without editing code via env VSB_SFX_DEBUG=1 (or
# the broader VSB_DEBUG=1, which also turns on the projection open/close trace).
SFX_DEBUG: bool = (
    os.environ.get("VSB_SFX_DEBUG", "").lower() in ("1", "true", "yes", "on")
    or os.environ.get("VSB_DEBUG", "").lower() in ("1", "true", "yes", "on")
)

_SFX_LOG_PATH: Optional[Path] = None
_SFX_LOG_LOCK = threading.Lock()

# ---- Transition / decode tuning (env-overridable, no rebuild needed) -------
# These let the show machine be tuned for a smooth crossfade without a rebuild.
#
# A video-to-video CROSSFADE briefly runs two things at once that can overload a
# modest laptop and make the audio stutter: (1) two clips DECODING, and (2) the
# COMPOSITING of two video windows whose transparency is changed many times a
# second. The two knobs below target those separately, so sweeping them also
# tells you which one is the bottleneck:
#
#   VSB_FADE_FPS   how many times/second the crossfade updates opacity. LOWER =
#                  far less compositing work (and a slightly less silky fade).
#                  Affects ONLY the compositing cost, not decoding — so if
#                  lowering this kills the stutter, the compositing was the hog.
#                  Default 30. Try 20, 15, 10 if a fade still stutters.
#   VSB_HWDECODE   1 = hardware video decode (default; offloads decode to the
#                  GPU, freeing the CPU), 0 = software decode (frees the GPU for
#                  compositing instead). If the stutter changes when you flip
#                  this, decoding was the hog.
#   VSB_FILE_CACHING  input buffer in ms (default 300); larger absorbs hiccups.
#   VSB_AOUT       libVLC audio output module for the video players. Defaults to
#                  "waveout", which the bundled libVLC 3.0.12 handles reliably on
#                  Windows (the SFX path uses it too). Set VSB_AOUT=auto (or
#                  "default") to let VLC choose, or name another module
#                  (e.g. "directsound", "mmdevice").
try:
    _FADE_FPS: int = int(os.environ.get("VSB_FADE_FPS", "30"))
except ValueError:
    _FADE_FPS = 30
_FADE_FPS = max(5, min(60, _FADE_FPS))
_FADE_INTERVAL_MS: int = max(1, round(1000 / _FADE_FPS))

_HW_DECODE_OFF: bool = (
    os.environ.get("VSB_HWDECODE", "1").strip().lower()
    not in ("1", "yes", "true", "on")
)

# Audio-output module for the video players. Default "waveout" (robust on the
# bundled libVLC 3.0.12); "auto"/"default"/"none" lets VLC pick. Sanitised to a
# bare module name so it can't inject other args.
_aout_raw: str = os.environ.get("VSB_AOUT", "waveout").strip().lower()
if _aout_raw in ("auto", "default", "none", "system", ""):
    _AOUT_MODULE: str = ""
else:
    _AOUT_MODULE = "".join(c for c in _aout_raw if c.isalnum() or c in ("_", "-"))

# Optional sequential audio hand-off: seconds to fade the OUTGOING clip's sound
# down BEFORE the new clip starts (they never overlap, so no two-output garble).
# 0 (default) = cut the old sound cleanly when the dissolve starts. A small value
# like 0.3 gives a gentle "old fades out, then new fades in" hand-off, at the cost
# of the picture dissolve beginning that much later.
try:
    _AUDIO_OUT_PRE: float = float(os.environ.get("VSB_AUDIO_OUT", "0"))
except ValueError:
    _AUDIO_OUT_PRE = 0.0
_AUDIO_OUT_PRE = max(0.0, min(5.0, _AUDIO_OUT_PRE))

# Transition style between cues:
#   "black" (default) — fade the OLD clip fully out to black (picture AND sound
#       together), then fade the NEW clip in from black (picture and sound
#       together). Fully sequential; the clips never overlap, so there's a brief
#       black beat between them. Simplest, most robust path: no two audio outputs
#       at once, no frame snapshot, and the new clip's brief black startup frame
#       is invisible (it comes up over black), so no blink.
#   "crossfade" — the new clip dissolves in over the old one's last frame; the
#       two pictures briefly overlap. (Set VSB_TRANSITION=crossfade.)
_TRANSITION: str = os.environ.get("VSB_TRANSITION", "black").strip().lower()
if _TRANSITION in ("crossfade", "dissolve", "xfade", "cross", "overlap"):
    _TRANSITION = "crossfade"
else:
    _TRANSITION = "black"

# How the OUTGOING clip is held during a crossfade:
#   "snapshot" (default) — capture its last frame and STOP the player (releases
#       its audio output). Robust against garble, but stopping + switching the
#       window to the still can blank the video surface for a frame ("flash") on
#       some hardware.
#   "pause" — just pause the player on its frame (no stop, no still-image swap),
#       which never flashes. The player's audio output stays open, so this relies
#       on the waveout module (the default) tolerating two outputs without garble.
_FREEZE_MODE: str = os.environ.get("VSB_FREEZE", "snapshot").strip().lower()
if _FREEZE_MODE in ("pause", "paused", "hold", "freeze"):
    _FREEZE_MODE = "pause"
else:
    _FREEZE_MODE = "snapshot"

try:
    _FILE_CACHING_MS: int = int(os.environ.get("VSB_FILE_CACHING", "300"))
except ValueError:
    _FILE_CACHING_MS = 300
_FILE_CACHING_MS = max(0, min(10000, _FILE_CACHING_MS))


def _sfx_log_path() -> Path:
    global _SFX_LOG_PATH
    if _SFX_LOG_PATH is not None:
        return _SFX_LOG_PATH
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent
    try:
        probe = base / ".sfxlog_probe"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except Exception:
        base = Path(_tempfile.gettempdir())
    _SFX_LOG_PATH = base / "video-soundboard-sfx.log"
    return _SFX_LOG_PATH


def _sfx_log(msg: str) -> None:
    if not SFX_DEBUG:
        return
    try:
        line = f"{_dt.datetime.now():%H:%M:%S.%f} {msg}\n"
        with _SFX_LOG_LOCK:
            with open(_sfx_log_path(), "a", encoding="utf-8") as fh:
                fh.write(line)
    except Exception:
        pass


# =============================================================================
# BackdropWindow — an always-black, fully-opaque window behind the layers
# =============================================================================
class BackdropWindow(QWidget):
    """Sits behind both MediaLayers so the projector shows BLACK rather than
    the Windows desktop before the first cue, between cues, and after a
    fade-out. It is always opaque and always at the bottom of the projection
    z-order; the media layers float above it."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Soundboard - Projection (Backdrop)")
        # Final window flags set ONCE here, at construction. Never change flags
        # at runtime: setWindowFlag() on Windows destroys and recreates the
        # native window (and hides it), which races with showFullScreen() and is
        # the cause of the "opens a couple of times then nothing happens" bug.
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.setCursor(Qt.BlankCursor)
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.setPalette(pal)
        self.setAutoFillBackground(True)
        self.setWindowOpacity(1.0)


# =============================================================================
# MediaLayer — one independent media surface on the projector
# =============================================================================
class MediaLayer(QWidget):
    """A frameless top-level window that can render one video (via VLC) or
    one static image, with overall window opacity controlled externally for
    crossfading."""

    f11_pressed = Signal()  # forwarded up so the controller can toggle fullscreen
    # Emitted (from a libVLC thread) when this layer's player actually starts
    # playing. Connected with a QUEUED connection so the re-assert runs on the
    # GUI thread — see _reassert_audio and __init__.
    _audio_wake = Signal()

    # Inaudible volume floor (1/100) held on a freshly-started player while it's
    # meant to be silent, so VLC doesn't suspend the audio output mid-clip.
    AUDIO_WARM_FLOOR = 0.01

    def __init__(self, identifier: str):
        super().__init__()
        self.identifier = identifier
        self.setWindowTitle(f"Video Soundboard - Projection ({identifier})")
        # Final window flags set ONCE here, at construction (see BackdropWindow):
        # never change flags at runtime, or Windows recreates/hides the native
        # window and the next showFullScreen() can be ignored.
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.setCursor(Qt.BlankCursor)
        # Allow the layer to receive key events (F11) when it has focus.
        self.setFocusPolicy(Qt.StrongFocus)

        # Solid black so anything underneath the layer's content is black,
        # not desktop background.
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        # Stack: black / video / image
        self.stack = QStackedWidget(self)

        self.black_frame = QFrame()
        self.black_frame.setStyleSheet("background-color: black;")

        self.video_frame = QFrame()
        self.video_frame.setStyleSheet("background-color: black;")
        self.video_frame.setAttribute(Qt.WA_NativeWindow, True)
        self.video_frame.setAttribute(Qt.WA_OpaquePaintEvent, True)

        self.image_label = QLabel()
        self.image_label.setStyleSheet("background-color: black;")
        self.image_label.setAlignment(Qt.AlignCenter)

        self.stack.addWidget(self.black_frame)   # 0
        self.stack.addWidget(self.video_frame)   # 1
        self.stack.addWidget(self.image_label)   # 2

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack)

        # Realize the native HWND for VLC to bind to before anything is shown.
        _ = self.video_frame.winId()

        # ---- Own VLC instance ----
        # Video decode defaults to HARDWARE (best for smooth single-clip
        # playback). If a video-to-video crossfade stutters the audio on a given
        # machine, tune it at launch without a rebuild (see the env knobs near
        # the top of this file): lower VSB_FADE_FPS first (cuts compositing
        # work), then try VSB_HWDECODE=0 (software decode) and/or a bigger
        # VSB_FILE_CACHING.
        vlc_args = [
            "--no-xlib",
            "--quiet",
            "--no-video-title-show",
            "--no-osd",
            "--no-snapshot-preview",
            "--no-disable-screensaver",
            ("--avcodec-hw=none" if _HW_DECODE_OFF else "--avcodec-hw=any"),
            f"--file-caching={_FILE_CACHING_MS}",
        ]
        if _AOUT_MODULE:
            # Opt-in: pin the audio output module (e.g. waveout) to work around
            # libVLC 3.0.12 contention when two video players run at once.
            vlc_args.append(f"--aout={_AOUT_MODULE}")
        self.vlc_instance = vlc.Instance(vlc_args)
        self.player = self.vlc_instance.media_player_new()
        self.player.video_set_mouse_input(False)
        self.player.video_set_key_input(False)

        handle = int(self.video_frame.winId())
        if sys.platform == "win32":
            self.player.set_hwnd(handle)
        elif sys.platform == "darwin":
            self.player.set_nsobject(handle)
        else:
            self.player.set_xwindow(handle)

        self.player.audio_set_volume(0)

        # Start fully transparent and showing black.
        self.setWindowOpacity(0.0)
        self.stack.setCurrentIndex(0)

        self._current_image: Optional[QPixmap] = None
        self._has_content = False
        # True when this layer is showing a video clip (vs a static image or
        # black). Only video layers can be "frozen" during a crossfade.
        self._is_video = False
        # True when this layer's video is paused on a still frame during a
        # crossfade, so it stops decoding while the incoming clip dissolves in
        # over it — this keeps only ONE clip decoding at a time (the heavy part
        # that otherwise starves audio on modest hardware) while preserving the
        # cross-dissolve look.
        self._frozen = False
        # When True, this layer's audio is forced silent regardless of the
        # crossfade level requested via set_audio_level. Used by the per-button
        # "Mute audio" option so a video can play with its picture fading
        # normally while its soundtrack stays off.
        self._muted = False

        # Audio cold-start handling.
        # A freshly started VLC player can SUSPEND its audio output if it is fed
        # pure silence (volume 0) during its first moments — and then it won't
        # produce sound for the rest of that playback, only after a re-trigger
        # warms it up. The soft crossfade holds an incoming clip silent while the
        # outgoing one finishes, which is exactly that "silence on a cold player"
        # situation. To keep the output awake we (a) hold an inaudible volume
        # FLOOR on a freshly-started layer instead of true zero, and (b) re-assert
        # the intended level the moment libVLC reports the player is really
        # playing. ``_target_alpha`` / ``_warm`` remember the last requested level
        # so the re-assert reproduces it.
        self._target_alpha = 0.0
        self._warm = False
        self._audio_wake.connect(self._reassert_audio, Qt.QueuedConnection)
        try:
            self._audio_events = self.player.event_manager()
            self._audio_events.event_attach(
                vlc.EventType.MediaPlayerPlaying, self._on_vlc_playing)
        except Exception as exc:
            sys.stderr.write(f"[playback] audio wake attach failed: {exc}\n")

    # ---- Content -----------------------------------------------------------
    def play_video(self, file_path: Path, loop: bool) -> None:
        try:
            media = self.vlc_instance.media_new(str(file_path))
            if loop:
                media.add_option("input-repeat=65535")
            self.player.set_media(media)
            self.stack.setCurrentIndex(1)
            # Start at the inaudible warm floor (not pure 0): keeps the audio
            # output from suspending on a cold start. The crossfade ramps the
            # real level from here; a muted cue is forced to 0 separately via
            # set_muted() right after this call.
            self.player.audio_set_volume(int(round(100 * self.AUDIO_WARM_FLOOR)))
            # Remember that we're sitting at the warm floor, so if VLC's Playing
            # event fires before the first fade tick, _reassert_audio reproduces
            # the floor (output stays awake) instead of reapplying a true 0,
            # which can make VLC suspend the audio output for the whole clip.
            self._target_alpha = 0.0
            self._warm = True
            self.player.play()
            self._current_image = None
            self._has_content = True
            self._is_video = True
            self._frozen = False
        except Exception as exc:
            # A missing/corrupt file or a VLC hiccup must never crash the show;
            # fall back to black on this layer.
            sys.stderr.write(f"[playback] could not play {file_path}: {exc}\n")
            self.clear()

    def show_image(self, pixmap: QPixmap, stop_first: bool = True) -> None:
        # Normally stop any video on this layer first. But when we're covering a
        # still video frame (the crossfade snapshot), stopping first would blank
        # the VLC surface for a frame before the image paints — a visible flash.
        # In that case (stop_first=False) we paint the image on top FIRST, then
        # stop the now-hidden player.
        if stop_first:
            try:
                self.player.stop()
            except Exception:
                pass
        self._current_image = pixmap
        self._rescale_image()
        self.stack.setCurrentIndex(2)
        self._has_content = True
        self._is_video = False
        self._frozen = False
        if not stop_first:
            try:
                self.player.stop()
            except Exception:
                pass

    def clear(self) -> None:
        """Stop video, drop image, switch to black."""
        try:
            self.player.stop()
        except Exception:
            pass
        self._current_image = None
        self._muted = False
        self._is_video = False
        self._frozen = False
        self.stack.setCurrentIndex(0)
        self._has_content = False

    def has_content(self) -> bool:
        return self._has_content

    def freeze(self) -> None:
        """Take the outgoing video out of the transition while keeping its last
        frame on screen, so only ONE VLC audio output is open during the fade.

        Preferred path: capture the current frame to a still image, then STOP
        the live player. Stopping releases the player's audio output entirely,
        so the incoming clip is the only audio output open while it dissolves in
        — matching the always-clean "from black"/instant-cut cases. The captured
        still is shown in place of the video, so it still reads as a cross-fade.

        Fallback (if the snapshot can't be taken): just pause the player on its
        frame and silence it. That stops decoding but, unlike a full stop,
        leaves the old audio output open — the situation we're trying to avoid —
        so it's only used when capturing the frame fails. No-op for images /
        empty layers.
        """
        if not self._is_video or self._frozen:
            return
        if _FREEZE_MODE == "snapshot":
            snap = self._take_snapshot()
            if snap is not None and not snap.isNull():
                # show_image(stop_first=False) paints the still on top FIRST, then
                # stops the now-hidden player — so the video surface never blanks
                # visibly (no flash). Stopping releases its audio output.
                self.show_image(snap, stop_first=False)
                self._frozen = True
                return
        # Pause mode (or snapshot failed/unavailable): hold the live frame paused.
        # No stop and no window swap, so it never flashes; the audio output stays
        # open, relying on the waveout module to tolerate two outputs.
        try:
            self.player.audio_set_volume(0)   # declick before pausing
            self.player.set_pause(1)
            self._frozen = True
        except Exception as exc:
            sys.stderr.write(f"[playback] freeze (pause) failed: {exc}\n")

    def _take_snapshot(self) -> Optional[QPixmap]:
        """Capture the player's current frame to a temp PNG and return it as a
        QPixmap (native size). Returns None on any failure so the caller can
        fall back. The temp file is always cleaned up."""
        path = None
        try:
            fd, path = _tempfile.mkstemp(suffix=".png", prefix="vsb_snap_")
            os.close(fd)
            # 0 = first video output; 0x0 = native size. Returns 0 on success.
            rc = self.player.video_take_snapshot(0, path, 0, 0)
            if rc == 0 and os.path.exists(path) and os.path.getsize(path) > 0:
                pix = QPixmap(path)
                if not pix.isNull():
                    return pix
        except Exception as exc:
            sys.stderr.write(f"[playback] snapshot failed: {exc}\n")
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return None

    def resume(self) -> None:
        """Un-pause a previously frozen layer (e.g. if a crossfade is reversed
        and this layer becomes active again)."""
        if not self._frozen:
            return
        try:
            self.player.set_pause(0)
        except Exception as exc:
            sys.stderr.write(f"[playback] resume failed: {exc}\n")
        self._frozen = False

    # ---- Opacity & audio ---------------------------------------------------
    def set_visual_opacity(self, alpha: float) -> None:
        self.setWindowOpacity(max(0.0, min(1.0, alpha)))

    def set_muted(self, muted: bool) -> None:
        """Silence (or un-silence) this layer's own audio. Takes effect
        immediately, so toggling it mid-clip works too."""
        self._muted = bool(muted)
        if self._muted:
            try:
                self.player.audio_set_volume(0)
            except Exception:
                pass

    def set_audio_level(self, alpha: float, warm: bool = False) -> None:
        """Set this layer's audio level. ``alpha`` in [0..1] maps to volume
        0..100.

        A muted layer stays at 0 regardless (so a clip's picture can fade while
        its soundtrack is off).

        ``warm=True`` keeps a freshly-started player's audio output alive while
        it's meant to be (near-)silent: instead of feeding pure 0 — which can
        make VLC suspend the output for the rest of the clip — we hold an
        inaudible floor (volume 1). Callers pass warm=True only for the
        incoming clip during a crossfade; teardown and fade-to-black leave it
        False so audio can reach true silence.
        """
        self._target_alpha = alpha
        self._warm = warm
        if self._muted or self._frozen:
            # Muted: the cue's own mute option. Frozen: the outgoing clip is
            # paused on its last frame during a crossfade — it must stay silent,
            # so the per-tick audio hand-off can't drive its volume back up (and
            # blare during the brief async pause latency) after freeze()
            # declicked it to zero.
            eff = 0.0
        else:
            eff = max(0.0, min(1.0, alpha))
            if warm and eff < self.AUDIO_WARM_FLOOR:
                eff = self.AUDIO_WARM_FLOOR
        vol = int(round(100 * eff))
        try:
            self.player.audio_set_volume(vol)
        except Exception:
            pass

    def _on_vlc_playing(self, _event) -> None:
        """libVLC thread: the player just reached Playing, so its audio output
        is now live. Re-assert the intended level on the GUI thread (queued) —
        this clears the cold-start case where the very first volume sets were
        applied before the output existed."""
        try:
            self._audio_wake.emit()
        except Exception:
            pass

    def _reassert_audio(self) -> None:
        # GUI thread. Re-apply whatever level we last intended, now that the
        # output is confirmed alive.
        self.set_audio_level(self._target_alpha, self._warm)

    def current_audio_level(self) -> float:
        try:
            v = self.player.audio_get_volume()
        except Exception:
            return 0.0
        if v is None or v < 0:
            return 0.0
        return min(1.0, v / 100.0)

    # ---- Image scaling -----------------------------------------------------
    def _rescale_image(self) -> None:
        if self._current_image is None:
            return
        self.image_label.setPixmap(
            self._current_image.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale_image()

    # ---- Keyboard ----------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_F11:
            self.f11_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    # ---- Shutdown ----------------------------------------------------------
    def shutdown(self) -> None:
        try:
            self.player.stop()
            self.player.release()
            self.vlc_instance.release()
        except Exception:
            pass


# =============================================================================
# ProjectionWindow — coordinates the two MediaLayers
# =============================================================================
class ProjectionWindow(QObject):
    """Owns and positions two MediaLayers identically on the projector.

    Exposes a single 'window-like' API (open / close / fullscreen toggle)
    to the rest of the app even though there are two windows underneath.
    """

    fullscreen_changed = Signal(bool)
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.backdrop = BackdropWindow()
        self.layer_a = MediaLayer("A")
        self.layer_b = MediaLayer("B")
        self.layers = (self.layer_a, self.layer_b)

        for layer in self.layers:
            layer.f11_pressed.connect(self.toggle_fullscreen)

        self._is_open = False
        self._target_geometry: Optional[QRect] = None
        self._target_screen = None
        self._windowed_geometry: Optional[QRect] = None
        # Debounce so a single F11 press can never toggle twice (e.g. if both
        # the control-window shortcut and a layer keyPressEvent ever fire).
        self._last_toggle_ms = 0

        # Catch the OS close button on any projection window.
        self._guard = _CloseGuard(self)
        self.backdrop.installEventFilter(self._guard)
        self.layer_a.installEventFilter(self._guard)
        self.layer_b.installEventFilter(self._guard)

    # ---- Open / close ------------------------------------------------------
    def open_on_screen(self, screen_index: int, fullscreen: bool = True) -> None:
        screens = QGuiApplication.screens()
        if 0 <= screen_index < len(screens):
            target_screen = screens[screen_index]
        else:
            target_screen = QGuiApplication.primaryScreen()
        geo = target_screen.geometry()
        self._target_screen = target_screen
        self._target_geometry = geo
        # A reasonable windowed size = half the chosen screen, centered.
        self._windowed_geometry = geo.adjusted(
            geo.width() // 4, geo.height() // 4,
            -geo.width() // 4, -geo.height() // 4,
        )
        self._is_open = True

        # NB: window flags (incl. always-on-top) are set at construction and
        # never touched here — see BackdropWindow/MediaLayer. Changing them at
        # runtime recreates the native window and breaks repeated open/close.

        _sfx_log(
            f"[proj] open_on_screen idx={screen_index} fs={fullscreen} "
            f"target={getattr(target_screen, 'name', lambda: '?')()}"
        )
        self._set_fullscreen(fullscreen)
        for win, tag in ((self.backdrop, "bd"), (self.layer_a, "A"),
                         (self.layer_b, "B")):
            h = win.windowHandle()
            _sfx_log(
                f"[proj]   after open {tag}: visible={win.isVisible()} "
                f"fs={bool(win.windowState() & Qt.WindowFullScreen)} "
                f"screen={(h.screen().name() if h and h.screen() else None)}"
            )

    def close_projection(self) -> None:
        # Exit fullscreen on each window WHILE it is still visible, then hide.
        # Hiding a window that is still in the WindowFullScreen state can leave
        # the native window stuck on Windows, so the next showFullScreen() is
        # silently ignored — which is the "opens a couple of times, then nothing
        # happens" bug. Clearing the state while visible avoids that. (_set_
        # fullscreen also clears it on the way back in, but clearing it here,
        # before hiding, is the part that actually unsticks the platform window.)
        for win in (self.backdrop, self.layer_a, self.layer_b):
            try:
                win.setWindowState(
                    win.windowState() & ~Qt.WindowFullScreen & ~Qt.WindowMaximized
                )
            except Exception:
                pass
        for layer in self.layers:
            layer.clear()
            layer.set_visual_opacity(0.0)
            layer.set_audio_level(0.0)
            layer.hide()
        self.backdrop.hide()
        self._is_open = False
        _sfx_log(
            f"[proj] close_projection done: bd_vis={self.backdrop.isVisible()} "
            f"A_vis={self.layer_a.isVisible()} B_vis={self.layer_b.isVisible()}"
        )

    def is_visible(self) -> bool:
        return self._is_open

    def is_fullscreen(self) -> bool:
        # Read the ACTUAL window state rather than a cached flag.
        return bool(self.layer_a.windowState() & Qt.WindowFullScreen)

    # ---- Fullscreen toggling ----------------------------------------------
    def toggle_fullscreen(self) -> None:
        if not self._is_open:
            return
        # Debounce: ignore a second toggle within 250 ms of the last one.
        from PySide6.QtCore import QDateTime
        now = QDateTime.currentMSecsSinceEpoch()
        if now - self._last_toggle_ms < 250:
            return
        self._last_toggle_ms = now
        # Decide based on the real current state, not a tracked boolean.
        self._set_fullscreen(not self.is_fullscreen())

    def _set_fullscreen(self, fullscreen: bool) -> None:
        """Place every projection window in the desired state on the target
        screen.

        Two things matter for landing on the correct monitor:

        1. A window only has a native handle (``windowHandle()``) once it has
           been created. On the FIRST open the windows have never been shown,
           so the handle is None and ``setScreen`` is silently skipped — the
           window then opens on the default monitor and only snaps over on a
           later toggle (the "inertial" bug). Calling ``winId()`` forces the
           native window to exist so the screen binding always applies.
        2. Any retained fullscreen/maximized state is cleared first, and the
           window is positioned ON the target screen before showing, so going
           fullscreen activates on the right monitor.
        """
        target_screen = self._target_screen
        # A stale screen (e.g. projector just unplugged) can make these Qt calls
        # raise; never let that crash the open.
        if target_screen is not None and target_screen not in QGuiApplication.screens():
            target_screen = QGuiApplication.primaryScreen()
            self._target_screen = target_screen
            self._target_geometry = target_screen.geometry()
        for win in (self.backdrop, self.layer_a, self.layer_b):
            try:
                win.winId()  # force native handle creation (no-op if already made)
                handle = win.windowHandle()
                # Drop stale fullscreen/maximized state so the move is honored.
                win.setWindowState(
                    win.windowState() & ~Qt.WindowFullScreen & ~Qt.WindowMaximized
                )
                # Bind to the target screen BEFORE positioning/showing.
                if handle is not None and target_screen is not None:
                    handle.setScreen(target_screen)
                if fullscreen:
                    win.setGeometry(self._target_geometry)
                    win.showFullScreen()
                else:
                    win.setGeometry(self._windowed_geometry)
                    win.showNormal()
            except Exception as exc:
                sys.stderr.write(f"[projection] place window failed: {exc}\n")

        # Keep the media layers above the black backdrop.
        self.layer_a.raise_()
        self.layer_b.raise_()
        self.fullscreen_changed.emit(fullscreen)

        # Belt-and-suspenders: some window managers still place the first paint
        # on the previous monitor before honoring the screen change. Once the
        # event loop has realized the windows, re-bind any that didn't land on
        # the target screen. This is a no-op in the common case (already
        # correct), so it doesn't cause a flicker on every open.
        if fullscreen and target_screen is not None:
            QTimer.singleShot(0, self._reassert_target_screen)
            QTimer.singleShot(60, self._reassert_target_screen)

    def _reassert_target_screen(self) -> None:
        """Move any projection window that landed on the wrong monitor back to
        the target screen and re-apply fullscreen. Only touches windows that
        are actually on the wrong screen, so correctly-placed windows are left
        untouched (no flicker)."""
        target = self._target_screen
        if target is None or not self._is_open:
            return
        if target not in QGuiApplication.screens():
            return  # screen vanished; _set_fullscreen's fallback already ran
        moved = False
        for win in (self.backdrop, self.layer_a, self.layer_b):
            try:
                handle = win.windowHandle()
                if handle is None:
                    continue
                if handle.screen() is not target:
                    win.setWindowState(win.windowState() & ~Qt.WindowFullScreen)
                    handle.setScreen(target)
                    win.setGeometry(self._target_geometry)
                    win.showFullScreen()
                    moved = True
            except Exception as exc:
                sys.stderr.write(f"[projection] re-assert failed: {exc}\n")
        if moved:
            self.layer_a.raise_()
            self.layer_b.raise_()


class _CloseGuard(QObject):
    """Eats the OS close-button click on a MediaLayer; we close via the API."""

    def __init__(self, projection: ProjectionWindow):
        super().__init__()
        self.projection = projection

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Close:
            event.ignore()
            self.projection.close_projection()
            self.projection.closed.emit()
            return True
        return False


# =============================================================================
# SFXPlayer — parallel audio cues (overlay sound effects)
# =============================================================================
class _ActiveSfx:
    """One playing SFX instance: its own VLC MediaPlayer + fade state.

    Each active SFX is independent of the video layers and of every other
    SFX, so multiple sound effects can overlap — and overlap with whatever
    video is on the projector — without interfering.
    """

    def __init__(self, vlc_instance: "vlc.Instance", cue: ButtonCue,
                 file_path: Path, index: int) -> None:
        self.cue = cue
        self.index = index
        self.player = vlc_instance.media_player_new()
        # Keep a reference to the media object alive for the player's lifetime
        # (cheap insurance against the wrapper being collected mid-playback).
        self.media = vlc_instance.media_new(str(file_path))
        if cue.loop:
            self.media.add_option("input-repeat=65535")
        self.player.set_media(self.media)
        # Fade state. mode in {None, "in", "out"}.
        self.fade_mode: Optional[str] = None
        self.fade_elapsed: float = 0.0
        self.fade_duration: float = 0.0
        # SFX cues start at full level. Do not pre-mute and then unmute here:
        # VLC 3.0.12 can keep a fresh audio-only player at reported volume 0
        # during Opening, which is enough to swallow sub-second cue attacks.
        self.current_level: float = 1.0
        self._fadeout_start_level: float = 1.0

        # End-of-media detection via libVLC's own event — the reliable signal.
        # Polling get_state() is fragile: a freshly created player reports
        # transient states while the audio output cold-starts, and reading one
        # of those as "ended" would release the player and cut the sound off.
        # The EndReached event fires exactly once, only at the genuine end, and
        # never fires for a looping clip (input-repeat restarts internally).
        # The callback runs on a VLC background thread, so it ONLY sets a flag;
        # the main-thread tick does the actual teardown.
        self._ended_flag = False
        self._events = self.player.event_manager()
        try:
            self._events.event_attach(
                vlc.EventType.MediaPlayerEndReached, self._on_vlc_end)
            self._events.event_attach(
                vlc.EventType.MediaPlayerEncounteredError, self._on_vlc_end)
        except Exception as exc:
            sys.stderr.write(f"[sfx] event attach failed: {exc}\n")
            _sfx_log(f"  idx={index} EVENT ATTACH FAILED: {exc}")

        # ---- Diagnostics only (do not affect playback) ----
        self._diag_t0 = _dt.datetime.now()
        self._diag_last_state = None
        self._diag_last_sample = 0.0
        _sfx_log(f"  idx={index} prepared file={Path(file_path).name} "
                 f"loop={cue.loop} length_ms={self.player.get_length()}")

    def _on_vlc_end(self, _event) -> None:
        # Runs on a libVLC thread — set a flag only. Never touch Qt or release
        # the player here (teardown happens on the main thread in tick()).
        self._ended_flag = True
        _sfx_log(f"  idx={self.index} EVENT end/error fired "
                 f"(+{self._elapsed_ms()}ms)")

    def _elapsed_ms(self) -> int:
        return int((_dt.datetime.now() - self._diag_t0).total_seconds() * 1000)

    def start(self) -> bool:
        try:
            self.player.play()
            return True
        except Exception as exc:
            sys.stderr.write(f"[sfx] play failed: {exc}\n")
            return False

    def begin_fade_in(self, duration: float) -> None:
        if duration <= 0.01:
            self.current_level = 1.0
            self._apply_volume(1.0)
            self.fade_mode = None
            return
        self.fade_mode = "in"
        self.fade_elapsed = 0.0
        self.fade_duration = duration

    def begin_fade_out(self, duration: float) -> None:
        # Idempotent: if already fading out, let it finish at its own rate.
        if self.fade_mode == "out":
            return
        if duration <= 0.01:
            # Instant stop is the caller's responsibility (tick will report
            # finished); set up so the next tick completes immediately.
            self.fade_mode = "out"
            self._fadeout_start_level = self.current_level
            self.fade_elapsed = 0.0
            self.fade_duration = 0.01
            return
        self.fade_mode = "out"
        self._fadeout_start_level = self.current_level
        self.fade_elapsed = 0.0
        self.fade_duration = duration

    def tick(self, dt: float) -> bool:
        """Advance fade by dt seconds, then check end-of-media.
        Returns True if this SFX has finished and should be reaped."""
        if self.fade_mode == "in":
            self.fade_elapsed += dt
            progress = min(1.0, self.fade_elapsed / max(self.fade_duration, 1e-6))
            # Equal-power ramp up so perceived loudness rises smoothly.
            level = math.sin(progress * math.pi / 2)
            self.current_level = level
            self._apply_volume(level)
            if progress >= 1.0:
                self.fade_mode = None
        elif self.fade_mode == "out":
            self.fade_elapsed += dt
            progress = min(1.0, self.fade_elapsed / max(self.fade_duration, 1e-6))
            level = math.cos(progress * math.pi / 2) * self._fadeout_start_level
            self.current_level = level
            self._apply_volume(level)
            if progress >= 1.0:
                return True

        # ---- Diagnostic sampling (logging only; does NOT affect playback) ----
        # Capture VLC's view of reality so a real machine can tell us which kind
        # of failure this is:
        #   * position stops advancing + no end event  -> went silent / stalled
        #   * position races to the end in a fraction of real time -> too fast
        #   * state flips to Ended/Stopped early        -> stopped early
        # Gated on SFX_DEBUG so a normal show makes ZERO extra libVLC calls per
        # tick (get_state / get_time / etc.) — only the EndReached flag below is
        # consulted in production.
        if SFX_DEBUG:
            try:
                self._diag_elapsed = self._diag_elapsed + dt  # type: ignore[has-type]
            except AttributeError:
                self._diag_elapsed = dt
            try:
                state = self.player.get_state()
                if state != self._diag_last_state:
                    _sfx_log(f"  idx={self.index} state={state} "
                             f"t={self.player.get_time()}ms/"
                             f"{self.player.get_length()}ms wall=+{self._elapsed_ms()}ms")
                    self._diag_last_state = state
                # Also sample position ~every 250ms to expose racing/stalling.
                if self._diag_elapsed - self._diag_last_sample >= 0.25:
                    self._diag_last_sample = self._diag_elapsed
                    _sfx_log(f"  idx={self.index} pos t={self.player.get_time()}ms "
                             f"len={self.player.get_length()}ms wall=+{self._elapsed_ms()}ms "
                             f"vol={self.player.audio_get_volume()}")
            except Exception:
                pass

        # End-of-media: reap when libVLC's EndReached/Error event has fired
        # (set on a background thread). No get_state() polling — that was the
        # source of the premature cutoff.
        if self.fade_mode != "out" and self._ended_flag:
            return True
        return False

    def _apply_volume(self, level: float) -> None:
        vol = int(round(100 * max(0.0, min(1.0, level))))
        try:
            self.player.audio_set_volume(vol)
        except Exception:
            pass

    def release(self) -> None:
        # Detach events first so no callback fires during/after teardown.
        try:
            self._events.event_detach(vlc.EventType.MediaPlayerEndReached)
            self._events.event_detach(vlc.EventType.MediaPlayerEncounteredError)
        except Exception:
            pass
        try:
            self.player.stop()
        except Exception:
            pass
        try:
            self.player.release()
        except Exception:
            pass


class SFXPlayer(QObject):
    """Manages overlay audio cues.

    Each SFX runs on its own dedicated VLC player so sound effects can stack
    on top of each other and on top of the projected video without touching
    the two video layers. A single QTimer ticks all active SFX to drive their
    fade-in/out curves and detect natural end-of-media.
    """

    sfx_started = Signal(int)   # button index just started
    sfx_ended = Signal(int)     # button index just finished (any reason)

    TICK_MS = 25                # 40 Hz — same cadence as the video crossfade

    def __init__(self) -> None:
        super().__init__()
        # Dedicated VLC instance shared by all SFX players (lighter than one
        # per SFX). Audio-only output, no video module needed.
        #
        # WORKAROUND — tied to the bundled libVLC 3.0.12. In a Qt GUI process,
        # that version's default Windows backend (and wasapi / mmdevice /
        # directsound when forced) fires MediaPlayerEndReached early for short
        # MP3 SFX, cutting them off partway. WaveOut is the one backend that
        # plays the same files to their natural end (verified on the target
        # machine). Trade-off: WaveOut has slightly higher output latency, which
        # is fine for theatre cues.
        #
        # RE-EVALUATE IF THE BUNDLED libVLC IS UPGRADED: later 3.0.x releases fix
        # the early-end bug, so on a newer libVLC this override can likely be
        # dropped to regain the lower-latency default output. It is NOT permanent
        # — it exists only to compensate for 3.0.12. Keep it scoped to SFX; the
        # video layers use their own VLC instance/config and are unaffected.
        args = ["--no-video", "--quiet"]
        if sys.platform == "win32":
            args.append("--aout=waveout")
        try:
            self.vlc_instance = vlc.Instance(args)
            _sfx_log(f"SFXPlayer init: instance OK args={args} "
                     f"libvlc={vlc.libvlc_get_version()}")
        except Exception as exc:
            self.vlc_instance = vlc.Instance()
            _sfx_log(f"SFXPlayer init: FELL BACK to bare instance ({exc}) "
                     f"libvlc={vlc.libvlc_get_version()}")
        self._active: dict[int, _ActiveSfx] = {}
        self._tick = QTimer(self)
        self._tick.setInterval(self.TICK_MS)
        self._tick.timeout.connect(self._on_tick)

    # ---- Public API --------------------------------------------------------
    def play(self, cue: ButtonCue, file_path: Path, index: int) -> None:
        """Start (or restart) the SFX bound to ``index``."""
        _sfx_log(f"play() called idx={index} file={Path(file_path).name} "
                 f"loop={cue.loop} (already_active={index in self._active})")
        # Re-triggering the same button restarts that SFX.
        if index in self._active:
            self._reap(index, emit_ended=False, reason="re-trigger restart")
        try:
            sfx = _ActiveSfx(self.vlc_instance, cue, file_path, index)
        except Exception as exc:
            sys.stderr.write(f"[sfx] could not prepare {file_path}: {exc}\n")
            _sfx_log(f"  idx={index} PREPARE FAILED: {exc}")
            return
        # SFX trigger at full volume immediately. Per-cue fade-in is suppressed
        # because a short SFX (e.g. half-second click) would be nearly inaudible
        # — by the time the volume ramped up, the clip would already be over.
        sfx.begin_fade_in(0.0)
        if not sfx.start():
            _sfx_log(f"  idx={index} START FAILED")
            sfx.release()
            return
        self._active[index] = sfx
        if not self._tick.isActive():
            self._tick.start()
        self.sfx_started.emit(index)
        _sfx_log(f"  idx={index} started OK, volume now "
                 f"{sfx.player.audio_get_volume()}")

    def stop_all(self) -> None:
        """Stop every active SFX instantly."""
        for idx in list(self._active.keys()):
            self._reap(idx, emit_ended=True, reason="stop_all")
        self._tick.stop()

    def is_playing(self, index: int) -> bool:
        """True if the SFX bound to ``index`` is currently playing."""
        return index in self._active

    def stop_one(self, index: int) -> None:
        """Stop a single SFX by its button index (no-op if not playing)."""
        if index in self._active:
            self._reap(index, emit_ended=True, reason="stop_one (toggle)")
        if not self._active:
            self._tick.stop()

    def fade_out_all(self, default_fade: float) -> None:
        """Fade every active SFX out at its cue's own fade-out (or fall back
        to the show's default fade if the cue's fade-out is effectively 0)."""
        if not self._active:
            return
        for sfx in self._active.values():
            dur = sfx.cue.fade_out if sfx.cue.fade_out > 0.01 else default_fade
            sfx.begin_fade_out(max(0.01, dur))
        # The tick reaps each SFX as its fade-out completes.

    def has_active(self) -> bool:
        return bool(self._active)

    def shutdown(self) -> None:
        try:
            self._tick.stop()
        except Exception:
            pass
        for sfx in self._active.values():
            try:
                sfx.release()
            except Exception:
                pass
        self._active.clear()

    # ---- Internals ---------------------------------------------------------
    def _reap(self, idx: int, emit_ended: bool, reason: str = "?") -> None:
        sfx = self._active.pop(idx, None)
        if sfx is None:
            return
        try:
            _sfx_log(f"  idx={idx} REAPED reason='{reason}' "
                     f"after +{sfx._elapsed_ms()}ms "
                     f"(pos={sfx.player.get_time()}ms/{sfx.player.get_length()}ms)")
        except Exception:
            pass
        sfx.release()
        if emit_ended:
            self.sfx_ended.emit(idx)

    def _on_tick(self) -> None:
        if not self._active:
            self._tick.stop()
            return
        dt = self.TICK_MS / 1000.0
        finished: list[int] = []
        for idx, sfx in list(self._active.items()):
            try:
                if sfx.tick(dt):
                    finished.append(idx)
            except Exception as exc:
                sys.stderr.write(f"[sfx] tick error on cue {idx}: {exc}\n")
                _sfx_log(f"  idx={idx} TICK RAISED: {exc}")
                finished.append(idx)
        for idx in finished:
            self._reap(idx, emit_ended=True, reason="natural end (event)")
        if not self._active:
            self._tick.stop()


# =============================================================================
# VideoPlayer — orchestrates cues across the two layers
# =============================================================================
class VideoPlayer(QObject):
    """Triggers cues and runs the crossfade between the two MediaLayers."""

    state_changed = Signal(str)   # 'playing' | 'stopped' | 'transitioning' | 'fading'
    cue_started = Signal(int)     # index of the button that just became active
    media_ended = Signal()        # non-looping video reached its natural end

    FADE_INTERVAL_MS = _FADE_INTERVAL_MS  # crossfade opacity update period (env VSB_FADE_FPS)
    EOM_POLL_MS = 300      # how often to check if a non-looping video has ended

    # ---- Audio hand-off during a crossfade ------------------------------
    # The PICTURE crossfades over the cue's full `fade_in`. During a video
    # crossfade the OUTGOING clip is FROZEN (paused) — see MediaLayer.freeze —
    # so it stops decoding AND goes silent immediately. That means the audio
    # hand-off is simple and gap-free:
    #
    #   * incoming: eases UP from silence over the whole fade (raised-cosine, so
    #     no click), landing at full volume as the picture finishes — audio and
    #     image settle together.
    #   * outgoing: already silent (frozen). We still ramp it quickly to 0 as a
    #     SAFETY for the rare case the freeze didn't take, so two soundtracks
    #     can't briefly overlap.
    #
    # Because the outgoing is silent from the start, the incoming can rise from
    # t=0 with no overlap and no silent gap.
    #
    # Tunable (seconds):
    #   AUDIO_OUT_S — quick safety fade-out of the old sound if it isn't frozen.
    AUDIO_OUT_S = 0.20     # safety fade-out for an un-frozen outgoing clip
    # Kept for reference / external callers.
    AUDIO_CROSSFADE_S = AUDIO_OUT_S

    def __init__(self, projection: ProjectionWindow):
        super().__init__()
        self.projection = projection
        self.layers = (projection.layer_a, projection.layer_b)

        # Overlay audio (sound-effect) subsystem — runs in parallel with the
        # video layers and emits its own sfx_started / sfx_ended signals so
        # the control window can light up green dots on SFX buttons too.
        self.sfx = SFXPlayer()

        # -1 = no layer is currently active (everything is black)
        self._active_idx: int = -1

        self._current_cue: Optional[ButtonCue] = None
        self._current_index: Optional[int] = None

        # Fade timer + state
        self._fade_timer = QTimer(self)
        self._fade_timer.setInterval(self.FADE_INTERVAL_MS)
        self._fade_timer.timeout.connect(self._on_fade_tick)
        self._fade_mode: Optional[str] = None   # crossfade | rollback | fadeout | audioout
        self._fade_elapsed_s: float = 0.0
        # Holds the pending crossfade args while the outgoing audio fades out
        # first (the optional VSB_AUDIO_OUT sequential hand-off).
        self._deferred: Optional[tuple] = None
        # Holds the cue to play after a fade-to-black completes, for the
        # VSB_TRANSITION=black fade-through-black style.
        self._pending_black: Optional[tuple] = None
        self._fade_duration_s: float = 0.0
        self._fade_outgoing_idx: Optional[int] = None
        self._fade_incoming_idx: Optional[int] = None
        self._pending_active_cue: Optional[ButtonCue] = None
        self._pending_active_index: Optional[int] = None
        # Captured per-layer audio levels at the moment a fade-out begins, so
        # the audio ramps down in step with the visual black veil.
        self._veil_audio_start: list[float] = [0.0, 0.0]

        # End-of-media polling. The control window uses media_ended to clear
        # the green "playing" dot when a non-looping video finishes on its own.
        # Polling on the main thread (instead of a libVLC event callback) keeps
        # us out of cross-thread UI hazards.
        self._eom_layer_idx: Optional[int] = None  # which layer to watch
        self._eom_timer = QTimer(self)
        self._eom_timer.setInterval(self.EOM_POLL_MS)
        self._eom_timer.timeout.connect(self._check_end_of_media)

    # ---- Public API --------------------------------------------------------
    def play_cue(self, cue: ButtonCue, file_path: Path, index: int) -> None:
        if cue.cue_type == "empty" or not file_path:
            return

        # Audio cues are sound effects — they overlay on top of whatever video
        # is on the projector instead of going through the two-layer crossfade.
        if cue.cue_type == "audio":
            self.sfx.play(cue, file_path, index)
            return

        # If a transition is already running, finish it instantly first so the
        # internal state machine is consistent before we begin the new one.
        if self._fade_timer.isActive():
            self._finalize_fade_now()

        # REPLAY: re-triggering the video clip that is already the active one
        # restarts it from the top, IN PLACE on its current layer. This is a
        # deliberate, self-contained branch that does not enter the two-layer
        # crossfade at all:
        #   - a clip that is still rolling just seeks back to 0 (instant, no
        #     flash, no reload);
        #   - a clip that already reached its end is reloaded from the top.
        # Crossfading to the other layer would re-open the same file in a second
        # VLC instance for no benefit, so we avoid it. Images and audio don't
        # reach here (audio returned above; images fall through to a normal
        # re-show, which for an identical image is a harmless no-op visually).
        if (cue.cue_type == "video" and self._active_idx >= 0
                and self._current_index == index):
            active = self.layers[self._active_idx]
            try:
                state = active.player.get_state()
            except Exception:
                state = None
            if state in (vlc.State.Playing, vlc.State.Paused):
                try:
                    active.player.set_time(0)
                except Exception:
                    active.play_video(file_path, cue.loop)
            else:
                active.play_video(file_path, cue.loop)
            active.set_visual_opacity(1.0)
            active.set_muted(cue.cue_type == "video" and bool(getattr(cue, "mute", False)))
            active.set_audio_level(1.0)
            self._current_cue = cue
            self._arm_eom_watch(self._active_idx, cue.cue_type)
            self.state_changed.emit("playing")
            self.cue_started.emit(index)
            return

        # Fade-through-black transition (default; VSB_TRANSITION=crossfade for the
        # old dissolve). Fade the CURRENT clip fully out to black — picture and
        # sound together — then fade the NEW clip in from black. The two clips
        # never play at once, so there's no two-output garble and no snapshot
        # blink; the cost is a brief black beat between cues. Only when something
        # is already showing and the new cue actually has a fade.
        if (_TRANSITION == "black" and self._active_idx >= 0
                and max(0.0, cue.fade_in) > 0.01):
            cur = self._current_cue
            out_dur = (cur.fade_out if (cur is not None
                       and getattr(cur, "fade_out", 0.0) > 0.01)
                       else max(0.0, cue.fade_in))
            if out_dur <= 0.01:
                # No fade-out time: cut to black, then fade the new cue in.
                self.blackout()
                self._pending_black = None
                self.play_cue(cue, file_path, index)
                return
            self._pending_black = (cue, file_path, index)
            self._begin_veil_fadeout(out_dur)
            return

        # Decide which layer is incoming vs outgoing.
        if self._active_idx < 0:
            incoming_idx = 0
            outgoing_idx = 1
        else:
            outgoing_idx = self._active_idx
            incoming_idx = 1 - self._active_idx

        outgoing = self.layers[outgoing_idx]
        incoming = self.layers[incoming_idx]

        fade_s = max(0.0, cue.fade_in)

        if fade_s <= 0.01:
            # Instant cut — preload incoming, snap it to full, clear outgoing.
            incoming.set_visual_opacity(0.0)
            incoming.set_audio_level(0.0, warm=True)
            if cue.cue_type == "image":
                pix = QPixmap(str(file_path))
                if pix.isNull():
                    self.stop_instant()
                    return
                incoming.show_image(pix)
            else:
                incoming.play_video(file_path, cue.loop)
            incoming.set_muted(cue.cue_type == "video" and bool(getattr(cue, "mute", False)))
            incoming.raise_()
            self._pending_active_cue = cue
            self._pending_active_index = index
            incoming.set_visual_opacity(1.0)
            incoming.set_audio_level(1.0)
            outgoing.clear()
            outgoing.set_visual_opacity(0.0)
            outgoing.set_audio_level(0.0)
            self._active_idx = incoming_idx
            self._current_cue = cue
            self._current_index = index
            self.state_changed.emit("playing")
            self.cue_started.emit(index)
            self._arm_eom_watch(incoming_idx, cue.cue_type)
            return

        # Real crossfade. Optionally (opt-in via VSB_AUDIO_OUT) fade the outgoing
        # clip's AUDIO out first, on its own, before the new clip starts — a
        # sequential "remove the old sound, then bring up the new" hand-off. The
        # two clips' audio never overlap, so there's no two-output garble; the
        # cost is that the picture dissolve waits for the audio fade (the single
        # player can't both hold a still for the dissolve and keep playing sound).
        # Only meaningful when the outgoing is a video with sound.
        if (_AUDIO_OUT_PRE > 0.0 and outgoing.has_content()
                and getattr(outgoing, "_is_video", False)):
            self._deferred = (outgoing_idx, incoming_idx, cue, index, file_path, fade_s)
            self._fade_outgoing_idx = outgoing_idx
            self._fade_mode = "audioout"
            self._fade_elapsed_s = 0.0
            self._fade_duration_s = _AUDIO_OUT_PRE
            self._fade_timer.start()
            self.state_changed.emit("transitioning")
            return

        # Default: snapshot/stop the outgoing and dissolve the new clip in over
        # it right away (outgoing sound cuts cleanly — only one audio output).
        self._begin_crossfade_phase(outgoing_idx, incoming_idx, cue, index, file_path, fade_s)

    def _begin_crossfade_phase(self, outgoing_idx: int, incoming_idx: int,
                               cue: ButtonCue, index: int, file_path: Path,
                               fade_s: float) -> None:
        """Capture/stop the outgoing clip and start the incoming clip dissolving
        in over its still frame. Shared by the immediate path and the deferred
        (post audio-fade) path."""
        outgoing = self.layers[outgoing_idx]
        incoming = self.layers[incoming_idx]
        # Snapshot + stop the outgoing (releases its audio output; holds its last
        # frame as a still). No-op for an image/black outgoing.
        outgoing.freeze()
        incoming.set_visual_opacity(0.0)
        incoming.set_audio_level(0.0, warm=True)
        if cue.cue_type == "image":
            pix = QPixmap(str(file_path))
            if pix.isNull():
                self.stop_instant()
                return
            incoming.show_image(pix)
        else:
            incoming.play_video(file_path, cue.loop)
        incoming.set_muted(cue.cue_type == "video" and bool(getattr(cue, "mute", False)))
        incoming.raise_()
        self._pending_active_cue = cue
        self._pending_active_index = index
        self._fade_mode = "crossfade"
        self._fade_outgoing_idx = outgoing_idx
        self._fade_incoming_idx = incoming_idx
        self._fade_duration_s = fade_s
        self._fade_elapsed_s = 0.0
        self._fade_timer.start()
        self.state_changed.emit("transitioning")
        # Watch the incoming layer right from the start — it's the cue the
        # operator just triggered, so it's what the green "playing" dot tracks.
        self._arm_eom_watch(incoming_idx, cue.cue_type)

    def stop_instant(self) -> None:
        """Stop the video layers instantly. Does NOT touch SFX — the SFX
        section has its own Stop / Fade Out controls. Use ``stop_all`` when
        you need everything (e.g., switching shows or closing the app)."""
        self._fade_timer.stop()
        # Drop any queued transition so a later fade-out can't resurrect it.
        self._pending_black = None
        self._deferred = None

    def stop_all(self) -> None:
        """Halt every audio and video output. Use when switching shows or
        closing the app — leaves nothing playing in the background."""
        try:
            self.sfx.stop_all()
        except Exception:
            pass
        self.stop_instant()
        self._fade_mode = None
        for layer in self.layers:
            layer.clear()
            layer.set_visual_opacity(0.0)
            layer.set_audio_level(0.0)
        # Bring the opaque black backdrop to the FRONT (covering both layers) so
        # the screen is unconditionally black. We raise rather than lower: an
        # opaque cover doesn't depend on the layers being transparent, and never
        # lowering the backdrop keeps the later Fade Out's raise reliable.
        self.projection.backdrop.setWindowOpacity(1.0)
        self.projection.backdrop.raise_()
        self._active_idx = -1
        self._current_cue = None
        self._current_index = None
        self._pending_active_cue = None
        self._pending_active_index = None
        self.state_changed.emit("stopped")
        self._disarm_eom_watch()

    def blackout(self) -> None:
        """Stop the video layers and return the projection to a clean black,
        leaving the projection window open. This is the video 'Stop' / blackout
        action behind the Stop button and Esc.

        It is deliberately SEPARATE from ``stop_instant`` (which only halts the
        fade timer and is used inside the fade/transition paths) and from the
        crossfade state machine: it touches no ``_finish_*`` / ``_apply_crossfade``
        logic. It just brings everything to rest at black, every time, by fully
        resetting state — which is what makes the blackout reliable on repeated
        use rather than only the first time. SFX are left alone (they have their
        own Stop / Fade Out).
        """
        self._fade_timer.stop()
        self._fade_mode = None
        # Clearing each layer also calls VLC stop(), which releases the open
        # media file — important so a show folder can be renamed/deleted while
        # a clip was playing.
        for layer in self.layers:
            layer.clear()
            layer.set_visual_opacity(0.0)
            layer.set_audio_level(0.0)
        # Bring the opaque black backdrop to the FRONT to cover both layers —
        # guaranteed black regardless of whether the layers went transparent.
        # Raise, never lower (keeps the next Fade Out's raise reliable).
        self.projection.backdrop.setWindowOpacity(1.0)
        self.projection.backdrop.raise_()
        self._active_idx = -1
        self._current_cue = None
        self._current_index = None
        self._pending_active_cue = None
        self._pending_active_index = None
        self._fade_outgoing_idx = None
        self._fade_incoming_idx = None
        self._pending_black = None
        self._deferred = None
        self._disarm_eom_watch()
        self.state_changed.emit("stopped")

    # ---- End-of-media watcher ---------------------------------------------
    def _arm_eom_watch(self, layer_idx: int, cue_type: str) -> None:
        """Start watching ``layer_idx`` for a non-looping video reaching its
        natural end. No-op for images (their VLC player isn't playing, so
        there's nothing to detect)."""
        if cue_type == "image":
            self._disarm_eom_watch()
            return
        self._eom_layer_idx = layer_idx
        if not self._eom_timer.isActive():
            self._eom_timer.start()

    def _disarm_eom_watch(self) -> None:
        self._eom_timer.stop()
        self._eom_layer_idx = None

    def _check_end_of_media(self) -> None:
        idx = self._eom_layer_idx
        if idx is None or not (0 <= idx < len(self.layers)):
            self._eom_timer.stop()
            return
        try:
            state = self.layers[idx].player.get_state()
        except Exception:
            return
        # Ended = natural finish on a non-looping video. Looping clips keep
        # restarting via VLC's input-repeat option and never reach Ended, so
        # this is safe to poll for all video cues. Error = playback failed.
        if state in (vlc.State.Ended, vlc.State.Error):
            self._disarm_eom_watch()
            self.media_ended.emit()

    def fade_out_current(self, default_fade: float = 1.0) -> None:
        """Manual Fade Out for the video layers.

        The fade-to-black runs over the ACTIVE CUE'S OWN ``fade_out`` duration
        (as the README specifies). ``default_fade`` (the show's Default Fade)
        is only a fallback used when there is no active cue or its ``fade_out``
        is unset/zero. A zero duration cuts straight to black rather than doing
        nothing. (A roll-back of an in-progress fade-in instead just rewinds at
        the rate it was coming in.)

        SFX have their own Fade Out control — this method does not touch them.
        """
        # Duration: the active cue's OWN fade_out is authoritative (per the
        # README, and because ButtonCue.fade_out is always a concrete per-cue
        # value — it defaults to the show's global fade at creation, so a value
        # of 0 is an explicit "cut instantly", not "inherit"). The passed-in
        # `default_fade` (the show's Default Fade) is only used when there is no
        # active cue. A zero result cuts straight to black, never a no-op.
        cue = self._current_cue
        if cue is not None:
            dur = getattr(cue, "fade_out", default_fade)
        else:
            dur = default_fade

        # A manual Fade Out supersedes any QUEUED transition — a fade-through-
        # black waiting to bring in the next cue, or a sequential audio pre-fade.
        # The operator wants the screen to go to black, not the next cue to
        # arrive, so drop anything queued before we (possibly) let a fade finish.
        self._pending_black = None
        self._deferred = None

        # Case 0: already fading out or rolling back -> let it finish. Clicking
        # again must NOT restart or snap it.
        if self._fade_timer.isActive() and self._fade_mode in ("fadeout", "rollback"):
            return

        # Case 1: a fade-IN (crossfade) is running.
        if self._fade_timer.isActive() and self._fade_mode == "crossfade":
            outgoing = self.layers[self._fade_outgoing_idx]
            if outgoing.has_content():
                # A real crossfade between two cues (old out + new in). Fade
                # the WHOLE composite to black uniformly with a black veil, so
                # both clips dim out together.
                self._begin_veil_fadeout(dur)
            else:
                # A brand-new cue fading in from black — roll the fade-in back
                # to black at the same rate it was coming in.
                self._fade_mode = "rollback"
                self.state_changed.emit("fading")
            return

        # Case 2: nothing is on screen -> just make sure we are black. (Black
        # out, never a silent no-op.)
        if self._active_idx < 0 or self._current_cue is None:
            self.blackout()
            return

        # Case 3: a cue is steady on screen. Fade it over `dur`; a zero/near-zero
        # duration means cut straight to black.
        if dur <= 0.01:
            self.blackout()
            return
        self._begin_veil_fadeout(dur)

    def _begin_veil_fadeout(self, dur: float) -> None:
        """Fade a black veil IN over everything on screen, dimming the whole
        composite (one or two layers) to black uniformly.

        The veil is the opaque black ``backdrop`` window, raised ON TOP of the
        media layers with its opacity ramped 0 -> 1. We do NOT fade the layers'
        own opacity: libVLC's video surface ignores the layer window's alpha on
        this hardware, so only an opaque window placed over the video actually
        hides it. The veil covering the video is the behaviour we have seen work
        on the target machine.

        Reliability note: the backdrop is raised here and is NEVER lowered
        afterwards (see _finish_fadeout / blackout / stop_all, which leave it
        raised at full opacity = a black screen). Lowering and then re-raising a
        window is the operation that fails on repeat on Windows ('worked once,
        then nothing'); raising a window that was never lowered is reliable.

        A zero/near-zero duration is an instant cut to black -> blackout()."""
        if dur <= 0.01:
            self.blackout()
            return
        # Capture current audio of both layers so we can ramp it down in step.
        self._veil_audio_start = [layer.current_audio_level() for layer in self.layers]
        # Raise the black backdrop above the media layers and start it clear,
        # then ramp it opaque. (Never lowered elsewhere — that is what broke the
        # second and later Fade Outs.)
        self.projection.backdrop.setWindowOpacity(0.0)
        self.projection.backdrop.raise_()
        _sfx_log(f"[proj] veil fadeout begin dur={dur} "
                 f"bd_vis={self.projection.backdrop.isVisible()}")
        self._fade_mode = "fadeout"
        self._fade_duration_s = dur
        self._fade_elapsed_s = 0.0
        self._fade_timer.start()
        self.state_changed.emit("fading")

    def is_playing(self) -> bool:
        return self._current_cue is not None

    # ---- Fade tick ---------------------------------------------------------
    def _on_fade_tick(self) -> None:
        dt = self._fade_timer.interval() / 1000.0
        dur = max(0.001, self._fade_duration_s)

        if self._fade_mode == "crossfade":
            self._fade_elapsed_s += dt
            progress = min(1.0, self._fade_elapsed_s / dur)
            self._apply_crossfade(progress)
            if progress >= 1.0:
                self._fade_timer.stop()
                self._finish_crossfade()

        elif self._fade_mode == "rollback":
            # Reverse the crossfade: count elapsed DOWN at the same rate, so
            # the incoming layer rewinds from its current opacity back to 0.
            self._fade_elapsed_s -= dt
            progress = max(0.0, self._fade_elapsed_s / dur)
            self._apply_crossfade(progress)
            if progress <= 0.0:
                self._fade_timer.stop()
                self._finish_rollback()

        elif self._fade_mode == "audioout":
            # Sequential hand-off step 1: fade the OUTGOING clip's sound down to
            # silence (it's still playing; the incoming hasn't started, so only
            # one audio output is open). When it reaches 0, snapshot/stop it and
            # begin the visual crossfade with the new clip.
            self._fade_elapsed_s += dt
            frac = min(1.0, self._fade_elapsed_s / dur)
            lvl = 0.5 * (1.0 + math.cos(math.pi * frac))   # 1 -> 0, raised-cosine
            if self._fade_outgoing_idx is not None:
                self.layers[self._fade_outgoing_idx].set_audio_level(lvl)
            if frac >= 1.0:
                self._fade_timer.stop()
                args = self._deferred
                self._deferred = None
                self._fade_mode = None
                if args is not None:
                    self._begin_crossfade_phase(*args)

        elif self._fade_mode == "fadeout":
            self._fade_elapsed_s += dt
            progress = min(1.0, self._fade_elapsed_s / dur)
            # The black veil (raised backdrop) fades IN over the whole composite
            # -> uniform fade to black. Audio of any playing layers ramps down in
            # step. The layers' own opacity is left alone (VLC video ignores it);
            # the opaque backdrop on top is what actually hides the video.
            self.projection.backdrop.setWindowOpacity(progress)
            for i, layer in enumerate(self.layers):
                layer.set_audio_level(self._veil_audio_start[i] * (1.0 - progress))
            if progress >= 1.0:
                self._fade_timer.stop()
                self._finish_fadeout()
                # Fade-through-black: now that the screen is black and the old
                # clip is stopped, fade the queued new cue in from black.
                pend = self._pending_black
                self._pending_black = None
                if pend is not None:
                    self.play_cue(*pend)

    def _audio_handoff_levels(self, elapsed: float, fade_dur: float
                              ) -> tuple[float, float]:
        """Return (outgoing_level, incoming_level) for the audio hand-off at
        ``elapsed`` seconds into a crossfade of length ``fade_dur``.

        The outgoing clip is frozen (silent) during a video crossfade, so the
        incoming simply eases 0 -> 1 over the whole fade — a smooth, raised-
        cosine fade-in that lands with the picture, with no overlap and no
        silent gap. The outgoing gets a quick raised-cosine ramp to 0 purely as
        a safety for the rare case it wasn't frozen.
        """
        e = max(0.0, elapsed)
        dur = max(1e-6, fade_dur)

        # Outgoing: quick safety fade to silence (moot when frozen).
        out_dur = min(self.AUDIO_OUT_S, 0.5 * dur)
        if out_dur <= 1e-6 or e >= out_dur:
            out = 0.0
        else:
            out = 0.5 * (1.0 + math.cos(math.pi * (e / out_dur)))

        # Incoming: gentle fade-in over the whole fade, landing with the picture.
        if e >= dur:
            inc = 1.0
        else:
            inc = 0.5 * (1.0 - math.cos(math.pi * (e / dur)))

        return out, inc

    def _apply_crossfade(self, progress: float) -> None:
        """Visual + audio mapping shared by crossfade (progress up) and
        rollback (progress down).

        Visual uses a LINEAR opacity ramp over the cue's full ``fade_in`` (this
        looks right and is what the operator sees as "the fade").

        Audio: the outgoing clip is frozen (silent), so the incoming clip's
        sound simply eases up from silence over the fade (see
        ``_audio_handoff_levels``), landing with the picture. A muted incoming
        layer stays silent (set_audio_level forces 0), so its picture fades in
        with no sound.
        """
        incoming = self.layers[self._fade_incoming_idx]
        outgoing = self.layers[self._fade_outgoing_idx]
        # Video: linear opacity feels right visually, over the full duration.
        incoming.set_visual_opacity(progress)
        # Audio: incoming eases up over the fade; outgoing is frozen/silent (the
        # out level is a safety only). Driven by elapsed time; on rollback,
        # elapsed counts back toward 0, resolving to incoming-silent again.
        out_lvl, in_lvl = self._audio_handoff_levels(
            self._fade_elapsed_s, self._fade_duration_s
        )
        # warm=True on the incoming (freshly started) layer holds an inaudible
        # floor while it's meant to be silent, so its audio output doesn't
        # suspend before the fade-in reaches it. The outgoing layer is frozen,
        # so set_audio_level forces it to true 0 regardless of out_lvl — the
        # hand-off can't accidentally turn the paused clip back up.
        incoming.set_audio_level(in_lvl, warm=True)
        outgoing.set_audio_level(out_lvl)

    # ---- Finalizers --------------------------------------------------------
    def _finalize_fade_now(self) -> None:
        """Snap whatever fade is running to its completed state. Used when a
        NEW cue is triggered mid-transition."""
        if not self._fade_timer.isActive() and self._fade_mode is None:
            return
        self._fade_timer.stop()
        if self._fade_mode == "crossfade":
            # settle=False: a new cue is being triggered right now, so the
            # just-finished incoming is about to become the next outgoing
            # (frozen/silenced) or be cleared. Bumping it to full volume first
            # would only cause a 0->100->0 twitch inside one click.
            self._finish_crossfade(settle=False)
        elif self._fade_mode == "rollback":
            self._finish_rollback()
        elif self._fade_mode == "fadeout":
            self._finish_fadeout()
            # Any queued fade-through-black cue is superseded by the new trigger.
            self._pending_black = None
        elif self._fade_mode == "audioout":
            # The incoming was deferred and never started; the outgoing is still
            # the active layer. Abandon the pre-fade and restore its sound, so
            # the new cue about to be triggered transitions from it cleanly.
            self._deferred = None
            self._fade_mode = None
            if self._fade_outgoing_idx is not None:
                try:
                    self.layers[self._fade_outgoing_idx].set_audio_level(1.0)
                except Exception:
                    pass
        else:
            self._fade_mode = None

    def _finish_crossfade(self, settle: bool = True) -> None:
        incoming = self.layers[self._fade_incoming_idx]
        outgoing = self.layers[self._fade_outgoing_idx]
        incoming.set_visual_opacity(1.0)
        if settle:
            # Normal completion: bring the new cue's sound to full.
            incoming.set_audio_level(1.0)
        # else: chaining straight into another cue — leave the level where the
        # fade left it; the next trigger will freeze/clear this layer anyway.
        outgoing.clear()
        outgoing.set_visual_opacity(0.0)
        outgoing.set_audio_level(0.0)
        self._active_idx = self._fade_incoming_idx
        self._current_cue = self._pending_active_cue
        self._current_index = self._pending_active_index
        self._pending_active_cue = None
        self._pending_active_index = None
        self._fade_mode = None
        self.state_changed.emit("playing")
        if self._current_index is not None:
            self.cue_started.emit(self._current_index)

    def _finish_rollback(self) -> None:
        incoming = self.layers[self._fade_incoming_idx]
        outgoing = self.layers[self._fade_outgoing_idx]
        # The incoming cue is fully rewound — drop it.
        incoming.clear()
        incoming.set_visual_opacity(0.0)
        incoming.set_audio_level(0.0)
        self._pending_active_cue = None
        self._pending_active_index = None
        self._fade_mode = None

        if outgoing.has_content():
            # There was a previous cue underneath — return to it.
            outgoing.resume()  # in case it was frozen (defensive; normally not)
            outgoing.set_visual_opacity(1.0)
            outgoing.set_audio_level(1.0)
            self._active_idx = self._fade_outgoing_idx
            # _current_cue / _current_index still point at that previous cue.
            self.state_changed.emit("playing")
            if self._current_index is not None:
                self.cue_started.emit(self._current_index)
            # Watch the restored cue for end-of-media (video) or no-op (image).
            if self._current_cue is not None:
                self._arm_eom_watch(self._fade_outgoing_idx, self._current_cue.cue_type)
        else:
            # Was fading in from black — return to black.
            self._active_idx = -1
            self._current_cue = None
            self._current_index = None
            self.state_changed.emit("stopped")
            self._disarm_eom_watch()

    def _finish_fadeout(self) -> None:
        # Behind the now-opaque black veil, clear both media layers.
        for layer in self.layers:
            layer.clear()
            layer.set_visual_opacity(0.0)
            layer.set_audio_level(0.0)
        # Leave the backdrop RAISED and fully opaque — that IS the black screen.
        # Do NOT lower it: lowering, then having to raise it again on the next
        # Fade Out, is the operation that fails on Windows after the first time.
        # The next cue's play_cue raises its layer above the backdrop, so the
        # clip still shows normally.
        self.projection.backdrop.setWindowOpacity(1.0)
        self.projection.backdrop.raise_()
        self._active_idx = -1
        self._current_cue = None
        self._current_index = None
        self._pending_active_cue = None
        self._pending_active_index = None
        self._fade_mode = None
        self.state_changed.emit("stopped")
        self._disarm_eom_watch()

    # ---- Shutdown ----------------------------------------------------------
    def shutdown(self) -> None:
        try:
            self._fade_timer.stop()
        except Exception:
            pass
        try:
            self._eom_timer.stop()
        except Exception:
            pass
        try:
            self.sfx.shutdown()
        except Exception:
            pass
        for layer in self.layers:
            try:
                layer.shutdown()
            except Exception:
                pass
