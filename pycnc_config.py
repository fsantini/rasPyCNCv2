import os

from PySide6.QtCore import Qt

# GrblWriter

SERIAL_PATTERN = "/dev/ttyACM*"  # can be overridden with the --port command line option
BAUD = 115200
SERIAL_DEBUG = False  # define if serial communication should be shown
SERIAL_CONNECT_TIMEOUT = 5.0  # seconds to wait for the Grbl welcome message when connecting
CHECK_GCODE = True  # define if every new GCode file should be run in check mode first

# filelist
# patterns for gcode files
GCODE_PATTERN = [r'.*\.nc', r'.*\.ngc', r'.*\.gc', r'.*\.gcode']
EXTRA_MOUNTPOINTS = ['/media/gcode']  # extra directories to show in the file list dialog

# GCode options
# unsupported gcode to silently remove
SUPPRESS_GCODE = ['M6', 'M06']

# enabled joggers. If a jogger is not found, it is anyway disregarded. Should be safe leaving them on true
JOG_KEYBOARD_ENABLED = True
JOG_JOYPAD_ENABLED = True
JOG_SHUTTLE_ENABLED = True


# standard feed rates used for jogging the machine
STD_FEED = 2000
STD_FEED_Z = 1000
MIN_FEED = 500
MAX_FEED = 4000
MIN_FEED_Z = 100
MAX_FEED_Z = 1000

# GCodeLoader
G0_FEED = 5000  # feed rate for G0. Default value that should get overwritten by the config

# Joypad repeat time
BTN_REPEAT = 100  # repeat time for buttons in ms

# JoyFileList
# values for joystick buttons corresponding to actions in the filelist
HAT_RIGHT = 0
HAT_LEFT = 1
HAT_UP = 2
HAT_DOWN = 3
BTN_SELECT = 0
BTN_OK = 8
BTN_CANCEL = 9

# JoyJogThread
BTN_ZERO = 0
BTN_ZEROZ = 1
BTN_HOME = 2

# KeyboardJogger
KEY_XPOS = [Qt.Key.Key_6]
KEY_XNEG = [Qt.Key.Key_4]
KEY_YPOS = [Qt.Key.Key_8]
KEY_YNEG = [Qt.Key.Key_2]
KEY_ZPOS = [Qt.Key.Key_9]
KEY_ZNEG = [Qt.Key.Key_3]
KEY_SETHOME = [Qt.Key.Key_0]
KEY_SETZ0 = [Qt.Key.Key_Enter]
KEY_HOME = [Qt.Key.Key_5]

# Mapping of joystick buttons and axes to movements.
# Analog axes are normalized to the range -1..1 using the range reported by the device (see JOY_AXIS_DEADZONE).
# Hats report -1, 0 or 1.

JOY_XAXIS_MAP = {
  'axes': [(0, 0), (1, 0)],  # analog axis 0 (left stick) and analog axis 1 (right stick), first coordinate (left-right)
  'axesMult': [50, 5],  # left stick moves maximum of 50, right stick of 5
  'hats': [(0, 0)],  # hat 0 (the only one) axis 0 (left-right) moves by 1 on x axis
  'hatsMult': [1],
  'btns': [],  # no buttons are mapped to x movement
  'btnsMult': []
}

JOY_YAXIS_MAP = {
  'axes': [(0, 1), (1, 1)],
  'axesMult': [-50, -5],
  'hats': [(0, 1)],
  'hatsMult': [-1],
  'btns': [],
  'btnsMult': []
}

JOY_ZAXIS_MAP = {
  'axes': [],
  'axesMult': [],
  'hats': [],
  'hatsMult': [],
  'btns': [4, 5, 6, 7],
  'btnsMult': [1, -1, 0.1, -0.1]
}

JOY_AXIS_DEADZONE = 0.15  # analog axis values (normalized to -1..1) below this are considered 0

# Shuttle jogger
SHUTTLE_IDENTIFIER = 'ShuttleXpress'  # how the system identifies the Shuttle
SHUTTLE_STEPSIZES = [0.1, 1.0, 10.0]  # pressing button 5 changes step sizes of the dial


def SHUTTLE_WHEEL_TO_MOVEMENT_TRANSFORMATION(wheelValue):  # this function defines how the wheel rotation is mapped to machine movement. This is simple 1:1. Might be quadratic or exponential?
    return wheelValue


# evdev codes for shuttle inputs. Don't change if you don't know what this is. Useful it you are not using the exact shuttlexpress. Use the evtest linux command
SHUTTLE_BUTTON_1 = 260
SHUTTLE_BUTTON_2 = 261
SHUTTLE_BUTTON_3 = 262
SHUTTLE_BUTTON_4 = 263
SHUTTLE_BUTTON_5 = 264

SHUTTLE_WHEEL = 8
SHUTTLE_DIAL = 7

# evdev codes for joystick
JOY_IDENTIFIER = 'Game Controller'
JOY_BUTTONS = [288, 289, 290, 291, 292, 293, 294, 295, 296, 297]
JOY_HATS = [[16, 17]]  # codes for each axis of each hat: [ [Hat0_X, Hat0_Y], [Hat1_X, Hat1_Y] ] etc...
JOY_AXES = [[0, 1], [5, 2]]  # codes for each axis of each "axes" (analog joy)


# Probing
ENABLE_PROBING = True
PROBING_DISTANCE = 20  # maximum distance the probe should travel in the Z direction
PROBING_FEED = 10  # speed at which the probe should travel
PROBING_SPACING = 10  # spacing in the probe grid
BACKLASH_CYCLES = 5  # how many times the Z backlash is measured, in each direction
BACKLASH_DISTANCE = 2.0  # mm, maximum movement to open or close the probe: must be larger than the backlash

# User interface
UI_STYLE = 'Fusion'  # Qt style. The Qt4 'Plastique' style no longer exists in Qt6


def _load_overrides(path):
    """Replaces the settings above with those in a JSON file ({"NAME": value, ...}), e.g. written by the image wizard"""
    import json
    with open(path) as f:
        overrides = json.load(f)
    for name, value in overrides.items():
        default = globals().get(name)
        if not name.isupper() or default is None or callable(default):
            raise ValueError("%s: unknown setting %s" % (path, name))
        if isinstance(default, float) and type(value) is int:
            value = float(value)
        if type(value) is not type(default) and not (type(default) is int and type(value) is float):
            raise ValueError("%s: %s must be of type %s" % (path, name, type(default).__name__))
        if isinstance(value, dict):  # JSON has no tuples, and JOY_?AXIS_MAP needs them: (stick, axis), (hat, axis)
            value = {k: [tuple(v) if isinstance(v, list) else v for v in values] for k, values in value.items()}
        globals()[name] = value


if os.environ.get("RASPYCNC_CONFIG"):
    _load_overrides(os.environ["RASPYCNC_CONFIG"])
