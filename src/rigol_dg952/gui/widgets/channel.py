"""One channel's full control surface: the waveform tab plus the advanced tabs."""

from __future__ import annotations

from PyQt6.QtWidgets import QGroupBox, QTabWidget, QVBoxLayout, QWidget

from ..models import ChannelState
from ..worker import InstrumentClient
from .arbitrary import ArbitraryTab
from .base import ChannelTab
from .burst import BurstTab
from .modulation import ModulationTab
from .sweep import SweepTab
from .waveform import WaveformTab


class ChannelPanel(QGroupBox):
    """Everything for one channel, boxed and titled."""

    def __init__(
        self,
        channel: int,
        client: InstrumentClient,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(f"Channel {channel}", parent)
        self.channel_number = channel
        #: Everything read so far. Fast polls only carry a few fields, so they
        #: are merged onto this rather than replacing it -- otherwise the
        #: readouts for load, polarity and the rest would blank out every
        #: second between full refreshes.
        self.state = ChannelState(channel)

        self.waveform = WaveformTab(channel, client)
        self.modulation = ModulationTab(channel, client)
        self.sweep = SweepTab(channel, client)
        self.burst = BurstTab(channel, client)
        self.arbitrary = ArbitraryTab(channel, client)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.waveform, "Waveform")
        self.tabs.addTab(self.modulation, "Modulation")
        self.tabs.addTab(self.sweep, "Sweep")
        self.tabs.addTab(self.burst, "Burst")
        self.tabs.addTab(self.arbitrary, "Arbitrary")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.tabs)

    @property
    def channel_tabs(self) -> tuple[ChannelTab, ...]:
        """Every tab, in display order."""
        return (
            self.waveform,
            self.modulation,
            self.sweep,
            self.burst,
            self.arbitrary,
        )

    def apply_state(self, state: ChannelState) -> None:
        """Merge a freshly read state into what is known, and show the result."""
        if state.number != self.channel_number:
            return
        self.state = self.state.merged(**vars(state))
        for tab in self.channel_tabs:
            tab.apply_state(self.state)

    def set_enabled(self, enabled: bool) -> None:
        """Grey the whole panel out while disconnected."""
        self.tabs.setEnabled(enabled)
