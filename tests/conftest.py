import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from pyJoy.JoyEvdev import InputHub  # noqa: E402

# never read/grab the real input devices of the machine running the tests
InputHub.disableReaders = True

from emulator.grbl_core import EmulatorTransport, GrblEmulator  # noqa: E402


def wait_until(predicate, timeout=10.0, interval=0.01, qtbot=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        if qtbot is not None:
            qtbot.wait(int(interval * 1000) or 1)
        else:
            time.sleep(interval)
    return predicate()


def surface(x, y):
    # a tilted probe surface (machine coordinates)
    return -8.0 + 0.02 * x - 0.01 * y


@pytest.fixture(params=['1.1', '0.9'])
def emulator(request):
    emu = GrblEmulator(version=request.param, time_scale=50, probe_surface=surface)
    emu.start()
    yield emu
    emu.stop()


@pytest.fixture
def emulator11():
    emu = GrblEmulator(version='1.1', time_scale=50, probe_surface=surface)
    emu.start()
    yield emu
    emu.stop()


def make_writer(emu):
    from gcode.GrblWriter import GrblWriter
    return GrblWriter('emulator:test', lambda path: EmulatorTransport(emu))


@pytest.fixture
def writer(qapp, emulator):
    w = make_writer(emulator)
    assert w.open()
    yield w
    w.close()


@pytest.fixture(autouse=True)
def state_folder(tmp_path_factory, monkeypatch):
    """Never read or write the backlash stored by the real program"""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture(autouse=True)
def fresh_input_hubs():
    InputHub._hubs = {}
    yield
    InputHub._hubs = {}
