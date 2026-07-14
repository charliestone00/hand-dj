"""Turn raw hand landmarks into named gestures.

This module deliberately has NO camera or MediaPipe imports. It only
needs a list of 21 (x, y) points, which means all of the logic here
can be unit tested without any hardware (see test_gestures.py).

MediaPipe hand landmark index reference:
    0            wrist
    1,  2,  3,  4    thumb   (4 = tip)
    5,  6,  7,  8    index   (5 = knuckle, 6 = middle joint, 8 = tip)
    9, 10, 11, 12    middle
   13, 14, 15, 16    ring
   17, 18, 19, 20    pinky

Coordinates are normalised: x and y go from 0.0 to 1.0, with y
increasing DOWNWARD (image convention).
"""

import math
from collections import deque
from enum import Enum, auto

# --- Landmark indices we care about -----------------------------------
WRIST = 0
THUMB_TIP = 4
INDEX_MCP = 5
INDEX_PIP, INDEX_TIP = 6, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP = 9, 10, 12
RING_PIP, RING_TIP = 14, 16
PINKY_PIP, PINKY_TIP = 18, 20

# --- Tunable thresholds ------------------------------------------------
# How much further from the wrist a fingertip must be, compared to that
# finger's middle joint, to count as "extended". Raise this if fingers
# read as extended too easily; lower it if they never do.
EXTENDED_RATIO = 1.15

# Thumb-to-index distance (normalised by hand size) below which the
# hand counts as pinching.
PINCH_THRESHOLD = 0.30

# Thumb-tip distance from the index knuckle (normalised) above which
# the thumb counts as extended (thumbs-up).
THUMB_EXTENDED_RATIO = 0.6


class Gesture(Enum):
    """Every pose the app can recognise."""

    NONE = auto()           # no hand, or nothing recognisable
    FIST = auto()           # all fingers folded (neutral / "clutch")
    OPEN_PALM = auto()      # four fingers extended   -> play / pause
    TWO_FINGERS = auto()    # index + middle (a "V")  -> next track
    THREE_FINGERS = auto()  # index + middle + ring   -> previous track
    PINCH = auto()          # thumb touches index tip -> volume mode
    THUMB_ONLY = auto()     # thumbs-up, other fingers folded
    INDEX_ONLY = auto()     # pointing, other fingers folded
    MIDDLE_ONLY = auto()    # middle finger up, others folded
    RING_ONLY = auto()      # ring finger up, others folded
    PINKY_ONLY = auto()     # pinky up, others folded


def _distance(point_a, point_b):
    """Euclidean distance between two (x, y) points."""
    return math.hypot(point_a[0] - point_b[0], point_a[1] - point_b[1])


def hand_size(landmarks):
    """Rough scale of the hand: wrist to middle-finger knuckle.

    Every other distance gets divided by this, so gestures behave the
    same whether the hand is close to the camera or far away.
    """
    size = _distance(landmarks[WRIST], landmarks[MIDDLE_MCP])
    return size if size > 1e-6 else 1e-6


def fingers_extended(landmarks):
    """Return [index, middle, ring, pinky] as True/False.

    A finger counts as extended when its tip is meaningfully further
    from the wrist than its middle joint (PIP). Comparing distances
    (instead of raw y coordinates) keeps this working even when the
    hand is tilted or sideways.

    The thumb is intentionally ignored here: it is unreliable to
    classify and none of our gestures need it.
    """
    wrist = landmarks[WRIST]
    finger_joints = [
        (INDEX_PIP, INDEX_TIP),
        (MIDDLE_PIP, MIDDLE_TIP),
        (RING_PIP, RING_TIP),
        (PINKY_PIP, PINKY_TIP),
    ]

    extended = []
    for pip_index, tip_index in finger_joints:
        tip_distance = _distance(landmarks[tip_index], wrist)
        pip_distance = _distance(landmarks[pip_index], wrist)
        extended.append(tip_distance > pip_distance * EXTENDED_RATIO)
    return extended


def thumb_extended(landmarks):
    reach = _distance(landmarks[THUMB_TIP], landmarks[INDEX_MCP])
    return reach / hand_size(landmarks) > THUMB_EXTENDED_RATIO


def pinch_strength(landmarks):
    """How far apart the thumb and index tips are.

    Returns a normalised value: ~0.0 means touching, ~1.0+ means fully
    spread apart. Lower = stronger pinch.
    """
    tip_gap = _distance(landmarks[THUMB_TIP], landmarks[INDEX_TIP])
    return tip_gap / hand_size(landmarks)


def pinch_midpoint_y(landmarks):
    """Vertical position of the pinch point (0.0 = top of frame)."""
    return (landmarks[THUMB_TIP][1] + landmarks[INDEX_TIP][1]) / 2


def detect_gesture(landmarks):
    """Classify one frame of landmarks into a Gesture.

    Expects a list of 21 (x, y) tuples. Returns Gesture.NONE for
    anything it cannot confidently recognise.
    """
    if not landmarks or len(landmarks) < 21:
        return Gesture.NONE

    index_up, middle_up, ring_up, pinky_up = fingers_extended(landmarks)

    # Pinch is checked first because the index finger is "busy" during
    # a pinch and would confuse the finger counting below. Requiring at
    # least one other finger up distinguishes a pinch from a fist
    # (where the thumb also ends up near the index tip).
    is_pinching = pinch_strength(landmarks) < PINCH_THRESHOLD
    if is_pinching and (middle_up or ring_up or pinky_up):
        return Gesture.PINCH

    extended_count = sum([index_up, middle_up, ring_up, pinky_up])

    if extended_count == 0:
        if thumb_extended(landmarks):
            return Gesture.THUMB_ONLY
        return Gesture.FIST
    if extended_count == 4:
        return Gesture.OPEN_PALM
    if index_up and middle_up and not ring_up and not pinky_up:
        return Gesture.TWO_FINGERS
    if index_up and middle_up and ring_up and not pinky_up:
        return Gesture.THREE_FINGERS
    if extended_count == 1:
        if index_up:
            return Gesture.INDEX_ONLY
        if middle_up:
            return Gesture.MIDDLE_ONLY
        if ring_up:
            return Gesture.RING_ONLY
        return Gesture.PINKY_ONLY

    return Gesture.NONE


class GestureStabilizer:
    """Debounces the raw per-frame gesture classification.

    Hand tracking jitters: a single wobbly frame should not skip a
    track. A gesture only becomes the "stable" gesture after it has
    been seen for `hold_frames` frames in a row (about 0.2 seconds at
    30 fps with the default).
    """

    def __init__(self, hold_frames=6):
        self.hold_frames = hold_frames
        self._candidate = Gesture.NONE
        self._streak = 0
        self.stable = Gesture.NONE

    def update(self, gesture):
        """Feed in this frame's raw gesture; get back the stable one."""
        if gesture == self._candidate:
            self._streak += 1
        else:
            self._candidate = gesture
            self._streak = 1

        if self._streak >= self.hold_frames:
            self.stable = self._candidate
        return self.stable


class SwipeDetector:
    """Detects fast horizontal hand movements (swipes).

    Feed it the wrist position every frame. It only accumulates motion
    while the hand is holding the "gate" pose (a fist by default), so
    you "grab" the track with a fist and flick it left or right.

    Returns "left", "right", or None from each update() call.
    """

    def __init__(self, min_distance=0.22, max_duration=0.45,
                 gate=Gesture.FIST):
        self.min_distance = min_distance    # fraction of frame width
        self.max_duration = max_duration    # seconds
        self.gate = gate
        self._history = deque()             # (timestamp, x, y) samples

    def update(self, timestamp, x, y, gesture):
        """Record one frame of motion; report a swipe if one completed."""
        if gesture == self.gate:
            self._history.append((timestamp, x, y))
        elif gesture == Gesture.NONE and self._history:
            # Fast flicks blur the image and tracking briefly drops.
            # Keep the motion history through the blip.
            return None
        else:
            self._history.clear()
            return None

        # Keep only recent samples inside the time window.
        while self._history and (timestamp - self._history[0][0]
                                 > self.max_duration):
            self._history.popleft()

        start_time, start_x, start_y = self._history[0]
        travelled_x = x - start_x
        travelled_y = y - start_y

        moved_far_enough = abs(travelled_x) >= self.min_distance
        mostly_horizontal = abs(travelled_x) > abs(travelled_y) * 1.5

        if moved_far_enough and mostly_horizontal:
            self._history.clear()  # don't fire twice on the same motion
            return "right" if travelled_x > 0 else "left"
        return None


class HoldToToggle:
    """Fires once when a condition has been held for enough frames.

    Used for the freeze/unfreeze gesture: holding a V sign for about
    a second flips the lock, and it will not flip again until the
    gesture is released and held again. `progress` (0.0 to 1.0) is
    handy for drawing a "hold to lock..." bar on screen.
    """

    def __init__(self, frames_required=25):
        self.frames_required = frames_required
        self._held_frames = 0
        self._already_fired = False

    def update(self, is_active):
        """Feed True while the gesture is held. Returns True once."""
        if not is_active:
            self._held_frames = 0
            self._already_fired = False
            return False

        self._held_frames += 1
        if self._held_frames >= self.frames_required and not self._already_fired:
            self._already_fired = True
            return True
        return False

    @property
    def progress(self):
        """How close the hold is to firing, from 0.0 to 1.0."""
        return min(self._held_frames / self.frames_required, 1.0)
