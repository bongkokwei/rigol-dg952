"""Helpers for formatting and parsing SCPI traffic to the DG952.

Kept separate from :mod:`rigol_dg952.driver` so the encoding/parsing logic can be
unit tested without a VISA session.
"""

from __future__ import annotations

from typing import Iterable, Sequence

#: Channels available on the DG952 (two-channel model).
CHANNELS = (1, 2)

#: Standard waveform shapes accepted by ``:SOURce<n>:FUNCtion``.
#: Keys are the friendly names used by this package, values are the SCPI mnemonics.
SHAPES = {
    "sine": "SIN",
    "square": "SQU",
    "ramp": "RAMP",
    "pulse": "PULS",
    "noise": "NOIS",
    "dc": "DC",
    "user": "USER",
    "arbitrary": "USER",
    "harmonic": "HARM",
    "dualtone": "DUALTONE",
    "prbs": "PRBS",
}

#: Amplitude units accepted by ``:SOURce<n>:VOLTage:UNIT``.
VOLTAGE_UNITS = ("VPP", "VRMS", "DBM")

#: Sweep spacing modes accepted by ``:SOURce<n>:SWEep:SPACing``.
SWEEP_SPACINGS = {
    "linear": "LIN",
    "log": "LOG",
    "logarithmic": "LOG",
    "step": "STE",
}

#: Burst modes accepted by ``:SOURce<n>:BURSt:MODE``.
BURST_MODES = {
    "triggered": "TRIG",
    "gated": "GAT",
    "infinity": "INF",
}

#: Trigger sources each burst type can run from, per Table 2-3 of the DG900
#: User's Guide ("Relations among Burst type, Trigger Source, and Carrier
#: Waveforms"). Gated burst is external-only; infinite burst cannot free-run.
BURST_TRIGGER_SOURCES = {
    "triggered": frozenset({"INT", "EXT", "MAN"}),
    "infinity": frozenset({"EXT", "MAN"}),
    "gated": frozenset({"EXT"}),
}

#: Modulation types accepted by ``:SOURce<n>:MOD:TYPe``.
MODULATION_TYPES = ("AM", "FM", "PM", "ASK", "FSK", "PSK", "PWM")


def validate_channel(channel: int) -> int:
    """Return ``channel`` if it names a real output, else raise.

    Args:
        channel: Output channel number.

    Returns:
        The validated channel number.

    Raises:
        ValueError: If the channel is not 1 or 2.
    """
    if channel not in CHANNELS:
        raise ValueError(
            f"DG952 has channels {CHANNELS}, got {channel!r}"
        )
    return channel


def resolve_shape(shape: str) -> str:
    """Map a friendly waveform name onto its SCPI mnemonic.

    Args:
        shape: Friendly name (e.g. ``"sine"``) or a raw SCPI mnemonic.

    Returns:
        The SCPI mnemonic, e.g. ``"SIN"``.

    Raises:
        ValueError: If the shape is not recognised.
    """
    key = shape.strip().lower()
    if key in SHAPES:
        return SHAPES[key]
    # Allow raw mnemonics to pass through so unusual shapes stay reachable.
    upper = shape.strip().upper()
    if upper in set(SHAPES.values()):
        return upper
    raise ValueError(
        f"Unknown waveform shape {shape!r}; expected one of {sorted(SHAPES)}"
    )


def format_number(value: float) -> str:
    """Format a float for SCPI transmission.

    Uses ten significant figures, which comfortably covers the DG952's 1 uHz
    frequency resolution at 50 MHz without emitting noise digits.

    Args:
        value: The numeric value to send.

    Returns:
        The formatted string.
    """
    return f"{float(value):.10G}"


def scpi_bool(state: bool) -> str:
    """Convert a Python bool to the ``ON``/``OFF`` token."""
    return "ON" if state else "OFF"


def parse_bool(response: str) -> bool:
    """Parse a boolean query response.

    The generator answers with ``1``/``0``, but ``ON``/``OFF`` is accepted too so
    the parser stays robust across firmware revisions.

    Args:
        response: Raw response text.

    Returns:
        The parsed boolean.

    Raises:
        ValueError: If the response is not a recognised boolean.
    """
    token = response.strip().upper()
    if token in ("1", "ON", "TRUE"):
        return True
    if token in ("0", "OFF", "FALSE"):
        return False
    raise ValueError(f"Cannot parse {response!r} as a boolean")


def parse_apply(response: str) -> dict[str, object]:
    """Parse the response of ``:SOURce<n>:APPLy?``.

    The generator replies with a quoted, comma-separated record, e.g.
    ``"SIN,1.000000E+03,5.000000E+00,0.000000E+00,0.000000E+00"`` meaning
    shape, frequency (Hz), amplitude (Vpp), offset (V), phase (deg).

    Args:
        response: Raw response text.

    Returns:
        Dict with keys ``shape``, ``frequency_hz``, ``amplitude_vpp``,
        ``offset_v`` and ``phase_deg``. Numeric fields the instrument reports as
        non-numeric (as it does for noise and DC) are returned as ``None``.
    """
    fields = response.strip().strip('"').strip("'").split(",")
    shape = fields[0].strip().upper() if fields else ""

    def _num(index: int) -> float | None:
        if index >= len(fields):
            return None
        try:
            return float(fields[index])
        except ValueError:
            # DC and noise report placeholders for the fields they do not use.
            return None

    return {
        "shape": shape,
        "frequency_hz": _num(1),
        "amplitude_vpp": _num(2),
        "offset_v": _num(3),
        "phase_deg": _num(4),
    }


def normalise_waveform(samples: Sequence[float] | Iterable[float]) -> list[float]:
    """Scale arbitrary waveform samples into the -1.0 to +1.0 range.

    The generator maps -1.0 to the negative amplitude peak and +1.0 to the
    positive peak, so the vertical scale is set by the channel amplitude rather
    than by the sample values. Scaling here means the caller can pass data in any
    units and still use the full DAC range.

    Args:
        samples: Waveform samples, in any units.

    Returns:
        The samples scaled so the largest magnitude is exactly 1.0. An all-zero
        input is returned unchanged, since it has no peak to scale by; any other
        constant input becomes a full-scale DC level of the same sign.

    Raises:
        ValueError: If ``samples`` is empty.
    """
    data = [float(sample) for sample in samples]
    if not data:
        raise ValueError("Arbitrary waveform needs at least one sample")

    peak = max(abs(min(data)), abs(max(data)))
    if peak == 0.0:
        return [0.0] * len(data)
    return [sample / peak for sample in data]
