# Hand DJ 🎵✋💡

Control your music AND your Govee smart light strip with hand gestures through your webcam. Left hand runs the music, right hand runs the lights.

## Gestures

| Gesture | Hand | Action |
|---|---|---|
| ✋ Open palm | either | Play / pause |
| ✊ Fist + flick right | either | Next track |
| ✊ Fist + flick left | either | Previous track |
| ✌️ V sign held ~1 sec | either | **Freeze / unfreeze** all gestures |
| 🤏 Pinch + move up/down | **left** | Volume |
| 🤏 Pinch + move up/down | **right** | Light brightness |
| 🤟 Three fingers | **right** | Light on / off |

**Freeze mode** is for dancing: hold a V sign about a second until the red FROZEN banner appears, boogie freely, then hold the V again to unlock. A progress bar shows the hold filling up.

**Swipes**: make a fist first ("grab" the track), then flick it sideways like you're throwing it away. Deliberate and fast — slow drifts won't trigger.

## Setup

Requires Python 3.9–3.12.

```bash
python3.12 -m venv venv
source venv/bin/activate        # (Windows: venv\Scripts\activate)
pip install -r requirements.txt
```

Note: mediapipe is pinned to 0.10.21 — newer versions removed the API this project uses.

## Light setup (Govee H617C, Bluetooth-only)

Your H617C has no WiFi chip, so it never shows up in Govee's cloud API — that's expected. This project talks to it directly over Bluetooth instead, no API key needed.

1. Make sure the light is powered on.
2. Close the Govee Home app on your phone (or turn its Bluetooth off) — only one device can hold the connection at a time.
3. Turn on your Mac's Bluetooth.
4. Test it standalone first:
   ```bash
   python lights_control.py --scan       # lists nearby BLE devices
   python lights_control.py --toggle     # should flip the light
   python lights_control.py --brightness 40
   ```

If `--scan` shows your light under a different name than "H617C", point at it:
```bash
export GOVEE_BLE_NAME="whatever --scan showed"
```

**Heads-up:** this Bluetooth protocol was reverse-engineered by the Govee community, not published officially, so it's not guaranteed on every firmware. Power toggling is the most reliable command — test that first. If brightness seems off (barely changes, or jumps straight to full), try:
```bash
export GOVEE_BLE_BRIGHTNESS_SCALE=254
```

## Run it

```bash
python hand_dj.py --demo      # safe: prints actions only
python hand_dj.py             # real control
python hand_dj.py --camera 1  # if the wrong camera opens
```

Each detected hand gets an **L** or **R** label on screen. If the labels are swapped (volume on the wrong hand), open `hand_dj.py` and set `SWAP_HANDEDNESS = True`.

Verify all gesture logic without a camera:
```bash
python test_gestures.py
```

## macOS permissions

System Settings → Privacy & Security:
- **Camera** → allow Terminal
- **Accessibility** → click **+**, add Terminal from Applications/Utilities (lets it press media keys)
- **Bluetooth** → allow Terminal, if prompted

Quit and reopen Terminal after changing permissions.

## Tuning

All in `hand_dj.py`:
- `FREEZE_HOLD_FRAMES` — how long the V must be held to lock/unlock
- `SWIPE_MIN_DISTANCE` / `SWIPE_MAX_DURATION` — how big and fast a swipe must be
- `BRIGHTNESS_SENSITIVITY` — light dimming speed per hand movement
- `HOLD_FRAMES`, `ACTION_COOLDOWN`, `VOLUME_STEP` — as before

And in `gestures.py`: `EXTENDED_RATIO`, `PINCH_THRESHOLD` for pose strictness.

## How it works

1. MediaPipe tracks up to two hands and labels each Left/Right.
2. `gestures.py` classifies poses per hand, a `SwipeDetector` watches wrist motion over time for flicks, and a `HoldToToggle` powers the freeze gesture.
3. `music_control.py` presses OS media keys. `lights_control.py` connects directly over Bluetooth Low Energy and writes raw command packets to the light's GATT characteristic, with a background thread throttling brightness updates.

## Ideas to extend it

- Right-hand swipe = change light **color** (needs a color command packet, similar structure to brightness)
- MIDI output (`mido` + virtual port) to control real DJ software
- Beat detection so lights pulse with the music automatically
