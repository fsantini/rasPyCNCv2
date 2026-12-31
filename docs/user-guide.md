# rasPyCNC user guide (Python 3 version)

rasPyCNC is a G-code sender for CNC machines controlled by Grbl (0.9 or 1.1). It is designed for a Raspberry Pi with
a 480x320 touchscreen, a USB joypad and, optionally, a ShuttleXpress and a numeric keypad. Everything can be done
with the joypad alone, so you don't need to touch the screen while the machine is running.

> **Use at your own risk.** A G-code sender moves a machine with sharp, fast tools. Before using it on your
> machine, test new versions and new configurations with the [emulator](emulator.md). Always keep a hardware
> emergency stop at hand.

- [Installation](#installation)
- [Starting the program](#starting-the-program)
- [Screens](#screens): connection, jog, file list, run, pause
- [Input devices](#input-devices): joypad, numeric keypad, ShuttleXpress
- [Checking G-code](#checking-g-code)
- [Probing](#probing) and an example PCB workflow
- [Host commands](#host-commands)
- [Errors, alarms and stops](#errors-alarms-and-stops)
- [Configuration reference](#configuration-reference)

## Installation

You need:

- the [ready-made image](raspberry-pi-image.md), which installs everything by itself: you can skip this section;

or, to install it by hand:

- a Raspberry Pi 3, 4 or 5 with the **64-bit** Raspberry Pi OS (any Linux PC works too);
- Python 3.9 or newer;
- PySide6 6.5 or newer, pyserial, evdev and psutil.

### Raspberry Pi OS Trixie (13)

    sudo apt install python3-pyside6.qtwidgets python3-serial python3-evdev python3-psutil

### Raspberry Pi OS Bookworm (12)

PySide6 versions 6.8 and newer need a newer C library (glibc 2.39) than Bookworm has. Install 6.7 from pip in a
virtual environment:

    sudo apt install python3-venv python3-serial python3-evdev python3-psutil
    python3 -m venv --system-site-packages ~/raspycnc-venv
    ~/raspycnc-venv/bin/pip install "PySide6-Essentials<6.8"

Then start the program with `~/raspycnc-venv/bin/python3` instead of `python3`.

### 32-bit Raspberry Pi OS

There is no PySide6 on pip for 32-bit ARM. Install the 64-bit OS, or use the distribution's PySide6 packages if your
release has them.

### Permissions

The program reads the serial port and the input devices directly, and without a desktop it also draws directly on the
screen. Add your user to the groups that own these devices, then log out and in again:

    sudo usermod -aG dialout,input,video $USER

### Getting the program

Clone the repository on the Pi:

    git clone https://github.com/fsantini/rasPyCNCv2.git

The program runs from the repository folder; it doesn't need to be installed.

## Starting the program

    cd rasPyCNCv2
    python3 raspyCNC.py [-f] [-p PORT] [-d [--dummy-version 0.9]] [--joypad NAME] [Qt options]

| Option            | Meaning                                                                          |
|-------------------|----------------------------------------------------------------------------------|
| `-f`, `--fullscreen` | Fill the whole screen (normal use on the touchscreen).                        |
| `-p`, `--port PORT`  | Serial port of the Grbl board, a path or a glob pattern. Default: `SERIAL_PATTERN` in `pycnc_config.py` (`/dev/ttyACM*`, the usual name of an Arduino Uno). |
| `-d`, `--dummy`      | Don't use a serial port: talk to a built-in Grbl emulator. Good for trying the program. `--dummy-version 0.9` emulates Grbl 0.9. |
| `--joypad NAME`      | Use the joypad whose device name contains `NAME`, instead of `JOY_IDENTIFIER` in `pycnc_config.py`. |
| Qt options           | Passed to Qt, e.g. `-platform linuxfb`.                                        |

### Running on the touchscreen without a desktop

On a Pi that boots to the console (no desktop), Qt can draw directly on the screen:

    python3 raspyCNC.py -f -platform linuxfb

If the touchscreen doesn't respond, tell Qt which input device it is. To find the event number, see
`cat /proc/bus/input/devices`:

    QT_QPA_GENERIC_PLUGINS=evdevtouch:/dev/input/event0 python3 raspyCNC.py -f -platform linuxfb

The screens are designed for exactly 480x320 pixels. For this reason the program turns off Qt's automatic scaling
(`QT_ENABLE_HIGHDPI_SCALING=0`) and uses 96 dpi fonts (`QT_FONT_DPI=96`). If you set these environment variables
yourself, your values are used.

On a larger screen you can use the resizable version of the screens. Rebuild them with `./rebuild_ui_expand.sh`
(needs `pyside6-uic`); `./rebuild_ui.sh` goes back to the 480x320 layout.

### Starting automatically

For example with a systemd service, `/etc/systemd/system/raspycnc.service` (adapt the user and paths):

    [Unit]
    Description=rasPyCNC
    After=multi-user.target

    [Service]
    User=pi
    WorkingDirectory=/home/pi/rasPyCNCv2
    ExecStart=/usr/bin/python3 raspyCNC.py -f -platform linuxfb
    Restart=on-failure

    [Install]
    WantedBy=multi-user.target

Then `sudo systemctl enable --now raspycnc`.

## Screens

### Connection (splash screen)

At startup, and after every reset or lost connection, the program shows a splash screen while it looks for the Grbl
board. It retries every second until it finds one, so it's fine to start the program before switching the machine on.

After connecting:

- **If homing is enabled** in Grbl (`$22=1`), the program asks to run the homing cycle. After a reconnection, it then
  offers to move back to the previous position.
- **If homing fails** (e.g. a limit switch isn't found, or the emergency stop is pressed), the reason is shown. *Retry*
  reconnects and starts homing again. *Unlock* continues without homing: the machine position is then unknown, so set
  your work zero again and be careful with the limits of the machine. *Close* exits the program.
- **If Grbl is in alarm state** (e.g. after an emergency stop), the program asks whether to unlock it (`$X`). Answer
  *No* if you want to check the machine first. In alarm state, Grbl refuses all moves.

### Jog screen

![Jog screen](images/jog.png)

The main screen. From here you move the machine, set the work origin, probe, load a file and start it.

- **Current Pos**: the work position (X, Y, Z) in mm.
- **Bounding box**: the minimum (top row) and maximum (bottom row) X, Y, Z of the loaded file, in work coordinates.
  Use it to check that the part fits in the stock.
- **Estimated time** of the loaded file.
- **Probe** opens the probing screen, and **Compensate** turns the grid and backlash compensations on and off: see
  [Probing](#probing) (only shown if `ENABLE_PROBING = True`).
- **Run (9)**: run the loaded file. The number in brackets is the joypad button that does the same.
- **Load (10)**: open the file list.
- **X**: exit the program.

### File list

![File list](images/filelist.png)

The left pane lists the mounted drives (USB sticks appear automatically), plus the folders in `EXTRA_MOUNTPOINTS`.
The right pane lists the folders (bold) and the G-code files (`.nc`, `.ngc`, `.gc`, `.gcode`) of the current folder.

With the joypad:

- **hat up/down**: move the selection;
- **hat left/right**: switch between the drive list and the folder;
- **button 1**: open the selected folder, or the selected drive;
- **OK (button 9)**: load the selected file (on a folder, opens it);
- **Cancel (button 10)**: go back without loading.

When a file is loaded, the program analyzes it in the background and shows its bounding box and estimated time. If
`CHECK_GCODE` is on, the program also offers to check the file (see [Checking G-code](#checking-g-code)).

### Run screen

![Run screen](images/run.png)

While a job runs, the estimated time is replaced by a progress bar.

- **STOP** (or joypad button 9): emergency stop. Grbl is reset immediately: the machine stops, but Grbl loses track
  of the position (the motors may have lost steps). The program reconnects and offers to unlock the machine. Check the
  zero before running again.
- **Pause** (or joypad button 10): see below.

### Pause

Pausing lets you move the machine during a job, e.g. to clean chips or check a cut:

1. Press **Pause**. The program lets Grbl finish the moves already sent, remembers the position, and goes back to the
   jog screen.
2. Jog as needed. The buttons now read **Cancel (9)** and **Resume (10)**.
3. **Resume** moves the tool back safely and continues the job. The tool first rises to its highest saved Z, then
   moves in X/Y, then goes down to the saved Z. **Cancel** abandons the job.

You can also put a pause in the G-code file with the [`@pause` host command](#host-commands).

## Input devices

### Joypad

Any USB gamepad that Linux recognizes. The default configuration matches a generic USB "Game Controller" with
10 buttons, one hat (D-pad) and two analog sticks.

| Control                      | Jog screen                           | File list           | Run screen   |
|------------------------------|--------------------------------------|---------------------|--------------|
| Left stick                   | move X/Y, fast (speed proportional to deflection) | –      | –            |
| Right stick                  | move X/Y, slow                       | –                   | –            |
| Hat (D-pad)                  | move X/Y slowly                      | move the selection  | –            |
| Buttons 5 / 6                | Z up / down                          | –                   | –            |
| Buttons 7 / 8                | Z up / down, slower                  | –                   | –            |
| Button 1                     | set X, Y and Z zero here             | open folder/drive   | –            |
| Button 2                     | set Z zero here                      | –                   | –            |
| Button 3                     | go to work zero (see below)          | –                   | –            |
| Button 9                     | Run (Cancel during pause)            | OK                  | STOP         |
| Button 10                    | Load (Resume during pause)           | Cancel              | Pause        |

**Go to zero** is a single rapid move (`G0`) in a straight line to X0 Y0 Z0. If clamps or the part are in the way,
raise Z first.

The movement continues as long as you hold the stick or button. The speed is proportional to the stick deflection
times the multiplier in the configuration. With Grbl 1.1 the movement is a smooth jog that
stops as soon as you let go. With Grbl 0.9 it is made of short moves. Speeds are limited by `MIN_FEED`/`MAX_FEED` and
`MIN_FEED_Z`/`MAX_FEED_Z`.

Button numbers are as printed on most gamepads (starting at 1). In `pycnc_config.py`, buttons are counted from 0.

If your joypad is different, see [Joypad configuration](#joypad-configuration).

### Numeric keypad

A USB numeric keypad (or a keyboard) can jog in 1 mm steps:

| Key   | Action          |
|-------|-----------------|
| 4 / 6 | X − / X +       |
| 2 / 8 | Y − / Y +       |
| 3 / 9 | Z − / Z +       |
| 5     | go to work zero |
| 0     | set X, Y, Z zero |
| Enter | set Z zero      |

### ShuttleXpress

The Contour ShuttleXpress (5 buttons, a jog wheel and a shuttle ring):

- **Buttons 1, 2, 3** select the X, Y and Z axis. The machine only moves while you **hold** one of them.
- **Axis button + jog wheel** (the inner, clicking wheel): moves the axis by one step per click. Press **button 5** to
  cycle the step size (`SHUTTLE_STEPSIZES`: 0.1 mm at start, then 1 and 10 mm). The current step is shown in the title of the position box.
- **Axis button + shuttle ring** (the outer, spring-loaded ring): moves the axis continuously, faster the more the
  ring is turned.
- **Axis button + button 4**: set the zero of that axis.

## Checking G-code

With `CHECK_GCODE = True`, the program offers to run each newly loaded file in Grbl's **check mode** (`$C`). In check
mode, Grbl parses every line and reports errors without moving. If a line has an error, the program shows the line and
the error, and you can:

- **Ignore** the error and continue checking;
- **Abort** the check.

When the whole file is OK, the program appends the comment `(raspycnc checked)` to the file, so it isn't checked
again the next time. If the file is read-only, the check simply isn't remembered.

Codes listed in `SUPPRESS_GCODE` (by default the tool change `M6`, which Grbl doesn't support) are removed from the
lines, together with their parameters (e.g. `T1`), before sending. The rest of the line is sent.

## Probing

Probing needs an electrical touch probe connected to the Grbl probe pin, and `ENABLE_PROBING = True`.
[Here's an example of a probe](https://www.shapeoko.com/forum/viewtopic.php?f=4&t=6444&p=50333#p50331).

Press **Probe** in the jog screen. The program asks you to confirm that the tool is at a safe height and that the probe is
connected, then opens the probing screen. **Back** (or the joypad button shown on it) returns to the jog screen.

- **Z Probe** moves down until the tool touches (at most `PROBING_DISTANCE` mm, at `PROBING_FEED` mm/min). It sets the
  work Z zero at the touch point, then goes back to the starting height. Use it to set the zero on the surface, or
  after a tool change.
- **Grid Probe** (needs a loaded file) probes a grid of points every `PROBING_SPACING` mm over the file's bounding
  box (X/Y, in work coordinates). The screen shows the area and the number of points. It starts from the minimum corner, so
  the last row and column can be up to one spacing beyond the box. Make sure there is room for that! The first point
  becomes the work Z zero. The grid compensation is then turned on.
- **Z Backlash** measures the play of the Z axis: how far the motor turns, when Z changes direction, before the tool moves.
  Z goes down until the tool touches, up until the contact opens, and down until it touches again. The last two steps are
  repeated `BACKLASH_CYCLES` times, then the tool goes back to the starting height. A dialog shows the average, and the
  smallest and largest value in each direction. The averages for the two directions are stored, also for the next times
  that the program is started. The compensation is not turned on automatically.

The backlash includes the play of the probe itself: a tool on a conductive plate has almost none, but a mechanical switch
opens and closes at different heights. If the values are very different, check that the tool and the plate are fixed and
clean. The weight of the spindle can hide a part of the backlash.

### Compensation

The two boxes under **Compensate**, in the jog screen, turn the compensations on and off:

- **Grid** adjusts Z continuously to follow the surface measured by the grid probe. This keeps the cutting depth constant on
  boards that are not perfectly flat. It is available after a grid probe, until the program is closed.
- **Backlash** is available when a backlash is stored. Each time Z changes direction, in a job or while jogging, the program
  first sends a `G0` that takes up the backlash. It is off when the program starts.

Some details of the grid compensation:

- Lines and arcs (`G2`/`G3`) are cut into pieces, also in files in inches or with relative coordinates. The tool stays within
  about 0.005 mm of the surface interpolated between the probed points. Smaller bumps between the points are not seen: reduce
  `PROBING_SPACING` if the board is very uneven.
- The grid stays where it was probed when you change the X/Y zero. When you set Z=0, or run **Z Probe** after a tool change,
  the compensation is relative to that point, which can be anywhere on the board.
- Outside the grid, the height of the nearest edge is used.
- Jogging and moves in machine coordinates (`G53`) are not compensated.
- Vertical arcs (`G18`, `G19`) are moved to the height of their start, but don't follow the surface.
- If the board is moved, or the machine is homed at another position, probe the grid again.

Some details of the backlash compensation:

- The average of the two stored values is used in both directions. With a different value for each direction, the tool would
  drift by their difference at each change of direction.
- After the `G0`, the work coordinates are moved by the same amount with the tool length offset (`G43.1`). Otherwise the next
  absolute Z would undo it. Files with `G43.1` or `G49` still work.
- X and Y stop for a moment at each change of direction of Z.
- Turning it on or off doesn't move the tool, but the Z shown can change by the backlash. Turn it on before setting the zero.
- Machine coordinates (`G53`) are those of the motor.

If the probe doesn't touch (or open, for the backlash) within the maximum distance, Grbl goes into alarm state. The program then offers to unlock
the machine.

### Example: milling a single-sided PCB

1. Design the PCB and convert it to G-code (e.g. with pcb2gcode or FlatCAM).
2. Fix the board on the machine.
3. Load the etching file.
4. Jog to where the board starts, and set zero (button 1).
5. Connect the probe, press **Probe** and run **Grid Probe**. Disconnect the probe.
6. Run the etching job. The program follows the board surface.
7. Change to the drilling bit. Load the drilling file.
8. Connect the probe, press **Probe** and run **Z Probe** (the new bit has a different length). Disconnect the probe.
9. Run the drilling job. Repeat for the outline.

You can try this workflow with a tilted probe surface in the [emulator](emulator.md#probe-surface).

## Host commands

Put `@pause` in a comment of a G-code file to pause the job there, e.g. for a tool change:

    G0 Z10
    (@pause)
    ; @pause     (also works)

The job pauses as if you had pressed Pause.

## Errors, alarms and stops

| What happens                                    | What the program does                                          |
|-------------------------------------------------|----------------------------------------------------------------|
| Grbl reports an error for a line during a job   | Pauses sending and shows the line and the error. **Ignore** continues with the next line; **Abort** stops the job. |
| Grbl reports an error outside a job (e.g. a jog) | Shows the error and offers to reset Grbl.                     |
| An alarm (limit switch, probe failure)          | Grbl locks itself. The program shows the alarm and offers to unlock it (`$X`). |
| STOP pressed                                    | Resets Grbl immediately, reconnects, and offers to unlock it.  |
| The USB cable is unplugged, or Grbl stops answering | Goes back to the connection screen and reconnects automatically. |
| Grbl resets by itself                           | Detects the restart and restores the work coordinates.         |

All these cases can be reproduced with the [emulator](emulator.md#faults-and-controls).

## Configuration reference

All settings are in `pycnc_config.py`, a Python file. Changes are applied when the program is restarted.

If the environment variable `RASPYCNC_CONFIG` contains the name of a JSON file, its settings replace those in
`pycnc_config.py`, e.g. `{"MAX_FEED": 3000, "SERIAL_PATTERN": "/dev/ttyUSB*"}`. Key assignments (`KEY_*`) can't be set
there. The program doesn't start if the file contains an unknown setting or a value of the wrong type. The
[Raspberry Pi image](raspberry-pi-image.md) uses this for `/etc/raspycnc/config.json`.

### Connection

| Setting                  | Default         | Meaning                                                          |
|--------------------------|-----------------|------------------------------------------------------------------|
| `SERIAL_PATTERN`         | `/dev/ttyACM*`  | Serial port glob pattern (overridden by `-p`). Use `/dev/ttyUSB*` for boards with a USB-serial chip. |
| `BAUD`                   | 115200          | Baud rate (Grbl's default).                                      |
| `SERIAL_CONNECT_TIMEOUT` | 5.0             | Seconds to wait for Grbl's welcome message.                      |
| `SERIAL_DEBUG`           | False           | Print the serial traffic to the terminal.                        |
| `CHECK_GCODE`            | True            | Offer to check new files in check mode.                          |

### Files and G-code

| Setting             | Default                       | Meaning                                         |
|---------------------|-------------------------------|-------------------------------------------------|
| `GCODE_PATTERN`     | `.nc .ngc .gc .gcode`         | Regular expressions of the files shown.          |
| `EXTRA_MOUNTPOINTS` | `['/media/gcode']`            | Extra folders listed with the drives (shown only if they exist). |
| `SUPPRESS_GCODE`    | `['M6', 'M06']`               | Codes removed (with their parameters) before sending. |
| `G0_FEED`           | 5000                          | Rapid speed used for the time estimate. The program uses Grbl's max rate (`$110`) if it can read it. |

### Jogging

| Setting                       | Default      | Meaning                                              |
|-------------------------------|--------------|------------------------------------------------------|
| `JOG_KEYBOARD_ENABLED`, `JOG_JOYPAD_ENABLED`, `JOG_SHUTTLE_ENABLED` | True | Enable each input device. A device that isn't connected is ignored. |
| `STD_FEED`, `STD_FEED_Z`      | 2000, 1000   | Feed rate (mm/min) for step moves and "go to zero".  |
| `MIN_FEED`, `MAX_FEED`        | 500, 4000    | X/Y jog speed range (mm/min).                        |
| `MIN_FEED_Z`, `MAX_FEED_Z`    | 100, 1000    | Z jog speed range (mm/min).                          |
| `BTN_REPEAT`                  | 100          | Repeat interval (ms) of held buttons and sticks.     |

### Joypad configuration

The wizard of the [Raspberry Pi image](raspberry-pi-image.md#joypad) can find these settings: it asks you to press the
buttons.

The joypad is read through evdev. To see the names and codes your device sends, use `evtest`
(`sudo apt install evtest`).

| Setting             | Meaning                                                                                |
|---------------------|----------------------------------------------------------------------------------------|
| `JOY_IDENTIFIER`    | A part of the device name, e.g. `'Game Controller'`. A device with exactly this name is preferred, otherwise the first one whose name contains it is used. |
| `JOY_BUTTONS`       | The evdev codes of the buttons, in order. The position in this list is the button number used below (from 0). |
| `JOY_HATS`          | evdev codes of the hat axes: `[[hat0_x, hat0_y], ...]`.                                |
| `JOY_AXES`          | evdev codes of the analog sticks: `[[stick0_x, stick0_y], [stick1_x, stick1_y]]`.      |
| `JOY_AXIS_DEADZONE` | Stick deflection (0–1) ignored around the center, so the machine doesn't creep.       |
| `BTN_ZERO`, `BTN_ZEROZ`, `BTN_HOME` | Buttons for set zero, set Z zero and go to zero (jog screen).          |
| `BTN_OK`, `BTN_CANCEL`, `BTN_SELECT` | Buttons for OK/Run/Stop, Cancel/Load/Pause, and select (file list).   |
| `JOY_XAXIS_MAP`, `JOY_YAXIS_MAP`, `JOY_ZAXIS_MAP` | What moves each machine axis, see below.               |

Each `JOY_?AXIS_MAP` lists the controls that move that machine axis, with a multiplier each:

```python
JOY_XAXIS_MAP = {
  'axes': [(0, 0), (1, 0)],   # (stick, axis): stick 0 left-right, stick 1 left-right
  'axesMult': [50, 5],        # stick 0 fast, stick 1 slow
  'hats': [(0, 0)],           # (hat, axis): hat 0 left-right
  'hatsMult': [1],
  'btns': [],                 # button numbers
  'btnsMult': []
}
```

Stick values go from −1 to 1 (full deflection), hats and buttons give −1, 0 or 1. The values are multiplied and added
up to give the direction and speed of the movement. A negative multiplier inverts the direction: the Y map uses
negative values because the sticks report "up" as negative.

### ShuttleXpress

| Setting                                  | Meaning                                                       |
|------------------------------------------|---------------------------------------------------------------|
| `SHUTTLE_IDENTIFIER`                     | Part of the device name (`'ShuttleXpress'`).                  |
| `SHUTTLE_STEPSIZES`                      | Step sizes (mm) of the jog wheel, cycled with button 5.      |
| `SHUTTLE_WHEEL_TO_MOVEMENT_TRANSFORMATION` | A function mapping the ring position to a speed. Linear by default. |
| `SHUTTLE_BUTTON_1`…`5`, `SHUTTLE_WHEEL`, `SHUTTLE_DIAL` | evdev codes. Change these only for a similar device that sends different codes. |

### Probing

| Setting            | Default | Meaning                                              |
|--------------------|---------|------------------------------------------------------|
| `ENABLE_PROBING`   | True    | Show the probe button and the compensations.         |
| `PROBING_DISTANCE` | 20      | Maximum probing travel down (mm).                    |
| `PROBING_FEED`     | 10      | Probing speed (mm/min).                              |
| `PROBING_SPACING`  | 10      | Grid spacing (mm).                                   |
| `BACKLASH_CYCLES`  | 5       | How many times the Z backlash is measured, in each direction. |
| `BACKLASH_DISTANCE` | 2      | Maximum movement (mm) to open or close the probe: must be larger than the backlash. |

### Interface

| Setting    | Default    | Meaning                                                                |
|------------|------------|------------------------------------------------------------------------|
| `UI_STYLE` | `'Fusion'` | Qt widget style. Run `python3 -c "from PySide6.QtWidgets import QStyleFactory; print(QStyleFactory.keys())"` to list the styles available. |

The keypad keys (`KEY_*`) are Qt key codes, e.g. `Qt.Key.Key_6`.

Button labels in the interface show the configured joypad buttons, e.g. *Run (9)*. They are written as
`Run (%BTN_OK+1%)`: the expression between `%` signs is computed from the configuration.
