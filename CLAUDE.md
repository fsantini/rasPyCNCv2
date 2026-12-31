# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

rasPyCNC is a Grbl G-code sender with a Qt GUI, for a Raspberry Pi with a 480x320 touchscreen plus a joypad (or ShuttleXpress / numeric keypad). This repository is the Python 3 / PySide6 port of the original Python 2 project (https://github.com/fsantini/rasPyCNCController), plus a Grbl emulator (`emulator/`) and a pytest suite. Linux-only: input devices are read through `evdev`.

Documentation is in `docs/`: `user-guide.md`, `raspberry-pi-image.md` (`create_image.py` and `pi_image/`: wizard for a DietPi image), `emulator.md`, `developer-guide.md` (layout, threading rules, protocol notes, tests) and `changes.md` (differences from the Python 2 version).

## Commands

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest                                   # all tests (offscreen, never opens real input devices)
.venv/bin/python -m pytest tests/test_ui.py -k job_end       # a single test
python3 raspyCNC.py -d                                       # whole program against an in-process emulator
python3 run_simulation.py                                    # Grbl emulator + virtual joypad (uinput) + program
python3 emulator/grbl_emulator_gui.py & python3 raspyCNC.py -p /tmp/ttyGRBL   # against the emulator GUI over a pty
python3 create_image.py                                      # wizard for the Raspberry Pi SD card image (needs mtools)
UIC=.venv/bin/pyside6-uic ./rebuild_ui.sh                    # regenerate *_ui.py from the 480x320 *.ui files
```

Edit `.ui` files and regenerate; never hand-edit `*_ui.py`. `rebuild_ui_expand.sh` builds the resizable `*_expand.ui` variants into the same outputs, so UI changes usually go in both `.ui` files.

## Constraints

- Must keep running on Raspberry Pi OS Bookworm: Python 3.11 and PySide6 ≤ 6.7 (newer PySide6 wheels need glibc 2.39). Don't use newer syntax or APIs.
- Blocking Grbl calls (`do_command`, probing, homing, `open`, ...) never run in the GUI thread: submit them to `gcode/TaskWorker.py`. Jobs stream in the `GCodeRunner` thread, which talks to the GUI only through flags and signals.
- Cross-thread signals must be connected to methods of QObjects living in the GUI thread, not to lambdas.
- `GrblWriter` serialises command/response transactions with `_lock`; real-time bytes (soft reset, jog cancel) use only `_write_lock`. Grbl 0.9 must never receive 0x85 (jog cancel); Grbl 1.1 refuses G-code with error:9 while in Jog state (`wait_idle()` after jogging).
- Input devices are owned by `InputHub` in `pyJoy/JoyEvdev.py` (one grab per device for the whole session); screens only activate/release consumers. `MainWindow` stops all input before switching screens.
- Settings live in `pycnc_config.py`; UI strings may contain `%EXPR%` placeholders evaluated against it (`string_format.py`).
- New modules of the program must be listed in `APP_FILES`/`APP_DIRS` (or `CONFIG_FILES`, for `raspycnc-config`) in `pi_image/builder.py`, or they are missing from the Raspberry Pi image. `pi_image/target/` runs on Debian Trixie (systemd, no desktop, Qt `linuxfb`).
- Bugs should be reproduced with the emulator first; extend `emulator/grbl_core.py` (and `tests/test_emulator.py`) when it doesn't behave like real Grbl.
