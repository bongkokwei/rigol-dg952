"""Plain data structures describing generator state.

Deliberately free of any Qt or PyVISA import so the state layer can be unit
tested without a display or an instrument.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ..driver import Channel

#: Shapes offered in the GUI, in menu order. A subset of :data:`utils.SHAPES`:
#: the aliases (``arbitrary``) and the shapes with no parameter form of their
#: own (``harmonic``, ``dualtone``, ``prbs``) are left out, since the driver
#: exposes no way to configure them beyond :meth:`Channel.set_shape`.
GUI_SHAPES = ("sine", "square", "ramp", "pulse", "noise", "dc", "user")

#: Human labels for the shape menu.
SHAPE_LABELS = {
    "sine": "Sine",
    "square": "Square",
    "ramp": "Ramp",
    "pulse": "Pulse",
    "noise": "Noise",
    "dc": "DC",
    "user": "Arbitrary",
}

#: SCPI mnemonics the instrument reports, mapped back onto GUI shape keys.
MNEMONIC_TO_SHAPE = {
    "SIN": "sine",
    "SQU": "square",
    "RAMP": "ramp",
    "PULS": "pulse",
    "NOIS": "noise",
    "DC": "dc",
    "USER": "user",
    "HARM": "harmonic",
    "DUALTONE": "dualtone",
    "PRBS": "prbs",
}

#: Documented DG952 upper frequency limit per shape, in Hz. The instrument
#: silently clamps above these, so the GUI warns rather than letting a setting
#: appear to take effect when it has not.
MAX_FREQUENCY_HZ = {
    "sine": 50e6,
    "square": 15e6,
    "ramp": 1.5e6,
    "pulse": 15e6,
    "user": 15e6,
}

#: Which extra parameter form each shape needs.
SHAPE_EXTRAS = {
    "square": ("duty",),
    "ramp": ("symmetry",),
    "pulse": ("width", "transition"),
}

#: Shapes for which frequency and phase are meaningless.
SHAPES_WITHOUT_FREQUENCY = frozenset({"noise", "dc"})

#: Shapes for which amplitude is meaningless.
SHAPES_WITHOUT_AMPLITUDE = frozenset({"dc"})


def shape_from_mnemonic(mnemonic: str) -> str:
    """Map an instrument-reported shape mnemonic onto a GUI shape key.

    Args:
        mnemonic: Raw text from ``:FUNCtion?`` or ``:APPLy?``, e.g. ``"SIN"``.

    Returns:
        The GUI shape key, or the lower-cased mnemonic if it is not one the
        GUI knows about, so an unexpected reply is displayed rather than lost.
    """
    return MNEMONIC_TO_SHAPE.get(mnemonic.strip().upper(), mnemonic.strip().lower())


def frequency_limit_hz(shape: str) -> float | None:
    """Return the documented maximum frequency for ``shape``, or None."""
    return MAX_FREQUENCY_HZ.get(shape)


@dataclass
class ChannelState:
    """Snapshot of one channel's settings as last read from the instrument.

    Every field is optional: a fast poll fills only the cheap ones, and a field
    stays ``None`` until something has actually read it.
    """

    number: int
    shape: str | None = None
    frequency_hz: float | None = None
    amplitude_vpp: float | None = None
    offset_v: float | None = None
    phase_deg: float | None = None
    output: bool | None = None
    voltage_unit: str | None = None
    load_ohm: float | None = None
    polarity: str | None = None
    sync: bool | None = None
    duty_pct: float | None = None
    symmetry_pct: float | None = None
    pulse_width_s: float | None = None
    modulation: bool | None = None
    modulation_type: str | None = None
    sweep: bool | None = None
    burst: bool | None = None
    arbitrary_points: int | None = None

    def merged(self, **updates) -> "ChannelState":
        """Return a copy with ``updates`` applied, ignoring ``None`` values."""
        return replace(
            self, **{key: value for key, value in updates.items() if value is not None}
        )


@dataclass
class InstrumentState:
    """Snapshot of the whole generator."""

    connected: bool = False
    identity: str = ""
    resource: str = ""
    simulated: bool = False
    channels: dict[int, ChannelState] = field(
        default_factory=lambda: {1: ChannelState(1), 2: ChannelState(2)}
    )


def read_channel_fast(channel: Channel) -> ChannelState:
    """Read the settings worth polling continuously.

    ``:APPLy?`` returns shape, frequency, amplitude, offset and phase in one
    round trip, so a fast poll costs five queries per channel rather than
    twenty. Everything else is left ``None`` for :func:`read_channel_full`.

    Args:
        channel: The channel to interrogate.

    Returns:
        A partially populated :class:`ChannelState`.
    """
    applied = channel.get_applied()
    return ChannelState(
        number=channel.number,
        shape=shape_from_mnemonic(str(applied["shape"])),
        frequency_hz=applied["frequency_hz"],  # type: ignore[arg-type]
        amplitude_vpp=applied["amplitude_vpp"],  # type: ignore[arg-type]
        offset_v=applied["offset_v"],  # type: ignore[arg-type]
        phase_deg=applied["phase_deg"],  # type: ignore[arg-type]
        output=channel.get_output(),
        modulation=channel.get_modulation(),
        sweep=channel.get_sweep(),
        burst=channel.get_burst(),
    )


def read_channel_full(channel: Channel) -> ChannelState:
    """Read every setting the GUI displays, including the shape-specific ones.

    Shape-specific queries are skipped when they do not apply, because the
    generator rejects (and so times out on) a duty-cycle query while a sine is
    selected on some firmware revisions.

    Args:
        channel: The channel to interrogate.

    Returns:
        A fully populated :class:`ChannelState`.
    """
    state = read_channel_fast(channel)
    state = state.merged(
        voltage_unit=channel.get_voltage_unit(),
        load_ohm=channel.get_load_ohm(),
        polarity=channel.get_polarity(),
        sync=channel.get_sync(),
        modulation_type=channel.get_modulation_type(),
        arbitrary_points=channel.get_arbitrary_points(),
    )
    if state.shape == "square":
        state = state.merged(duty_pct=channel.get_square_duty_cycle_pct())
    elif state.shape == "ramp":
        state = state.merged(symmetry_pct=channel.get_ramp_symmetry_pct())
    elif state.shape == "pulse":
        state = state.merged(pulse_width_s=channel.get_pulse_width_s())
    return state
