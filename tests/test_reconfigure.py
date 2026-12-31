"""The text wizard for the Raspberry Pi, with temporary folders and typed answers. systemd is not used"""
import json
import uuid

import pytest

import pycnc_config
from pi_image import builder, joypad_learner as jl, reconfigure as rc, settings as st

ORIGINAL = "# DietPi\narm_64bit=1\n"
CMDLINE = "root=x console=tty1 rootwait\n"


def imageSettings(**changes):
    return st.ImageSettings(**dict(dict(model="3", screen="waveshare35a"), **changes))


@pytest.fixture
def pi(tmp_path, monkeypatch):
    """Creates the files of a Raspberry Pi. run(answers) returns the exit status"""
    commands = []

    class Pi:
        etc, boot, base = tmp_path / "etc", tmp_path / "boot", tmp_path / "opt"
        calibration = tmp_path / "touch-matrix"
        running = True

        def create(self, **changes):
            s = imageSettings(**changes)
            (self.boot / "config.txt").write_text(builder.configTxt(ORIGINAL, s))
            (self.boot / "cmdline.txt").write_text(builder.cmdlineTxt(CMDLINE, s))
            (self.etc / "launch.conf").write_text(json.dumps(builder.launchConf(s)))
            (self.etc / "config.json").write_text(json.dumps(builder.raspycncConfig(s)))
            self.calibration.write_text("1 0 0 0 1 0\n")

        def run(self, *answers):
            """answers: (start of the question, answer). All the others are Enter. Each must be used once, in this order"""
            left = list(answers)
            self.questions = []

            def ask(text):
                self.questions.append(text)
                assert len(self.questions) < 200
                if left and left[0][0] in text:
                    answer = left.pop(0)[1]
                    if isinstance(answer, BaseException):
                        raise answer
                    return answer
                return ""
            monkeypatch.setattr("builtins.input", ask)
            status = rc.main()
            assert left == []
            return status

        def config(self):
            return json.loads((self.etc / "config.json").read_text())

        def launch(self):
            return json.loads((self.etc / "launch.conf").read_text())

        def text(self, name):
            return (self.boot / name).read_text()

        def state(self):
            return {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    p = Pi()
    p.commands = commands
    for folder in (p.etc, p.boot, p.boot / "overlays", p.base):
        folder.mkdir()
    (tmp_path / "model").write_text("Raspberry Pi 3 Model B Rev 1.2\0")
    for name, value in (("ETC", p.etc), ("BOOT", p.boot), ("BASE", p.base), ("CALIBRATION", p.calibration),
                        ("MODEL", tmp_path / "model")):
        monkeypatch.setattr(rc, name, str(value))
    monkeypatch.setattr(rc.os, "geteuid", lambda: 0)
    monkeypatch.setattr(rc.os, "umask", lambda mask: None)
    monkeypatch.setattr(rc.os, "sync", lambda: None)
    monkeypatch.setattr(rc.signal, "signal", lambda *a: None)
    monkeypatch.setattr(rc.sys, "argv", ["raspycnc-config"])

    def call(command):
        commands.append(" ".join(command))
        return 0 if p.running or "is-active" not in command else 3
    monkeypatch.setattr(rc.subprocess, "call", call)
    p.create()
    return p


WRITE = ("Write these changes", "y")


def test_all_steps_can_be_skipped(pi):
    before = pi.state()
    assert pi.run() == 0
    assert pi.state() == before and pi.commands == []
    assert len(pi.questions) == 1 + 1 + 4 + 1 + 1  # one for each step


@pytest.mark.parametrize("answers", [
    [("Change the screen", "y"), ("Screen and driver", KeyboardInterrupt())], [("Change these", EOFError())],
    [("Calibrate", "y"), ("Write these", "n")]])
def test_stop_without_changes(pi, answers):
    before = pi.state()
    assert pi.run(*answers) == 1 and pi.state() == before


def test_rotate(pi):
    assert pi.run(("Change the screen", "y"), ("Rotate", "y"), WRITE, ("Restart the Raspberry Pi now", "y")) == 0
    assert pi.text("config.txt") == builder.configTxt(ORIGINAL, imageSettings(rotated=True)) and "rotate=180" in pi.text("config.txt")
    assert pi.text("config.txt").count("dtoverlay") == 1
    assert pi.text("cmdline.txt") == builder.cmdlineTxt(CMDLINE, imageSettings())
    assert not pi.calibration.exists() and pi.commands == ["systemctl reboot"]
    assert (pi.boot / "config.txt.bak").exists() and not list(pi.boot.glob("*.new"))
    # and back: the rotation is found again
    assert pi.run(("Change the screen", "y"), ("Rotate the picture by 180 degrees (upside down)? [Y/n]", "n"), WRITE) == 0
    assert pi.text("config.txt") == builder.configTxt(ORIGINAL, imageSettings())


def test_change_screen(pi):
    if builder.findUic() is None:
        pytest.skip("needs pyside6-uic")
    for name in ("app", "app.old"):
        builder.copyApp(str(pi.base / name), resizable=False)
    small = (pi.base / "app" / "splash_ui.py").read_bytes()
    keys = list(st.SCREENS)
    answers = [("Change the screen", "y"), ("Screen and driver", str(keys.index("official7") + 1)), ("Rotate", "y"), WRITE]
    assert pi.run(*answers) == 0
    s = imageSettings(screen="official7", rotated=True)
    assert pi.launch() == builder.launchConf(s) and pi.launch()["resizable"] and pi.launch()["touch_matrix"]
    assert pi.text("cmdline.txt") == builder.cmdlineTxt(CMDLINE, s) and "fbcon" not in pi.text("cmdline.txt")
    large = (pi.base / "app" / "splash_ui.py").read_bytes()
    assert large != small and (pi.base / "app.old" / "splash_ui.py").read_bytes() == large
    assert pi.run(("Change the screen", "y"), ("Screen and driver", str(keys.index("waveshare35a") + 1)), ("Rotate", "n"),
                  WRITE) == 0
    assert pi.text("config.txt") == builder.configTxt(ORIGINAL, imageSettings()) and not pi.launch()["resizable"]
    assert pi.launch()["calibrate"] and pi.text("cmdline.txt") == builder.cmdlineTxt(CMDLINE, imageSettings())
    assert not list(pi.base.rglob("*.new"))


def test_failed_screen_generation_changes_nothing(pi, monkeypatch, capsys):
    before = pi.state()
    monkeypatch.setattr(builder, "findUic", lambda: None)
    assert pi.run(("Change the screen", "y"), ("Screen and driver", "1"), WRITE) == 1
    assert pi.state() == before and "uic" in capsys.readouterr().err


def test_custom_screen(pi, tmp_path):
    overlay = tmp_path / "my.dtbo"
    overlay.write_text("x")
    number = str(list(st.SCREENS).index("custom") + 1)
    pi.create(screen="hdmi", resolution="1024x600")
    assert pi.run(("Change the screen", "y"), ("Screen and driver", number), (">", "dtoverlay=my"), (">", "dtparam=x"), (">", ""),
                  ("overlay file", str(tmp_path / "missing.dtbo")), ("Try again", "y"), ("overlay file", str(overlay)),
                  WRITE) == 0
    assert "[all]\ndtoverlay=my\ndtparam=x\n" in pi.text("config.txt") and "HDMI" not in pi.text("cmdline.txt")
    assert (pi.boot / "overlays" / "my.dtbo").read_text() == "x"
    current = rc.Current()
    assert current.settings.screen == "custom" and current.settings.custom_config == "dtoverlay=my\ndtparam=x"


def test_screen_that_does_not_fit(pi):
    (pi.etc.parent / "model").write_text("Raspberry Pi Zero 2 W Rev 1.0")
    before = pi.state()
    assert pi.run(("Change the screen", "y"), ("Screen and driver", "1"), ("Try again", "n")) == 0
    assert pi.state() == before


@pytest.mark.parametrize("text, model", [("Raspberry Pi 3 Model B Rev 1.2", "3"), ("Raspberry Pi 500 Rev 1.0", "5"),
                                         ("Raspberry Pi Compute Module 4 Rev 1", "4"), ("Raspberry Pi Zero 2 W", "zero2"), ("", "4")])
def test_model(text, model):
    assert rc.piModel(text) == model


@pytest.mark.parametrize("changes", [
    dict(screen=key, rotated=rotated) for key in st.SCREENS if key != "custom" for rotated in (False, True)
    if not rotated or st.SCREENS[key].can_rotate] + [dict(screen="hdmi", resolution="800x480"),
                                                     dict(screen="custom", custom_config="a=1\nb=2")])
def test_detect_screen(changes):
    s = imageSettings(**changes)
    text, cmdline = builder.configTxt(ORIGINAL, s) + "added=1\n", builder.cmdlineTxt(CMDLINE, s)
    rest, lines = builder.splitConfigTxt(text)
    assert rest == ORIGINAL + "added=1\n"
    found = builder.detectScreen(lines, cmdline)
    assert found == dict(dict(screen="", rotated=False, resolution="auto", custom_config=""), **changes)
    # the first images had no end mark
    old = builder.configTxt(ORIGINAL, s).replace(builder.SCREEN_END + "\n", "")
    assert builder.splitConfigTxt(old + "\nadded=1\n") == (ORIGINAL + "\nadded=1\n", lines)


def test_unknown_screen_configuration(pi):
    (pi.boot / "config.txt").write_text(ORIGINAL)
    before = pi.state()
    assert pi.run() == 0 and pi.state() == before
    assert pi.run(("Change the screen", "y"), ("Screen and driver", "3"), WRITE) == 0
    assert pi.text("config.txt") == builder.configTxt(ORIGINAL, imageSettings())


def test_calibration(pi):
    pi.create(screen="hdmi")
    assert not pi.launch()["calibrate"]
    assert pi.run(("Calibrate the touchscreen", "y"), WRITE, ("Restart rasPyCNC", "y")) == 0
    assert pi.launch()["calibrate"] and not pi.calibration.exists()
    assert pi.commands == ["systemctl restart raspycnc.service"]
    pi.calibration.write_text("x")
    assert pi.run(("Change these settings", "y")) == 0  # another step: the calibration is kept
    assert pi.calibration.exists()


def test_options(pi, tmp_path, monkeypatch):
    pi.create(raspycnc={"MAX_FEED": 3000, "BTN_REPEAT": 100, "BAUD": 9600})
    values = dict(pi.config(), UI_STYLE="Windows")  # added by hand
    (pi.etc / "config.json").write_text(json.dumps(values))
    assert pi.run(("Change these", "y"), ("Baud rate", "-"), ("Offer to check", "maybe"), ("Offer to check", "n"),
                  ("Change these", ""), ("Change these", "y"), ("Standard X/Y", "fast"), ("Standard X/Y", "99999999"),
                  ("Standard X/Y", "1500"), ("Slowest X/Y", "3500"), ("Try again", "y"), ("Slowest X/Y", "400"), WRITE,
                  ("Restart rasPyCNC now", KeyboardInterrupt())) == 0
    config = pi.config()
    assert config == {"UI_STYLE": "Windows", "EXTRA_MOUNTPOINTS": values["EXTRA_MOUNTPOINTS"], "MAX_FEED": 3000,
                      "CHECK_GCODE": False, "STD_FEED": 1500, "MIN_FEED": 400}
    before = dict(vars(pycnc_config))
    try:
        pycnc_config._load_overrides(str(pi.etc / "config.json"))
        assert pycnc_config.MIN_FEED == 400
    finally:
        vars(pycnc_config).update(before)


def test_system(pi):
    assert pi.run(("Joypad", ""), ("Change these", "y"), ("When the program", "3"),
                  ("Allow writing", "y"), WRITE) == 0
    assert pi.launch() == dict(builder.launchConf(imageSettings()), on_exit="login", usb_options="rw")
    assert pi.text("config.txt") == builder.configTxt(ORIGINAL, imageSettings())


def test_not_root(monkeypatch, capsys):
    monkeypatch.setattr(rc.sys, "argv", ["raspycnc-config"])
    monkeypatch.setattr(rc.os, "geteuid", lambda: 1000)
    assert rc.main() == 1 and "sudo" in capsys.readouterr().err


# ---------------------------------------------------------------- joypad

LEARNED = {"BTN_OK": 7, "JOY_BUTTONS": list(range(288, 300))}


def test_joypad_step(pi, monkeypatch):
    found = [[], [("My Pad X", [])]]
    monkeypatch.setattr(jl, "findJoypads", lambda: found.pop(0))
    monkeypatch.setattr(jl, "inputDeviceNames", lambda: {"My Pad X", "My Mouse"})
    monkeypatch.setattr(rc, "learnJoypad", lambda name, buttons: LEARNED)
    assert pi.run(("Joypad (Enter", "2"), ("Stop rasPyCNC", "y"), ("Try again", "y"), ("Name to look", "Mouse"),
                  ("Name to look", "My"), ("Use it anyway", "n"), ("Name to look", "Pad"), WRITE) == 0
    assert {name: pi.config()[name] for name in list(LEARNED) + ["JOY_IDENTIFIER"]} == dict(LEARNED, JOY_IDENTIFIER="Pad")
    assert pi.commands == ["systemctl is-active --quiet raspycnc.service", "systemctl stop raspycnc.service",
                           "systemctl start raspycnc.service"]
    # standard buttons
    assert pi.run(("Joypad (Enter", "3"), WRITE) == 0
    assert not set(st.JOYPAD_SETTINGS) & set(pi.config())


def test_joypad_step_starts_the_program_again(pi, monkeypatch):
    monkeypatch.setattr(jl, "findJoypads", lambda: [("Pad", [])])

    def interrupted(name, buttons):
        raise KeyboardInterrupt
    monkeypatch.setattr(rc, "learnJoypad", interrupted)
    before = pi.state()
    assert pi.run(("Joypad (Enter", "2"), ("Stop rasPyCNC", "y")) == 1
    assert pi.commands[-1] == "systemctl start raspycnc.service" and pi.state() == before
    pi.commands.clear()
    assert pi.run(("Joypad (Enter", "2"), ("Stop rasPyCNC", "n")) == 0  # refused: not stopped
    assert pi.commands == ["systemctl is-active --quiet raspycnc.service"]


def test_learn_with_a_virtual_joypad(monkeypatch):
    """Through the kernel (uinput). Skipped where it is not available"""
    from conftest import wait_until
    from emulator.joypad_emulator import JoypadError, VirtualJoypad
    pad = VirtualJoypad("rasPyCNC text " + uuid.uuid4().hex[:8])
    try:
        pad.plug()
    except JoypadError as e:
        pytest.skip(str(e).splitlines()[0])
    try:
        if not wait_until(lambda: pad.name in dict(jl.findJoypads()), timeout=3):
            pytest.skip("no permission to read the virtual joypad")
        presses = {}
        for name, control, x, y in (("dpad_right", 0, 1, 0), ("dpad_up", 0, 0, -1), ("fast_right", 0, 1, 0), ("fast_up", 0, 0, -1)):
            move = pad.hat if name.startswith("dpad") else pad.stick
            presses[name] = lambda m=move, c=control, x=x, y=y: (m(c, x, y), m(c, 0, 0))
        for name, n in (("z_up", 4), ("z_down", 5), ("BTN_ZERO", 0), ("BTN_ZEROZ", 1), ("BTN_HOME", 2), ("BTN_OK", 8), ("BTN_CANCEL", 9)):
            presses[name] = lambda n=n: (pad.button(n, True), pad.button(n, False))
        learners, seen = [], []
        create = jl.JoypadLearner
        monkeypatch.setattr(jl, "JoypadLearner", lambda buttons: learners.append(create(buttons)) or learners[0])

        def keyboard():  # plays the user, once for each step
            step = learners[0].step
            if step is None or step.name in seen:
                return None
            seen.append(step.name)
            if step.name not in presses:
                return "s"
            presses[step.name]()
        result = rc.learnJoypad(pad.name, dict(jl.findJoypads())[pad.name], keyboard)
        assert result["JOY_HATS"] == [[16, 17]] and result["JOY_AXES"] == [[0, 1]] and result["BTN_OK"] == 8
        assert result["JOY_ZAXIS_MAP"]["btns"] == [4, 5]
        assert st.checkRaspycnc(st.ImageSettings(raspycnc=result)) == []
        monkeypatch.setattr(jl, "JoypadLearner", create)
        assert rc.learnJoypad(pad.name, [], lambda: "q") is None
    finally:
        pad.unplug()
