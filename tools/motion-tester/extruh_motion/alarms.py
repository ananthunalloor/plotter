"""Plain text for the alarm codes of grblHAL (ALARM:n).

The text is the same as in pi-server/extruh_pi/alarms.py.
"""

ALARM_TEXT = {
    1: "Hard limit. A limit input went on. Check the DIAG wires and the stall threshold.",
    2: "Soft limit. A move was outside the machine travel.",
    3: "The machine stopped during a move. The position can be wrong. Home again.",
    4: "Probe failed. The probe was not in the expected state.",
    5: "Probe failed. The probe did not touch.",
    6: "Homing failed. A reset came during homing.",
    7: "Homing failed. The door was open.",
    8: "Homing failed. The carriage did not move off the limit.",
    9: "Homing failed. No stop was found. Check the stall threshold and the DIAG wires.",
    10: "Emergency stop is on.",
    11: "Homing is required. Click Home ($H).",
    12: "A limit input is on at the start. Move the carriage off the limit, then Unlock ($X).",
    13: "Probe protection.",
    14: "Spindle (pen servo) fault.",
    15: "Homing failed. Auto-squaring found no stop.",
    16: "Self-test failed.",
    17: "Motor fault. Check the TMC2209 drivers and the motor wires.",
    18: "Homing failed.",
    19: "Modbus error.",
    20: "I/O expander error.",
    21: "Settings memory error.",
    22: "Buffer overflow. Reset the machine.",
}


def describe_alarm(code: int) -> str:
    return ALARM_TEXT.get(code, f"Alarm {code}.")
