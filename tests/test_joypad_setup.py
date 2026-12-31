"""The joypad setup of the image wizard. The joypads are simulated: no input device is opened"""
import json

import pytest

import pycnc_config
from pi_image import joypad_learner as jl, joypad_setup as js, settings as st
from pyJoy.JoyEvdev import EV_ABS, EV_KEY, InputHub

GENERIC = list(range(288, 300))


class Player:
    """Presses the controls, with its own clock"""

    def __init__(self, learner):
        self.learner = learner
        self.now = 100.0

    def wait(self, seconds):
        self.now += seconds
        self.learner.tick(self.now)

    def axis(self, code, *values):
        for value in values:
            self.learner.feed(EV_ABS, code, float(value), self.now)
            self.wait(0.05)
        self.wait(0.5)

    def key(self, code):
        self.learner.feed(EV_KEY, code, 1.0, self.now)
        self.wait(0.05)
        self.learner.feed(EV_KEY, code, 0.0, self.now)
        self.wait(0.5)


def name(learner):
    return learner.step.name if learner.step else None


def playGeneric(player):
    player.axis(16, 1, 0)
    player.axis(17, -1, 0)
    player.axis(0, 0.5, 1, 0.4, 0)
    player.axis(1, -0.6, -1, 0)
    player.axis(5, 1, 0)
    player.axis(2, -1, 0)
    for code in (292, 293, 294, 295, 288, 289, 290, 296, 297):
        player.key(code)


def check(result):
    """valid for the image, also after JSON"""
    values = json.loads(json.dumps(result))
    s = st.ImageSettings(raspycnc=dict(values, JOY_IDENTIFIER="My pad"))
    assert st.checkRaspycnc(s) == []
    return values


@pytest.fixture
def restoreConfig():
    before = dict(vars(pycnc_config))
    yield
    vars(pycnc_config).clear()
    vars(pycnc_config).update(before)


def apply(tmp_path, values):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(values))
    pycnc_config._load_overrides(str(path))


def test_generic_joypad_gives_the_standard_configuration(tmp_path, restoreConfig):
    learner = js.JoypadLearner(GENERIC)
    playGeneric(Player(learner))
    assert learner.step is None
    standard = {n: getattr(pycnc_config, n) for n in st.JOYPAD_SETTINGS if n != "JOY_BUTTONS"}
    apply(tmp_path, check(learner.settings()))
    assert {n: getattr(pycnc_config, n) for n in standard} == standard  # with tuples again
    assert pycnc_config.JOY_BUTTONS == GENERIC


def test_dpad_with_buttons_and_no_sticks(qtbot, tmp_path, restoreConfig):
    learner = js.JoypadLearner([304, 305, 307, 308, 310, 311, 314, 315, 544, 545, 546, 547])
    player = Player(learner)
    for code, following in ((547, "dpad_left"), (546, "dpad_up"), (544, "dpad_down"), (545, "fast_right")):
        player.key(code)
        assert name(learner) == following
    learner.skip()
    assert name(learner) == "slow_right"
    learner.skip()
    player.key(310)
    player.key(311)
    learner.skip()
    assert name(learner) == "BTN_ZERO" and not learner.canSkip()
    for code in (304, 305, 307, 314, 315):
        player.key(code)
    values = check(learner.settings())
    assert values["JOY_HATS"] == values["JOY_AXES"] == [] and values["JOY_ZAXIS_MAP"]["btnsMult"] == [1, -1]
    apply(tmp_path, values)

    # the program: file list and jog
    from Joggers.JoyJogThread import JoyJogThread
    from pyJoy.JoyEvdev import JoyEvdevUIEventGenerator
    ui, jogger, events, moves = JoyEvdevUIEventGenerator(), JoyJogThread(), [], []
    for direction in ("right", "left", "up", "down"):
        getattr(ui, "event_" + direction).connect(lambda d=direction: events.append(d))
    jogger.continuous_move_event.connect(lambda xyz, feed: moves.append(xyz))
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    ui.start()
    for code in (547, 546, 544, 545):
        hub.injectEvent(EV_KEY, code, 1.0)
        hub.injectEvent(EV_KEY, code, 0.0)
    assert events == ["right", "left", "up", "down"]
    jogger.start()
    hub.injectEvent(EV_KEY, 545, 1.0)
    hub.injectEvent(0, 0, 0.0)
    jogger.stop()
    assert moves[0] == [0, -1, 0]


def test_inverted_axes_and_dpad_on_the_stick_axes():
    learner = js.JoypadLearner(GENERIC)
    player = Player(learner)
    player.axis(0, 1, 0)
    player.axis(1, 1, 0)  # up is positive
    player.axis(0, 1, 0)  # the stick sends the same as the D-pad
    assert name(learner) == "fast_right" and "already used" in learner.message
    learner.skip()
    player.axis(3, -1, 0)
    player.axis(4, -0.9, 0)
    s = learner
    assert name(s) == "z_up"
    for code in GENERIC[:9]:
        player.key(code)
    values = check(learner.settings())
    assert values["JOY_HATS"] == [[0, 1]] and values["JOY_YAXIS_MAP"]["hatsMult"] == [1]
    assert values["JOY_AXES"] == [[3, 4]] and values["JOY_XAXIS_MAP"]["axesMult"] == [-5]


def test_triggers_and_wrong_controls():
    learner = js.JoypadLearner(GENERIC)
    player = Player(learner)
    player.axis(16, 1, 0)
    player.axis(17, -1, 0)
    player.axis(2, -0.5, 1, 0, -1)  # an analog trigger, released at -1
    assert name(learner) == "fast_right" and "trigger" in learner.message
    player.axis(2, -0.9, -1)  # pressed a little
    player.wait(4)
    player.axis(1, 0.75, 0)  # hardly any movement in the other direction counts...
    assert name(learner) == "fast_up"
    learner.back()
    for code, value in ((1, 0.75), (0, 1), (1, 0), (0, 0)):  # ...if there is a larger one
        learner.feed(EV_ABS, code, float(value), player.now)
    player.wait(0.5)
    assert learner.assigned["fast_right"] == ("axis", 0, 1)
    player.axis(1, -1, 0)
    learner.skip()
    # a trigger that is also a button
    learner.feed(EV_KEY, 294, 1.0, player.now)
    player.axis(2, 0, 1)
    learner.feed(EV_KEY, 294, 0.0, player.now)
    player.axis(2, 0, -1)
    assert name(learner) == "z_down" and learner.message == ""
    player.key(294)
    assert name(learner) == "z_down" and "already used" in learner.message
    player.axis(0, 1, 0)
    assert "not a button" in learner.message


def test_back_and_skip():
    learner = js.JoypadLearner(GENERIC)
    player = Player(learner)
    assert not learner.canGoBack()
    player.axis(16, 1, 0)
    learner.skip()  # the whole D-pad
    assert name(learner) == "fast_right" and learner.assigned == {}
    learner.back()
    assert name(learner) == "dpad_right" and not learner.canGoBack()
    playGeneric(player)
    learner.back()
    assert name(learner) == "BTN_CANCEL"
    player.key(299)
    assert learner.settings()["BTN_CANCEL"] == 11


@pytest.mark.parametrize("changes", [
    {"BTN_OK": 10}, {"BTN_OK": None}, {"JOY_BUTTONS": [1, 1]}, {"JOY_HATS": []}, {"JOY_AXES": [[0]]}, {"JOY_XAXIS_MAP": {}},
    {"JOY_XAXIS_MAP": dict(pycnc_config.JOY_XAXIS_MAP, hatsMult=[])}, {"JOY_XAXIS_MAP": dict(pycnc_config.JOY_XAXIS_MAP, btns=[99], btnsMult=[1])}])
def test_invalid_settings(changes):
    assert len(st.checkRaspycnc(st.ImageSettings(raspycnc=changes))) == 1


class FakeReader(js.InputDeviceReader):
    def start(self):
        self.connection_changed.emit(True)


def test_dialog_in_the_wizard(qtbot, tmp_path, monkeypatch):
    from pi_image import wizard as wz
    monkeypatch.setattr(js, "findJoypads", lambda: [("My pad", GENERIC)])
    monkeypatch.setattr(js, "InputDeviceReader", FakeReader)
    monkeypatch.setattr(jl, "SETTLE_TIME", 0.0)

    def play(dialog):
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(lambda: dialog.device.currentText() == "My pad")
        assert not dialog.okButton.isEnabled() and "D-pad" in dialog.title.text()
        for step, events in (("dpad_right", [(16, 1), (16, 0)]), ("dpad_up", [(17, -1), (17, 0)])):
            assert dialog.learner.step.name == step
            for code, value in events:
                dialog.reader.input_event.emit(EV_ABS, code, float(value))
            qtbot.waitUntil(lambda: dialog.learner.step.name != step)
        dialog.skipButton.click()
        dialog.skipButton.click()
        dialog.setJoypads([])  # unplugged: nothing is lost
        dialog.setJoypads([("My pad", GENERIC)])
        for code in GENERIC[:9]:
            assert not dialog.grab().isNull()
            dialog.reader.input_event.emit(EV_KEY, code, 1.0)
            dialog.reader.input_event.emit(EV_KEY, code, 0.0)
        assert dialog.title.text() == "Done"
        dialog.okButton.click()
        return dialog.result()

    monkeypatch.setattr(js.JoypadDialog, "exec", play)
    w = wz.ImageWizard(st.ImageSettings())
    qtbot.addWidget(w)
    page = w.pages_[4]
    page.setupJoypad()
    page.widgets["MAX_FEED"].setValue(4500)
    page.store()
    stored = w.settings.raspycnc
    assert stored["JOY_IDENTIFIER"] == "My pad" and stored["MAX_FEED"] == 4500 and stored["BTN_OK"] == 7
    assert st.checkRaspycnc(w.settings) == []
    w.pages_[-1].initializePage()
    assert "buttons of the joypad" in w.pages_[-1].summary.text()

    w.settings.save(tmp_path / "s.json")
    w.replaceSettings(st.ImageSettings.load(tmp_path / "s.json"))
    page.store()
    assert w.settings.raspycnc == stored
    page.joypadReset.click()
    page.store()
    assert set(w.settings.raspycnc) == {"JOY_IDENTIFIER", "MAX_FEED"}


def test_name_pattern(qtbot, monkeypatch):
    full = "Logitech Gamepad F310"
    monkeypatch.setattr(js, "findJoypads", lambda: [])
    monkeypatch.setattr(js, "InputDeviceReader", FakeReader)
    monkeypatch.setattr(jl, "inputDeviceNames", lambda: {full, "Logitech USB Receiver", full + " Motion"})
    d = js.JoypadDialog()
    qtbot.addWidget(d)
    assert not d.pattern.isEnabled()
    d.setJoypads([(full, GENERIC)])
    assert d.pattern.text() == full and d.patternMessage.text() == ""  # the exact name is preferred
    player = Player(d.learner)
    playGeneric(player)
    d.refresh()
    assert d.okButton.isEnabled()
    for text, usable, message in (("Gamepad F3", True, "Motion"), ("Logitech", True, "USB Receiver"), ("  ", False, "Enter"),
                                  ("Logitech F310", False, "gaps"), ("gamepad", False, "capital")):
        d.pattern.setText(text)
        assert d.okButton.isEnabled() == usable and message in d.patternMessage.text()
    d.accept()
    assert d.result_ is None
    monkeypatch.setattr(jl, "inputDeviceNames", lambda: {full, "Logitech USB Receiver"})
    d.pattern.setText(" Gamepad ")
    assert d.patternMessage.text() == ""
    d.setJoypads([(full, GENERIC), ("Other", GENERIC)])
    assert d.pattern.text() == " Gamepad "  # kept, with the steps already done
    d.okButton.click()
    assert d.result_["JOY_IDENTIFIER"] == "Gamepad"


def test_another_joypad_resets_the_pattern(qtbot, monkeypatch):
    monkeypatch.setattr(js, "findJoypads", lambda: [])
    monkeypatch.setattr(js, "InputDeviceReader", FakeReader)
    d = js.JoypadDialog()
    qtbot.addWidget(d)
    d.setJoypads([("First pad", GENERIC), ("Second pad", GENERIC)])
    d.pattern.setText("First")
    d.device.setCurrentText("Second pad")
    assert d.pattern.text() == "Second pad"
    d.done(0)


def test_exact_name_is_preferred(monkeypatch):
    from pyJoy import JoyEvdev

    class Device:
        def __init__(self, path):
            self.name, self.closed = path, False
            opened.append(self)

        def close(self):
            self.closed = True

    class FakeEvdev:
        InputDevice = Device

        @staticmethod
        def list_devices():
            return ["Pad Touchpad", "Pad Motion", "Pad"]

    opened = []
    monkeypatch.setattr(JoyEvdev, "evdev", FakeEvdev)
    assert JoyEvdev.InputDeviceReader("Pad")._findDevice().name == "Pad"
    assert [d.closed for d in opened] == [True, True, False]
    assert JoyEvdev.InputDeviceReader("Pad T")._findDevice().name == "Pad Touchpad"
