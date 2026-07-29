"""Frequency-sweep controls for one channel."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..models import ChannelState
from .base import ChannelTab
from .common import FREQUENCY_UNITS, TIME_UNITS, UnitSpinBox, group

#: Spacing modes, as (menu label, driver keyword).
SPACINGS = (("Linear", "linear"), ("Logarithmic", "log"), ("Step", "step"))

#: Trigger sources the sweep accepts.
TRIGGER_SOURCES = ("internal", "external", "manual")


class SweepTab(ChannelTab):
    """Configure and run a frequency sweep."""

    def __init__(self, channel: int, client, parent: QWidget | None = None) -> None:
        super().__init__(channel, client, parent)
        self._building = True

        self.enabled = QCheckBox("Sweep enabled")
        self.enabled.toggled.connect(self._on_enabled_toggled)

        self.start = UnitSpinBox(FREQUENCY_UNITS, 1e-6, 50e6)
        self.start.set_si_value(100.0)
        self.stop = UnitSpinBox(FREQUENCY_UNITS, 1e-6, 50e6)
        self.stop.set_si_value(1e3)
        self.stop.setToolTip("May be below the start frequency for a downward sweep")

        self.sweep_time = UnitSpinBox(TIME_UNITS, 1e-3, 500.0)
        self.sweep_time.set_si_value(1.0)
        self.return_time = UnitSpinBox(TIME_UNITS, 0.0, 500.0)
        self.return_time.set_si_value(0.0)
        self.hold_start = UnitSpinBox(TIME_UNITS, 0.0, 500.0)
        self.hold_start.set_si_value(0.0)
        self.hold_stop = UnitSpinBox(TIME_UNITS, 0.0, 500.0)
        self.hold_stop.set_si_value(0.0)

        self.spacing = QComboBox()
        for label, key in SPACINGS:
            self.spacing.addItem(label, key)

        self.trigger_source = QComboBox()
        self.trigger_source.addItems(TRIGGER_SOURCES)
        self.trigger_source.currentTextChanged.connect(self._on_trigger_source_changed)

        self.configure_button = QPushButton("Configure sweep")
        self.configure_button.clicked.connect(self._on_configure)

        self.trigger_button = QPushButton("Trigger now")
        self.trigger_button.setEnabled(False)
        self.trigger_button.setToolTip("Only has an effect with a manual trigger")
        self.trigger_button.clicked.connect(
            lambda: self.send(
                "sweep trigger",
                lambda dg: dg.channel(self.channel_number).trigger_sweep(),
            )
        )

        form = QFormLayout()
        form.addRow("Start", self.start)
        form.addRow("Stop", self.stop)
        form.addRow("Spacing", self.spacing)
        form.addRow("Sweep time", self.sweep_time)
        form.addRow("Return time", self.return_time)
        form.addRow("Hold at start", self.hold_start)
        form.addRow("Hold at stop", self.hold_stop)
        form.addRow("Trigger source", self.trigger_source)
        settings = QWidget()
        settings.setLayout(form)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.enabled)
        layout.addWidget(
            group("Sweep", settings, self.configure_button, self.trigger_button)
        )
        layout.addStretch(1)

        self._building = False

    # ---------------------------------------------------------------- events

    def _on_enabled_toggled(self, enabled: bool) -> None:
        if self._building:
            return
        self.send(
            "sweep on" if enabled else "sweep off",
            lambda dg, e=enabled: dg.channel(self.channel_number).set_sweep(e),
        )

    def _on_trigger_source_changed(self, source: str) -> None:
        self.trigger_button.setEnabled(source == "manual")
        if self._building:
            return
        self.send(
            f"sweep trigger source {source}",
            lambda dg, s=source: dg.channel(
                self.channel_number
            ).set_sweep_trigger_source(s),
        )

    def _on_configure(self) -> None:
        number = self.channel_number
        start = self.start.si_value()
        stop = self.stop.si_value()
        sweep_time = self.sweep_time.si_value()
        spacing = self.spacing.currentData()
        return_time = self.return_time.si_value()
        hold_start = self.hold_start.si_value()
        hold_stop = self.hold_stop.si_value()

        def action(dg):
            dg.channel(number).configure_sweep(
                start_frequency_hz=start,
                stop_frequency_hz=stop,
                sweep_time_s=sweep_time,
                spacing=spacing,
                return_time_s=return_time,
                hold_start_s=hold_start,
                hold_stop_s=hold_stop,
            )

        self.send("configure sweep", action)

    # ----------------------------------------------------------------- state

    def apply_state(self, state: ChannelState) -> None:
        super().apply_state(state)
        if state.sweep is None:
            return
        self._building = True
        try:
            self.enabled.setChecked(state.sweep)
        finally:
            self._building = False
