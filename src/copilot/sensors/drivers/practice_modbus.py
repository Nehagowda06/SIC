"""The Modbus driver for a practice device on this machine (lab/devices.py). Its readings are labelled as simulated."""

from copilot.contracts import Origin

from . import modbus


class Driver(modbus.Driver):
    origin = Origin.SIM
