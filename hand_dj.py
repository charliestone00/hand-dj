"""Hand DJ - control music AND lights with hand gestures via webcam.

Gesture map
-----------
  EITHER HAND
    Open palm                      play / pause
    Fist + flick left / right      previous / next track
    V sign held ~1 second          freeze / unfreeze all gestures
                                   (so you can dance!)
  LEFT HAND
    Pinch + move up / down         volume
  RIGHT HAND
    Pinch + move up / down         light brightness (Govee)
    Three fingers                  lights on / off (Govee)

Usage
-----
  python hand_dj.py             # the real thing
  python hand_dj.py --demo      # print actions instead (safe testing)
  python hand_dj.py --camera 1  # pick a different webcam

Press 'q' in the video window to quit.
"""

import argparse
import sys
import time

from gestures import (
    Gesture,
    GestureStabilizer,
    HoldToToggle,
    SwipeDetector,
    detect_gesture,
    pinch_midpoint_y,
)
from lights_control import GoveeLights
from music_control import MusicController

# --- Tunable behaviour -------------------------------------------------
ACTION_COOLDOWN = 1.0        # seconds between discrete actions
VOLUME_STEP = 0.045          # hand travel per volume tick (fraction)
HOLD_FRAMES = 6              # frames before a pose counts (jitter filter)
FREEZE_HOLD_FRAMES = 25      # ~1s of V sign to lock/unlock
SWIPE_MIN_DISTANCE = 0.15
SWIPE_MAX_DURATION = 0.60
BRIGHTNESS_SENSITIVITY = 220 # brightness points per full-frame hand travel

# MediaPipe labels hands assuming a mirrored (selfie) image, which is
# what we feed it. If your on-screen L/R labels are backwards anyway,
# flip this to True.
SWAP_HANDEDNESS = False

WRIST = 0
HANDS = ("Left", "Right")

# One color per raised finger on the right hand.
RIGHT_HAND_COLORS = {
    Gesture.THUMB_ONLY: ("Red", (255, 0, 0)),
    Gesture.INDEX_ONLY: ("Orange", (255, 80, 0)),
    Gesture.MIDDLE_ONLY: ("Yellow", (255, 200, 0)),
    Gesture.RING_ONLY: ("Green", (0, 255, 0)),
    Gesture.PINKY_ONLY: ("Blue", (0, 0, 255)),
}
LEFT_PURPLE = (140, 0, 255)


def open_camera(camera_index):
    """Open the webcam or exit with a friendly message."""
    import cv2

    capture = cv2.VideoCapture(camera_index)
    if not capture.isOpened():
        sys.exit(
            f"Could not open camera {camera_index}. "
            "Try --camera 1 (or 0/2), and check camera permissions."
        )
    return capture


def draw_bar(frame, cv2, side, fraction, label, colour):
    """Draw a vertical level bar on the left or right edge."""
    height, width = frame.shape[:2]
    top, bottom = 90, height - 50
    x = 20 if side == "left" else width - 40
    fill_y = int(bottom - fraction * (bottom - top))
    cv2.rectangle(frame, (x, top), (x + 20, bottom), (255, 255, 255), 2)
    cv2.rectangle(frame, (x + 2, fill_y), (x + 18, bottom), colour, -1)
    cv2.putText(frame, label, (x - 5, top - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 2)


def draw_overlay(frame, cv2, frozen, freeze_progress, last_action,
                 stable, volume_fraction, brightness):
    """Status text, freeze banner, and level bars."""
    height, width = frame.shape[:2]

    left = stable["Left"].name.replace("_", " ").title()
    right = stable["Right"].name.replace("_", " ").title()
    cv2.putText(frame, f"L: {left}   R: {right}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    cv2.putText(frame, f"Last: {last_action}", (10, 60),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 0), 2)
    cv2.putText(frame, "q = quit", (10, height - 15),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)

    # Progress bar while the V sign is being held.
    if 0 < freeze_progress < 1:
        text = "Unlocking..." if frozen else "Locking..."
        cv2.putText(frame, text, (10, 90),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2)
        cv2.rectangle(frame, (10, 100), (210, 112), (255, 255, 255), 1)
        cv2.rectangle(frame, (10, 100),
                      (10 + int(200 * freeze_progress), 112),
                      (0, 165, 255), -1)

    # Big unmissable banner while frozen.
    if frozen:
        cv2.rectangle(frame, (0, 0), (width, 45), (0, 0, 200), -1)
        cv2.putText(frame, "FROZEN - hold V sign ~1s to unlock",
                    (int(width / 2) - 230, 32),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)

    if volume_fraction is not None:
        draw_bar(frame, cv2, "left", volume_fraction, "VOL",
                 (255, 200, 0))
    if brightness is not None:
        draw_bar(frame, cv2, "right", brightness / 100, "LIGHT",
                 (0, 200, 255))
        cv2.putText(frame, f"{int(brightness)}%",
                    (frame.shape[1] - 55, frame.shape[0] - 25),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 255), 2)


def main():
    parser = argparse.ArgumentParser(description="Gesture music control")
    parser.add_argument("--camera", type=int, default=0,
                        help="webcam index (default 0)")
    parser.add_argument("--demo", action="store_true",
                        help="print actions instead of doing them")
    args = parser.parse_args()

    try:
        import cv2
        import mediapipe as mp
    except ImportError as error:
        sys.exit(
            f"Missing dependency: {error.name}.\n"
            "Install everything with:  pip install -r requirements.txt"
        )

    music = MusicController(demo_mode=args.demo)
    lights = GoveeLights(demo_mode=args.demo)

    mp_hands = mp.solutions.hands
    mp_drawing = mp.solutions.drawing_utils
    hands = mp_hands.Hands(
        max_num_hands=2,
        model_complexity=1,
        min_detection_confidence=0.6,
        min_tracking_confidence=0.6,
    )

    stabilizers = {side: GestureStabilizer(HOLD_FRAMES) for side in HANDS}
    swipers = {side: SwipeDetector(SWIPE_MIN_DISTANCE,
                                   SWIPE_MAX_DURATION) for side in HANDS}
    freeze_hold = HoldToToggle(FREEZE_HOLD_FRAMES)

    frozen = False
    previous_stable = {side: Gesture.NONE for side in HANDS}
    last_action_time = 0.0
    last_action_label = "-"
    volume_anchor_y = None       # left-hand pinch anchor
    brightness_prev_y = None     # right-hand pinch previous position

    capture = open_camera(args.camera)
    print("Hand DJ running. Hold a V sign ~1s to freeze/unfreeze. "
          "Press q in the video window to quit.")

    try:
        while True:
            frame_ok, frame = capture.read()
            if not frame_ok:
                print("Camera frame not received; stopping.")
                break

            frame = cv2.flip(frame, 1)  # mirror view
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            result = hands.process(rgb_frame)

            # ----- Collect landmarks per physical hand ---------------
            detected = {}
            if result.multi_hand_landmarks and result.multi_handedness:
                pairs = zip(result.multi_hand_landmarks,
                            result.multi_handedness)
                for hand_landmarks, handedness in pairs:
                    label = handedness.classification[0].label
                    if SWAP_HANDEDNESS:
                        label = "Right" if label == "Left" else "Left"
                    if label in detected:
                        continue  # ignore a duplicate label
                    points = [(p.x, p.y) for p in hand_landmarks.landmark]
                    detected[label] = points
                    mp_drawing.draw_landmarks(frame, hand_landmarks,
                                              mp_hands.HAND_CONNECTIONS)
                    wrist_px = (int(points[WRIST][0] * frame.shape[1]),
                                int(points[WRIST][1] * frame.shape[0]) + 25)
                    cv2.putText(frame, label[0], wrist_px,
                                cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                                (255, 0, 255), 2)

            stable = {}
            for side in HANDS:
                raw = detect_gesture(detected.get(side))
                stable[side] = stabilizers[side].update(raw)

            now = time.time()

            # ----- Freeze toggle works even while frozen --------------
            v_held = (stable["Left"] == Gesture.TWO_FINGERS
                      or stable["Right"] == Gesture.TWO_FINGERS)
            if freeze_hold.update(v_held):
                frozen = not frozen
                last_action_label = "LOCKED" if frozen else "Unlocked"
                volume_anchor_y = None
                brightness_prev_y = None

            volume_fraction = None
            brightness_display = None

            if not frozen:
                # ----- Discrete actions on pose transitions ----------
                for side in HANDS:
                    changed = stable[side] != previous_stable[side]
                    cooled = (now - last_action_time) >= ACTION_COOLDOWN
                    if not (changed and cooled):
                        continue
                    if stable[side] == Gesture.OPEN_PALM:
                        music.play_pause()
                        last_action_label = "Play / Pause"
                        last_action_time = now
                    elif (side == "Right"
                          and stable[side] == Gesture.THREE_FINGERS):
                        lights.toggle_power()
                        last_action_label = "Lights on/off"
                        last_action_time = now
                    elif (side == "Right"
                          and stable[side] in RIGHT_HAND_COLORS):
                        name, rgb = RIGHT_HAND_COLORS[stable[side]]
                        lights.set_color(*rgb)
                        last_action_label = f"Light: {name}"
                        last_action_time = now
                    elif (side == "Left"
                          and stable[side] == Gesture.THUMB_ONLY):
                        lights.set_color(*LEFT_PURPLE)
                        last_action_label = "Light: Purple"
                        last_action_time = now
                    elif (side == "Left"
                          and stable[side] == Gesture.MIDDLE_ONLY):
                        lights.toggle_color_cycle()
                        last_action_label = "Color cycle"
                        last_action_time = now

                # ----- Swipes: fist + horizontal flick ----------------
                for side in HANDS:
                    if side not in detected:
                        swipers[side].update(now, 0, 0, Gesture.NONE)
                        continue
                    wrist_x, wrist_y = detected[side][WRIST]
                    direction = swipers[side].update(
                        now, wrist_x, wrist_y, stable[side])
                    if direction and (now - last_action_time
                                      >= ACTION_COOLDOWN):
                        if direction == "right":
                            music.next_track()
                            last_action_label = "Next track  >>"
                        else:
                            music.previous_track()
                            last_action_label = "<<  Previous track"
                        last_action_time = now

                # ----- LEFT pinch = volume ----------------------------
                if stable["Left"] == Gesture.PINCH and "Left" in detected:
                    hand_y = pinch_midpoint_y(detected["Left"])
                    if volume_anchor_y is None:
                        volume_anchor_y = hand_y
                    while volume_anchor_y - hand_y > VOLUME_STEP:
                        music.volume_up()
                        last_action_label = "Volume up"
                        volume_anchor_y -= VOLUME_STEP
                    while hand_y - volume_anchor_y > VOLUME_STEP:
                        music.volume_down()
                        last_action_label = "Volume down"
                        volume_anchor_y += VOLUME_STEP
                    volume_fraction = 1 - hand_y
                else:
                    volume_anchor_y = None

                # ----- RIGHT pinch = light brightness -----------------
                if stable["Right"] == Gesture.PINCH and "Right" in detected:
                    hand_y = pinch_midpoint_y(detected["Right"])
                    if brightness_prev_y is not None:
                        moved_up = brightness_prev_y - hand_y
                        new_value = (lights.brightness
                                     + moved_up * BRIGHTNESS_SENSITIVITY)
                        lights.set_brightness(new_value)
                        last_action_label = "Light brightness"
                    brightness_prev_y = hand_y
                    brightness_display = lights.brightness
                else:
                    brightness_prev_y = None

            previous_stable = dict(stable)

            draw_overlay(frame, cv2, frozen, freeze_hold.progress,
                         last_action_label, stable, volume_fraction,
                         brightness_display)
            cv2.imshow("Hand DJ  (q to quit)", frame)

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    finally:
        capture.release()
        cv2.destroyAllWindows()
        hands.close()
        lights.disconnect()


if __name__ == "__main__":
    main()
