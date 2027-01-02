"""The BACnet driver for a practice device on this machine (lab/devices.py). Its readings are labelled as simulated."""

from copilot.contracts import Origin

from . import bacnet


class Driver(bacnet.Driver):
    origin = Origin.SIM
