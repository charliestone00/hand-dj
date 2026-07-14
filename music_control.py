"""Send media commands to the operating system.

Uses pynput to "press" the same keys a keyboard's media buttons send
(play/pause, next, previous, volume up/down). This means the gestures
control whatever app is currently playing audio: Spotify, a browser
tab with YouTube, Apple Music, VLC, and so on.

If pynput is missing or cannot start (for example on a machine with
no display server), the controller falls back to demo mode and simply
prints each action instead.
"""


class MusicController:
    """Translates named actions into media key presses."""

    def __init__(self, demo_mode=False):
        """Set up key control, or fall back to printing actions.

        Pass demo_mode=True to test gestures without actually
        touching your music player.
        """
        self.demo_mode = demo_mode
        self._keyboard = None
        self._keys = {}

        if not self.demo_mode:
            try:
                from pynput.keyboard import Controller, Key

                self._keyboard = Controller()
                self._keys = {
                    "play/pause": Key.media_play_pause,
                    "next track": Key.media_next,
                    "previous track": Key.media_previous,
                    "volume up": Key.media_volume_up,
                    "volume down": Key.media_volume_down,
                }
            except Exception as error:
                print(f"[music] Could not set up media keys ({error}).")
                print("[music] Falling back to demo mode (printing only).")
                self.demo_mode = True

    def _press(self, action_name):
        """Tap a single media key, or print it in demo mode."""
        if self.demo_mode:
            print(f"[music] {action_name}")
            return
        key = self._keys[action_name]
        self._keyboard.press(key)
        self._keyboard.release(key)

    def play_pause(self):
        """Toggle play/pause on the active player."""
        self._press("play/pause")

    def next_track(self):
        """Skip to the next track."""
        self._press("next track")

    def previous_track(self):
        """Go back to the previous track."""
        self._press("previous track")

    def volume_up(self):
        """Nudge the system volume up one step."""
        self._press("volume up")

    def volume_down(self):
        """Nudge the system volume down one step."""
        self._press("volume down")
