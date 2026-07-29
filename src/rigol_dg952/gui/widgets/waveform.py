"""Waveform and output-path controls for one channel."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...utils import VOLTAGE_UNITS
from ..models import (
    GUI_SHAPES,
    SHAPE_LABELS,
    SHAPES_WITHOUT_AMPLITUDE,
    SHAPES_WITHOUT_FREQUENCY,
    ChannelState,
    frequency_limit_hz,
)
from .base import ChannelTab
from .common import (
    FREQUENCY_UNITS,
    TIME_UNITS,
    VOLTAGE_UNITS as VOLTAGE_UNIT_STEPS,
    ReadoutLabel,
    UnitSpinBox,
    format_si,
    group,
)

#: Load-impedance presets. The value is what gets sent to the driver.
LOAD_PRESETS = (
    ("50 Ohm", 50.0),
    ("75 Ohm", 75.0),
    ("600 Ohm", 600.0),
    ("High-Z", "INF"),
    ("Custom", None),
)

#: Style for the output toggle in each state -- the one control worth making
#: unmissable, since it is what puts a signal on the bench.
_OUTPUT_ON_STYLE = "background: #2e9e4f; color: white; font-weight: bold;"
_OUTPUT_OFF_STYLE = "font-weight: bold;"

#: How each SCPI amplitude unit is spelled for a human.
UNIT_LABELS = {"VPP": "Vpp", "VRMS": "Vrms", "DBM": "dBm"}


class WaveformTab(ChannelTab):
    """Shape, the parameters that shape needs, and the output path."""

    def __init__(self, channel: int, client, parent: QWidget | None = None) -> None:
        super().__init__(channel, client, parent)
        self._building = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self._build_waveform_group())
        layout.addWidget(self._build_output_group())
        layout.addWidget(self._build_readout_group())
        layout.addStretch(1)

        self._building = False
        self._update_visibility("sine")

    # ------------------------------------------------------------- building

    def _build_waveform_group(self) -> QWidget:
        self.shape = QComboBox()
        for key in GUI_SHAPES:
            self.shape.addItem(SHAPE_LABELS[key], key)
        self.shape.currentIndexChanged.connect(self._on_shape_changed)

        self.frequency = UnitSpinBox(FREQUENCY_UNITS, 1e-6, 50e6, decimals=6)
        self.frequency.edited.connect(
            lambda value: self.send(
                "frequency", lambda dg, v=value: dg.channel(self.channel_number)
                .set_frequency_hz(v)
            )
        )

        self.amplitude = QDoubleSpinBox()
        self.amplitude.setRange(-100.0, 100.0)
        self.amplitude.setDecimals(4)
        self.amplitude.setSuffix(" Vpp")
        self.amplitude.setKeyboardTracking(False)
        self.amplitude.editingFinished.connect(
            lambda: self.send(
                "amplitude",
                lambda dg, v=self.amplitude.value(): dg.channel(
                    self.channel_number
                ).set_amplitude_vpp(v),
            )
        )

        self.amplitude_unit = QComboBox()
        self.amplitude_unit.addItems(VOLTAGE_UNITS)
        self.amplitude_unit.currentTextChanged.connect(self._on_amplitude_unit_changed)

        self.offset = UnitSpinBox(VOLTAGE_UNIT_STEPS, -10.0, 10.0, decimals=4)
        self.offset.edited.connect(
            lambda value: self.send(
                "offset",
                lambda dg, v=value: dg.channel(self.channel_number).set_offset_v(v),
            )
        )

        self.phase = QDoubleSpinBox()
        self.phase.setRange(0.0, 360.0)
        self.phase.setDecimals(3)
        self.phase.setSuffix(" deg")
        self.phase.setKeyboardTracking(False)
        self.phase.editingFinished.connect(
            lambda: self.send(
                "phase",
                lambda dg, v=self.phase.value(): dg.channel(
                    self.channel_number
                ).set_phase_deg(v),
            )
        )
        self.align_button = QPushButton("Align phases")
        self.align_button.setToolTip(
            "Reset both channels' phase accumulators so their relative phase "
            "matches the configured start phases"
        )
        self.align_button.clicked.connect(
            lambda: self.send(
                "align phase",
                lambda dg: dg.channel(self.channel_number).align_phase(),
            )
        )

        # Shape-specific parameters. Only the relevant ones are ever visible.
        self.duty = QDoubleSpinBox()
        self.duty.setRange(0.01, 99.99)
        self.duty.setValue(50.0)
        self.duty.setDecimals(2)
        self.duty.setSuffix(" %")
        self.duty.setKeyboardTracking(False)
        self.duty.editingFinished.connect(self._on_duty_edited)

        self.symmetry = QDoubleSpinBox()
        self.symmetry.setRange(0.0, 100.0)
        self.symmetry.setValue(50.0)
        self.symmetry.setDecimals(2)
        self.symmetry.setSuffix(" %")
        self.symmetry.setKeyboardTracking(False)
        self.symmetry.editingFinished.connect(
            lambda: self.send(
                "ramp symmetry",
                lambda dg, v=self.symmetry.value(): dg.channel(
                    self.channel_number
                ).set_ramp_symmetry_pct(v),
            )
        )

        self.pulse_width = UnitSpinBox(
            TIME_UNITS, 1e-9, 1.0, decimals=4, initial_unit=2
        )
        self.pulse_width.set_si_value(5e-7)
        self.pulse_width.edited.connect(
            lambda value: self.send(
                "pulse width",
                lambda dg, v=value: dg.channel(self.channel_number).set_pulse_width_s(
                    v
                ),
            )
        )

        self.pulse_edge = UnitSpinBox(
            TIME_UNITS, 1e-9, 1.0, decimals=4, initial_unit=3
        )
        self.pulse_edge.set_si_value(8.4e-9)
        self.pulse_edge.edited.connect(
            lambda value: self.send(
                "pulse edge time",
                lambda dg, v=value: dg.channel(
                    self.channel_number
                ).set_pulse_transition_s(v),
            )
        )

        self.apply_button = QPushButton("Apply all")
        self.apply_button.setToolTip(
            "Send shape, frequency, amplitude, offset and phase as a single "
            ":APPLy command, the way the instrument applies them atomically"
        )
        self.apply_button.clicked.connect(self._on_apply_all)

        form = QFormLayout()
        form.setLabelAlignment(form.labelAlignment())
        form.addRow("Shape", self.shape)
        self._frequency_row = self._add_row(form, "Frequency", self.frequency)
        amplitude_row = QWidget()
        amplitude_layout = QHBoxLayout(amplitude_row)
        amplitude_layout.setContentsMargins(0, 0, 0, 0)
        amplitude_layout.addWidget(self.amplitude, 1)
        amplitude_layout.addWidget(self.amplitude_unit)
        self._amplitude_row = self._add_row(form, "Amplitude", amplitude_row)
        form.addRow("Offset", self.offset)
        phase_row = QWidget()
        phase_layout = QHBoxLayout(phase_row)
        phase_layout.setContentsMargins(0, 0, 0, 0)
        phase_layout.addWidget(self.phase, 1)
        phase_layout.addWidget(self.align_button)
        self._phase_row = self._add_row(form, "Phase", phase_row)
        self._duty_row = self._add_row(form, "Duty cycle", self.duty)
        self._symmetry_row = self._add_row(form, "Symmetry", self.symmetry)
        self._width_row = self._add_row(form, "Pulse width", self.pulse_width)
        self._edge_row = self._add_row(form, "Edge time", self.pulse_edge)
        form.addRow("", self.apply_button)

        container = QWidget()
        container.setLayout(form)
        return group("Waveform", container)

    def _build_output_group(self) -> QWidget:
        self.output_button = QPushButton("Output OFF")
        self.output_button.setCheckable(True)
        self.output_button.setMinimumHeight(36)
        self.output_button.setStyleSheet(_OUTPUT_OFF_STYLE)
        self.output_button.clicked.connect(self._on_output_toggled)

        self.load = QComboBox()
        for label, _ in LOAD_PRESETS:
            self.load.addItem(label)
        self.load.currentIndexChanged.connect(self._on_load_changed)

        self.custom_load = QDoubleSpinBox()
        self.custom_load.setRange(1.0, 10000.0)
        self.custom_load.setValue(50.0)
        self.custom_load.setSuffix(" Ohm")
        self.custom_load.setEnabled(False)
        self.custom_load.setKeyboardTracking(False)
        self.custom_load.editingFinished.connect(self._on_load_changed)

        self.invert = QCheckBox("Invert polarity")
        self.invert.toggled.connect(self._on_invert_toggled)

        self.sync = QCheckBox("Sync output")
        self.sync.toggled.connect(self._on_sync_toggled)

        form = QFormLayout()
        load_row = QWidget()
        load_layout = QHBoxLayout(load_row)
        load_layout.setContentsMargins(0, 0, 0, 0)
        load_layout.addWidget(self.load, 1)
        load_layout.addWidget(self.custom_load)
        form.addRow("Load", load_row)
        form.addRow("", self.invert)
        form.addRow("", self.sync)

        container = QWidget()
        container.setLayout(form)
        return group("Output", self.output_button, container)

    def _build_readout_group(self) -> QWidget:
        self.readouts = {
            key: ReadoutLabel()
            for key in ("shape", "frequency", "amplitude", "offset", "phase", "load")
        }
        form = QFormLayout()
        form.addRow("Shape", self.readouts["shape"])
        form.addRow("Frequency", self.readouts["frequency"])
        form.addRow("Amplitude", self.readouts["amplitude"])
        form.addRow("Offset", self.readouts["offset"])
        form.addRow("Phase", self.readouts["phase"])
        form.addRow("Load", self.readouts["load"])
        container = QWidget()
        container.setLayout(form)
        box = group("Reported by instrument", container)
        box.setToolTip("Polled from the generator, not what is typed above")
        return box

    @staticmethod
    def _add_row(form: QFormLayout, label: str, widget: QWidget) -> QLabel:
        """Add a form row and return its label, so the pair can be hidden together."""
        label_widget = QLabel(label)
        form.addRow(label_widget, widget)
        return label_widget

    # ---------------------------------------------------------------- events

    def _on_shape_changed(self) -> None:
        shape = self.shape.currentData()
        self._update_visibility(shape)
        if self._building:
            return
        self.send(
            "shape",
            lambda dg, s=shape: dg.channel(self.channel_number).set_shape(s),
        )
        # Shape-specific parameters are not in the fast poll, so fetch them now.
        self.client.refresh(True)

    def _update_visibility(self, shape: str) -> None:
        """Show only the parameters that mean something for ``shape``."""
        has_frequency = shape not in SHAPES_WITHOUT_FREQUENCY
        has_amplitude = shape not in SHAPES_WITHOUT_AMPLITUDE
        for widget, visible in (
            (self.frequency, has_frequency),
            (self._frequency_row, has_frequency),
            (self.amplitude, has_amplitude),
            (self.amplitude_unit, has_amplitude),
            (self._amplitude_row, has_amplitude),
            (self.phase, has_frequency),
            (self.align_button, has_frequency),
            (self._phase_row, has_frequency),
            (self.duty, shape == "square"),
            (self._duty_row, shape == "square"),
            (self.symmetry, shape == "ramp"),
            (self._symmetry_row, shape == "ramp"),
            (self.pulse_width, shape == "pulse"),
            (self._width_row, shape == "pulse"),
            (self.pulse_edge, shape == "pulse"),
            (self._edge_row, shape == "pulse"),
        ):
            widget.setVisible(visible)

        limit = frequency_limit_hz(shape)
        if limit is not None:
            self.frequency.set_si_range(1e-6, limit)
            self.frequency.setToolTip(
                f"DG952 maximum for a {SHAPE_LABELS.get(shape, shape).lower()} "
                f"is {format_si(limit, 'Hz')}"
            )

    def _on_duty_edited(self) -> None:
        value = self.duty.value()
        if self.state.shape == "pulse":
            self.send(
                "pulse duty cycle",
                lambda dg, v=value: dg.channel(
                    self.channel_number
                ).set_pulse_duty_cycle_pct(v),
            )
        else:
            self.send(
                "square duty cycle",
                lambda dg, v=value: dg.channel(
                    self.channel_number
                ).set_square_duty_cycle_pct(v),
            )

    def _on_amplitude_unit_changed(self, unit: str) -> None:
        self.amplitude.setSuffix(f" {UNIT_LABELS.get(unit.upper(), unit)}")
        if self._building:
            return
        self.send(
            "amplitude unit",
            lambda dg, u=unit: dg.channel(self.channel_number).set_voltage_unit(u),
        )

    def _on_invert_toggled(self, checked: bool) -> None:
        # Guarded, or a poll that reports a polarity differing from the
        # checkbox would tick it and send the very command it just read.
        if self._building:
            return
        self.send(
            "polarity",
            lambda dg, c=checked: dg.channel(self.channel_number).set_polarity(c),
        )

    def _on_sync_toggled(self, checked: bool) -> None:
        if self._building:
            return
        self.send(
            "sync",
            lambda dg, c=checked: dg.channel(self.channel_number).set_sync(c),
        )

    def _on_output_toggled(self, checked: bool) -> None:
        self._style_output(checked)
        self.send(
            "output on" if checked else "output off",
            lambda dg, c=checked: dg.channel(self.channel_number).set_output(c),
        )

    def _style_output(self, on: bool) -> None:
        self.output_button.setText("Output ON" if on else "Output OFF")
        self.output_button.setStyleSheet(
            _OUTPUT_ON_STYLE if on else _OUTPUT_OFF_STYLE
        )

    def _on_load_changed(self) -> None:
        index = self.load.currentIndex()
        _, value = LOAD_PRESETS[index]
        self.custom_load.setEnabled(value is None)
        if self._building:
            return
        target = self.custom_load.value() if value is None else value
        self.send(
            "load",
            lambda dg, v=target: dg.channel(self.channel_number).set_load_ohm(v),
        )

    def _on_apply_all(self) -> None:
        """Send the whole waveform in one ``:APPLy`` command."""
        shape = self.shape.currentData()
        frequency = self.frequency.si_value()
        amplitude = self.amplitude.value()
        offset = self.offset.si_value()
        phase = self.phase.value()

        def action(dg, shape=shape, f=frequency, a=amplitude, o=offset, p=phase):
            channel = dg.channel(self.channel_number)
            if shape == "noise":
                channel.apply_noise(a, o)
            elif shape == "dc":
                channel.apply_dc(o)
            elif shape == "sine":
                channel.apply_sine(f, a, o, p)
            elif shape == "square":
                channel.apply_square(f, a, o, p)
            elif shape == "ramp":
                channel.apply_ramp(f, a, o, p)
            elif shape == "pulse":
                channel.apply_pulse(f, a, o, p)
            else:
                channel.apply_arbitrary(f, a, o, p)

        self.send(f"apply {shape}", action)
        self.client.refresh(True)

    # ----------------------------------------------------------------- state

    def apply_state(self, state: ChannelState) -> None:
        """Show what the instrument reported without echoing it back as commands."""
        super().apply_state(state)
        self._building = True
        try:
            if state.shape is not None:
                index = self.shape.findData(state.shape)
                if index >= 0:
                    self.shape.setCurrentIndex(index)
                    self._update_visibility(state.shape)
            self.frequency.set_si_value(state.frequency_hz)
            if state.amplitude_vpp is not None and not self.amplitude.hasFocus():
                self.amplitude.setValue(state.amplitude_vpp)
            self.offset.set_si_value(state.offset_v)
            if state.phase_deg is not None and not self.phase.hasFocus():
                self.phase.setValue(state.phase_deg)
            if state.duty_pct is not None and not self.duty.hasFocus():
                self.duty.setValue(state.duty_pct)
            if state.symmetry_pct is not None and not self.symmetry.hasFocus():
                self.symmetry.setValue(state.symmetry_pct)
            self.pulse_width.set_si_value(state.pulse_width_s)
            if state.voltage_unit:
                index = self.amplitude_unit.findText(state.voltage_unit.upper())
                if index >= 0:
                    self.amplitude_unit.setCurrentIndex(index)
            if state.output is not None:
                self.output_button.setChecked(state.output)
                self._style_output(state.output)
            if state.polarity is not None:
                self.invert.setChecked(state.polarity.strip().upper().startswith("INV"))
            if state.sync is not None:
                self.sync.setChecked(state.sync)
            self._apply_load_state(state.load_ohm)
            self._update_readouts(state)
        finally:
            self._building = False

    def _apply_load_state(self, load_ohm: float | None) -> None:
        if load_ohm is None:
            return
        # High impedance reads back as a huge number rather than infinity.
        if load_ohm > 10000.0:
            self.load.setCurrentIndex(3)
            return
        for index, (_, value) in enumerate(LOAD_PRESETS):
            if isinstance(value, float) and abs(value - load_ohm) < 0.5:
                self.load.setCurrentIndex(index)
                return
        self.load.setCurrentIndex(len(LOAD_PRESETS) - 1)
        self.custom_load.setValue(load_ohm)

    def _update_readouts(self, state: ChannelState) -> None:
        unit = (state.voltage_unit or "VPP").upper()
        amplitude_unit = UNIT_LABELS.get(unit, unit)
        shape = state.shape or ""
        # A merged state keeps the last known frequency and phase, which would
        # be a stale reading once the shape has no frequency to report.
        has_frequency = shape not in SHAPES_WITHOUT_FREQUENCY
        has_amplitude = shape not in SHAPES_WITHOUT_AMPLITUDE

        self.readouts["shape"].setText(SHAPE_LABELS.get(shape, shape or "--"))
        self.readouts["frequency"].setText(
            format_si(state.frequency_hz, "Hz") if has_frequency else "n/a"
        )
        self.readouts["amplitude"].setText(
            f"{state.amplitude_vpp:g} {amplitude_unit}"
            if has_amplitude and state.amplitude_vpp is not None
            else ("n/a" if not has_amplitude else "--")
        )
        self.readouts["offset"].setText(format_si(state.offset_v, "V"))
        self.readouts["phase"].setText(
            "n/a"
            if not has_frequency
            else ("--" if state.phase_deg is None else f"{state.phase_deg:g} deg")
        )
        self.readouts["load"].setText(
            "Hi-Z"
            if state.load_ohm is not None and state.load_ohm > 10000.0
            else format_si(state.load_ohm, "Ohm")
        )
