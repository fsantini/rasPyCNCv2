"""run_simulation.py: the command lines and the life cycle of the programs (replaced by dummies: the real rasPyCNC would
open the input devices of this machine)"""
import argparse
import os
import sys

import run_simulation

LONG = [sys.executable, "-c", "import time; time.sleep(60)"]


def short(code=0, delay=0.3):
    return [sys.executable, "-c", "import sys, time; time.sleep(%s); sys.exit(%d)" % (delay, code)]


def run(monkeypatch, commands):
    """Returns the exit code and checks that no program is left running"""
    started = []
    popen = run_simulation.subprocess.Popen

    def recordingPopen(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(run_simulation.subprocess, "Popen", recordingPopen)
    code = run_simulation.runAll(commands)
    assert len(started) == len(commands)
    assert all(proc.poll() is not None for proc in started)
    return code


def test_commands():
    args = argparse.Namespace(grbl="0.9", homing=True, speed=5, probe_z=-3, area=(100, 90, 80), headless=True, no_3d=True,
                              no_joypad=False, no_tiling=True)
    commands = run_simulation.buildCommands(args, ["-f"], "/x/tty", "Pad")
    assert list(commands) == ["Grbl emulator", "joypad emulator", "rasPyCNC"]
    assert all(os.path.exists(c[1]) for c in commands.values())
    assert commands["Grbl emulator"][2:] == ["--link", "/x/tty", "--grbl", "0.9", "--speed", "5", "--probe-z", "-3",
                                             "--area", "100", "90", "80",
                                             "--homing", "--no-3d", "--headless"]
    assert commands["joypad emulator"][2:] == ["--name", "Pad"]
    assert commands["rasPyCNC"][2:] == ["--port", "/x/tty", "--joypad", "Pad", "-f"]
    args.no_tiling = False
    commands = run_simulation.buildCommands(args, [], "/x/tty", "Pad")
    assert commands["Grbl emulator"][-2:] == ["--place", "right"]
    assert commands["joypad emulator"][-2:] == ["--place", "bottom-left"]
    assert commands["rasPyCNC"][-2:] == ["-qwindowgeometry", "+0+0"]
    assert "-qwindowgeometry" not in run_simulation.buildCommands(args, ["-f"], "/x/tty", "Pad")["rasPyCNC"]
    args.no_tiling = True
    args.no_joypad = True
    args.homing = False
    commands = run_simulation.buildCommands(args, [], "/x/tty", "Pad")
    assert commands["rasPyCNC"][2:] == ["--port", "/x/tty"] and len(commands) == 2
    assert "--no-homing" in commands["Grbl emulator"]


def test_closing_the_program_stops_everything(monkeypatch):
    assert run(monkeypatch, {"Grbl emulator": LONG, "joypad emulator": LONG, "rasPyCNC": short()}) == 0


def test_emulator_failure_is_reported(monkeypatch, capsys):
    assert run(monkeypatch, {"Grbl emulator": short(3), "rasPyCNC": LONG}) == 1
    assert "Grbl emulator ended with code 3" in capsys.readouterr().out


def test_continues_without_joypad(monkeypatch, capsys):
    assert run(monkeypatch, {"Grbl emulator": LONG, "joypad emulator": short(1, 0), "rasPyCNC": short(0, 1.5)}) == 0
    out = capsys.readouterr().out
    assert "continuing without joypad" in out and "rasPyCNC ended:" in out
