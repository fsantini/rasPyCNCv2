# Changes from the Python 2 version

The Python 3 port keeps the screens, the workflow and the configuration file of the original program. This page lists
what changed, and the bugs that were found and fixed while porting.

## Threading model

See also the [developer guide](developer-guide.md#threading-model).

- All serial transactions are serialised by a lock in `GrblWriter`. Real time bytes (soft reset, jog cancel) only
  use a write lock, so they are sent immediately.
- Blocking Grbl operations (jogging, probing, homing, gcode checking, connecting) run in one background thread
  (`gcode/TaskWorker.py`), so the GUI never freezes. Jobs run in the `GCodeRunner` thread, which communicates only
  through signals.
- Each input device (joypad, ShuttleXpress) is opened and grabbed once, by one reader thread (`InputHub`). Its
  events are processed in the GUI thread by the screen that is currently active.

## Configuration (`pycnc_config.py`)

- The `axes` entries of `JOY_*_MAP` are now only evdev tuples `(stick, axis)`. The pygame-era integer indices are
  gone. Analog axes are normalized to -1..1 using the range reported by the device, with a dead zone
  (`JOY_AXIS_DEADZONE`). The multipliers are therefore 50 and 5, as in the pygame era.
- New settings: `SERIAL_CONNECT_TIMEOUT` and `UI_STYLE`. The Qt4 "Plastique" style no longer exists, so the default
  is "Fusion".
- A JSON file named in `RASPYCNC_CONFIG` can replace the settings (used by the Raspberry Pi image).

## Joggers

`AbstractJogger` has a new signal, `continuous_move_event`, for "keep moving while held" input
(joypad, Shuttle wheel). With Grbl 1.1 this is a smooth `$J` jog. `relative_move_event` now always means "move by
exactly this distance" (keyboard, Shuttle dial).

## Other changes

- `--dummy` uses the internal emulator instead of an echo-only writer, so the whole program works without a machine.
- `pyJoy/JoyEventGenerator.py` and `pyJoy/JoyStatus.py` (unused pygame code) were not ported.
- After connecting, a Grbl in alarm state (e.g. after a stop during a job) asks whether to unlock (`$X`).
- After a failed probe, the program offers to unlock the machine.

## Bugs fixed

### Joypad and threading

- The joypad did not work in the jog screen after a job ended (or was paused) until the load screen was opened.
  Every screen grabbed the device with its own handle. The jog screen tried to grab it before the run screen
  had released it, so the grab failed.
- Reader threads stayed blocked after stopping. The joypad thread started a QTimer from the wrong thread and
  called `processEvents()` from a worker thread. The Shuttle jogger changed widgets from its thread.
- The runner left stale connections behind: every finished job kept a connection to `grbl_error`, so old jobs
  showed error dialogs. The Stop button and joypad OK gained one connection per job.

### Serial protocol

- `read_response` compared a method object with 0: it never waited, and it fails in Python 3.
- Several threads used the serial port without synchronisation.
- A failed probe was never detected: the ALARM line was not part of the response.
- A failed homing cycle was ignored: the jog screen was shown with Grbl still locked. Now the program asks whether to
  retry, unlock or close.
- Grid probing read the start position before the previous move had finished, so the stored heights depended
  on timing. The position display was also wrong after probing.
- After a Z probe or a grid probe, the position was read while the last move was still running. The display showed the old position until the next jog.
- Grbl 1.1: stopping a jog sent `G4 P0` while Grbl was still in Jog state, which Grbl answers with error 9.
- Grbl 0.9: the jog-cancel byte (0x85) was sent too. Grbl 0.9 puts it at the start of the next command line, so
  that command fails.
- On Grbl 1.1, a keyboard step jogged ~6.7 mm instead of 1 mm, and the Shuttle dial crashed.
- Z-compensated arcs sent a line without a newline and forced F100.
- With Z compensation, other codes on the same line as a move (e.g. `G90`, `M3`) were dropped.

### Gcode analysis

- The analyzer passed `re.I` as the maxsplit argument of `re.split`, so lines with more than 2 codes were not
  split correctly.
- G53 moves computed the wrong Z.
- Lines without spaces (`G1X10`) broke modal moves.
- The converter added the last Y to lines with only an X (and vice versa). This was wrong in relative and
  imperial mode.
- `syncStatusWithGrbl` crashed when Grbl reports only WPos.
- `ZCompensation.isValid` always raised a TypeError.

### User interface

- OK on a directory in the file list loaded an empty file name.
- The hat directions in the file list were inverted (evdev reports -1 for "up").
- The gcode error dialog during a job showed the line after the one that failed.
- After a refused Run (no file loaded), the joypad stayed disabled.
- A stop could not interrupt the wait for the last acknowledgements at the end of a job.
- Exit called `destroy()`, which closed the window but did not quit the application.
