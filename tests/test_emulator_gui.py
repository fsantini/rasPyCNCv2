"""The window of the Grbl emulator. The 3D scene is only built, not drawn: there may be no OpenGL here"""
import argparse

import pytest

from emulator import grbl_emulator_gui
from emulator.grbl_core import GrblEmulator


def run_moves(emu, lines):
    emu.receive(lines)
    emu.tick(1000)


@pytest.fixture
def emu():
    """No thread: moves are executed by tick()"""
    return GrblEmulator(probe_surface=lambda x, y: -10 + 0.1 * x)


@pytest.fixture
def view(qtbot, emu):
    pytest.importorskip("pyqtgraph")
    pytest.importorskip("OpenGL")
    from emulator.view3d import MachineView3D
    v = MachineView3D(emu)
    qtbot.addWidget(v)
    return v


@pytest.mark.parametrize("homing", [True, False])
def test_default_machine(monkeypatch, homing):
    """The defaults of the command line: headroom above the surface, and a probe that works at the start"""
    parsed = []
    monkeypatch.setattr(grbl_emulator_gui, "runGui", parsed.append)
    monkeypatch.setattr("sys.argv", ["emulator", "--homing" if homing else "--no-homing"])
    grbl_emulator_gui.main()
    emu, _ = grbl_emulator_gui.makeEmulator(parsed[0])
    snap = emu.snapshot()
    assert snap['travel'][:2] == (290, 290)
    surface = emu.probe_surface(*snap['tool'][:2])
    assert 0 - surface >= 60 and surface > -snap['travel'][2]
    assert all(-t < p < 0 for t, p in zip(snap['travel'], snap['tool']))
    emu.receive(b"$21=1\n$X\nG38.2 Z-20 F500\n")
    emu.tick(10)
    assert emu.snapshot()['tool'][2] == pytest.approx(surface) and emu.snapshot()['state'] == 'Idle'


@pytest.mark.parametrize("probe_z", [-5, -500, 100])
def test_start_is_inside_the_area(probe_z):
    args = argparse.Namespace(grbl="1.1", homing=False, speed=1, probe_z=probe_z, area=(50, 40, 30))
    emu, _ = grbl_emulator_gui.makeEmulator(args)
    assert all(-t < p < 0 for t, p in zip((50, 40, 30), emu.snapshot()['tool']))


def test_window_without_3d(qtbot, tmp_path):
    args = argparse.Namespace(grbl="1.1", homing=True, speed=1, probe_z=-60, area=(200, 100, 90), link=str(tmp_path / "tty"), no_3d=True)
    window = grbl_emulator_gui.EmulatorWindow(args)
    qtbot.addWidget(window)
    window.show()
    window.emulator.receive(b"$H\n")
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Home")
    assert window.view3d is None
    assert window.emulator.snapshot()['travel'] == (200, 100, 90)
    window.limitsCheck.click()
    assert window.emulator.settings[21] == 1
    window.estopButton.click()
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Alarm (emergency stop)")
    window.emulator.settings[21] = 0
    qtbot.waitUntil(lambda: not window.limitsCheck.isChecked())
    window.estopButton.click()
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Alarm")
    window.close()


def test_fast_button(qtbot, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    args = argparse.Namespace(grbl="1.1", homing=False, speed=3, probe_z=-60, area=(200, 100, 90), no_3d=True,
                              link=str(tmp_path / "tty"))
    window = grbl_emulator_gui.EmulatorWindow(args)
    qtbot.addWidget(window)
    window.show()
    emu, button, left = window.emulator, window.fastButton, Qt.MouseButton.LeftButton
    qtbot.mousePress(button, left)
    assert emu.time_scale == 30
    qtbot.mouseRelease(button, left)
    assert emu.time_scale == 3
    qtbot.mousePress(button, left)
    window.speedCombo.setCurrentText("5x")  # changed while the button is pressed
    assert emu.time_scale == 50
    qtbot.mouseRelease(button, left, pos=QPoint(-50, -50))  # released outside the button
    qtbot.waitUntil(lambda: emu.time_scale == 5)
    window.close()


def test_window_fits_next_to_the_others(qtbot, tmp_path):
    """Full HD at 125%: 1536x864, minus the panel, the title bar and the joypad window (about 520 wide)"""
    pytest.importorskip("pyqtgraph")
    pytest.importorskip("OpenGL")
    args = argparse.Namespace(grbl="1.1", homing=True, speed=1, probe_z=-60, area=(200, 100, 90), no_3d=False,
                              link=str(tmp_path / ("long" * 30)))
    window = grbl_emulator_gui.EmulatorWindow(args)
    qtbot.addWidget(window)
    size = window.size().expandedTo(window.minimumSizeHint())
    assert window.view3d is not None and size.width() <= 1000 and size.height() <= 780
    window.close()


@pytest.mark.parametrize("place", ["right", "bottom-left"])
def test_place_window(qtbot, place):
    from PySide6.QtWidgets import QWidget
    from emulator.window_place import placeWindow
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(200, 100)
    window.show()
    placeWindow(window, place)
    area = window.screen().availableGeometry()

    def placed():
        frame = window.frameGeometry()
        return (frame.right() == area.right() and frame.top() == area.top() if place == "right" else
                frame.left() == area.left() and frame.bottom() == area.bottom())
    qtbot.waitUntil(placed)


def test_3d_path_and_spindle(view, emu):
    from emulator.view3d import COLORS
    run_moves(emu, b"G0 X10\nG1 Z-1 F500\nG1 Y20\nM3 S1000\n")
    view.refresh()
    assert [tuple(v) for v in view.vertices] == [(0, 0, 0), (10, 0, 0), (10, 0, 0), (10, 0, -1), (10, 0, -1), (10, 20, -1)]
    assert view.colors[0] == COLORS['rapid'] and view.colors[-1] == COLORS['cut']
    column = view.spindle.rotating[0].transform().column(3)
    assert (column.x(), column.y(), column.z()) == (10, 20, -1)
    angle = view.spindle.angle
    view.refresh()
    assert view.spindle.angle != angle
    emu.clear_toolpath()
    view.refresh()
    assert view.pathItems == []


def test_3d_long_path_is_split(view, emu, monkeypatch):
    monkeypatch.setattr("emulator.view3d.CHUNK", 10)
    for i in range(25):
        run_moves(emu, b"G91 G0 X1\n")
        view.refresh()
    assert len(view.pathItems) == 3
    assert [len(item.pos) for item in view.pathItems] == [20, 20, 10]


def test_3d_whole_spindle_is_visible(view, emu):
    assert view.low[2] <= emu.snapshot()['tool'][2] and view.high[2] >= emu.snapshot()['tool'][2] + 64


def test_3d_surface_follows_the_slope(view, emu):
    for x, y, z in view.surfaceKey:
        assert z == pytest.approx(-10 + 0.1 * x)
    emu.probe_surface = lambda x, y: -30
    view.refresh()
    assert all(z == -30 for _, _, z in view.surfaceKey)


def test_3d_working_area(view, emu):
    assert not view.areaItem.visible()
    low, high = view.low.copy(), view.high.copy()
    emu.receive(b"$130=250\n$21=1\n")
    view.refresh()
    assert view.areaItem.visible()
    pos = view.areaItem.pos
    assert len(pos) == 24  # the 12 edges of a box
    assert all((abs(a - b) > 0).sum() == 1 for a, b in zip(pos[::2], pos[1::2]))
    assert tuple(pos.min(axis=0)) == (-250, -290, -70) and tuple(pos.max(axis=0)) == (0, 0, 0)
    assert view.low[0] <= -250 and view.low[1] <= -290 and view.low[2] == -70  # all visible
    emu.receive(b"$21=0\n")
    view.refresh()
    assert not view.areaItem.visible()
    assert (view.low == low).all() and (view.high == high).all()


def test_2d_working_area(qtbot, emu):
    view = grbl_emulator_gui.ToolpathView(emu)
    qtbot.addWidget(view)
    view.show()
    run_moves(emu, b"G0 X10\n")
    view.refresh()
    bounds = view.bounds
    emu.receive(b"$21=1\n")
    run_moves(emu, b"G0 X-10\n")
    view.refresh()
    view.grab()
    assert view.area == ((-290, -290, -70), (0, 0, 0))
    assert view.bounds[0] < -290 and view.bounds[2] < -290
    assert len(view.segments) == 2  # the path is kept
    emu.receive(b"$21=0\n")
    view.refresh()
    assert view.area is None and view.bounds[0] > -100 and view.bounds[1] == bounds[1]


def test_3d_mouse(view, emu, qtbot):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QVector3D
    view.resize(400, 300)

    def drag(button):
        for etype, x, y in ((QEvent.Type.MouseButtonPress, 100, 100), (QEvent.Type.MouseMove, 140, 120)):
            p = QPointF(x, y)
            event = QMouseEvent(etype, p, p, button, button, Qt.KeyboardModifier.NoModifier)
            (view.mousePressEvent if etype == QEvent.Type.MouseButtonPress else view.mouseMoveEvent)(event)

    azimuth, center = view.opts['azimuth'], QVector3D(view.opts['center'])
    drag(Qt.MouseButton.LeftButton)
    assert view.opts['azimuth'] != azimuth and view.opts['center'] == center
    azimuth = view.opts['azimuth']
    drag(Qt.MouseButton.RightButton)
    assert view.opts['azimuth'] == azimuth and view.opts['center'] != center
    # the view doesn't move by itself anymore, until a double click
    center = QVector3D(view.opts['center'])
    run_moves(emu, b"G0 X500\n")
    view.refresh()
    assert view.opts['center'] == center
    view.mouseDoubleClickEvent(QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(1, 1), QPointF(1, 1),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
    assert view.autoFit and view.opts['center'] != center


def test_real_position_of_the_head(qtbot, tmp_path):
    args = argparse.Namespace(grbl="1.1", homing=False, speed=1, probe_z=-60, area=(200, 100, 90), link=str(tmp_path / "tty2"), no_3d=True)
    window = grbl_emulator_gui.EmulatorWindow(args)
    qtbot.addWidget(window)
    emu = window.emulator
    emu.stop()
    emu.z_backlash = 0.2
    run_moves(emu, b"$X\nG10 L20 P1 X0 Y0 Z0\nG0 Z-1\nG0 Z1\n")
    snap = emu.snapshot()
    assert snap['wpos'][2] == pytest.approx(1) and snap['headWork'][2] == pytest.approx(0.8)
    assert snap['mpos'][2] - snap['head'][2] == pytest.approx(0.2)
    window.refresh()
    assert "Z 0.800" in window.headWorkLabel.text() and "Z 1.000" in window.wposLabel.text()
    assert window.surfaceLabel.text() == "%.3f mm" % (snap['tool'][2] - emu.probe_surface(*snap['tool'][:2]))
    window.close()
