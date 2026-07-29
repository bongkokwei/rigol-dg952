"""Modulation controls for one channel."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import SHAPE_LABELS, ChannelState
from .base import ChannelTab
from .common import FREQUENCY_UNITS, UnitSpinBox, group

#: Modulation types with a dedicated configure form. The rest are selectable
#: but only get the type command, since the driver wraps no parameters for them.
CONFIGURABLE_TYPES = ("AM", "FM", "PM", "FSK")

#: Types the driver can select but not configure in detail.
SELECT_ONLY_TYPES = ("ASK", "PSK", "PWM")

#: Shapes usable as an internal modulating waveform.
MODULATING_SHAPES = ("sine", "square", "ramp", "noise")


class ModulationTab(ChannelTab):
    """Pick a modulation type, configure it, and switch it on."""

    def __init__(self, channel: int, client, parent: QWidget | None = None) -> None:
        super().__init__(channel, client, parent)
        self._building = True

        self.enabled = QCheckBox("Modulation enabled")
        self.enabled.toggled.connect(self._on_enabled_toggled)

        self.type = QComboBox()
        self.type.addItems(CONFIGURABLE_TYPES + SELECT_ONLY_TYPES)
        self.type.currentIndexChanged.connect(self._on_type_changed)

        self.source = QComboBox()
        self.source.addItems(["internal", "external"])
        self.source.setToolTip(
            "With an external source the depth and rate come from the rear-panel "
            "modulation input and the internal settings below are ignored"
        )

        self.stack = QStackedWidget()
        self._build_am_page()
        self._build_fm_page()
        self._build_pm_page()
        self._build_fsk_page()
        self._build_placeholder_page()

        self.configure_button = QPushButton("Configure")
        self.configure_button.setToolTip(
            "Send the settings above; use the checkbox to switch modulation on"
        )
        self.configure_button.clicked.connect(self._on_configure)

        header = QFormLayout()
        header.addRow("Type", self.type)
        header.addRow("Source", self.source)
        header_widget = QWidget()
        header_widget.setLayout(header)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.enabled)
        layout.addWidget(
            group("Modulation", header_widget, self.stack, self.configure_button)
        )
        layout.addStretch(1)

        self._update_type_ui()
        self._building = False

    # ------------------------------------------------------------- building

    def _modulating_shape_combo(self) -> QComboBox:
        combo = QComboBox()
        for key in MODULATING_SHAPES:
            combo.addItem(SHAPE_LABELS.get(key, key), key)
        return combo

    def _build_am_page(self) -> None:
        self.am_depth = QDoubleSpinBox()
        self.am_depth.setRange(0.0, 120.0)
        self.am_depth.setValue(100.0)
        self.am_depth.setSuffix(" %")
        self.am_depth.setToolTip(
            "Above 100% the carrier is over-modulated and the envelope inverts"
        )
        self.am_frequency = UnitSpinBox(FREQUENCY_UNITS, 2e-3, 1e6)
        self.am_frequency.set_si_value(100.0)
        self.am_shape = self._modulating_shape_combo()

        form = QFormLayout()
        form.addRow("Depth", self.am_depth)
        form.addRow("Modulating freq", self.am_frequency)
        form.addRow("Modulating shape", self.am_shape)
        page = QWidget()
        page.setLayout(form)
        self.stack.addWidget(page)

    def _build_fm_page(self) -> None:
        self.fm_deviation = UnitSpinBox(FREQUENCY_UNITS, 0.0, 25e6)
        self.fm_deviation.set_si_value(1e3)
        self.fm_deviation.setToolTip(
            "Peak deviation; carrier plus deviation must stay within the "
            "channel's maximum frequency"
        )
        self.fm_frequency = UnitSpinBox(FREQUENCY_UNITS, 2e-3, 1e6)
        self.fm_frequency.set_si_value(100.0)
        self.fm_shape = self._modulating_shape_combo()

        form = QFormLayout()
        form.addRow("Deviation", self.fm_deviation)
        form.addRow("Modulating freq", self.fm_frequency)
        form.addRow("Modulating shape", self.fm_shape)
        page = QWidget()
        page.setLayout(form)
        self.stack.addWidget(page)

    def _build_pm_page(self) -> None:
        self.pm_deviation = QDoubleSpinBox()
        self.pm_deviation.setRange(0.0, 360.0)
        self.pm_deviation.setValue(90.0)
        self.pm_deviation.setSuffix(" deg")
        self.pm_frequency = UnitSpinBox(FREQUENCY_UNITS, 2e-3, 1e6)
        self.pm_frequency.set_si_value(100.0)
        self.pm_shape = self._modulating_shape_combo()

        form = QFormLayout()
        form.addRow("Deviation", self.pm_deviation)
        form.addRow("Modulating freq", self.pm_frequency)
        form.addRow("Modulating shape", self.pm_shape)
        page = QWidget()
        page.setLayout(form)
        self.stack.addWidget(page)

    def _build_fsk_page(self) -> None:
        self.fsk_hop = UnitSpinBox(FREQUENCY_UNITS, 1e-6, 50e6)
        self.fsk_hop.set_si_value(2e3)
        self.fsk_hop.setToolTip("The output alternates between carrier and hop")
        self.fsk_rate = UnitSpinBox(FREQUENCY_UNITS, 2e-3, 1e6)
        self.fsk_rate.set_si_value(100.0)

        form = QFormLayout()
        form.addRow("Hop frequency", self.fsk_hop)
        form.addRow("Rate", self.fsk_rate)
        page = QWidget()
        page.setLayout(form)
        self.stack.addWidget(page)

    def _build_placeholder_page(self) -> None:
        label = QLabel(
            "This modulation type can be selected here, but its parameters are "
            "not wrapped by the driver -- set them from the front panel."
        )
        label.setWordWrap(True)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)
        self.stack.addWidget(page)

    # ---------------------------------------------------------------- events

    def _update_type_ui(self) -> None:
        """Show the parameter page for the selected type. Sends nothing."""
        mod_type = self.type.currentText()
        if mod_type in CONFIGURABLE_TYPES:
            self.stack.setCurrentIndex(CONFIGURABLE_TYPES.index(mod_type))
            self.configure_button.setEnabled(True)
        else:
            self.stack.setCurrentIndex(len(CONFIGURABLE_TYPES))
            self.configure_button.setEnabled(False)

    def _on_type_changed(self) -> None:
        self._update_type_ui()
        if self._building:
            return
        mod_type = self.type.currentText()
        self.send(
            f"modulation type {mod_type}",
            lambda dg, t=mod_type: dg.channel(
                self.channel_number
            ).set_modulation_type(t),
        )

    def _on_enabled_toggled(self, enabled: bool) -> None:
        if self._building:
            return
        self.send(
            "modulation on" if enabled else "modulation off",
            lambda dg, e=enabled: dg.channel(self.channel_number).set_modulation(e),
        )

    def _on_configure(self) -> None:
        mod_type = self.type.currentText()
        source = self.source.currentText()
        number = self.channel_number

        if mod_type == "AM":
            depth = self.am_depth.value()
            frequency = self.am_frequency.si_value()
            shape = self.am_shape.currentData()

            def action(dg):
                dg.channel(number).configure_am(depth, frequency, shape, source)

        elif mod_type == "FM":
            deviation = self.fm_deviation.si_value()
            frequency = self.fm_frequency.si_value()
            shape = self.fm_shape.currentData()

            def action(dg):
                dg.channel(number).configure_fm(deviation, frequency, shape, source)

        elif mod_type == "PM":
            deviation = self.pm_deviation.value()
            frequency = self.pm_frequency.si_value()
            shape = self.pm_shape.currentData()

            def action(dg):
                dg.channel(number).configure_pm(deviation, frequency, shape, source)

        else:  # FSK
            hop = self.fsk_hop.si_value()
            rate = self.fsk_rate.si_value()

            def action(dg):
                dg.channel(number).configure_fsk(hop, rate, source)

        self.send(f"configure {mod_type}", action)

    # ----------------------------------------------------------------- state

    def apply_state(self, state: ChannelState) -> None:
        super().apply_state(state)
        self._building = True
        try:
            if state.modulation is not None:
                self.enabled.setChecked(state.modulation)
            if state.modulation_type:
                index = self.type.findText(state.modulation_type.strip().upper())
                if index >= 0:
                    self.type.setCurrentIndex(index)
                    self._update_type_ui()
        finally:
            self._building = False
