"""Connects the brain to the virtual FarmBot.

Only ``publish`` differs from the real bridge. Replies come back as the same
text the firmware sends and go through the real bridge's own parsers.
"""

from __future__ import annotations

from types import SimpleNamespace

from growmate_pi.farmbot_ros2_bridge import CommandRecord, FarmBotROS2Bridge


class DemoBridge(FarmBotROS2Bridge):
    def __init__(self, robot):
        super().__init__(ros2_enabled=False)
        self._robot = robot
        robot.on_busy = lambda busy: self._on_busy(SimpleNamespace(data=busy))
        robot.on_uart = lambda line: self._on_uart(SimpleNamespace(data=line))

    def publish(self, command: str, track: bool = False) -> CommandRecord:
        if self._robot.submit(command):
            record = CommandRecord(command, "simulated", self._describe(command))
        else:
            record = CommandRecord(command, "error", self._describe(command),
                                   "the demo robot has no such command")
        self.command_log.append(record)
        return record
