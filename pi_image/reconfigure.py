# rasPyCNCController - text wizard that changes the settings on the Raspberry Pi
#
# This file is part of rasPyCNCController.
#
# rasPyCNCController is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# rasPyCNCController is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with rasPyCNCController.  If not, see <http://www.gnu.org/licenses/>.

"""
Changes the settings of rasPyCNC, of the screen and of the joypad on the Raspberry Pi, e.g. over SSH:

    sudo raspycnc-config

Each step can be skipped with Enter, which keeps the current settings. The files are only written at the end, after a
confirmation. Ctrl-C stops without changes.
"""

import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys

os.environ.pop("RASPYCNC_CONFIG", None)  # pycnc_config must contain the standard values

import pycnc_config  # noqa: E402
from pi_image import builder, joypad_learner as jl, settings as st  # noqa: E402
from pyJoy.JoyEvdev import InputDeviceReader, evdev_available  # noqa: E402

ETC = "/etc/raspycnc"
BOOT = "/boot/firmware"
BASE = "/opt/raspycnc"
CALIBRATION = "/var/lib/raspycnc/touch-matrix"
MODEL = "/proc/device-tree/model"
SERVICE = "raspycnc.service"


class Quit(Exception):
    """Stop without writing anything"""


# ---------------------------------------------------------------- questions

def title(text):
    print("\n=== %s ===" % text)


def yes(question, default=False):
    while True:
        answer = input("%s [%s] " % (question, "Y/n" if default else "y/N")).strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes", "n", "no"):
            return answer[0] == "y"
        print("Please answer y or n")


def choose(question, items, current):
    """items: {value: label}. Enter keeps the current value"""
    values = list(items)
    for n, value in enumerate(values, 1):
        print(" %s%2d) %s" % ("*" if value == current else " ", n, items[value]))
    while True:
        answer = input("%s (Enter: keep *) " % question).strip()
        if not answer:
            return current
        if answer.isdigit() and 1 <= int(answer) <= len(values):
            return values[int(answer) - 1]
        print("Enter a number from 1 to %d" % len(values))


def show(value):
    return {True: "yes", False: "no"}[value] if isinstance(value, bool) else "%g" % value if isinstance(value, float) else value


def askOption(option, current, standard):
    """Asks for one of st.OPTIONS"""
    unit = " " + option.unit if option.unit else ""
    text = "%s [%s%s]" % (option.label, show(current), unit)
    if option.choices:
        print("  e.g. " + "  ".join(option.choices))
    while True:
        answer = input(text + ": ").strip()
        if not answer:
            return current
        if answer == "-":
            print("  Standard value: %s%s" % (show(standard), unit))
            return standard
        if isinstance(standard, bool):
            if answer.lower() in ("y", "yes", "n", "no"):
                return answer[0].lower() == "y"
            print("Please answer y or n")
        elif isinstance(standard, str):
            return answer
        else:
            try:
                value = type(standard)(answer)
            except ValueError:
                print("Enter a%s number" % (" whole" if isinstance(standard, int) else ""))
                continue
            if option.minimum <= value <= option.maximum:
                return value
            print("Enter a number between %g and %g" % (option.minimum, option.maximum))


# ---------------------------------------------------------------- files

def readFile(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def writeFile(path, text):
    """The file is never incomplete, also if the power fails"""
    temporary = path + ".new"
    with open(temporary, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def piModel(text):
    """The key in st.MODELS"""
    if "Zero 2" in text:
        return "zero2"
    match = re.search(r"Raspberry Pi (?:Compute Module )?([2-5])", text)  # also 400 and 500
    return match.group(1) if match else "4"


class Current:
    """The settings found on this Raspberry Pi"""

    def __init__(self):
        self.configTxt = readFile(os.path.join(BOOT, "config.txt"))
        self.cmdline = readFile(os.path.join(BOOT, "cmdline.txt"))
        self.launch = json.loads(readFile(os.path.join(ETC, "launch.conf")))
        self.config = json.loads(readFile(os.path.join(ETC, "config.json")))
        try:
            model = readFile(MODEL)
        except OSError:
            model = ""
        self.screen = builder.detectScreen(builder.splitConfigTxt(self.configTxt)[1], self.cmdline)
        known = {option.name for option in st.OPTIONS} | set(st.JOYPAD_SETTINGS)
        self.settings = st.ImageSettings(
            model=piModel(model), on_exit=self.launch.get("on_exit", "poweroff"),
            usb_writable=self.launch.get("usb_options") == "rw", custom_calibrate=bool(self.launch.get("calibrate")),
            raspycnc={name: value for name, value in self.config.items() if name in known}, **(self.screen or {}))


# ---------------------------------------------------------------- service

def serviceIsRunning():
    return subprocess.call(["systemctl", "is-active", "--quiet", SERVICE]) == 0


# ---------------------------------------------------------------- wizard

class Wizard:
    def __init__(self):
        self.current = Current()
        self.s = st.ImageSettings(**dict(vars(self.current.settings), raspycnc=dict(self.current.settings.raspycnc)))
        self.recalibrate = False
        self.screenChosen = False
        self.written = False
        self.stopped = False  # the program was stopped by this wizard

    def value(self, name):
        return self.s.raspycnc.get(name, getattr(pycnc_config, name))

    def setValue(self, name, value):
        if value == getattr(pycnc_config, name):
            self.s.raspycnc.pop(name, None)
        else:
            self.s.raspycnc[name] = value

    # ------------------------------------------------------------ steps

    def askScreen(self):
        s = self.s
        title("Screen")
        if self.current.screen is None:
            print("The screen settings in config.txt were not written by rasPyCNC. If you choose a screen here, remove the "
                  "other\nlines for the screen from %s/config.txt." % BOOT)
        else:
            print("Current: %s%s" % (st.SCREENS[s.screen].label, ", upside down" if s.rotated else ""))
            if s.screen == "custom":
                print("  " + s.custom_config.replace("\n", "\n  "))
        if not yes("Change the screen, its driver or its rotation?"):
            return
        before = {name: getattr(s, name) for name in ("screen", "rotated", "resolution", "custom_config", "custom_overlay",
                                                      "custom_calibrate")}
        while True:
            s.screen = choose("Screen and driver", {key: screen.label for key, screen in st.SCREENS.items()}, s.screen)
            screen = st.SCREENS[s.screen]
            s.rotated = screen.can_rotate and yes("Rotate the picture by 180 degrees (upside down)?", s.rotated)
            if s.screen == "hdmi":
                s.resolution = input('Resolution, like 1024x600, or "auto" [%s]: ' % s.resolution).strip() or s.resolution
            else:
                s.resolution = "auto"
            if s.screen == "custom":
                self.askCustomScreen()
            else:
                s.custom_config = s.custom_overlay = ""
            errors = st.checkScreen(s)
            if not errors:
                self.screenChosen = True
                return
            print("\n".join(errors))
            if not yes("Try again?", True):
                for name, value in before.items():
                    setattr(s, name, value)
                return

    def askCustomScreen(self):
        s = self.s
        print("Lines for config.txt, from the instructions of the screen. End with an empty line%s:"
              % (" (at once: keep the current ones)" if s.custom_config else ""))
        lines = []
        while True:
            line = input("> ").strip()
            if not line:
                break
            lines.append(line)
        s.custom_config = "\n".join(lines) or s.custom_config
        s.custom_overlay = input("Path of the overlay file (.dtbo) of the manufacturer, if it needs one: ").strip()
        s.custom_calibrate = yes("Does the touchscreen need calibration (resistive)?", s.custom_calibrate)

    def screenChanged(self):
        if self.current.screen is None:
            return self.screenChosen
        return any(getattr(self.s, name) != getattr(self.current.settings, name) for name in (
            "screen", "rotated", "resolution", "custom_config", "custom_overlay", "custom_calibrate"))

    def askCalibration(self):
        title("Touchscreen calibration")
        if self.screenChanged() and self.s.calibrate():
            print("The screen was changed: the calibration is repeated after the restart.")
            self.recalibrate = True
            return
        self.recalibrate = yes("Calibrate the touchscreen at the next start? You will have to tap some crosses on it.")

    def askOptions(self):
        for group in dict.fromkeys(option.group for option in st.OPTIONS):
            options = [option for option in st.OPTIONS if option.group == group]
            title("rasPyCNC: " + group)
            for option in options:
                print("  %s: %s%s" % (option.label, show(self.value(option.name)), " " + option.unit if option.unit else ""))
            if not yes("Change these settings?"):
                continue
            print("Enter: keep the value. -: standard value")
            before = dict(self.s.raspycnc)
            while True:
                for option in options:
                    self.setValue(option.name, askOption(option, self.value(option.name), getattr(pycnc_config, option.name)))
                errors = st.checkRaspycnc(self.s)
                if not errors:
                    break
                print("\n".join(errors))
                if not yes("Try again?", True):
                    self.s.raspycnc = before
                    break

    def askJoypad(self):
        title("Joypad")
        custom = any(name in self.s.raspycnc for name in st.JOYPAD_SETTINGS)
        print("Current: %s, %s buttons" % (self.value("JOY_IDENTIFIER"), "configured" if custom else "standard"))
        action = choose("Joypad", {"keep": "Keep the current buttons", "setup": "Set up the joypad: press its buttons when asked",
                                   "standard": "Use the standard buttons"}, "keep")
        if action == "standard":
            for name in st.JOYPAD_SETTINGS:
                self.s.raspycnc.pop(name, None)
        elif action == "setup":
            result = self.setupJoypad()
            if result:
                for name, value in result.items():
                    self.setValue(name, value)
                self.setValue("JOG_JOYPAD_ENABLED", True)
            else:
                print("The joypad settings were not changed")

    def setupJoypad(self):
        """Returns the settings, or None"""
        if not evdev_available:
            print("The python evdev module is missing")
            return None
        if not self.stopped and serviceIsRunning():
            print("rasPyCNC uses the joypad: it must be stopped for this step. IF A JOB IS RUNNING, IT WILL BE INTERRUPTED.")
            if not yes("Stop rasPyCNC now? It is started again at the end"):
                return None
            self.stopped = True
            if subprocess.call(["systemctl", "stop", SERVICE]):
                print("rasPyCNC can't be stopped")
                return None
        while True:
            joypads = dict(jl.findJoypads())
            if joypads:
                break
            if not yes("No joypad found. Connect it to the Raspberry Pi. Try again?", True):
                return None
        names = list(joypads)
        name = names[0] if len(names) == 1 else choose("Joypad", {n: n for n in names}, names[0])
        print("Joypad: " + name)
        settings = learnJoypad(name, joypads[name])
        if settings is None:
            return None
        print("\nrasPyCNC uses the joypad whose name contains this text. A shorter text also finds similar joypads.")
        while True:
            pattern = input("Name to look for [%s]: " % name).strip() or name
            usable, message = jl.checkPattern(pattern, name)
            if message:
                print(message)
            if usable and (not message or yes("Use it anyway?")):
                return dict(settings, JOY_IDENTIFIER=pattern)

    def askSystem(self):
        title("System")
        print("When the program is closed: %s\nWriting to USB sticks: %s" % (
            st.ON_EXIT.get(self.s.on_exit, self.s.on_exit), "allowed" if self.s.usb_writable else "not allowed"))
        if yes("Change these settings?"):
            self.s.on_exit = choose("When the program is closed", st.ON_EXIT, self.s.on_exit)
            self.s.usb_writable = yes("Allow writing to USB sticks? (Then they must not be unplugged while in use)",
                                      self.s.usb_writable)

    # ------------------------------------------------------------ result

    def files(self):
        """{path: new content} of the files that change"""
        current, s = self.current, self.s
        config = {name: value for name, value in current.config.items() if name not in current.settings.raspycnc}
        config.update(s.raspycnc)
        launch = dict(current.launch, on_exit=s.on_exit, usb_options="rw" if s.usb_writable else "ro")
        new = {}
        if self.screenChanged():
            launch.update(builder.launchConf(s))
            new[os.path.join(BOOT, "config.txt")] = (current.configTxt, builder.configTxt(current.configTxt, s))
            new[os.path.join(BOOT, "cmdline.txt")] = (current.cmdline, builder.cmdlineTxt(current.cmdline, s))
        if self.recalibrate:
            launch["calibrate"] = True
        result = {path: text for path, (old, text) in new.items() if text != old}
        for name, old, value in (("launch.conf", current.launch, launch), ("config.json", current.config, config)):
            if value != old:
                result[os.path.join(ETC, name)] = json.dumps(value, indent=2) + "\n"
        return result

    def summary(self):
        s, old = self.s, self.current.settings
        lines = []
        if self.screenChanged():
            lines.append("Screen: %s%s%s" % (st.SCREENS[s.screen].label, ", upside down" if s.rotated else "",
                                             ", " + s.resolution if s.screen == "hdmi" else ""))
        if self.recalibrate:
            lines.append("Calibrate the touchscreen at the next start")
        for option in st.OPTIONS:
            if self.value(option.name) != old.raspycnc.get(option.name, getattr(pycnc_config, option.name)):
                lines.append("%s: %s" % (option.label, show(self.value(option.name))))
        if any(s.raspycnc.get(name) != old.raspycnc.get(name) for name in st.JOYPAD_SETTINGS):
            lines.append("Buttons of the joypad")
        if s.on_exit != old.on_exit:
            lines.append("When the program is closed: " + st.ON_EXIT[s.on_exit])
        if s.usb_writable != old.usb_writable:
            lines.append("Writing to USB sticks: " + ("allowed" if s.usb_writable else "not allowed"))
        return lines

    def apply(self):
        """Returns True if the Raspberry Pi must be restarted"""
        files = self.files()
        boot = [path for path in files if path.startswith(BOOT + "/")]
        if self.screenChanged():
            resizable = self.s.screenSize() != (480, 320)
            if resizable != self.current.launch.get("resizable", False):
                print("Preparing the program for this screen size...")
                for name in ("app", "app.old"):  # app.old: for "raspycnc-update --rollback"
                    app = os.path.join(BASE, name)
                    if name == "app" or os.path.exists(os.path.join(app, builder.UI_FILES[0] + ".ui")):
                        builder.generateScreens(app, resizable)
            if self.s.custom_overlay:
                shutil.copyfile(self.s.custom_overlay,
                                os.path.join(BOOT, "overlays", os.path.basename(self.s.custom_overlay)))
        for path in files:
            if os.path.exists(path):
                shutil.copyfile(path, path + ".bak")
        for path, text in files.items():
            writeFile(path, text)
        if (self.recalibrate or self.screenChanged()) and os.path.exists(CALIBRATION):
            os.remove(CALIBRATION)
        os.sync()
        return bool(boot)

    def run(self):
        print("Settings of rasPyCNC. Enter skips a step and keeps its settings. Nothing is written until the end.")
        self.askScreen()
        self.askCalibration()
        self.askOptions()
        self.askJoypad()
        self.askSystem()

        title("Changes")
        changes = self.summary()
        if not changes:
            print("None")
            return
        print("  " + "\n  ".join(changes))
        errors = st.checkRaspycnc(self.s) + (st.checkScreen(self.s) if self.screenChanged() else [])
        if errors:
            raise Quit("\n".join(errors))
        if not yes("Write these changes?"):
            raise Quit
        reboot = self.apply()
        self.written = True
        print("Written. The previous files have the extension .bak")
        if reboot:
            print("The Raspberry Pi must be restarted. IF A JOB IS RUNNING, IT WILL BE INTERRUPTED.")
            self.stopped = False  # with the new settings, but the old screen, the calibration would be wrong
            if yes("Restart the Raspberry Pi now?"):
                subprocess.call(["systemctl", "reboot"])
            else:
                print("Do it later with: sudo reboot\nUntil then, rasPyCNC should not be started again.")
        elif self.stopped:
            pass  # started by main
        else:
            print("rasPyCNC must be restarted. IF A JOB IS RUNNING, IT WILL BE INTERRUPTED.")
            if yes("Restart rasPyCNC now?"):
                subprocess.call(["systemctl", "restart", SERVICE])
            else:
                print("The changes are used at the next start of rasPyCNC or of the Raspberry Pi.")


# ---------------------------------------------------------------- joypad

def readKeyboard():
    """A line, if one was typed"""
    if select.select([sys.stdin], [], [], 0)[0]:
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        return line.strip().lower()
    return None


def learnJoypad(name, buttons, keyboard=readKeyboard):
    """Asks to press the buttons. Returns the settings, or None"""
    reader = InputDeviceReader(name)  # not started as a thread: only used to open the device and to normalize the axes
    if not reader._openDevice():
        print("The joypad can't be opened")
        return None
    learner = jl.JoypadLearner(buttons)
    print("Follow the instructions. You can also type a letter and Enter:\n"
          "  s: my joypad doesn't have it (skip)   b: go back   q: stop the joypad setup")
    shown = None, None
    try:
        while learner.step is not None:
            state = learner.step, learner.message
            if state != shown:
                if learner.message:
                    print("  ! " + learner.message)
                if learner.step is not shown[0]:
                    print("[%d/%d] %s%s" % (jl.STEPS.index(learner.step) + 1, len(jl.STEPS), learner.step.title,
                                            ".  " + learner.step.text if learner.step.text else ""))
                shown = state
            if select.select([reader.device.fd], [], [], 0.05)[0]:
                for event in reader.device.read():
                    value = reader.normalize(event.code, event.value) if event.type == jl.EV_ABS else event.value
                    learner.feed(event.type, event.code, float(value))
            learner.tick()
            key = keyboard()
            if key == "q":
                return None
            if key == "b":
                learner.back()
            elif key == "s":
                if learner.canSkip():
                    learner.skip()
                else:
                    print("  ! This one is necessary: press any free button")
        result = learner.settings()
        print("Done. The numbers shown by rasPyCNC: " + ", ".join(
            "%s %d" % (text, result[button] + 1) for button, text in (
                ("BTN_OK", "Run/OK/Stop"), ("BTN_CANCEL", "Load/Cancel/Pause"), ("BTN_ZERO", "Set zero"),
                ("BTN_ZEROZ", "Set Z zero"), ("BTN_HOME", "Go to zero"))))
        return result
    except OSError:
        print("The joypad was disconnected")
        return None
    finally:
        reader._closeDevice()


def main():
    if len(sys.argv) > 1:
        print(__doc__.strip())
        return 0 if sys.argv[1] in ("-h", "--help") else 2
    if os.geteuid() != 0:
        print("Use: sudo raspycnc-config", file=sys.stderr)
        return 1
    for number in (signal.SIGHUP, signal.SIGTERM):  # e.g. the SSH connection is lost: start rasPyCNC again
        signal.signal(number, lambda *a: sys.exit(1))
    os.umask(0o022)
    wizard = None
    try:
        wizard = Wizard()
        wizard.run()
        return 0
    except (Quit, EOFError, KeyboardInterrupt) as e:
        if wizard is not None and wizard.written:
            print("\nThe changes were written. They are used after a restart: sudo reboot")
            return 0
        print("\n%sNothing was changed" % (str(e) + "\n" if str(e) else ""))
        return 1
    except (builder.BuildError, OSError, ValueError) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    finally:
        if wizard is not None and wizard.stopped:
            subprocess.call(["systemctl", "start", SERVICE])


if __name__ == "__main__":
    sys.exit(main())
