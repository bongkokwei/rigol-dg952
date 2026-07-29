"""Plain data structures describing generator state.

Deliberately free of any Qt or PyVISA import so the state layer can be unit
tested without a display or an instrument.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ..driver import Channel, RigolDG952Error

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


#: Readbacks polled continuously, as (state field, Channel method, the SCPI it
#: sends). ``:APPLy?`` and the output state are handled separately: they are
#: the two the panel cannot work without.
OPTIONAL_POLLED_READS = (
    ("modulation", "get_modulation", "[:SOURce<n>]:MOD?"),
    ("sweep", "get_sweep", "[:SOURce<n>]:SWEep:STATe?"),
    ("burst", "get_burst", "[:SOURce<n>]:BURSt:STATe?"),
)

#: Readbacks fetched only on a full refresh.
OPTIONAL_FULL_READS = (
    ("voltage_unit", "get_voltage_unit", "[:SOURce<n>]:VOLTage:UNIT?"),
    ("load_ohm", "get_load_ohm", ":OUTPut<n>:IMPedance?"),
    ("polarity", "get_polarity", ":OUTPut<n>:POLarity?"),
    ("sync", "get_sync", ":OUTPut<n>:SYNC?"),
    ("modulation_type", "get_modulation_type", "[:SOURce<n>]:MOD:TYPe?"),
    ("arbitrary_points", "get_arbitrary_points", "[:SOURce<n>]:DATA:POINts?"),
)

#: The one extra readback each shape needs, keyed by shape.
SHAPE_READS = {
    "square": (
        "duty_pct",
        "get_square_duty_cycle_pct",
        "[:SOURce<n>]:FUNCtion:SQUare:DCYCle?",
    ),
    "ramp": (
        "symmetry_pct",
        "get_ramp_symmetry_pct",
        "[:SOURce<n>]:FUNCtion:RAMP:SYMMetry?",
    ),
    "pulse": ("pulse_width_s", "get_pulse_width_s", "[:SOURce<n>]:PULSe:WIDTh?"),
}


class ChannelReader:
    """Reads a channel, learning which queries this instrument will not answer.

    This driver's command set has not been checked against the DG952
    programming guide (see the README), and a command the instrument does not
    recognise produces no response at all -- so the query times out rather than
    returning an error. One such query must not take the whole refresh down
    with it, and must not be retried on every poll: each timeout costs a full
    VISA timeout, which would make the panel unusable.

    So every optional readback is attempted individually, and one that fails is
    dropped for the rest of the session. Its field stays blank and the reason is
    reported once.
    """

    def __init__(self) -> None:
        #: Method names this instrument has rejected.
        self.unsupported: set[str] = set()

    def read(self, channel: Channel, full: bool = False) -> tuple[ChannelState, list[str]]:
        """Read a channel.

        Args:
            channel: The channel to interrogate.
            full: Also read the settings left out of the continuous poll.

        Returns:
            ``(state, notes)``. Notes describe queries newly found unsupported,
            and are empty on every subsequent read.

        Raises:
            RigolDG952Error: If ``:APPLy?`` or the output state fails. Those two
                are what the panel is built on, so a failure there is a real
                connection problem rather than a dialect mismatch.
        """
        applied = channel.get_applied()
        state = ChannelState(
            number=channel.number,
            shape=shape_from_mnemonic(str(applied["shape"])),
            frequency_hz=applied["frequency_hz"],  # type: ignore[arg-type]
            amplitude_vpp=applied["amplitude_vpp"],  # type: ignore[arg-type]
            offset_v=applied["offset_v"],  # type: ignore[arg-type]
            phase_deg=applied["phase_deg"],  # type: ignore[arg-type]
            output=channel.get_output(),
        )

        reads = list(OPTIONAL_POLLED_READS)
        if full:
            reads += list(OPTIONAL_FULL_READS)
            shape_read = SHAPE_READS.get(state.shape or "")
            if shape_read is not None:
                reads.append(shape_read)

        notes: list[str] = []
        for name, method, command in reads:
            value, note = self._try_read(channel, method, command)
            if note is not None:
                notes.append(note)
            if value is not None:
                state = state.merged(**{name: value})
        return state, notes

    def _try_read(
        self, channel: Channel, method: str, command: str
    ) -> tuple[object | None, str | None]:
        """Attempt one optional readback, retiring it if the instrument balks."""
        if method in self.unsupported:
            return None, None
        try:
            return getattr(channel, method)(), None
        except (RigolDG952Error, ValueError) as exc:
            self.unsupported.add(method)
            return None, (
                f"CH{channel.number}: {command} was not answered, so that field "
                f"will stay blank ({exc}). This driver's command set is "
                f"unverified -- see scripts/probe_scpi.py."
            )


def read_channel_fast(channel: Channel) -> ChannelState:
    """Read the settings worth polling continuously.

    ``:APPLy?`` returns shape, frequency, amplitude, offset and phase in one
    round trip, so a fast poll costs five queries per channel rather than
    twenty. Everything else is left ``None`` for :func:`read_channel_full`.

    A convenience wrapper around :class:`ChannelReader` that keeps no memory of
    unsupported commands; the GUI uses a long-lived reader instead.
    """
    return ChannelReader().read(channel, full=False)[0]


def read_channel_full(channel: Channel) -> ChannelState:
    """Read every setting the GUI displays, including the shape-specific ones.

    Shape-specific queries are skipped when they do not apply, because the
    generator rejects (and so times out on) a duty-cycle query while a sine is
    selected on some firmware revisions.
    """
    return ChannelReader().read(channel, full=True)[0]
