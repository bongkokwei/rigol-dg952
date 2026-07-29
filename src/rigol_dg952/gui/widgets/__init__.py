"""Widgets making up the DG952 control panel."""

from .arbitrary import ArbitraryTab
from .base import ChannelTab
from .burst import BurstTab
from .channel import ChannelPanel
from .connection import ConnectionBar
from .modulation import ModulationTab
from .preview import WaveformPreview
from .sweep import SweepTab
from .waveform import WaveformTab

__all__ = [
    "ArbitraryTab",
    "BurstTab",
    "ChannelPanel",
    "ChannelTab",
    "ConnectionBar",
    "ModulationTab",
    "SweepTab",
    "WaveformPreview",
    "WaveformTab",
]
