#!/usr/bin/env python3
# rasPyCNCController - complete simulation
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
Starts the complete simulation: the Grbl emulator, the joypad emulator and rasPyCNC, connected to each other.

    python3 run_simulation.py [--grbl 1.1|0.9] [--no-homing] [--speed 5] [--area X Y Z]
                              [--headless] [--no-joypad] [rasPyCNC options]

Closing rasPyCNC or the Grbl emulator (or Ctrl-C) ends the simulation. Closing the joypad only unplugs it.
"""

import argparse
import os
import signal
import subprocess
import sys
import tempfile
import time

from emulator.grbl_core import DEFAULT_SURFACE_Z, DEFAULT_TRAVEL

HERE = os.path.dirname(os.path.abspath(__file__))


def script(*path):
    return [sys.executable, os.path.join(HERE, *path)]


def buildCommands(args, appArgs, link, joypadName):
    """name -> command line of each program, in starting order"""
    emulator = script("emulator", "grbl_emulator_gui.py") + [
        "--link", link, "--grbl", args.grbl, "--speed", str(args.speed), "--probe-z", str(args.probe_z),
        "--area"] + [str(size) for size in args.area]
    emulator.append("--homing" if args.homing else "--no-homing")
    if args.no_3d:
        emulator.append("--no-3d")
    if args.headless:
        emulator.append("--headless")
    if not args.no_tiling:
        emulator += ["--place", "right"]
    commands = {"Grbl emulator": emulator}
    app = script("raspyCNC.py") + ["--port", link]
    if not args.no_joypad:
        commands["joypad emulator"] = script("emulator", "joypad_emulator_gui.py") + ["--name", joypadName]
        if not args.no_tiling:
            commands["joypad emulator"] += ["--place", "bottom-left"]
        app += ["--joypad", joypadName]  # not a real joypad that may be connected too
    if not args.no_tiling and not {"-f", "--fullscreen"} & set(appArgs):
        app += ["-qwindowgeometry", "+0+0"]  # Qt option: top left
    commands["rasPyCNC"] = app + appArgs
    return commands


def stopAll(processes):
    for proc in processes.values():
        if proc.poll() is None:
            proc.terminate()
    for proc in processes.values():
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def runAll(commands):
    """Runs the programs until one of them ends (except the joypad, which is optional). Returns the exit code."""
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    processes = {}
    try:
        for name, command in commands.items():
            # own session: Ctrl-C reaches only this script, which then stops the programs
            processes[name] = subprocess.Popen(command, env=env, start_new_session=True)
        joypadRunning = "joypad emulator" in processes
        while True:
            for name, proc in processes.items():
                code = proc.poll()
                if code is None:
                    continue
                if name != "joypad emulator":
                    print("%s ended%s: closing the simulation" % (name, " with code %d" % code if code else ""))
                    return 1 if code else 0
                if joypadRunning:
                    joypadRunning = False
                    print("The joypad emulator %s: continuing without joypad"
                          % ("could not run" if code else "was closed"))
            time.sleep(0.1)
    except KeyboardInterrupt:
        return 0
    finally:
        stopAll(processes)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run rasPyCNC with an emulated Grbl board and an emulated joypad",
        epilog="All other options are passed to raspyCNC.py, e.g. -f")
    parser.add_argument("--grbl", default="1.1", choices=["1.1", "0.9"], help="emulated Grbl version")
    parser.add_argument("--homing", action=argparse.BooleanOptionalAction, default=True,
                        help="the machine starts locked and must be homed")
    parser.add_argument("--speed", type=float, default=1, help="simulation speed factor")
    parser.add_argument("--area", type=float, nargs=3, metavar=("X", "Y", "Z"), default=DEFAULT_TRAVEL,
                        help="size of the working area in mm. Default: %g %g %g" % DEFAULT_TRAVEL)
    parser.add_argument("--probe-z", type=float, default=DEFAULT_SURFACE_Z,
                        help="machine Z of the probe surface. Default: %(default)g")
    parser.add_argument("--no-3d", action="store_true", help="no 3D view in the Grbl emulator")
    parser.add_argument("--headless", action="store_true", help="run the Grbl emulator without its window")
    parser.add_argument("--no-tiling", action="store_true", help="don't arrange the windows on the screen")
    parser.add_argument("--no-joypad", action="store_true",
                        help="no virtual joypad: use the real one, if connected")
    args, appArgs = parser.parse_known_args(argv)

    def terminate(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    # private names, so that several simulations (or a separately started emulator) don't interfere
    with tempfile.TemporaryDirectory(prefix="raspycnc-") as folder:
        return runAll(buildCommands(args, appArgs, os.path.join(folder, "ttyGRBL"),
                                    "rasPyCNC Virtual Joypad %d." % os.getpid()))


if __name__ == "__main__":
    sys.exit(main())
