"""Small reusable widgets and formatting helpers."""

from __future__ import annotations

import math

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

#: Unit menus for the quantities the GUI edits, as (label, multiplier to SI).
FREQUENCY_UNITS = (("Hz", 1.0), ("kHz", 1e3), ("MHz", 1e6))
TIME_UNITS = (("s", 1.0), ("ms", 1e-3), ("us", 1e-6), ("ns", 1e-9))
VOLTAGE_UNITS = (("V", 1.0), ("mV", 1e-3))

#: Metric prefixes for read-only display, largest first.
_DISPLAY_PREFIXES = (
    (1e9, "G"),
    (1e6, "M"),
    (1e3, "k"),
    (1.0, ""),
    (1e-3, "m"),
    (1e-6, "u"),
    (1e-9, "n"),
    (1e-12, "p"),
)


def format_si(value: float | None, unit: str, decimals: int = 4) -> str:
    """Format a value with a metric prefix, e.g. ``1.5 kHz``.

    Args:
        value: The value in base SI units, or None if not yet known.
        unit: Base unit symbol, e.g. ``"Hz"``.
        decimals: Significant decimals to keep after the prefix is applied.

    Returns:
        The formatted string, or ``"--"`` when ``value`` is None.
    """
    if value is None:
        return "--"
    if not math.isfinite(value):
        # High-impedance load reads back as a very large number, not a finite ohm value.
        return "Hi-Z" if unit == "Ohm" else str(value)
    if value == 0.0:
        return f"0 {unit}"

    magnitude = abs(value)
    for scale, prefix in _DISPLAY_PREFIXES:
        if magnitude >= scale:
            break
    else:
        scale, prefix = 1e-12, "p"
    scaled = value / scale
    text = f"{scaled:.{decimals}f}".rstrip("0").rstrip(".")
    return f"{text} {prefix}{unit}"


class UnitSpinBox(QWidget):
    """A numeric entry paired with a unit menu, reading and writing SI values.

    Emits :attr:`edited` when the user commits a change -- on Enter or focus
    loss, not on every keystroke, so a typed digit does not fire a command per
    character. Programmatic updates via :meth:`set_si_value` never emit, so a
    background poll cannot echo back as a fresh command.
    """

    edited = pyqtSignal(float)

    def __init__(
        self,
        units: tuple[tuple[str, float], ...],
        minimum: float = 0.0,
        maximum: float = 1e12,
        decimals: int = 6,
        initial_unit: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._units = units
        self._min_si = minimum
        self._max_si = maximum
        self._updating = False

        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(decimals)
        self.spin.setKeyboardTracking(False)
        self.spin.setRange(-1e15, 1e15)
        self.spin.setMinimumWidth(110)
        self.spin.editingFinished.connect(self._commit)

        self.unit = QComboBox()
        for label, _ in units:
            self.unit.addItem(label)
        self.unit.setCurrentIndex(initial_unit)
        self.unit.currentIndexChanged.connect(self._on_unit_changed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.spin, 1)
        layout.addWidget(self.unit)

    # --------------------------------------------------------------- values

    def si_value(self) -> float:
        """Return the current value in base SI units."""
        return self.spin.value() * self._units[self.unit.currentIndex()][1]

    def set_si_value(self, value: float | None) -> None:
        """Display ``value`` (base SI units), choosing a readable unit.

        Does not emit :attr:`edited`, and does nothing while the entry has
        focus so a poll cannot overwrite something being typed.
        """
        if value is None or self.spin.hasFocus():
            return
        index = self._best_unit(value)
        self._updating = True
        try:
            self.unit.setCurrentIndex(index)
            self.spin.setValue(value / self._units[index][1])
        finally:
            self._updating = False

    def set_si_range(self, minimum: float, maximum: float) -> None:
        """Set the accepted range in base SI units, for out-of-range warnings."""
        self._min_si = minimum
        self._max_si = maximum
        self._update_warning()

    def _best_unit(self, value: float) -> int:
        """Pick the largest unit that keeps the displayed number at or above 1.

        Falls back to the smallest unit available, so a value below every
        multiplier -- 500 ns in a menu starting at seconds -- still shows
        readable digits instead of rounding to zero.
        """
        magnitude = abs(value)
        if magnitude == 0.0:
            # Zero fits every unit, so show it in the base one.
            return min(
                range(len(self._units)),
                key=lambda index: abs(math.log10(self._units[index][1])),
            )
        candidates = [
            index
            for index, (_, multiplier) in enumerate(self._units)
            if magnitude >= multiplier
        ]
        if candidates:
            return max(candidates, key=lambda index: self._units[index][1])
        return min(
            range(len(self._units)), key=lambda index: self._units[index][1]
        )

    # ---------------------------------------------------------------- events

    def _on_unit_changed(self) -> None:
        # Changing the unit reinterprets the number, matching how the
        # instrument's own front panel behaves: type 1, press kHz, get 1 kHz.
        if self._updating:
            return
        self._commit()

    def _commit(self) -> None:
        if self._updating:
            return
        self._update_warning()
        self.edited.emit(self.si_value())

    def _update_warning(self) -> None:
        """Tint the entry when the value is outside the instrument's range."""
        value = self.si_value()
        out_of_range = not self._min_si <= value <= self._max_si
        self.spin.setStyleSheet(
            "background: #ffd9d9; color: #000000;" if out_of_range else ""
        )
        self.spin.setToolTip(
            f"Outside the instrument range "
            f"({format_si(self._min_si, '')} to {format_si(self._max_si, '')}); "
            "the DG952 will clamp this."
            if out_of_range
            else ""
        )


class ReadoutLabel(QLabel):
    """A right-aligned monospace label for values read back from the instrument."""

    def __init__(self, text: str = "--", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.setStyleSheet("font-family: monospace;")


def group(title: str, *widgets: QWidget) -> QGroupBox:
    """Stack ``widgets`` vertically inside a titled group box."""
    box = QGroupBox(title)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    for widget in widgets:
        layout.addWidget(widget)
    return box


def row(*widgets: QWidget, stretch_last: bool = False) -> QWidget:
    """Lay ``widgets`` out horizontally in a bare container."""
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    for index, widget in enumerate(widgets):
        last = index == len(widgets) - 1
        layout.addWidget(widget, 1 if (stretch_last and last) else 0)
    if not stretch_last:
        layout.addStretch(1)
    return container
