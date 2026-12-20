import math

import pytest

from gcode.GCodeAnalyzer import GCodeAnalyzer, MovementGCode
from gcode.gcodeconv import GCodeConverter
from gcode.GCodeRunner import truncateGCode
from gcode.GrblWriter import suppressAllInvalidGCodes, ZCompensation, parseStatus


def analyze(lines, **kw):
    a = GCodeAnalyzer(**kw)
    for l in lines:
        a.Analyze(l)
    return a


def test_absolute_relative_moves():
    a = analyze(["G90", "G0 X10 Y5 Z2", "G91", "G1 X1 Y1 Z-1 F100"])
    assert a.getPosition() == (11, 6, 1)
    assert a.relative


def test_imperial_units():
    a = analyze(["G20", "G0 X1 Y2"])
    assert a.getPosition() == pytest.approx((25.4, 50.8, 0))


def test_modal_moves_and_unspaced_gcode():
    # "G1X10Y10" (no spaces) followed by modal lines
    a = analyze(["G1X10Y10F600", "X20", "Y30"])
    assert a.getPosition() == (20, 30, 0)


def test_converter_modal():
    c = GCodeConverter()
    assert c.convert("G1X10Y10") == "G1X10Y10"
    assert c.convert("X5") == "G1 X5"
    assert c.convert("G0 Z1") == "G0 Z1"
    assert c.convert("Y2") == "G0 Y2"


def test_multiple_codes_on_one_line():
    # the original passed re.I as the maxsplit argument of re.split: more than 2 codes were not split
    a = analyze(["G90 G21 G0 X5 Y5", "G91 G20 G1 X1 F10"])
    assert a.getPosition() == pytest.approx((5 + 25.4, 5, 0))
    assert not a.metric and a.relative


def test_nonmovement_codes_are_kept():
    a = GCodeAnalyzer()
    a.Analyze("G90 G1 X10 M3 S1000")
    assert a.lastMovementGCode is not None
    assert "G90" in a.lastNonMovementCodes and "M3" in a.lastNonMovementCodes


def test_g53_machine_coordinates():
    a = analyze(["G10 P0 L20 X0 Y0 Z0", "G0 X10 Y10 Z10", "G10 P0 L20 X0 Y0 Z0"])
    # work = machine - 10. A G53 move to machine 0,0,0 is work -10,-10,-10 (Z used to be wrong)
    a.Analyze("G53 G0 X0 Y0 Z0")
    assert a.getPosition() == pytest.approx((-10, -10, -10))
    assert a.getMachineXYZ() == pytest.approx((0, 0, 0))


def test_g10_offsets():
    a = analyze(["G0 X10 Y20 Z5", "G10 P0 L20 X0 Y0"])
    assert a.getWorkXYZ() == (0, 0, 5)
    assert a.getMachineXYZ() == (10, 20, 5)


def test_time_and_travel():
    a = analyze(["G1 X60 F600"])  # 60 mm at 600 mm/min = 0.1 min
    assert a.getTravelTime() == pytest.approx(0.1)
    a = analyze(["G1 X10 F100", "G2 X10 Y0 I-10 J0"])  # full circle, r=10
    assert a.getTravelLen() == pytest.approx(10 + 2 * math.pi * 10)


def test_feed_only_line():
    a = analyze(["F300", "G1 X30"])
    assert a.getTravelTime() == pytest.approx(0.1)


def test_bounding_box():
    a = analyze(["G0 X-5 Y3", "G1 X12 Y-4 Z-1 F100"])
    assert a.getBoundingBox() == ((-5, -4, -1), (12, 3, 0))


def test_undo():
    a = analyze(["G0 X10"])
    a.Analyze("G0 X20")
    a.undo()
    assert a.getPosition() == (10, 0, 0)


def test_sync_status_work_only():
    # Grbl 1.1 with $10=0 only reports WPos: used to crash
    a = GCodeAnalyzer()
    a.syncStatusWithGrbl({'type': 'Work', 'position': (1.0, 2.0, 3.0)})
    assert a.getPosition() == (1.0, 2.0, 3.0)
    a.syncStatusWithGrbl({'type': 'Machine', 'position': (11.0, 12.0, 13.0)},
                         {'type': 'Work', 'position': (1.0, 2.0, 3.0)})
    assert a.getMachineXYZ() == (11.0, 12.0, 13.0)


def test_host_commands_and_comments():
    a = analyze(["(comment X100)", "; X100", "@pause", "G0 X1 ; X5", "$J=G91 X100 F100"])
    assert a.getPosition() == (1, 0, 0)


def test_split_movement():
    m = MovementGCode(1)
    m.startX, m.startY, m.startZ = 0, 0, 0
    m.x, m.y, m.z = 40, 0, 0
    parts = m.splitMovement(10)
    assert len(parts) == 4
    assert parts[-1].x == 40


def test_truncate_and_suppress():
    assert truncateGCode("G1 X1.123456 Y-2.5") == "G1 X1.1234 Y-2.5"
    assert suppressAllInvalidGCodes("M6 T1").strip() == ""
    assert suppressAllInvalidGCodes("M66 P1") == "M66 P1"
    assert suppressAllInvalidGCodes("G0 X1 M06").strip() == "G0 X1"


def test_zcompensation_interpolation():
    zc = ZCompensation((0, 20), (0, 10), 10)
    assert zc.nPointsX == 3 and zc.nPointsY == 2
    assert not zc.isValid()  # used to raise TypeError
    plane = lambda x, y: 0.1 * x - 0.2 * y
    for i, (x, y) in enumerate(zc.getProbePoints()):
        zc.setZValue(i, plane(x, y))
    assert zc.isValid()
    for x, y in [(0, 0), (5, 5), (13, 2.5), (20, 10), (17, 9)]:
        assert zc.getZValue(x, y) == pytest.approx(plane(x, y))
    # outside the grid: clamped
    assert zc.getZValue(-5, -5) == pytest.approx(plane(0, 0))
    # serpentine order
    assert zc.getProbePoints()[:4] == [(0, 0), (10, 0), (20, 0), (20, 10)]


def test_parse_status():
    s = parseStatus("<Idle|MPos:1.000,2.000,3.000|FS:0,0|WCO:1.000,1.000,1.000>")
    assert s['state'] == 'Idle' and s['Machine'] == (1, 2, 3) and s['Work'] is None and s['WCO'] == (1, 1, 1)
    s = parseStatus("<Run,MPos:1.000,2.000,3.000,WPos:0.000,1.000,2.000>")
    assert s['state'] == 'Run' and s['Work'] == (0, 1, 2)
    assert parseStatus("ok") is None
