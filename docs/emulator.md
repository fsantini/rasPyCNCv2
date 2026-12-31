# The Grbl emulator (G-code simulator)

`emulator/` contains a simulated Grbl board. To rasPyCNC it looks like a real machine on a serial port, so you can
test the whole program — connecting, jogging, loading, checking, running, pausing, probing and error handling —
without a CNC machine, an Arduino or even a Raspberry Pi.

It emulates the serial protocol, not the electronics. The emulator:

- answers every line with `ok` or `error`, keeps the planner buffer and sends `ALARM` messages, like Grbl does;
- implements the real time commands (`?` status, `!` feed hold, `~` cycle start, Ctrl-X soft reset, 0x85 jog
  cancel);
- sends status reports in the Grbl 1.1 format (`<Idle|MPos:...|FS:...|WCO:...>`) or in the 0.9 format
  (`<Idle,MPos:...,WPos:...>`);
- supports `$$`, `$x=value`, `$#`, `$G`, `$I`, `$X`, `$H`, `$C` (check mode) and `$J=` (jogging, Grbl 1.1 only);
- executes `G0`, `G1`, `G2`/`G3` (also with `R`), `G4`, `G10 L2/L20`, `G20`/`G21`, `G28`/`G30`, `G38.x`
  probing, `G53`, `G54`–`G59`, `G90`/`G91`, `G92` and the M codes Grbl knows;
- rejects unsupported codes with the same error numbers as Grbl;
- moves the simulated machine at the programmed feed rate, so moves take time, and the state goes
  `Idle → Run/Jog → Idle` as on a real machine.

The Grbl emulator has these parts:

| File                            | What it is                                                                       |
|---------------------------------|----------------------------------------------------------------------------------|
| `emulator/grbl_core.py`         | The Grbl simulation itself (no GUI). Also used directly by the automated tests and by `raspyCNC.py -d`. |
| `emulator/view3d.py`            | The 3D view of the window (optional, needs `requirements-emulator.txt`).       |
| `emulator/pty_link.py`          | Connects the simulation to a Linux pseudo terminal, i.e. a virtual serial port. |
| `emulator/grbl_emulator_gui.py` | The program you start: the window described below, or a headless server.        |

## Everything at once: `run_simulation.py`

    python3 run_simulation.py

This starts the Grbl emulator, the [joypad emulator](#joypad-emulator) and rasPyCNC, already connected to each other.
Closing rasPyCNC or the Grbl emulator (or Ctrl-C in the terminal) ends the simulation. Closing the joypad window only
unplugs the joypad.

| Option                                      | Meaning                                                          |
|---------------------------------------------|------------------------------------------------------------------|
| `--grbl`, `--no-homing`, `--speed`, `--area`, `--probe-z` | Passed to the Grbl emulator, see [Command line options](#command-line-options). |
| `--no-3d`                                   | Only the 2D top view in the Grbl emulator.                       |
| `--headless`                                | Run the Grbl emulator without its window.                        |
| `--no-tiling`                               | Don't arrange the windows (see below).                           |
| `--no-joypad`                               | Don't create a virtual joypad. A real one is used, if connected. |
| anything else                               | Passed to `raspyCNC.py`, e.g. `-f`.                              |

The windows are arranged to fit a Full HD screen: rasPyCNC at the top left, the joypad at the bottom left and the Grbl
emulator on the right. Programs can't choose their position on Wayland: move the windows by hand there.

Each simulation uses its own serial port link and joypad name, so it doesn't interfere with a separately started
emulator or with a real joypad.

## The 3D view

The 3D view needs two more packages:

    pip install -r requirements-emulator.txt

Without them the emulator works in the same way, but shows only the 2D top view. If OpenGL doesn't work on your computer,
use the option `--no-3d`.

## Quick start with separate programs

Open two terminals in the repository folder.

Terminal 1 — start the emulator:

    python3 emulator/grbl_emulator_gui.py

The emulator creates a virtual serial port and the link `/tmp/ttyGRBL` that points to it.

Terminal 2 — start rasPyCNC on that port:

    python3 raspyCNC.py -p /tmp/ttyGRBL

rasPyCNC connects as it would to a real board and shows the jog screen. Then, for example:

1. Jog with the joypad, the keyboard (numeric keys) or a ShuttleXpress. The green lines in the emulator's tool path
   view show the jog moves.
2. Press **Load**, open the `emulator/` folder and select `sample.nc`. The bounding box and estimated time
   appear in rasPyCNC. (`sample.nc` ends with the `(raspycnc checked)` marker, so the check mode step is skipped. To
   see a check, copy the file and delete that last line. rasPyCNC then offers to run it in check mode, the emulator's
   state shows `Check`, and no lines are drawn.)
3. Press **Run**. The tool path appears in the emulator while the progress bar advances in rasPyCNC.

At the default speed (1x) the jobs run in real time. Select a faster speed in the emulator window to save time (see
[Settings](#settings)).

The emulator and rasPyCNC don't have to run on the same computer. On a Raspberry Pi you can run the emulator headless
(see [Headless mode](#headless-mode)) and rasPyCNC on the touchscreen. You can also run both on a PC and test the
whole program there.

## Command line options

    python3 emulator/grbl_emulator_gui.py [--link PATH] [--grbl {1.1,0.9}] [--no-homing] [--speed N]
                                          [--area X Y Z] [--probe-z Z] [--no-3d] [--headless [-v]]

| Option         | Default        | Meaning                                                                       |
|----------------|----------------|-------------------------------------------------------------------------------|
| `--link PATH`  | `/tmp/ttyGRBL` | Symbolic link created to the virtual serial port. Pass this path to `raspyCNC.py -p`. |
| `--grbl`       | `1.1`          | Emulated Grbl version. With `0.9` rasPyCNC uses its Grbl 0.9 code paths (G-code jogging, 0.9 status format). |
| `--no-homing`  | homing on      | Disables homing (`$22=0`). By default homing is enabled: the board starts in alarm state and rasPyCNC asks to run the homing cycle. |
| `--speed N`    | `1`            | Simulation speed factor: with `10`, a move that takes 10 s on a real machine takes 1 s. |
| `--area X Y Z` | `290 290 70`   | Size of the working area in mm (the travel settings `$130`-`$132`). It extends from machine position 0 (top, right, back) in the negative direction. |
| `--probe-z Z`  | `-60`          | Machine Z of the probe surface (see [Probe surface](#probe-surface)). The top of the working area is 0, so by default there are 60 mm above the surface and 10 mm below it. |
| `--no-3d`      | off            | Show only the 2D top view.                                                    |
| `--headless`   | off            | No window: the emulator runs until Ctrl-C or SIGTERM.                         |
| `-v`           | off            | In headless mode, print the serial traffic to the terminal.                   |

The default X and Y sizes are those of a Shapeoko 2. Its Z travel is shorter (about 54 mm). For its real size, use
`--area 290 290 54 --probe-z -44`.

Grbl always starts with machine position X0 Y0 Z0 and all work offsets at zero, like a real board that was
just switched on. The
tool is really 10 mm above the probe surface, inside the working area.

## The window

The window has the tool path view on the left, the control panels on the right and the serial console at the bottom.

![Emulator window after running sample.nc](images/emulator.png)

### 3D view

Shows the spindle, the tool path and the probe surface (the brown plane, with a 10 mm grid; it follows the settings in
[Probe surface](#probe-surface)). The tip of the tool is the current position, and the tool turns while the spindle is on.
The three short lines are the work origin: X red, Y green, Z blue.

| Mouse                   | Action                                                                   |
|-------------------------|--------------------------------------------------------------------------|
| left button, drag       | rotate                                                                   |
| right or middle button, drag | pan                                                                 |
| wheel                   | zoom                                                                     |
| double click            | back to the initial view, which follows the tool path automatically      |

### Tool path view

A top view (X/Y plane) of everything the machine did, in **machine coordinates**, with a 10 mm grid. With the 3D view, it
is in the lower left corner; drag the borders to resize it. Both views use the same colors. The view zooms
out automatically to fit the tool path. The lines are colored by type of move:

| Line            | Meaning                                                           |
|-----------------|-------------------------------------------------------------------|
| gray, dashed    | rapid moves (`G0`)                                                |
| blue            | feed moves (`G1`/`G2`/`G3`) with the tool above work Z0 (cutting air) |
| red             | feed moves with the tool below work Z0 (cutting the material)      |
| green           | jog moves (joypad, keyboard, Shuttle)                              |
| purple, thick   | probe moves                                                        |
| orange          | homing cycle                                                       |

The cross marked **W0** is the current work origin (where you set zero in rasPyCNC), and the circle is the current
tool position.

The colors are a quick check of the depth: if a job you expect to cut is drawn blue, the work Z0 is set too low (or
the file never goes below Z0). Red lines where the tool should only move between cuts mean the tool travels inside the
material.

**Clear tool path** (in the Faults and controls panel) erases the drawing, for example before starting a new job.

### Connection

Shows the link and the pseudo terminal it points to, e.g. `/tmp/ttyGRBL -> /dev/pts/6`.

**Unplug** closes the virtual port, as if the USB cable was pulled out. rasPyCNC loses the
connection and goes back to the splash screen, where it keeps trying to reconnect. **Plug in again** recreates the
port. As on a real board powered by USB, the emulated Grbl restarts: positions and work offsets are lost.

### Machine

- **State**: the Grbl state, with a color: Idle (green), Run (blue), Jog (cyan), Hold (orange), Alarm (red), Home
  (violet), Check (brown).
- **MPos / WPos / WCO**: machine position, work position and work coordinate offset (WPos = MPos − WCO), in mm.
  Compare WPos with the position shown by rasPyCNC.
- **Head MPos / Head WPos**: where the head really is, in the same coordinates. Grbl reports the position of the
  motors: with a [Z backlash](#probe-surface), the head stays behind when Z changes direction. With the backlash compensation of
  rasPyCNC, Head WPos reaches the programmed Z. (The tool length offset is not included in it, because the compensation uses it.)
- **Above surface**: height of the head above the probe surface, negative when cutting. With the grid compensation it stays
  constant during a cut at constant depth.
- The information line shows the Grbl version, the current feed rate, the spindle state (`M3`/`M4`/`M5`), the number
  of blocks in the planner buffer (at most 15, as in Grbl) and the number of G-code lines executed.

### Settings

| Control                   | Applied     | Meaning                                                      |
|---------------------------|-------------|--------------------------------------------------------------|
| Grbl version              | power cycle | 1.1 or 0.9.                                                  |
| Limit switches ($21)      | immediately | Hard limits, off by default as in Grbl. See [Limit switches](#limit-switches). |
| Homing ($22)      | power cycle | If checked, the board starts locked in alarm state until homing (`$H`) or unlock (`$X`). |
| WCO in status (1.1)       | immediately | Grbl 1.1 only sends the work offset (`WCO:`) in some of its status reports. Uncheck this to test that rasPyCNC also works when the status reports never contain it (it then queries `$#`). |
| Speed                     | immediately | 1x (real time) to 50x.                                       |
| **Hold to go 10x faster** | while pressed | The machine runs 10 times faster than the selected speed, e.g. to skip a long move. It returns to the selected speed when the button is released. |
| **Power cycle**   |             | Restarts the board with the selected version and homing settings, like switching it off and on. Positions, offsets and the planner are lost. |

At 50x, moves are very fast, and some things you would see on the screen at real speed (the progress bar, the jog
position updates) happen in a flash. Use 1x–5x to test the interactive parts, and 10x–50x to run long jobs.

You can also change the Grbl settings from the host, e.g. `$110=3000`. The default settings are those of a
typical small machine: max rate 5000 mm/min for X/Y and 1000 mm/min for Z (`$110`–`$112`). rasPyCNC reads them when it
connects. Changed settings are kept until the emulator is closed.

### Probe surface

The emulator simulates a conductive surface for probing (Z probe, Grid probe, and any `G38.2` in a file). The surface
is a plane, in machine coordinates:

    Z_surface(X, Y) = Z at X0 Y0 + Slope X · X + Slope Y · Y

A probe move stops where it touches the plane, as with a real touch probe. If the move ends without touching, Grbl
answers with a probe failure alarm (`ALARM:5` in Grbl 1.1, `ALARM: Probe fail` in 0.9). The fields are applied immediately.

`G38.4` and `G38.5` move until the contact opens. As in Grbl, a probe move is refused with an alarm (`ALARM:4`) if the
probe is already in the final state.

**Z backlash** is the distance that the motor turns without moving the tool when Z changes direction. The position reported by
Grbl is that of the motor; the drawing shows the tool. Set e.g. 0.1 mm, and run **Z Backlash** in the probing screen of rasPyCNC.
Then turn on **Backlash** under **Compensate**: the tool reaches the programmed heights, while MPos differs by the backlash after
each move up.

The coordinates are those after homing. The tool starts 10 mm above the surface, within the default `PROBING_DISTANCE`
of 20 mm in `pycnc_config.py`, so a Z probe succeeds immediately. After homing the tool is at the top: move it down close to the
surface before probing.

**Testing the grid probe.** Set a slope, for example Slope X = 0.02 (the surface rises 0.2 mm every 10 mm along X).
In rasPyCNC:

1. load a file and set the work zero above the surface;
2. press **Probe**, then **Grid Probe**, and watch the purple probe moves in the emulator;
3. run the job.

With Z compensation active, the red lines are the cuts below work Z0. Check **Above surface** and the MPos Z in the
Machine panel at different X positions: the machine Z follows the slope, so the cutting depth stays constant. Set a large Z (e.g. Z at
X0 Y0 = −100) to test what happens when the probe never touches.

### Emergency stop

The red button is the emergency stop button of the machine. It stays pressed until you click it again. When it is pressed:

- all motion and the spindle stop immediately, and Grbl resets with `ALARM:3` (`ALARM:6` during homing);
- the machine is locked: G-code gives `error:9`, and `$X` and `$H` give `error:13`, as with a button wired to Grbl's reset and
  safety door inputs.

Releasing the button doesn't restart anything: the machine must be homed or unlocked. In rasPyCNC, abort the job when
the error is shown, release the button, then accept the reset and the homing cycle.

If the button is still pressed when rasPyCNC tries to home, it shows "Homing failed". Release the button and choose
**Retry**.

### Homing

With homing enabled, the limit switches are at machine position 0 (as usual for Grbl, at the positive end of X, Y and
Z). With the default settings, the tool starts at X-116 Y-87 Z-50, but like a real board, Grbl doesn't know: it reports 0 and is locked.
The views show the real position of the tool.

`$H` runs the same cycle as Grbl, first for Z, then for X and Y together:

1. search the switch at `$25` (500 mm/min);
2. pull off by `$27` (1 mm);
3. approach the switch again slowly, at `$24` (25 mm/min), to locate it precisely;
4. pull off again.

After each move there is a pause of `$26` (250 ms). X and Y each stop at their own switch. With the default settings, the
first homing takes about 27 seconds at 1x. At the end the machine is at -1 (`-$27`) on each axis. `$23` moves switches to the
negative end of the travel (`$130`-`$132`).

After a power cycle the tool stays where it is, and Grbl forgets the position until the next homing. A reset during
homing gives `ALARM:6`.

### Limit switches

With **Limit switches ($21)** checked, there are switches at both ends of each axis: at machine position 0 and at the end of
the travel (`$130`-`$132`: by default X -290, Y -290, Z -70; see `--area`). A move that reaches one stops there with `ALARM:1`. After `$X` you can move
away from the switch. The switches work with the real
position of the tool, also before homing.

The boundaries of this working area are shown in pink: a box in the 3D view, a dashed rectangle in the top view.

If the box is not checked, the machine can travel anywhere. Homing works in both cases.

### Faults and controls

These buttons create the situations that are hard to reproduce on a real machine:

| Button                | What the emulator does                                                       |
|-----------------------|------------------------------------------------------------------------------|
| **Error on next line** | The next G-code line is answered with `error:N` (N = the number next to the button; default 20, "unsupported command"). In Grbl 0.9 format, the matching text message is sent. Use it during a job to test the error dialog, its Ignore/Abort choices, and that the line shown is the one that failed. |
| **Hard limit alarm**  | Like hitting a limit switch: motion stops immediately, the planner is cleared, `ALARM:1` is sent and the machine is locked until `$X`. |
| **Spontaneous reset** | Grbl resets as if the reset pin was triggered or the board browned out: motion stops, the welcome message is sent again, and the work offsets are lost. rasPyCNC detects the welcome message and restores the work position. |
| **Feed hold**         | The real time `!` command, as if a feed hold button was pressed on the machine: the state goes to Hold and motion pauses. |
| **Cycle start**       | The real time `~` command: resumes after a feed hold.                        |
| **Clear tool path**   | Clears the tool path view (the machine is not affected).                     |

### Serial console

Shows the serial traffic. `<-` lines were received from rasPyCNC, `->` lines were sent by the emulated Grbl. rasPyCNC
asks for the status several times per second. These queries (`?`) and the answers (`<...>`) are hidden unless you
check **show status reports**. **Clear** empties the console.

The console is the quickest way to see what rasPyCNC actually sends, e.g. how a jog is translated, or how Z
compensation rewrites the lines of a job.

## Headless mode

    python3 emulator/grbl_emulator_gui.py --headless -v --link /tmp/ttyGRBL

The same emulator without a window (no display needed). It prints the serial traffic with `-v`. Use it:

- on the Raspberry Pi, to test rasPyCNC on the real touchscreen and joypad without a machine;
- over ssh;
- in scripts.

Stop it with Ctrl-C.

## Joypad emulator

    python3 emulator/joypad_emulator_gui.py [--name NAME]

![Joypad emulator](images/joypad.png)

Creates a virtual joypad with the Linux `uinput` system. rasPyCNC reads it through evdev like a real one, with no
special configuration. Drag the hat and the sticks (they spring back when released) and hold down the buttons. The labels
show what each button does, according to `pycnc_config.py`. **Unplug** removes the device, like pulling the USB cable; rasPyCNC
finds it again about 2 seconds after **Plug in again**.

If a real joypad is connected too, rasPyCNC may choose that one. Select the virtual one with
`python3 raspyCNC.py --joypad "rasPyCNC Virtual"`.

The program needs write access to `/dev/uinput`. If it is refused, the error message shows the commands that enable it.
The ShuttleXpress is not emulated.

`emulator/joypad_emulator.py` contains the device without the window, for scripts and tests (controls are numbered
from 0; -1 is left/up):

```python
from emulator.joypad_emulator import VirtualJoypad

joypad = VirtualJoypad()
joypad.plug()
joypad.stick(0, 1.0, 0)      # left stick fully to the right
joypad.stick(0, 0, 0)
joypad.button(8, True)       # button 9
joypad.button(8, False)
joypad.unplug()
```

## Without a separate emulator: `raspyCNC.py -d`

    python3 raspyCNC.py -d                    # Grbl 1.1
    python3 raspyCNC.py -d --dummy-version 0.9

rasPyCNC runs the same emulator internally (at real time speed, without a window and without a serial port). This is
the quickest way to try the user interface. You can't watch the tool path or inject faults in this mode.

## Using the emulator with other programs

The virtual port behaves like a serial port, so other G-code senders that accept a port path (e.g. `/tmp/ttyGRBL`) can
connect to it too. The baud rate is ignored.

A program that insists on the port name pattern `/dev/ttyACM*` or `/dev/ttyUSB*` can't find the emulator. rasPyCNC
itself accepts any path with `-p`, or with `SERIAL_PATTERN` in `pycnc_config.py`.

## Limitations

The emulator is meant to test a sender, not to predict how a machine moves:

- **Motion**: moves run at constant speed, without acceleration. Arcs are drawn as short segments. Times are
  therefore shorter than on a real machine.
- **Limits**: there are no soft limits (`$20`). Hard limits are optional, see [Limit switches](#limit-switches).
- **Spindle and coolant**: these are only states (shown in the information line).
- **Homing**: the switches are always found, also if the tool was moved beyond them (it goes back). Without `$22=1`,
  `$H` is refused with error 5, as in Grbl.
- **Protocol coverage**: the protocol details that matter for rasPyCNC are emulated: line buffer, planner, the timing
  of `ok`, alarm lock, check mode reset, and jog cancel on 1.1 only. Parameters, sleep mode, startup blocks (`$N`) and
  overrides are accepted but have no effect.

## Using the emulator in tests

`grbl_core.GrblEmulator` has no Qt dependency and can be driven directly from Python:

```python
from emulator.grbl_core import GrblEmulator, EmulatorTransport
from gcode.GrblWriter import GrblWriter

emulator = GrblEmulator(version='1.1', time_scale=50,
                        probe_surface=lambda x, y: -8 + 0.02 * x)   # optional
emulator.start()                                                     # simulation thread
writer = GrblWriter("emulator:test", lambda path: EmulatorTransport(emulator))
writer.open()
writer.do_command("G0 X10 Y5")
writer.wait_motion()
print(emulator.snapshot()['mpos'])
writer.close(); emulator.stop()
```

Useful methods for tests:

- `snapshot()`: state, positions, planner and spindle;
- `inject_error(code)`, `trigger_alarm(code)`, `soft_reset()`, `power_cycle()`, `feed_hold()`, `cycle_start()`;
- `toolpath_segments(since)`: everything the machine did, as segments;
- `line_listeners`: a list of callbacks `f(direction, line)` that see every line sent and received.

See `tests/conftest.py` for the fixtures and `tests/test_pty.py` for a test of the real pseudo terminal.
