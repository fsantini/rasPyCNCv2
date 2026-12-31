# Developer guide

This guide is for working on the code. For using the program, see the [user guide](user-guide.md).

## Setup

    cd rasPyCNCv2
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt -r requirements-dev.txt

The code must keep running on Raspberry Pi OS Bookworm, which has Python 3.11 and at most PySide6 6.7. So:

- don't use Python syntax newer than 3.9;
- don't use PySide6 APIs added after 6.5;
- if you can, test with both an old and a recent PySide6, e.g. a second virtual environment with
  `pip install "PySide6-Essentials==6.7.3"`.

## Source layout

| Path                     | Contents                                                                       |
|--------------------------|--------------------------------------------------------------------------------|
| `raspyCNC.py`            | Entry point and `MainWindow`: the screen switching, the connection, homing/unlock prompts, pause and resume. |
| `pycnc_config.py`        | Configuration (see the [user guide](user-guide.md#configuration-reference)).    |
| `gcode/GrblWriter.py`    | Everything that talks to Grbl: connection, commands, status, probing, Z compensation, check mode. |
| `gcode/GCodeRunner.py`   | `QThread` that streams a job.                                                  |
| `gcode/GCodeLoader.py`   | `QThread` that loads and analyzes a file (bounding box, time).                 |
| `gcode/GCodeAnalyzer.py` | Tracks the modal state and position through G-code; estimates times.           |
| `gcode/gcodeconv.py`     | Normalizes lines before sending (adds the modal G code to lines that are only coordinates). |
| `gcode/JogHelper.py`     | Turns jog requests into Grbl commands: `JogHelper` (Grbl 0.9), `JogHelper1_1` (`$J=` jogging). |
| `gcode/TaskWorker.py`    | The background thread for blocking Grbl operations.                            |
| `JogWidget/`, `ProbeWidget/`, `RunWidget/`, `pyFileList/` | The screens: Qt Designer files (`*.ui`), generated code (`*_ui.py`) and the widget classes. |
| `Joggers/`               | Input devices for jogging: keyboard, joypad, ShuttleXpress.                   |
| `pyJoy/JoyEvdev.py`      | evdev input: device readers, `InputHub`, joypad navigation for the file list and run screens. |
| `emulator/`              | The Grbl and joypad emulators (see [emulator.md](emulator.md)).                |
| `run_simulation.py`      | Starts both emulators and rasPyCNC, connected to each other.                   |
| `create_image.py`, `pi_image/` | The [Raspberry Pi image](raspberry-pi-image.md): `settings.py` (models, screens, settings and their checks), `builder.py` (creates the image), `wizard.py` (the GUI), `joypad_setup.py` (asks to press the buttons of the joypad; its logic is in `joypad_learner.py`), `reconfigure.py` (the text wizard `raspycnc-config` on the Raspberry Pi), `sd_card_dialog.py` (window for `write_sd_card.py`), `target/` (the scripts that run on the Raspberry Pi). |
| `write_sd_card.py`       | Writes an image to an SD card. Only uses the standard library, because a copy of it runs as root (`sudo` or `pkexec`). |
| `tests/`                 | pytest suite.                                                                  |

## Threading model

The program has these threads:

| Thread               | What runs there                                                                    |
|----------------------|------------------------------------------------------------------------------------|
| GUI (main) thread    | All widgets, all joypad/keyboard/Shuttle event processing, timers.                 |
| `TaskWorker`         | One persistent worker for blocking Grbl operations: connecting, jogging, probing, homing, check mode, unlock. |
| `GCodeRunner`        | Streams a job; exists only while a job runs.                                       |
| `GCodeLoader`        | Reads and analyzes a file after loading.                                           |
| `InputDeviceReader`  | One per input device: reads evdev events and forwards them to the GUI thread.      |

Rules:

1. **Nothing that waits for Grbl runs in the GUI thread.** That includes `do_command`, `wait_motion`, probing, homing
   and `open`. Use the worker:

   ```python
   self.worker.submit(lambda: grbl.probe_z_offset(), on_done=self.probeDone, on_error=self.probeError)
   ```

   `on_done` and `on_error` are called in the GUI thread. With `drop_if_busy=True` the task is dropped if the worker
   is busy (jog moves use this: a jog request that arrives while the machine is still moving is discarded).

2. **The serial port is shared through `GrblWriter`'s locks.** A complete command/response exchange holds `_lock`
   (re-entrant), so the worker and the runner can't take each other's `ok`. Real-time bytes (soft reset,
   jog cancel) only take `_write_lock`, so the GUI thread can send them while another thread is waiting for an answer.
   `emergency_stop()` is safe from any thread: it also aborts any thread waiting for a response.

3. **Cross-thread signals go to methods of QObjects that live in the GUI thread.** Qt then queues the call into the
   GUI thread. Don't connect a signal from another thread to a lambda or a plain function: it would run in the
   sending thread.

4. **The runner only communicates through flags and signals.** The GUI sets `pause()`, `resume()`, `stop()` and
   `errorResponse(ignore)`; the runner emits `progress_event`, `pause_event`, `end_event`, `stop_event`,
   `error_event` and `gcode_error`. The runner never touches widgets.

5. **Input devices are owned by `InputHub`.** Each physical device is opened and grabbed once, for the whole session.
   The screens don't open devices: they register a consumer and `activate()`/`release()` it. Only the active
   consumer receives events, and activation order doesn't matter. `MainWindow` stops all input before each screen
   switch and then starts the new screen's input. In the original version, each screen grabbed the device itself;
   this is what caused the joypad to stop working after a job.

## Grbl protocol notes

Things the code relies on (and the emulator reproduces):

- **Streaming.** A job is streamed with `do_command_nonblock` and `ack_received`. Grbl answers `ok` when a line is in
  the planner, not when it has been executed. To wait until motion ends, `wait_motion()` sends `G4 P0`, whose `ok`
  comes only when the planner is empty.
- **Grbl 1.1 jogging.** In Jog state, Grbl 1.1 refuses normal G-code with `error:9`. After a jog, `wait_idle()` polls
  the status until the state is no longer `Jog`. Only then is the next command sent.
- **Jog cancel.** The 0x85 jog cancel byte exists only in Grbl 1.1. Grbl 0.9 puts it at the start of the next line,
  which then fails. `JogHelper` (for 0.9) never sends it.
- **Status reports.** 1.1 reports either `MPos` or `WPos`, plus `WCO` only in some reports. When the offset is
  missing, `get_status()` reads it from `$#`.
- **Check mode.** Leaving `$C` makes Grbl reset itself. `set_check_mode(False)` waits for the welcome message and then
  restores the state.
- **Resets.** A welcome message in the middle of a response means Grbl reset by itself; the writer restores the work
  coordinates.
- **Alarms.** An alarm locks Grbl until `$X` or `$H`.
- **Grid compensation.** `GrblWriter._compensatedMove` replaces a movement with the pieces calculated by
  `gcode/GridCompensation.py` (arcs become shorter, helical arcs). The grid is tied to the machine coordinates of X and Y, and its
  heights to the point where Z=0 was set. The Z of the analyzer is that of the file during a job, but the actual one after reading
  the position from Grbl: `_convertZ` converts it. `tests/test_grid_compensation.py` measures the height above an uneven board.
- **Backlash.** `GrblWriter._beforeZMove` runs before every line that moves Z, in jobs and while jogging. At a change of
  direction it sends `G91 G0 Z±backlash`, then moves the work coordinates by the same amount with `G43.1` (volatile, unlike
  `G10`, which writes to the EEPROM). The offset only depends on the last direction (0 after a move down, the backlash after a
  move up), so errors don't add up. Probe moves only change the offset, without the `G0`. After the `G0`, a line without its
  own G0–G3 gets it added, because the modal motion has changed. `tests/test_backlash.py` compares the tool with that of a
  machine without backlash.

## Tests

    .venv/bin/python -m pytest                       # everything, about 1 minute
    .venv/bin/python -m pytest tests/test_ui.py      # one file
    .venv/bin/python -m pytest -k job_end            # tests whose name contains "job_end"

The tests run offscreen (`QT_QPA_PLATFORM=offscreen`). Message boxes are replaced by stubs that return a chosen
answer. The real input devices are never opened (`InputHub.disableReaders = True`): joypad events are injected with
`InputHub.injectEvent`. Only `test_uinput.py` uses the real reader, restricted to a virtual joypad; it is skipped if
`/dev/uinput` is not accessible. The emulator runs faster than real time (`time_scale`), so the tests are quick.

| File                     | Covers                                                                        |
|--------------------------|-------------------------------------------------------------------------------|
| `test_gcode_analyzer.py` | Analyzer and converter: modal moves, units, G53, offsets, bounding box, time estimates, code suppression. |
| `test_emulator.py`       | The emulator itself, so that it can be trusted by the other tests.           |
| `test_backlash.py`       | Backlash compensation: the tool of a machine with backlash must move like that of a perfect one. |
| `test_grid_compensation.py` | The tool must stay at the programmed height above an uneven board. |
| `test_grbl_writer.py`    | Connection, commands, status in both formats, probing, grid probing, Z compensation, check mode, jogging on 0.9/1.1, concurrent access from several threads, emergency stop. |
| `test_runner.py`         | Job streaming, pause/resume, the `@pause` host command, stop, line errors with Ignore/Abort. |
| `test_joystick.py`       | Joypad and Shuttle event decoding, axis normalization, consumer activation order. |
| `test_uinput.py`         | The virtual joypad through the kernel and the real reader: events, grab, unplug/reconnect, the joypad window, jogging. |
| `test_emulator_gui.py`   | The emulator window and the contents and mouse control of its 3D view (skipped without `requirements-emulator.txt`). |
| `test_simulation.py`     | `run_simulation.py`: command lines, starting and stopping the programs.       |
| `test_ui.py`             | Whole program, driven by joypad events: startup, jogging, the joystick after a job end, pause/jog/resume, stop and reconnect, cancel during pause, file list, check mode, probing, error dialogs, homing at startup. |
| `test_joypad_setup.py`   | The joypad setup of the image wizard: different kinds of joypads, the dialog, and the resulting configuration in the program. |
| `test_write_sd_card.py`  | Which disks are offered, writing and checking (to a file: no disk is opened), permissions, interruption, the window. |
| `test_reconfigure.py`    | The text wizard for the Raspberry Pi, with temporary folders and typed answers. |
| `test_pi_image.py`       | The image wizard: checks of the settings, generated files, the program started from the archive, a small image with a FAT partition (skipped without mtools), calibration, the wizard pages. Nothing is downloaded. |
| `test_pty.py`            | The real path: pyserial over a pseudo terminal, unplug/reconnect, the headless emulator as a subprocess. |

Most fixtures in `tests/conftest.py` are parametrized to run with both Grbl 1.1 and 0.9.

When you fix a bug, first write a test that reproduces it with the emulator. If the emulator can't reproduce it,
extend the emulator (`emulator/grbl_core.py`) to behave like the real Grbl, and add a test for that to
`test_emulator.py`.

Timing-dependent bugs may only appear sometimes. Run the suspicious tests several times:

    for i in $(seq 10); do .venv/bin/python -m pytest -q tests/test_ui.py || break; done

## User interface files

The screens are designed in Qt Designer (`pyside6-designer`). Edit the `.ui` file, then regenerate the Python code;
don't edit `*_ui.py` by hand.

    ./rebuild_ui.sh          # 480x320 layouts (*.ui), the default
    ./rebuild_ui_expand.sh   # resizable layouts (*_expand.ui)

Both scripts write the same `*_ui.py` files and use `pyside6-uic` from the `PATH`, or `UIC=.venv/bin/pyside6-uic`.
The two variants use the same widget names, so a change usually has to be made in both `.ui` files.

The icons are set in the widget classes (`paths.imagePath(...)`), not in the `.ui` files, so the program works from
any directory.

## Writing a jogger

A jogger is an input device for the jog screen. Derive from `Joggers/AbstractJogger.py`; its header comment
documents the signals:

- **`relative_move_event(xyz, feed)`**: move by exactly `xyz` mm (a keypad step). With `feed=None`, a rapid move is
  executed.
- **`continuous_move_event(xyz, feed)`**: "keep moving in this direction". Send it every `BTN_REPEAT` ms while the
  control is held, and send `(0, 0, 0)` when it's released. With Grbl 1.1 this is a smooth `$J` jog that stops
  immediately when the control is released.
- **`absolute_move_event(xyz, feed)`**: move to work coordinates `xyz`.
- **`home_update_event(xyz)`**: set the current work position; `None` leaves an axis unchanged (`(None, None, 0)` sets Z
  zero).
- **`exit_event(ok)`**: the Run/Load buttons.

All coordinates are in mm. Signals must be emitted from the GUI thread.

- `install(widget)` is called once with the jog widget (e.g. to install a Qt event filter).
- `start()` and `stop()` are called when the jog screen is shown or hidden.

For an evdev device, use the `JoyEvdev` mixin (see `JoyJogThread` and `ShuttleJogger`). It connects the jogger to
the device's `InputHub`.

Install the jogger in `JogWidget.__init__` (next to the existing ones) with `self.installJogger(jogger)`, and add a
`JOG_..._ENABLED` setting.

## Debugging tips

- `SERIAL_DEBUG = True` in `pycnc_config.py` prints the serial traffic to the terminal. The emulator's console
  shows the same traffic from the other side.
- `python3 raspyCNC.py -d` runs the whole program with no hardware at all.
- Run the emulator with a high speed and the **Faults and controls** buttons to reproduce error paths. See
  [emulator.md](emulator.md).
- To see which input device names and codes a joypad sends: `evtest`.
