"""Input hub and joypad/shuttle consumers (with injected evdev events)"""
import pytest

import pycnc_config
from Joggers.JoyJogThread import JoyJogThread
from Joggers.ShuttleJogger import ShuttleJogger
from pyJoy.JoyEvdev import EV_ABS, EV_KEY, EV_REL, EV_SYN, SYN_REPORT, InputHub, JoyEvdevUIEventGenerator, \
    InputDeviceReader

BTN = pycnc_config.JOY_BUTTONS
HAT_X, HAT_Y = pycnc_config.JOY_HATS[0]


def press(hub, code, value=1):
    hub.injectEvent(EV_KEY, code, value)
    hub.injectEvent(EV_SYN, SYN_REPORT, 0)


def hat(hub, code, value):
    hub.injectEvent(EV_ABS, code, value)
    hub.injectEvent(EV_SYN, SYN_REPORT, 0)


class Recorder:
    def __init__(self, obj, *names):
        self.events = []
        for name in names:
            getattr(obj, name).connect(lambda *args, n=name: self.events.append((n,) + args))


def test_activation_order_does_not_matter(qapp):
    """The original bug: at the end of a job the jog screen was started before the run screen was stopped, so
    the jog screen could not grab the joypad. Now the order of start/stop calls is irrelevant."""
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    runJoy = JoyEvdevUIEventGenerator()
    jog = JoyJogThread()
    rec = Recorder(jog, 'exit_event')
    runJoy.start()
    jog.start()  # start the new consumer first...
    runJoy.stop()  # ...then stop the old one
    assert hub.activeConsumer is jog
    press(hub, BTN[pycnc_config.BTN_OK])
    assert rec.events == [('exit_event', True)]


def test_only_active_consumer_receives(qapp):
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    a = JoyEvdevUIEventGenerator()
    b = JoyEvdevUIEventGenerator()
    ra = Recorder(a, 'event_ok')
    rb = Recorder(b, 'event_ok')
    a.start()
    press(hub, BTN[pycnc_config.BTN_OK])
    b.start()
    press(hub, BTN[pycnc_config.BTN_OK])
    b.stop()
    press(hub, BTN[pycnc_config.BTN_OK])
    assert len(ra.events) == 1 and len(rb.events) == 1


def test_ui_directions(qapp):
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    gen = JoyEvdevUIEventGenerator()
    rec = Recorder(gen, 'event_up', 'event_down', 'event_left', 'event_right')
    gen.start()
    hat(hub, HAT_Y, -1)  # evdev: -1 is up
    hat(hub, HAT_Y, 0)
    hat(hub, HAT_Y, 1)
    hat(hub, HAT_X, 1)
    hat(hub, HAT_X, -1)
    gen.stop()
    assert [e[0] for e in rec.events] == ['event_up', 'event_down', 'event_right', 'event_left']


def test_jog_hat_and_release(qapp, qtbot):
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    jog = JoyJogThread()
    rec = Recorder(jog, 'continuous_move_event')
    jog.start()
    hat(hub, HAT_X, 1)
    qtbot.wait(int(pycnc_config.BTN_REPEAT * 2.5))  # the timer keeps sending while the hat is pressed
    hat(hub, HAT_X, 0)
    moves = [e for e in rec.events if e[1] != [0, 0, 0]]
    assert len(moves) >= 3
    assert moves[0][1] == [1, 0, 0]
    assert rec.events[-1][1] == [0, 0, 0]  # stop
    qtbot.wait(pycnc_config.BTN_REPEAT * 2)
    assert rec.events[-1][1] == [0, 0, 0]  # the timer was stopped
    jog.stop()


def test_jog_stops_when_deactivated(qapp, qtbot):
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    jog = JoyJogThread()
    rec = Recorder(jog, 'continuous_move_event')
    jog.start()
    press(hub, BTN[4])  # Z+ button
    jog.stop()  # e.g. the screen changes while the button is held
    assert rec.events[-1][1] == [0, 0, 0]
    n = len(rec.events)
    qtbot.wait(pycnc_config.BTN_REPEAT * 2)
    assert len(rec.events) == n


def test_jog_buttons(qapp):
    hub = InputHub.get(pycnc_config.JOY_IDENTIFIER)
    jog = JoyJogThread()
    rec = Recorder(jog, 'home_update_event', 'absolute_move_event', 'exit_event')
    jog.start()
    press(hub, BTN[pycnc_config.BTN_ZERO])
    press(hub, BTN[pycnc_config.BTN_ZEROZ])
    press(hub, BTN[pycnc_config.BTN_HOME])
    press(hub, BTN[pycnc_config.BTN_CANCEL])
    jog.stop()
    assert rec.events == [('home_update_event', [0, 0, 0]), ('home_update_event', [None, None, 0]),
                          ('absolute_move_event', [0, 0, 0], None), ('exit_event', False)]


def test_axis_normalization(qapp):
    reader = InputDeviceReader("x")
    reader._absinfo = {0: (0, 255), 16: (-1, 1), 5: (-32768, 32767)}
    assert reader.normalize(0, 255) == pytest.approx(1)
    assert reader.normalize(0, 0) == pytest.approx(-1)
    assert reader.normalize(0, 128) == 0  # dead zone
    assert reader.normalize(16, -1) == -1
    assert reader.normalize(5, 16384) == pytest.approx(0.5, abs=0.01)


class FakeJogWidget:
    class Group:
        def __init__(self):
            self.t = "Position"

        def title(self):
            return self.t

        def setTitle(self, t):
            self.t = t

    def __init__(self):
        self.posGroup = self.Group()


def test_shuttle(qapp, qtbot):
    hub = InputHub.get(pycnc_config.SHUTTLE_IDENTIFIER)
    sh = ShuttleJogger()
    widget = FakeJogWidget()
    sh.install(widget)
    rec = Recorder(sh, 'relative_move_event', 'continuous_move_event', 'home_update_event')
    sh.start()

    def ev(code, value, etype=EV_KEY):
        hub.injectEvent(etype, code, value)
        hub.injectEvent(EV_SYN, SYN_REPORT, 0)

    ev(pycnc_config.SHUTTLE_DIAL, 10, EV_REL)  # first dial event: reference
    ev(pycnc_config.SHUTTLE_BUTTON_2, 1)  # Y axis
    ev(pycnc_config.SHUTTLE_DIAL, 12, EV_REL)  # two steps
    ev(pycnc_config.SHUTTLE_BUTTON_5, 1)  # step size 0.1 -> 1.0
    assert "Step: 1.0" in widget.posGroup.title()
    ev(pycnc_config.SHUTTLE_DIAL, 11, EV_REL)
    ev(pycnc_config.SHUTTLE_WHEEL, 3, EV_REL)  # wheel: continuous jog
    qtbot.wait(int(pycnc_config.BTN_REPEAT * 1.5))
    ev(pycnc_config.SHUTTLE_WHEEL, 0, EV_REL)
    ev(pycnc_config.SHUTTLE_BUTTON_4, 1)  # zero Y
    ev(pycnc_config.SHUTTLE_BUTTON_2, 0)
    sh.stop()
    rel = [e for e in rec.events if e[0] == 'relative_move_event']
    assert rel[0][1] == pytest.approx([0, 0.2, 0]) and rel[1][1] == pytest.approx([0, -1.0, 0])
    cont = [e for e in rec.events if e[0] == 'continuous_move_event']
    assert cont[0][1] == [0, 3.0, 0] and cont[-1][1] == [0, 0, 0]
    assert ('home_update_event', [None, 0.0, None]) in rec.events
