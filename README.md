# Video Soundboard

A lightweight Windows soundboard for video and image cues, built for live
theater. The control panel lives on the laptop screen; cues play on the
projector when you click **Open Projection**. No cursor, no chrome, no UI
ever leaks onto the projection.

---

## What you get

- A modern two-panel control window: **sidebar** with Shows / Show Folder /
  Default Fade / Projection / Grid, and a **main area** with the cue grid and
  top-bar controls.
- A separate **projection window** that you open on demand to the projector.
- Default grid: **8 columns × 4 rows = 32 cues**, configurable up to 12 × 12,
  with an **+ Add Row** button to grow as you need.
- Per-button **label**, **media file**, **loop** (videos), **fade in** (0–10 s),
  **fade out** (0–10 s).
- A sidebar **Default Fade** slider that seeds new buttons; per-button values
  still override.
- Supports **MP4, MOV, AVI, MKV, WMV, M4V, WEBM** for video and
  **JPG, JPEG, PNG, BMP, GIF** for images.
- **STOP** (instant black) and **FADE OUT** (smooth) right in the top bar
  plus **Esc** / **Space** keyboard shortcuts.
- **F11** toggles the projection between fullscreen and windowed at any time.

---

## First-time setup

### Option A — Run the prebuilt VideoSoundboard folder (recommended for the show machine)

1. Unzip `VideoSoundboard` somewhere on the show laptop — for example,
   `C:\Users\Administrator\Documents\VideoSoundboard`.
2. Double-click **`VideoSoundboard.exe`**.

VLC is bundled inside that folder, so nothing else needs to be installed.

#### First launch: Windows SmartScreen & Microsoft Defender

The app is **not code-signed**, so the very first time you run it Windows may
warn you or block it. This is expected for any small unsigned app — it is **not
a virus warning about this app specifically**, just Windows being cautious about
software it hasn't seen signed by a paid certificate. You only have to clear
these once per machine.

**1. "Windows protected your PC" (SmartScreen) when you double-click the .exe**
- Click the small **More info** link in that blue dialog.
- A **Run anyway** button appears — click it. The app starts and won't ask again.

**2. The file is "blocked" because it came from the internet**
If Run anyway doesn't appear, Windows may have flagged the download:
- Best done **before** unzipping: right-click the downloaded **`.zip`** →
  **Properties** → tick **Unblock** at the bottom → **OK**, then unzip. This
  clears the flag on everything inside in one step.
- If you already unzipped, right-click **`VideoSoundboard.exe`** → **Properties**
  → tick **Unblock** → **OK**.

**3. Microsoft Defender (or other antivirus) quarantines or deletes the .exe**
If the app vanishes after extracting, or won't launch at all, an antivirus may
have quarantined it. Add the app's folder as an exclusion:
- Open **Windows Security** → **Virus & threat protection**.
- Under *Virus & threat protection settings*, click **Manage settings**.
- Scroll to **Exclusions** → **Add or remove exclusions** → **Add an exclusion**
  → **Folder**, and pick the whole `VideoSoundboard` folder.
- If it was already quarantined: **Protection history**, find the item, and
  choose **Restore** / **Allow**, then add the exclusion above so it stays.

> Only add an exclusion for a folder you trust and control. Do this on the show
> laptop you own, not on a shared/managed corporate machine without IT's OK.

**Why this happens, and the permanent fix.** Windows trusts apps signed with a
**code-signing certificate**. This app isn't signed, so SmartScreen/Defender
treat it as "unknown publisher." The only way to make these prompts disappear
for everyone, on every machine, is to sign the build with a certificate — those
run roughly **$200–$400/year** from a certificate authority. Until then, the
one-time steps above are the standard workaround. (The steps don't lower your
machine's overall protection — they only tell Windows this one app is OK.)

### Option B — Run from source (development)

1. Install **Python 3.10+** (64-bit): https://www.python.org/downloads/
2. Install **VLC Media Player 64-bit** — easiest way is from a Command Prompt:
   ```
   winget install VideoLAN.VLC
   ```
   Or download from https://www.videolan.org/vlc/
3. From this folder, run:
   ```
   pip install -r requirements.txt
   python soundboard.py
   ```
   …or just double-click `run.bat`.

---

## Workflow at a glance

1. **Launch the app.** Only the control window opens — the projection stays
   hidden until you ask for it.
2. In the sidebar's **Projection** section, pick your projector from the
   **Display** dropdown.
3. Click **Open Projection**. A fullscreen black window appears on the
   projector. The button now says **Close Projection**.
4. Pick a show from the sidebar (or create one with **+ New Show**).
5. Click **Open Clips Folder** and drop your videos/images into it.
6. Turn on **Edit Mode** (top bar) and click each button to assign clips,
   set labels, loop, fade in/out. Turn it off when you're done.
7. **Run the show.** Click buttons to trigger cues. Press **Esc** to cut to
   black, **Space** to fade out, **F11** to toggle the projection between
   fullscreen and windowed.

---

## Selecting the projector display

1. Connect the projector via HDMI. In Windows display settings, set the mode
   to **Extend** (not Duplicate).
2. Launch the app.
3. In the sidebar's **Projection** section, the **Display** dropdown lists
   every connected display with its resolution.
4. Pick the projector — by default the app already selects the last display,
   which is usually the projector when the laptop has its built-in screen as
   display 1.
5. Click **Open Projection** — the fullscreen black window appears on that
   display, with the cursor hidden.
6. If you plug or unplug a display while the app is open, re-open the **Display**
   dropdown to refresh.

> If something goes wrong and the projection lands on the wrong screen, just
> change the dropdown — the projection re-positions automatically as long as
> it's still open.

---

## Building a show

A "show" is a saved board with its own clips and its own button layout.

### Create a show

1. Click **+ New Show** in the sidebar. Type a name (e.g. *Macbeth Tour*).
2. The app creates a folder under `shows\` like this:
   ```
   shows\
     Macbeth Tour\
       clips\          <-- drop your videos and images here
       board.json      <-- saved automatically as you edit
   ```
3. Click **Open Clips Folder** in the sidebar to open `clips\` in Explorer.
4. Drag your `.mp4` / `.jpg` / etc. files into that folder.

### Assign clips to buttons

1. Click **Edit Mode** in the top bar.
2. Click any button to open its editor.
3. In the editor:
   - **Label** — what the operator sees on the button.
   - **Media File** — pick from the dropdown of files in the clips folder.
     If you just added a new file, press the **↻** refresh button next to
     the dropdown. Use **Browse / Import…** to pick a file anywhere on disk
     (the app offers to copy it in for portability). Large files copy in the
     background with a progress bar, so the window stays responsive — and you
     can **Cancel** a copy without leaving a half-written file behind.
   - **Loop** — only meaningful for videos; the clip loops until you trigger
     another cue, STOP, or FADE OUT.
   - **Mute audio** — *video cues only.* Plays the clip with its own
     soundtrack silenced while the picture still fades in and out normally.
     Use it for background-loop footage you want silent without re-editing the
     file. (Not shown for images, which have no audio; SFX buttons never have
     it, since their whole job is to play sound.)
   - **Fade In** — 0–10 seconds. How long this clip fades in when triggered.
   - **Fade Out** — 0–10 seconds. How long this clip fades out when something
     else takes over or you press FADE OUT.
4. Click **OK**. The change is saved immediately.
5. Click **Edit Mode** again to turn it off and go back to live trigger mode.

> The sidebar's **Default Fade** slider only seeds *new* buttons. Existing
> buttons keep whatever they were set to in the dialog.

> Right-click any button at any time for *Edit / Clear / Trigger now*.

### Switching shows

The **Shows** dropdown at the top of the sidebar lists every folder under
`shows\`. Click it to drop down the list (it overlays the window, so it isn't
squished when the window is small), and click a show to load it. Right-click the
dropdown for **Rename**, **Open Folder**, or **Delete** of the selected show.

### Growing the grid

The grid starts at 8 × 4 = 32 cues. Use **+ Add Row** (in the sidebar or below
the grid) to add one row of 8 more. **Grid Size…** (sidebar) lets you set
exact rows × columns up to 12 × 12.

---

## Running a show

- **Edit Mode: OFF.** Every button click triggers its cue.
- **Esc** = instant stop (cuts straight to black).
- **Space** = fade out the current cue using *its* fade-out time, then black.
- **F11** = open the projection if it's closed, or toggle fullscreen if it's open.
- The top-bar **STOP** (red) and **Fade Out** controls do the same thing as
  the keyboard shortcuts — they're big and obvious for the operator.
- The currently-playing cue is highlighted **blue** on the grid so the operator
  always knows what's live.

### Transition behavior

The app uses a **two-layer crossfade**: when you trigger a cue, the next clip
is loaded into a hidden second layer, then its *picture* ramps in on top of the
current one over the cue's fade time, so there's no snap or gap.

For clean audio, the instant you trigger the next cue the **outgoing clip's
current frame is captured to a still and its player is stopped**. Its last frame
stays on screen and dissolves into the new clip (so it still reads as a
cross-fade), but stopping it releases its audio output — so only the new clip's
audio output is open during the fade. (Two live video audio outputs at once is
what garbled the sound on the bundled VLC.) On fast-motion clips you may notice
the outgoing image hold still for the brief fade; on most material it's not
noticeable.

The **audio** follows suit: the stopped clip is silent, and the new clip's sound
eases up smoothly from silence over the fade (no click), arriving with the
picture.

**Two transition styles** (set at launch with `VSB_TRANSITION`):
- `black` (default) — the old clip fades fully out to black (picture **and**
  sound together), then the new clip fades in from black (picture and sound
  together). Fully sequential — the clips never overlap, so there's a short black
  beat between them. This keeps picture and sound perfectly in step, and the new
  clip's brief black startup frame is hidden (it comes up over black), so there's
  no blink. Each clip uses its own fade times: the old fades out over its
  **fade_out** (or, if that's 0, over the new clip's **fade_in**), and the new
  fades in over its **fade_in**.
- `crossfade` — the new clip dissolves in over the old one's last frame; the two
  pictures briefly overlap. To use it: `set VSB_TRANSITION=crossfade` then
  `run.bat`.

| Action | What happens |
|---|---|
| Trigger a cue while nothing is playing | Cue fades in from black over **new.fade_in** seconds. |
| Trigger a cue while a video is playing | **Crossfade** over **new.fade_in** seconds — the old clip freezes and dissolves into the new one; its sound stops and the new clip's eases in. |
| Trigger a cue while an image is showing | Same crossfade behavior over **new.fade_in**. |
| Press **FADE OUT** (Space) | The current cue fades to black over its own **fade_out** seconds. |
| Press **STOP** (Esc) | Instant cut to black. |

**Fade durations**
- `fade_in` = how long the crossfade takes when this button is triggered.
- `fade_out` = how long the manual FADE OUT control takes for this cue.
- Set `fade_in = 0` for a snap cut, on either video or image cues.
- Images crossfade by default just like videos. The original "snap an image"
  behavior is just `fade_in = 0`.

---

## File / folder layout

```
VideoSoundboard\
  VideoSoundboard.exe       <-- launch this (in a built/portable folder)
  libvlc.dll                <-- bundled by build.bat
  libvlccore.dll            <-- bundled by build.bat
  plugins\                  <-- bundled by build.bat
  README.md
  shows\                    <-- created on first run
    Default Show\
      clips\
      board.json
    Your Show\
      clips\
        intro.mp4
        title-card.jpg
      board.json
```

Everything is plain JSON. To copy a show to another machine, copy its folder.
To back up everything, back up `shows\`.

---

## Troubleshooting

**The control panel doesn't appear / appears behind the projection.**
This was fixed in v1.1: the projection no longer auto-opens. If you ever lose
the control window behind the projection, press **F11** twice (toggles the
projection out of fullscreen and gives focus back to the control window) or
**Alt+Tab** to it.

**Projection appears on the wrong screen.**
Pick a different entry in the sidebar's **Display** dropdown. The projection
re-positions immediately while it's open. If your projector isn't listed,
check Windows display settings (set to *Extend*).

**Cursor briefly visible on the projector.**
Click on the laptop window so it regains focus. The projection window hides
its own cursor, but Windows can briefly show one when focus moves across
screens.

**Video stutters or stalls.**
- Use **MP4 / H.264** when you can — it's the safest format for hardware decoding.
- Make sure the laptop is plugged in and on the **High Performance** power plan.
- Avoid network drives — keep clips on the local SSD.
- Close other heavy apps (Chrome with many tabs, Zoom, etc.) before the show.

**Audio stutters/garbles during a video-to-video crossfade.**
This was two VLC audio outputs running at once during the fade. The app now
captures the outgoing clip's last frame and **stops its player** at the start of
a fade, so only the incoming clip's audio output is open — and the video players
default to the `waveout` audio module, which the bundled libVLC 3.0.12 handles
reliably on Windows. If you still hear any issue on a particular machine, you can
tune it at launch without a rebuild (from a Command Prompt, set the variable then
start the app):
- **Try a different audio module** — `set VSB_AOUT=directsound` (or `mmdevice`),
  or `set VSB_AOUT=auto` to let VLC choose. Default is `waveout`.
- **Toggle decoding** — `set VSB_HWDECODE=0` (software) vs `=1` (hardware, the
  default).
- **Lower the fade frame-rate** — `set VSB_FADE_FPS=15` (try 20/15/10).
- **Enlarge the buffer** — `set VSB_FILE_CACHING=600` (milliseconds).

By default the old clip's sound **cuts cleanly** when a dissolve starts (that
clean cut is what keeps the audio garble-free — the old and new sound never play
at once). If you'd prefer the old sound to **fade out** instead, set
`VSB_AUDIO_OUT=0.3` (seconds): the old clip's sound eases down to silence first,
then the new clip starts and fades in. They never overlap (so still no garble),
but the picture dissolve begins that fraction of a second later. Set it back to
`0` for the clean cut.

To make a setting permanent, launch from a shortcut that sets the variable, or
ask for a build with it baked in.

**The picture flashes/blinks once at the start of a crossfade.**
By default the outgoing clip is captured to a still and its player stopped, and
on some hardware stopping + swapping in the still blanks the video for a frame.
Try `set VSB_FREEZE=pause`: this holds the outgoing clip paused on its frame
instead (no stop, no image swap), which doesn't flash. It keeps the clip's audio
output open, so it relies on the default `waveout` module to avoid garble — if
the audio stays clean for you with `VSB_FREEZE=pause`, that's the better setting.
Alternatively, `set VSB_TRANSITION=black` avoids the snapshot entirely (fade
through black instead of a dissolve).

**Audio plays from the wrong device.**
The app uses whatever output Windows has set as default. Switch the default
audio device in Windows sound settings *before* launching the app — for HDMI
audio out of the projector, that's usually the projector itself or the AV receiver.

**A cue button shows "File not found" when triggered.**
The file in the show's `clips\` folder was renamed or deleted. Re-add it, or
edit the button and reassign.

**MOV / AVI clip won't play.**
Some older MOV/AVI files use codecs that need extra plugins. Convert the
clip to MP4/H.264 with HandBrake (free).

**App won't start; says "Failed to load VLC".**
You're running source / dev without VLC installed. Either install VLC 64-bit
(`winget install VideoLAN.VLC`) or use the prebuilt `VideoSoundboard.exe`
folder which already has VLC bundled.

**Windows blocks the app, or it disappears after unzipping (SmartScreen /
Defender).**
The app is unsigned, so Windows is cautious about it the first time. See
**First launch: Windows SmartScreen & Microsoft Defender** under First-time
setup: click **More info → Run anyway** on the SmartScreen prompt, **Unblock**
the file in its Properties, and if antivirus quarantines it, add the
`VideoSoundboard` folder as an exclusion. The permanent fix is a paid
code-signing certificate.

---

## Pre-show checklist

1. ☑ Projector connected, Windows set to **Extend**.
2. ☑ Default Windows audio device set correctly.
3. ☑ Power plan = **High Performance**, laptop plugged in.
4. ☑ Launch app, pick the projector in the **Display** dropdown.
5. ☑ Click **Open Projection** — confirm fullscreen black appears on the projector.
6. ☑ Run every cue once in order with **STOP** between them. Watch for any
     "File not found" dialogs.
7. ☑ Test **Fade Out** (Space) and **STOP** (Esc).
8. ☑ Close all other apps.

---

## Building a fresh portable folder (for the developer)

1. Install Python 3.10+ (64-bit) and VLC 64-bit on the dev machine.
2. From this folder, double-click **`build.bat`**.
3. The output is in `dist\VideoSoundboard\`. Zip and ship the whole folder.

---

## `board.json` format (advanced)

Each show's `board.json` is human-readable. You can hand-edit it, then
reload the show in the app:

```json
{
  "name": "Macbeth Tour",
  "grid_rows": 4,
  "grid_cols": 8,
  "global_fade": 1.0,
  "buttons": [
    {
      "label": "Opening Storm",
      "file": "storm.mp4",
      "type": "video",
      "loop": false,
      "fade_in": 1.5,
      "fade_out": 2.0
    },
    {
      "label": "Title Card",
      "file": "title.jpg",
      "type": "image",
      "loop": false,
      "fade_in": 0.0,
      "fade_out": 0.0
    }
  ]
}
```

`file` is just the filename, relative to that show's `clips\` folder. The
app pads / trims the `buttons` array to match `grid_rows * grid_cols` on load.
