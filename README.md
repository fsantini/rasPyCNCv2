rasPyCNC - Python 3 / PySide6 version
=====================================

A G-code sender for Grbl CNC machines, designed for a Raspberry Pi with a 480x320 touchscreen and a joypad. This is
the Python 3 / PySide6 (Qt 6) port of [rasPyCNC](https://github.com/fsantini/rasPyCNCController).

![Jog screen](docs/images/jog.png)

The repository also contains a **Grbl emulator with a graphical interface**. It connects to the program through a virtual
serial port, so you can test everything without a CNC machine.

## Documentation

| Document                                     | Contents                                                           |
|----------------------------------------------|--------------------------------------------------------------------|
| [User guide](docs/user-guide.md)             | Installation on the Raspberry Pi, starting the program, the screens, joypad/keypad/Shuttle controls, checking, probing, errors, and all configuration settings. |
| [Raspberry Pi image](docs/raspberry-pi-image.md) | Wizard that creates an SD card image which installs and starts rasPyCNC by itself. |
| [Grbl emulator](docs/emulator.md)            | How to use the G-code simulator to test the program: the window, faults, probe surface, headless mode, use in tests. |
| [Developer guide](docs/developer-guide.md)   | Code layout, threading rules, Grbl protocol notes, tests, UI files, writing a jogger. |
| [Changes](docs/changes.md)                   | Differences from the Python 2 version and the bugs fixed in the port. |

## Quick start

Install the dependencies. On Raspberry Pi OS Bookworm, use `PySide6-Essentials<6.8`; see the
[user guide](docs/user-guide.md#installation).

    pip install -r requirements.txt

Try the program without any hardware:

    python3 raspyCNC.py -d

Or run the complete simulation, with the Grbl emulator and a virtual joypad in their own windows:

    pip install -r requirements-emulator.txt    # optional: 3D view
    python3 run_simulation.py

Test it against the emulator. Run the emulator in a second terminal:

    python3 emulator/grbl_emulator_gui.py
    python3 raspyCNC.py -p /tmp/ttyGRBL

Create an SD card image for the Raspberry Pi with a graphical wizard (needs `sudo apt install mtools`):

    python3 create_image.py

The wizard can also write the image to the card. To do it later:

    python3 write_sd_card.py raspycnc.img

Run it on the machine, fullscreen on the touchscreen:

    python3 raspyCNC.py -f -platform linuxfb

Run the tests:

    pip install -r requirements-dev.txt
    python3 -m pytest

## License

GPL v3, see `LICENSE.txt`. `gcode/GrblWriter.py` contains code from Will Welch
(https://github.com/welch/shapeoko). `gcode/GCodeAnalyzer.py` contains code from RepetierHost (Apache 2.0 License).
