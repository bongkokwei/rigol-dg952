"""Control the Rigol DG952 function/arbitrary waveform generator over VISA."""

from .driver import MAX_ARB_POINTS, Channel, RigolDG952, RigolDG952Error

__all__ = ["RigolDG952", "Channel", "RigolDG952Error", "MAX_ARB_POINTS"]
__version__ = "0.1.0"
