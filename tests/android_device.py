"""Run on a clean Android emulator after starting the SonicAM APK."""
import argparse
import os
import re
import subprocess
import time
from xml.etree import ElementTree as ET

PACKAGE = os.environ["PACKAGE"]
WINDOW = "/sdcard/sonicam-test.xml"


def adb(*args):
    return subprocess.check_output(["adb", *args], text=True, timeout=15).strip()


def read_screen():
    """Read fresh accessibility labels, ignoring the lock screen and system UI."""
    status = adb("shell", "uiautomator", "dump", WINDOW)
    if "dumped" not in status:
        return {}
    root = ET.fromstring(adb("exec-out", "cat", WINDOW))
    points = {}
    for node in root.iter("node"):
        if node.get("package") != PACKAGE:
            continue
        label = (node.get("text") or node.get("content-desc") or "").strip()
        if not label:
            continue
        x1, y1, x2, y2 = map(int, re.findall(r"-?\d+", node.get("bounds")))
        if x2 > x1 and y2 > y1:
            points[label] = str((x1 + x2) // 2), str((y1 + y2) // 2)
    if not points:
        print("Foreground packages", sorted({n.get("package", "") for n in root.iter("node")}), flush=True)
    return points


def find(pattern, seconds=30):
    deadline = time.monotonic() + seconds
    screen = {}
    while time.monotonic() < deadline:
        try:
            screen = read_screen()
            for text, point in screen.items():
                if re.search(pattern, text, re.I):
                    print("Found", text, flush=True)
                    return screen, point
        except (ET.ParseError, subprocess.SubprocessError) as error:
            print("Waiting for accessibility tree", error, flush=True)
        time.sleep(1)
    raise AssertionError(f"Missing {pattern} in {list(screen)[:35]}")


def tap(point):
    adb("shell", "input", "tap", *point)


def check_navigation():
    link = r"Identify song|Link, song or artist|Explore sources"
    find(link, 45)
    pid = adb("shell", "pidof", PACKAGE)
    tap(find(r"^(Upload )?File\b")[1])
    find(r"Browse files|Choose a video or audio file")
    tap(find(r"^(Live Ambient )?Mic\b")[1])
    find(r"Tap the microphone|Start Ambient Listening")
    tap(find(r"^(Web )?Link\b")[1])
    find(link)
    # Wait for HOME to finish before relaunching through Android's launcher.
    # An immediate restart after sending KEYCODE_HOME can race the launcher.
    print(adb("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN",
              "-c", "android.intent.category.HOME"), flush=True)
    until = time.monotonic() + 15
    while time.monotonic() < until:
        focus = next((s for s in adb("shell", "dumpsys", "window").splitlines()
                      if "mCurrentFocus=Window" in s), "")
        if focus and PACKAGE not in focus:
            print("Home screen", focus.strip(), flush=True)
            break
        time.sleep(1)
    else:
        raise AssertionError("SonicAM remained in front after the Home action")
    print(adb("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN",
              "-c", "android.intent.category.LAUNCHER", "-f", "0x10200000",
              "-n", PACKAGE + "/.MainActivity"), flush=True)
    find(link, 45)
    assert pid and adb("shell", "pidof", PACKAGE) == pid, "Process restarted on resume"
    print("PASS: launch, File, Mic, Link and resume")


def elapsed(screen):
    for label in screen:
        match = re.search(r"(\d+):(\d{2})\s*/", label)
        if match:
            return 60 * int(match[1]) + int(match[2])
    raise AssertionError(f"Missing playback timer in {list(screen)[:30]}")


def check_player():
    """Opt-in, live end-to-end check using the built-in Snowman example."""
    if "Snowman" not in read_screen():
        adb("shell", "input", "swipe", "370", "900", "370", "630", "400")
    tap(find(r"^Snowman$")[1])
    find(r"^Sia$|Suggested song|Song preview|Play audio", 55)
    result = read_screen()
    assert any("snowman" in text.lower() for text in result), result
    assert any("sia" in text.lower() for text in result), result
    if not any("play audio" in text.lower() for text in result):
        adb("shell", "input", "swipe", "370", "950", "370", "730", "400")
    before, play = find("Play audio")
    assert not any("pause audio" in text.lower() for text in before)
    # The moving timer can keep Android 14's UIAutomator busy for the
    # entire preview. Press the same toggle twice and inspect the actual
    # position after pausing. This also detects a reset on the second play.
    def play_then_pause(button, seconds):
        tap(button)
        time.sleep(seconds)
        tap(button)
        screen, button = find("Play audio")
        stopped = elapsed(screen)
        assert elapsed(find("Play audio")[0]) == stopped, "Timer advanced while paused"
        return stopped, button

    position, play = play_then_pause(play, 7)
    assert position > 0, "Playback never started"
    resumed, _ = play_then_pause(play, 4)
    assert resumed > position, "Playback did not resume from the paused position"
    print(f"PASS: live search, pause at {position}s and resume to {resumed}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", action="store_true", help="Test playback with a live catalog request")
    if parser.parse_args().player:
        check_player()
    else:
        check_navigation()
    crash = adb("logcat", "-b", "crash", "-d")
    assert PACKAGE not in crash, crash[-1500:]
