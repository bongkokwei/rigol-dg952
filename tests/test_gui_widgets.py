"""Tests for the control widgets.

Each widget is given a recording stand-in for the instrument client, so a test
can capture the command a control produced and then run it against the
simulator. That checks the whole path -- widget, driver, SCPI -- without
needing a worker thread or hardware.
"""

import pytest

pytest.importorskip("PyQt6")

from rigol_dg952.gui.models import ChannelState  # noqa: E402
from rigol_dg952.gui.simulator import SimulatedDG952  # noqa: E402
from rigol_dg952.gui.widgets.arbitrary import ArbitraryTab  # noqa: E402
from rigol_dg952.gui.widgets.burst import BurstTab  # noqa: E402
from rigol_dg952.gui.widgets.channel import ChannelPanel  # noqa: E402
from rigol_dg952.gui.widgets.common import UnitSpinBox, format_si  # noqa: E402
from rigol_dg952.gui.widgets.connection import ConnectionBar  # noqa: E402
from rigol_dg952.gui.widgets.modulation import ModulationTab  # noqa: E402
from rigol_dg952.gui.widgets.sweep import SweepTab  # noqa: E402
from rigol_dg952.gui.widgets.waveform import WaveformTab  # noqa: E402


class RecordingClient:
    """Stands in for :class:`InstrumentClient`, capturing queued commands."""

    def __init__(self, generator=None):
        self.commands: list[tuple[str, object]] = []
        self.refreshes: list[bool] = []
        self.generator = generator

    def execute(self, label, action):
        self.commands.append((label, action))
        if self.generator is not None:
            action(self.generator)

    def refresh(self, full=False):
        self.refreshes.append(full)

    @property
    def labels(self) -> list[str]:
        return [label for label, _ in self.commands]

    def label_containing(self, fragment: str) -> str | None:
        return next((label for label in self.labels if fragment in label), None)


@pytest.fixture
def sim():
    with SimulatedDG952() as generator:
        yield generator


@pytest.fixture
def client(sim):
    """A recording client that applies each command to the simulator."""
    return RecordingClient(sim)


# ------------------------------------------------------------------ helpers


def test_format_si_uses_metric_prefixes():
    assert format_si(1500.0, "Hz") == "1.5 kHz"
    assert format_si(0.001, "V") == "1 mV"
    assert format_si(50e6, "Hz") == "50 MHz"
    assert format_si(0.0, "V") == "0 V"
    assert format_si(None, "Hz") == "--"


def test_format_si_shows_high_impedance_as_hi_z():
    assert format_si(float("inf"), "Ohm") == "Hi-Z"


def test_unit_spin_box_round_trips_si_values(qtbot):
    box = UnitSpinBox((("Hz", 1.0), ("kHz", 1e3), ("MHz", 1e6)))
    qtbot.addWidget(box)
    box.set_si_value(2.5e6)
    assert box.unit.currentText() == "MHz"
    assert box.spin.value() == pytest.approx(2.5)
    assert box.si_value() == pytest.approx(2.5e6)


def test_unit_spin_box_keeps_small_values_readable(qtbot):
    """500 ns in a menu that starts at seconds must not round away to zero."""
    box = UnitSpinBox(
        (("s", 1.0), ("ms", 1e-3), ("us", 1e-6), ("ns", 1e-9)), decimals=4
    )
    qtbot.addWidget(box)
    box.set_si_value(5e-7)
    assert box.unit.currentText() == "ns"
    assert box.spin.value() == pytest.approx(500.0)
    assert box.si_value() == pytest.approx(5e-7)


def test_unit_spin_box_picks_the_largest_fitting_unit(qtbot):
    box = UnitSpinBox((("s", 1.0), ("ms", 1e-3), ("us", 1e-6), ("ns", 1e-9)))
    qtbot.addWidget(box)
    for value, expected in ((2.0, "s"), (0.05, "ms"), (2e-6, "us"), (4e-9, "ns")):
        box.set_si_value(value)
        assert box.unit.currentText() == expected, value


def test_unit_spin_box_shows_zero_in_the_base_unit(qtbot):
    box = UnitSpinBox((("V", 1.0), ("mV", 1e-3)))
    qtbot.addWidget(box)
    box.set_si_value(0.0)
    assert box.unit.currentText() == "V"
    assert box.si_value() == 0.0


def test_unit_spin_box_does_not_emit_on_programmatic_updates(qtbot):
    """A background poll must never look like a user edit."""
    box = UnitSpinBox((("Hz", 1.0), ("kHz", 1e3)))
    qtbot.addWidget(box)
    emitted = []
    box.edited.connect(emitted.append)
    box.set_si_value(5e3)
    assert emitted == []


def test_unit_spin_box_emits_when_the_unit_changes(qtbot):
    box = UnitSpinBox((("Hz", 1.0), ("kHz", 1e3)))
    qtbot.addWidget(box)
    box.set_si_value(100.0)
    emitted = []
    box.edited.connect(emitted.append)
    box.unit.setCurrentIndex(1)
    # Picking kHz reinterprets the number, as the front panel does.
    assert emitted == [pytest.approx(100e3)]


def test_unit_spin_box_flags_out_of_range_values(qtbot):
    box = UnitSpinBox((("Hz", 1.0), ("MHz", 1e6)), minimum=0.0, maximum=1.5e6)
    qtbot.addWidget(box)
    box.spin.setValue(2.0)
    box.unit.setCurrentIndex(1)  # 2 MHz, past the limit.
    assert box.spin.styleSheet() != ""
    box.spin.setValue(1.0)
    box._commit()
    assert box.spin.styleSheet() == ""


# ----------------------------------------------------------------- waveform


def test_waveform_tab_sends_nothing_while_being_built(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    assert client.commands == []


def test_changing_shape_sends_the_shape(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.shape.setCurrentIndex(tab.shape.findData("square"))
    assert client.label_containing("shape") == "CH1 shape"
    assert sim.ch1.get_shape() == "SQU"


def test_shape_change_triggers_a_full_refresh(qtbot, client):
    """Shape-specific parameters are not in the fast poll, so they need fetching."""
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.shape.setCurrentIndex(tab.shape.findData("ramp"))
    assert client.refreshes == [True]


def test_frequency_edit_reaches_the_instrument(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.frequency.set_si_value(2e3)
    tab.frequency._commit()
    assert sim.ch1.get_frequency_hz() == 2e3


def test_output_toggle_drives_the_output(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.output_button.click()
    assert sim.ch1.get_output() is True
    assert tab.output_button.text() == "Output ON"
    tab.output_button.click()
    assert sim.ch1.get_output() is False


def test_only_the_second_channel_is_touched_by_its_own_panel(qtbot, client, sim):
    tab = WaveformTab(2, client)
    qtbot.addWidget(tab)
    tab.output_button.click()
    assert sim.ch2.get_output() is True
    assert sim.ch1.get_output() is False


@pytest.mark.parametrize(
    "shape,visible,hidden",
    [
        ("square", ["duty"], ["symmetry", "pulse_width"]),
        ("ramp", ["symmetry"], ["duty", "pulse_width"]),
        ("pulse", ["pulse_width", "pulse_edge"], ["duty", "symmetry"]),
        ("sine", [], ["duty", "symmetry", "pulse_width"]),
    ],
)
def test_only_the_relevant_shape_parameters_are_shown(
    qtbot, client, shape, visible, hidden
):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.show()
    tab.shape.setCurrentIndex(tab.shape.findData(shape))
    for name in visible:
        assert getattr(tab, name).isVisible(), f"{name} should be visible for {shape}"
    for name in hidden:
        assert not getattr(tab, name).isVisible(), f"{name} should be hidden for {shape}"


def test_noise_hides_frequency_and_phase(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.show()
    tab.shape.setCurrentIndex(tab.shape.findData("noise"))
    assert not tab.frequency.isVisible()
    assert not tab.phase.isVisible()
    # Amplitude still applies to noise.
    assert tab.amplitude.isVisible()


def test_dc_hides_amplitude(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.show()
    tab.shape.setCurrentIndex(tab.shape.findData("dc"))
    assert not tab.amplitude.isVisible()
    assert tab.offset.isVisible()


def test_frequency_range_follows_the_shape(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.shape.setCurrentIndex(tab.shape.findData("ramp"))
    # The ramp ceiling is 1.5 MHz, far below the 50 MHz sine limit.
    assert tab.frequency._max_si == 1.5e6
    tab.shape.setCurrentIndex(tab.shape.findData("sine"))
    assert tab.frequency._max_si == 50e6


def test_duty_control_targets_the_right_command_for_pulse(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.state = ChannelState(1, shape="pulse")
    tab.duty.setValue(25.0)
    tab._on_duty_edited()
    assert client.label_containing("pulse duty") is not None
    assert sim.ch1.get_pulse_duty_cycle_pct() == 25.0


def test_duty_control_targets_the_square_command_otherwise(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.state = ChannelState(1, shape="square")
    tab.duty.setValue(30.0)
    tab._on_duty_edited()
    assert client.label_containing("square duty") is not None
    assert sim.ch1.get_square_duty_cycle_pct() == 30.0


def test_apply_all_sends_one_apply_command(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.shape.setCurrentIndex(tab.shape.findData("sine"))
    tab.frequency.set_si_value(3e3)
    tab.amplitude.setValue(1.5)
    tab.offset.set_si_value(0.2)
    tab.phase.setValue(45.0)
    client.commands.clear()

    tab.apply_button.click()

    assert client.labels == ["CH1 apply sine"]
    assert sim.ch1.get_applied() == {
        "shape": "SIN",
        "frequency_hz": 3e3,
        "amplitude_vpp": 1.5,
        "offset_v": 0.2,
        "phase_deg": 45.0,
    }


def test_apply_all_uses_the_dc_form_for_dc(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.shape.setCurrentIndex(tab.shape.findData("dc"))
    tab.offset.set_si_value(1.25)
    tab.apply_button.click()
    applied = sim.ch1.get_applied()
    assert applied["shape"] == "DC"
    assert applied["offset_v"] == 1.25


def test_load_preset_sends_high_impedance(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.load.setCurrentIndex(3)  # High-Z
    assert sim.ch1.get_load_ohm() > 10000.0


def test_custom_load_is_enabled_only_for_the_custom_preset(qtbot, client, sim):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    assert not tab.custom_load.isEnabled()
    tab.load.setCurrentIndex(4)  # Custom
    assert tab.custom_load.isEnabled()
    tab.custom_load.setValue(200.0)
    tab._on_load_changed()
    assert sim.ch1.get_load_ohm() == 200.0


def test_applying_state_does_not_echo_commands_back(qtbot, client):
    """The poll must not turn readbacks into a command storm."""
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    state = ChannelState(
        1,
        shape="square",
        frequency_hz=5e3,
        amplitude_vpp=2.0,
        offset_v=0.5,
        phase_deg=30.0,
        output=True,
        duty_pct=25.0,
        load_ohm=50.0,
        polarity="INV",
        sync=True,
    )
    tab.apply_state(state)
    assert client.commands == []


def test_applying_state_updates_the_controls_and_readouts(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.apply_state(
        ChannelState(
            1,
            shape="ramp",
            frequency_hz=1.2e3,
            amplitude_vpp=3.0,
            offset_v=0.1,
            phase_deg=15.0,
            output=True,
            symmetry_pct=20.0,
            load_ohm=75.0,
            polarity="INV",
            sync=True,
            voltage_unit="VPP",
        )
    )
    assert tab.shape.currentData() == "ramp"
    assert tab.frequency.si_value() == pytest.approx(1.2e3)
    assert tab.amplitude.value() == pytest.approx(3.0)
    assert tab.symmetry.value() == pytest.approx(20.0)
    assert tab.output_button.isChecked()
    assert tab.invert.isChecked()
    assert tab.sync.isChecked()
    assert tab.readouts["frequency"].text() == "1.2 kHz"
    assert tab.readouts["load"].text() == "75 Ohm"


def test_high_impedance_readback_selects_the_high_z_preset(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.apply_state(ChannelState(1, load_ohm=1e11))
    assert tab.load.currentText() == "High-Z"
    assert tab.readouts["load"].text() == "Hi-Z"


# --------------------------------------------------------------- modulation


def test_modulation_tab_sends_nothing_while_being_built(qtbot, client):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    assert client.commands == []


def test_configure_am_reaches_the_instrument(qtbot, client, sim):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    tab.type.setCurrentText("AM")
    tab.am_depth.setValue(80.0)
    tab.am_frequency.set_si_value(250.0)
    tab.configure_button.click()
    assert sim.ch1.get_modulation_type() == "AM"
    assert ":SOUR1:MOD:AM 80" in sim.simulator.history
    assert ":SOUR1:MOD:AM:INT:FREQ 250" in sim.simulator.history


def test_configure_fsk_sends_hop_and_rate(qtbot, client, sim):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    tab.type.setCurrentText("FSK")
    tab.fsk_hop.set_si_value(5e3)
    tab.fsk_rate.set_si_value(200.0)
    tab.configure_button.click()
    assert ":SOUR1:MOD:FSK 5000" in sim.simulator.history
    assert ":SOUR1:MOD:FSK:RATE 200" in sim.simulator.history


def test_types_the_driver_cannot_configure_disable_the_button(qtbot, client):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    tab.type.setCurrentText("PWM")
    assert not tab.configure_button.isEnabled()
    tab.type.setCurrentText("FM")
    assert tab.configure_button.isEnabled()


def test_modulation_checkbox_switches_modulation(qtbot, client, sim):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    tab.enabled.setChecked(True)
    assert sim.ch1.get_modulation() is True


def test_modulation_state_does_not_echo_back(qtbot, client):
    tab = ModulationTab(1, client)
    qtbot.addWidget(tab)
    tab.apply_state(ChannelState(1, modulation=True, modulation_type="FM"))
    assert client.commands == []
    assert tab.enabled.isChecked()
    assert tab.type.currentText() == "FM"


# -------------------------------------------------------------------- sweep


def test_configure_sweep_sends_the_whole_setup(qtbot, client, sim):
    tab = SweepTab(1, client)
    qtbot.addWidget(tab)
    tab.start.set_si_value(1e3)
    tab.stop.set_si_value(10e3)
    tab.sweep_time.set_si_value(2.0)
    tab.spacing.setCurrentIndex(1)  # Logarithmic
    tab.configure_button.click()
    history = sim.simulator.history
    assert ":SOUR1:FREQ:STAR 1000" in history
    assert ":SOUR1:FREQ:STOP 10000" in history
    assert ":SOUR1:SWE:TIME 2" in history
    assert ":SOUR1:SWE:SPAC LOG" in history


def test_manual_trigger_button_is_only_live_for_a_manual_source(qtbot, client):
    tab = SweepTab(1, client)
    qtbot.addWidget(tab)
    assert not tab.trigger_button.isEnabled()
    tab.trigger_source.setCurrentText("manual")
    assert tab.trigger_button.isEnabled()


def test_sweep_checkbox_starts_the_sweep(qtbot, client, sim):
    tab = SweepTab(1, client)
    qtbot.addWidget(tab)
    tab.enabled.setChecked(True)
    assert sim.ch1.get_sweep() is True


# -------------------------------------------------------------------- burst


def test_gated_burst_offers_only_the_external_trigger(qtbot, client):
    """The DG900 allows gated burst from an external trigger only."""
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.mode.setCurrentIndex(1)  # Gated
    options = [tab.trigger_source.itemData(i) for i in range(tab.trigger_source.count())]
    assert options == ["external"]


def test_infinite_burst_cannot_free_run(qtbot, client):
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.mode.setCurrentIndex(2)  # Infinite
    options = [tab.trigger_source.itemData(i) for i in range(tab.trigger_source.count())]
    assert "internal" not in options
    assert set(options) == {"external", "manual"}


def test_triggered_burst_offers_every_trigger(qtbot, client):
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    options = [tab.trigger_source.itemData(i) for i in range(tab.trigger_source.count())]
    assert set(options) == {"internal", "external", "manual"}


def test_configure_burst_reaches_the_instrument(qtbot, client, sim):
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.cycles.setValue(7)
    tab.period.set_si_value(0.05)
    tab.configure_button.click()
    history = sim.simulator.history
    assert ":SOUR1:BURS:MODE TRIG" in history
    assert ":SOUR1:BURS:NCYC 7" in history
    assert ":SOUR1:BURS:INT:PER 0.05" in history


def test_burst_phase_is_left_alone_unless_asked_for(qtbot, client, sim):
    """:BURSt:PHASe is unconfirmed on the DG952, so it must be opt-in."""
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.configure_button.click()
    assert not any(":BURS:PHAS" in command for command in sim.simulator.history)

    tab.set_phase.setChecked(True)
    tab.phase.setValue(90.0)
    tab.configure_button.click()
    assert ":SOUR1:BURS:PHAS 90" in sim.simulator.history


def test_period_is_only_sent_for_an_internal_trigger(qtbot, client, sim):
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.trigger_source.setCurrentIndex(
        [tab.trigger_source.itemData(i) for i in range(tab.trigger_source.count())]
        .index("manual")
    )
    tab.configure_button.click()
    assert not any(":BURS:INT:PER" in command for command in sim.simulator.history)


def test_gated_mode_configures_without_raising(qtbot, client, sim):
    """The mode/trigger filtering must keep the driver's validation happy."""
    tab = BurstTab(1, client)
    qtbot.addWidget(tab)
    tab.mode.setCurrentIndex(1)  # Gated, external-only
    tab.configure_button.click()
    assert ":SOUR1:BURS:MODE GAT" in sim.simulator.history
    assert ":SOUR1:BURS:TRIG:SOUR EXT" in sim.simulator.history


# ---------------------------------------------------------------- arbitrary


def test_generating_a_waveform_enables_upload(qtbot, client):
    tab = ArbitraryTab(1, client)
    qtbot.addWidget(tab)
    assert not tab.upload_button.isEnabled()
    tab.points.setValue(512)
    tab.generate_button.click()
    assert tab.upload_button.isEnabled()
    assert "512 points" in tab.summary.text()


def test_upload_sends_the_samples(qtbot, client, sim):
    tab = ArbitraryTab(1, client)
    qtbot.addWidget(tab)
    tab.points.setValue(64)
    tab.generate_button.click()
    tab.upload_button.click()
    assert sim.ch1.get_arbitrary_points() == 64


def test_upload_and_play_switches_the_shape(qtbot, client, sim):
    tab = ArbitraryTab(1, client)
    qtbot.addWidget(tab)
    tab.points.setValue(32)
    tab.generate_button.click()
    tab.play_button.click()
    assert sim.ch1.get_arbitrary_points() == 32
    assert sim.ch1.get_shape() == "USER"


def test_arbitrary_point_count_is_reported_back(qtbot, client):
    tab = ArbitraryTab(1, client)
    qtbot.addWidget(tab)
    tab.apply_state(ChannelState(1, arbitrary_points=2048))
    assert "2048" in tab.on_instrument.text()


# ------------------------------------------------------------------- panels


def test_channel_panel_has_every_tab(qtbot, client):
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    titles = [panel.tabs.tabText(i) for i in range(panel.tabs.count())]
    assert titles == ["Waveform", "Modulation", "Sweep", "Burst", "Arbitrary"]


def test_channel_panel_ignores_state_for_the_other_channel(qtbot, client):
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    panel.apply_state(ChannelState(2, frequency_hz=9e3))
    assert panel.waveform.readouts["frequency"].text() == "--"


def test_a_fast_poll_does_not_blank_out_what_a_full_read_found(qtbot, client):
    """Fast polls carry a handful of fields; the rest must survive them."""
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    panel.apply_state(
        ChannelState(1, shape="sine", frequency_hz=1e3, load_ohm=75.0, polarity="INV")
    )
    assert panel.waveform.readouts["load"].text() == "75 Ohm"

    # A fast poll: shape and frequency present, load and polarity absent.
    panel.apply_state(ChannelState(1, shape="sine", frequency_hz=2e3))

    assert panel.waveform.readouts["frequency"].text() == "2 kHz"
    assert panel.waveform.readouts["load"].text() == "75 Ohm"
    assert panel.state.polarity == "INV"


def test_readouts_say_not_applicable_rather_than_a_stale_value(qtbot, client):
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    panel.apply_state(ChannelState(1, shape="sine", frequency_hz=1e3, phase_deg=90.0))
    assert panel.waveform.readouts["frequency"].text() == "1 kHz"

    # Noise has no frequency or phase, so the merged-in old values must not show.
    panel.apply_state(ChannelState(1, shape="noise", amplitude_vpp=1.0))

    assert panel.waveform.readouts["frequency"].text() == "n/a"
    assert panel.waveform.readouts["phase"].text() == "n/a"
    assert panel.waveform.readouts["amplitude"].text() == "1 Vpp"


def test_dc_reports_no_amplitude(qtbot, client):
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    panel.apply_state(ChannelState(1, shape="dc", offset_v=1.5))
    assert panel.waveform.readouts["amplitude"].text() == "n/a"
    assert panel.waveform.readouts["offset"].text() == "1.5 V"


def test_amplitude_suffix_follows_the_voltage_unit(qtbot, client):
    tab = WaveformTab(1, client)
    qtbot.addWidget(tab)
    tab.amplitude_unit.setCurrentText("VRMS")
    assert tab.amplitude.suffix() == " Vrms"
    tab.amplitude_unit.setCurrentText("DBM")
    assert tab.amplitude.suffix() == " dBm"


def test_channel_panel_distributes_state_to_every_tab(qtbot, client):
    panel = ChannelPanel(1, client)
    qtbot.addWidget(panel)
    panel.apply_state(
        ChannelState(1, frequency_hz=9e3, burst=True, sweep=True, arbitrary_points=8)
    )
    assert panel.waveform.readouts["frequency"].text() == "9 kHz"
    assert panel.burst.enabled.isChecked()
    assert panel.sweep.enabled.isChecked()
    assert "8" in panel.arbitrary.on_instrument.text()


# --------------------------------------------------------------- connection


def test_connection_bar_reports_the_typed_resource(qtbot):
    bar = ConnectionBar()
    qtbot.addWidget(bar)
    bar.resource.setCurrentText("TCPIP0::192.168.1.50::INSTR")
    with qtbot.waitSignal(bar.connect_requested) as blocker:
        bar.connect_button.click()
    resource, timeout, simulated = blocker.args
    assert resource == "TCPIP0::192.168.1.50::INSTR"
    assert timeout == pytest.approx(5.0)
    assert simulated is False


def test_connection_bar_button_becomes_disconnect(qtbot):
    bar = ConnectionBar()
    qtbot.addWidget(bar)
    bar.set_connected(True, "RIGOL,DG952,X,1.0")
    assert bar.connect_button.text() == "Disconnect"
    assert bar.identity.text() == "RIGOL,DG952,X,1.0"
    with qtbot.waitSignal(bar.disconnect_requested):
        bar.connect_button.click()


def test_simulate_disables_the_resource_entry(qtbot):
    bar = ConnectionBar()
    qtbot.addWidget(bar)
    bar.simulate.setChecked(True)
    assert not bar.resource.isEnabled()
    with qtbot.waitSignal(bar.connect_requested) as blocker:
        bar.connect_button.click()
    assert blocker.args[2] is True
