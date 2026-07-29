"""Arbitrary-waveform generators and file loading.

Kept out of the widget layer so the sample maths can be tested without Qt.
Pure Python on purpose: the DG952 takes at most 16384 points, which is small
enough that pulling in numpy would buy nothing.
"""

from __future__ import annotations

import math
from pathlib import Path

from ..driver import MAX_ARB_POINTS

#: Built-in shapes offered on the Arbitrary tab, as (label, key).
BUILTIN_WAVEFORMS = (
    ("Sine", "sine"),
    ("Triangle", "triangle"),
    ("Sawtooth", "sawtooth"),
    ("Square", "square"),
    ("Gaussian pulse", "gaussian"),
    ("Sinc", "sinc"),
    ("Exponential rise", "exp_rise"),
    ("Exponential decay", "exp_decay"),
    ("Half sine", "half_sine"),
)


def generate(kind: str, points: int) -> list[float]:
    """Build one period of a built-in waveform, spanning -1.0 to +1.0.

    Args:
        kind: One of the keys in :data:`BUILTIN_WAVEFORMS`.
        points: Number of samples to generate.

    Returns:
        The samples.

    Raises:
        ValueError: If the waveform name or point count is not usable.
    """
    if not 2 <= points <= MAX_ARB_POINTS:
        raise ValueError(
            f"Point count must be 2 to {MAX_ARB_POINTS}, got {points!r}"
        )

    # Normalised position through the period, 0 to just under 1.
    positions = [index / points for index in range(points)]

    if kind == "sine":
        return [math.sin(2 * math.pi * x) for x in positions]
    if kind == "triangle":
        return [4 * abs(x - math.floor(x + 0.5)) - 1 for x in positions]
    if kind == "sawtooth":
        return [2 * x - 1 for x in positions]
    if kind == "square":
        return [1.0 if x < 0.5 else -1.0 for x in positions]
    if kind == "gaussian":
        # Centred, with the 1/e half-width a twelfth of the period, so the
        # tails have decayed well before the wrap-around.
        sigma = 1 / 12
        return [math.exp(-(((x - 0.5) / sigma) ** 2) / 2) for x in positions]
    if kind == "sinc":
        # Five lobes either side of centre.
        samples = []
        for x in positions:
            argument = math.pi * (x - 0.5) * 20
            samples.append(1.0 if argument == 0 else math.sin(argument) / argument)
        return samples
    if kind == "exp_rise":
        return [1 - math.exp(-5 * x) for x in positions]
    if kind == "exp_decay":
        return [math.exp(-5 * x) for x in positions]
    if kind == "half_sine":
        return [max(0.0, math.sin(2 * math.pi * x)) for x in positions]

    raise ValueError(f"Unknown waveform {kind!r}")


def load_samples(path: str | Path) -> list[float]:
    """Read waveform samples from a text or CSV file.

    Blank lines and ``#`` comments are skipped, and a non-numeric first row is
    treated as a header. Three layouts are recognised:

    * one value per line -- the whole file is the waveform;
    * several values on a single line -- that line is the whole waveform;
    * several columns over several lines -- the last column is taken, so a
      ``time,voltage`` scope export works.

    Args:
        path: File to read.

    Returns:
        The samples, in file order.

    Raises:
        ValueError: If the file holds no usable numbers, or more than
            :data:`MAX_ARB_POINTS` of them.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    rows: list[list[float]] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = [
            field for field in line.replace(",", " ").replace(";", " ").split() if field
        ]
        if not fields:
            continue
        try:
            rows.append([float(field) for field in fields])
        except ValueError as exc:
            if line_number == 1:
                continue  # A header row.
            raise ValueError(
                f"{Path(path).name} line {line_number}: cannot read "
                f"{raw_line.strip()!r} as numbers"
            ) from exc

    if len(rows) == 1:
        # Everything on one line is the waveform itself, however long.
        samples = rows[0]
    else:
        # Otherwise each row is a sample: one column is the value, and several
        # columns are x,y data whose last column holds the value.
        samples = [row[0] if len(row) == 1 else row[-1] for row in rows]

    if not samples:
        raise ValueError(f"{Path(path).name} contains no numeric samples")
    if len(samples) > MAX_ARB_POINTS:
        raise ValueError(
            f"{Path(path).name} has {len(samples)} samples; DG952 volatile "
            f"memory holds at most {MAX_ARB_POINTS}. Decimate it first."
        )
    return samples
