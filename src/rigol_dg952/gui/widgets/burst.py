"""Burst controls for one channel."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...utils import BURST_TRIGGER_SOURCES
from ..models import ChannelState
from .base import ChannelTab
from .common import TIME_UNITS, UnitSpinBox, group

#: Burst modes, as (menu label, driver keyword).
MODES = (("Triggered", "triggered"), ("Gated", "gated"), ("Infinite", "infinity"))

#: Trigger sources, as (menu label, driver keyword, SCPI token). The token is
#: what :data:`utils.BURST_TRIGGER_SOURCES` is keyed on.
TRIGGER_SOURCES = (
    ("Internal", "internal", "INT"),
    ("External", "external", "EXT"),
    ("Manual", "manual", "MAN"),
)


class BurstTab(ChannelTab):
    """Configure and run burst output.

    The trigger menu is filtered by burst mode using the driver's own table, so
    a combination the DG900 does not allow -- gated burst on an internal
    trigger, say -- cannot be selected in the first place.
    """

    def __init__(self, channel: int, client, parent: QWidget | None = None) -> None:
        super().__init__(channel, client, parent)
        self._building = True

        self.enabled = QCheckBox("Burst enabled")
        self.enabled.toggled.connect(self._on_enabled_toggled)

        self.mode = QComboBox()
        for label, key in MODES:
            self.mode.addItem(label, key)
        self.mode.currentIndexChanged.connect(self._on_mode_changed)

        self.cycles = QSpinBox()
        self.cycles.setRange(1, 1_000_000)
        self.cycles.setValue(1)
        self.cycles.setToolTip("Carrier cycles per burst; ignored in gated and infinite modes")

        self.period = UnitSpinBox(TIME_UNITS, 1e-6, 500.0, initial_unit=1)
        self.period.set_si_value(0.01)
        self.period.setToolTip(
            "Interval between the starts of consecutive bursts. Must exceed "
            "cycles / carrier frequency plus about 1 us of dead time"
        )

        self.set_phase = QCheckBox("Set start phase")
        self.set_phase.setToolTip(
            "Left off, the burst start phase is not touched, so the phase set on "
            "the Waveform tab survives. :BURSt:PHASe is documented for the DG900 "
            "Pro series and is unconfirmed on the DG952"
        )
        self.set_phase.toggled.connect(lambda on: self.phase.setEnabled(on))

        self.phase = QDoubleSpinBox()
        self.phase.setRange(-360.0, 360.0)
        self.phase.setSuffix(" deg")
        self.phase.setEnabled(False)

        self.trigger_source = QComboBox()
        self.trigger_source.currentIndexChanged.connect(
            self._on_trigger_source_changed
        )

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: palette(mid);")

        self.configure_button = QPushButton("Configure burst")
        self.configure_button.clicked.connect(self._on_configure)

        self.trigger_button = QPushButton("Trigger now")
        self.trigger_button.setEnabled(False)
        self.trigger_button.setToolTip("Only has an effect with a manual trigger")
        self.trigger_button.clicked.connect(
            lambda: self.send(
                "burst trigger",
                lambda dg: dg.channel(self.channel_number).trigger_burst(),
            )
        )

        form = QFormLayout()
        form.addRow("Mode", self.mode)
        self._cycles_label = QLabel("Cycles")
        form.addRow(self._cycles_label, self.cycles)
        self._period_label = QLabel("Period")
        form.addRow(self._period_label, self.period)
        form.addRow("Trigger source", self.trigger_source)
        form.addRow(self.set_phase, self.phase)
        settings = QWidget()
        settings.setLayout(form)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.enabled)
        layout.addWidget(
            group(
                "Burst",
                settings,
                self.note,
                self.configure_button,
                self.trigger_button,
            )
        )
        layout.addStretch(1)

        self._building = False
        self._on_mode_changed()

    # ---------------------------------------------------------------- events

    def _on_mode_changed(self) -> None:
        """Rebuild the trigger menu for the modes this burst type allows."""
        mode = self.mode.currentData()
        allowed = BURST_TRIGGER_SOURCES[mode]
        previous = self.trigger_source.currentData()

        was_building = self._building
        self._building = True
        try:
            self.trigger_source.clear()
            for label, key, token in TRIGGER_SOURCES:
                if token in allowed:
                    self.trigger_source.addItem(label, key)
            index = self.trigger_source.findData(previous)
            self.trigger_source.setCurrentIndex(max(index, 0))
        finally:
            self._building = was_building

        triggered = mode == "triggered"
        self.cycles.setEnabled(triggered)
        self._cycles_label.setEnabled(triggered)
        internal = self.trigger_source.currentData() == "internal"
        self.period.setEnabled(internal)
        self._period_label.setEnabled(internal)

        if mode == "gated":
            self.note.setText(
                "Gated burst runs only from an external trigger: the output "
                "follows the rear-panel gate signal, so cycle count and period "
                "do not apply."
            )
        elif mode == "infinity":
            self.note.setText(
                "Infinite burst runs continuously once triggered, so it cannot "
                "free-run from the internal trigger."
            )
        else:
            limit = 500_000 if internal else 1_000_000
            self.note.setText(f"Cycle count may be 1 to {limit:,} with this trigger.")
        self.cycles.setMaximum(1_000_000 if not internal else 500_000)

        self._on_trigger_source_changed()

    def _on_trigger_source_changed(self) -> None:
        source = self.trigger_source.currentData()
        self.trigger_button.setEnabled(source == "manual")
        internal = source == "internal"
        self.period.setEnabled(internal)
        self._period_label.setEnabled(internal)

    def _on_enabled_toggled(self, enabled: bool) -> None:
        if self._building:
            return
        self.send(
            "burst on" if enabled else "burst off",
            lambda dg, e=enabled: dg.channel(self.channel_number).set_burst(e),
        )

    def _on_configure(self) -> None:
        number = self.channel_number
        mode = self.mode.currentData()
        source = self.trigger_source.currentData()
        cycles = self.cycles.value()
        # Period only applies to an internally triggered burst; sending it
        # otherwise would just queue an instrument error.
        period = self.period.si_value() if source == "internal" else None
        phase = self.phase.value() if self.set_phase.isChecked() else None

        def action(dg):
            dg.channel(number).configure_burst(
                cycles=cycles,
                mode=mode,
                period_s=period,
                phase_deg=phase,
                trigger_source=source,
            )

        self.send("configure burst", action)

    # ----------------------------------------------------------------- state

    def apply_state(self, state: ChannelState) -> None:
        super().apply_state(state)
        if state.burst is None:
            return
        self._building = True
        try:
            self.enabled.setChecked(state.burst)
        finally:
            self._building = False
