"""Shared base class for the per-channel tabs."""

from __future__ import annotations

from PyQt6.QtWidgets import QWidget

from ..models import ChannelState
from ..worker import Action, InstrumentClient


class ChannelTab(QWidget):
    """A tab controlling one channel.

    Subclasses build their own layout and override :meth:`apply_state` to show
    what the instrument reported. All of them send commands through
    :meth:`send`, which tags the label with the channel number and hands the
    work to the worker thread.
    """

    def __init__(
        self,
        channel: int,
        client: InstrumentClient,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.channel_number = channel
        self.client = client
        #: Last state received, so handlers can consult values they do not own.
        self.state = ChannelState(channel)

    def send(self, label: str, action: Action) -> None:
        """Queue an instrument command described by ``label``."""
        self.client.execute(f"CH{self.channel_number} {label}", action)

    def apply_state(self, state: ChannelState) -> None:
        """Update the widgets from a freshly read state. Overridden by subclasses."""
        self.state = state
