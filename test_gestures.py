"""Tests for gestures.py using synthetic hand landmarks.

Run with:  python test_gestures.py

No camera or libraries needed - these build fake 21-point hands and
check that they classify correctly.
"""

from gestures import (
    Gesture,
    GestureStabilizer,
    detect_gesture,
    pinch_strength,
)

# X positions for each finger column in the fake hand (upright pose).
FINGER_X = {"index": 0.42, "middle": 0.48, "ring": 0.54, "pinky": 0.60}
PIP_Y = 0.52       # middle joint height for every finger
TIP_UP_Y = 0.33    # fingertip height when extended
TIP_DOWN_Y = 0.78  # fingertip height when folded (curled near palm)


def make_hand(index_up, middle_up, ring_up, pinky_up, pinching=False):
    """Build a fake upright hand as 21 (x, y) points.

    Only the landmarks the gesture logic reads are placed carefully;
    the rest get harmless filler positions.
    """
    points = [(0.5, 0.75)] * 21
    points[0] = (0.5, 0.9)   # wrist
    points[9] = (0.5, 0.6)   # middle knuckle (sets hand size = 0.3)

    fingers = [
        ("index", index_up, 6, 8),
        ("middle", middle_up, 10, 12),
        ("ring", ring_up, 14, 16),
        ("pinky", pinky_up, 18, 20),
    ]
    for name, is_up, pip_i, tip_i in fingers:
        x = FINGER_X[name]
        points[pip_i] = (x, PIP_Y)
        points[tip_i] = (x, TIP_UP_Y if is_up else TIP_DOWN_Y)

    if pinching:
        # Thumb and index tips meet away from the palm.
        points[8] = (0.42, 0.45)
        points[4] = (0.43, 0.46)
    else:
        # Thumb resting off to the side.
        points[4] = (0.30, 0.70)

    return points


def check(label, actual, expected):
    status = "PASS" if actual == expected else "FAIL"
    print(f"[{status}] {label}: got {actual}, expected {expected}")
    return actual == expected


def run_tests():
    results = []

    results.append(check(
        "open palm -> OPEN_PALM",
        detect_gesture(make_hand(True, True, True, True)),
        Gesture.OPEN_PALM,
    ))
    results.append(check(
        "fist -> FIST",
        detect_gesture(make_hand(False, False, False, False)),
        Gesture.FIST,
    ))
    results.append(check(
        "V sign -> TWO_FINGERS",
        detect_gesture(make_hand(True, True, False, False)),
        Gesture.TWO_FINGERS,
    ))
    results.append(check(
        "three fingers -> THREE_FINGERS",
        detect_gesture(make_hand(True, True, True, False)),
        Gesture.THREE_FINGERS,
    ))
    results.append(check(
        "pinch with fingers relaxed up -> PINCH",
        detect_gesture(make_hand(False, True, True, True, pinching=True)),
        Gesture.PINCH,
    ))
    results.append(check(
        "no landmarks -> NONE",
        detect_gesture(None),
        Gesture.NONE,
    ))

    # A pinch should read as a much smaller strength than an open hand.
    open_strength = pinch_strength(make_hand(True, True, True, True))
    pinch = pinch_strength(make_hand(False, True, True, True, pinching=True))
    results.append(check(
        "pinch strength far below open-hand strength",
        pinch < 0.3 < open_strength,
        True,
    ))

    # Stabilizer: gesture becomes stable only after hold_frames frames.
    stabilizer = GestureStabilizer(hold_frames=3)
    stabilizer.update(Gesture.OPEN_PALM)
    early = stabilizer.update(Gesture.OPEN_PALM)
    settled = stabilizer.update(Gesture.OPEN_PALM)
    results.append(check(
        "stabilizer waits for hold_frames",
        (early, settled),
        (Gesture.NONE, Gesture.OPEN_PALM),
    ))

    # A single flicker frame must not change the stable gesture.
    flicker = stabilizer.update(Gesture.FIST)
    results.append(check(
        "single flicker frame ignored",
        flicker,
        Gesture.OPEN_PALM,
    ))

    passed = sum(results)
    print(f"\n{passed}/{len(results)} tests passed")
    return passed == len(results)


# (main entry point is at the bottom of the file)


def run_motion_tests():
    """Tests for the swipe detector and hold-to-toggle added later."""
    from gestures import HoldToToggle, SwipeDetector

    results = []

    # A fast fist-flick to the right should read as a right swipe.
    swiper = SwipeDetector(min_distance=0.22, max_duration=0.45)
    outcome = None
    for step in range(10):
        t = step * 0.03                    # 30 fps
        x = 0.3 + step * 0.035             # moves 0.315 in 0.27s
        fired = swiper.update(t, x, 0.5, Gesture.FIST)
        outcome = fired or outcome
    results.append(check("fast fist flick right -> 'right'",
                         outcome, "right"))

    # The same motion with an open palm must NOT swipe (wrong pose).
    swiper = SwipeDetector()
    outcome = None
    for step in range(10):
        fired = swiper.update(step * 0.03, 0.3 + step * 0.035, 0.5,
                              Gesture.OPEN_PALM)
        outcome = fired or outcome
    results.append(check("palm movement never swipes", outcome, None))

    # Slow drifting should never trigger (too slow for the window).
    swiper = SwipeDetector()
    outcome = None
    for step in range(40):
        fired = swiper.update(step * 0.03, 0.3 + step * 0.005, 0.5,
                              Gesture.FIST)
        outcome = fired or outcome
    results.append(check("slow drift never swipes", outcome, None))

    # Diagonal movement (more vertical than horizontal) is rejected.
    swiper = SwipeDetector()
    outcome = None
    for step in range(10):
        fired = swiper.update(step * 0.03, 0.3 + step * 0.035,
                              0.2 + step * 0.04, Gesture.FIST)
        outcome = fired or outcome
    results.append(check("diagonal movement rejected", outcome, None))

    # Hold-to-toggle fires exactly once, only after enough frames.
    hold = HoldToToggle(frames_required=5)
    fired_frames = [hold.update(True) for _ in range(8)]
    results.append(check("hold fires exactly once at frame 5",
                         (fired_frames.count(True),
                          fired_frames.index(True)),
                         (1, 4)))

    # After releasing, it can fire again.
    hold.update(False)
    refired = [hold.update(True) for _ in range(5)].count(True)
    results.append(check("hold can fire again after release",
                         refired, 1))

    passed = sum(results)
    print(f"\nMotion tests: {passed}/{len(results)} passed")
    return passed == len(results)




if __name__ == "__main__":
    pose_ok = run_tests()
    motion_ok = run_motion_tests()
    raise SystemExit(0 if (pose_ok and motion_ok) else 1)
