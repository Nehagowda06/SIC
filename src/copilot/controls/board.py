"""A light on a virtual board that stands for an air conditioner or a fan.

There is nothing to send from here: the edge process never uses the internet. It writes down what each
thing should do, and the api passes that on to the board (api/boards.py).
"""

from __future__ import annotations


class Driver:
    simulated = True

    def __init__(self, config):
        self.config = config

    def apply(self, *_) -> None:
        pass

    def close(self) -> None:
        pass
