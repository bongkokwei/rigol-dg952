"""Tests for the in-process fake DG952 the GUI uses when no hardware is present.

The simulator is only useful if commands reach it through the real driver, so
these drive :class:`SimulatedDG952` exactly as calling code would.
"""

import pytest

from rigol_dg952.driver import ARB_DAC_FULL_SCALE, MAX_ARB_POINTS
from rigol_dg952.gui.simulator import SIMULATED_IDENTITY, SimulatedDG952


@pytest.fixture
def sim():
    """An opened simulated generator."""
    with SimulatedDG952() as generator:
        yield generator


def test_identify_reports_a_dg952(sim):
    assert sim.identify() == SIMULATED_IDENTITY
    assert "DG952" in sim.identify()


def test_context_manager_closes(sim):
    assert sim.is_open


def test_apply_sine_round_trips(sim):
    sim.ch1.apply_sine(frequency_hz=2.5e3, amplitude_vpp=1.5, offset_v=0.25, phase_deg=90)
    applied = sim.ch1.get_applied()
    assert applied == {
        "shape": "SIN",
        "frequency_hz": 2500.0,
        "amplitude_vpp": 1.5,
        "offset_v": 0.25,
        "phase_deg": 90.0,
    }


def test_channels_are_independent(sim):
    sim.ch1.set_frequency_hz(1e3)
    sim.ch2.set_frequency_hz(2e3)
    assert sim.ch1.get_frequency_hz() == 1e3
    assert sim.ch2.get_frequency_hz() == 2e3


def test_output_state_round_trips(sim):
    assert sim.ch1.get_output() is False
    sim.ch1.output_on()
    assert sim.ch1.get_output() is True
    sim.all_outputs_off()
    assert sim.ch1.get_output() is False
    assert sim.ch2.get_output() is False


def test_noise_reports_placeholders_for_frequency_and_phase(sim):
    sim.ch1.apply_noise(amplitude_vpp=2.0, offset_v=0.1)
    applied = sim.ch1.get_applied()
    assert applied["shape"] == "NOIS"
    assert applied["amplitude_vpp"] == 2.0
    assert applied["offset_v"] == 0.1
    # The instrument has no frequency or phase for noise, and neither has this.
    assert applied["frequency_hz"] is None
    assert applied["phase_deg"] is None


def test_dc_keeps_only_the_offset(sim):
    sim.ch1.apply_dc(offset_v=1.25)
    applied = sim.ch1.get_applied()
    assert applied["shape"] == "DC"
    assert applied["offset_v"] == 1.25


def test_apply_ramp_resets_symmetry(sim):
    sim.ch1.set_shape("ramp")
    sim.ch1.set_ramp_symmetry_pct(20.0)
    sim.ch1.apply_ramp(frequency_hz=1e3, amplitude_vpp=1.0)
    assert sim.ch1.get_ramp_symmetry_pct() == 50.0


@pytest.mark.parametrize(
    "shape,requested_hz,expected_hz",
    [
        ("sine", 60e6, 50e6),
        ("square", 20e6, 15e6),
        ("ramp", 5e6, 1.5e6),
        ("sine", 1e6, 1e6),  # Within range, left alone.
    ],
)
def test_frequency_is_clamped_to_the_shape_ceiling(sim, shape, requested_hz, expected_hz):
    sim.ch1.set_shape(shape)
    sim.ch1.set_frequency_hz(requested_hz)
    assert sim.ch1.get_frequency_hz() == expected_hz


def test_clamping_queues_an_error(sim):
    sim.ch1.set_shape("ramp")
    sim.ch1.set_frequency_hz(10e6)
    code, message = sim.get_error()
    assert code == -222
    assert "range" in message.lower()
    # Queue is drained by the read.
    assert sim.get_error() == (0, "No error")


def test_no_error_when_in_range(sim):
    sim.ch1.apply_sine(1e3, 1.0)
    assert sim.get_error() == (0, "No error")
    sim.raise_on_error()  # Must not raise.


def test_load_impedance_round_trips(sim):
    sim.ch1.set_load_ohm(75.0)
    assert sim.ch1.get_load_ohm() == 75.0
    sim.ch1.set_load_ohm("INF")
    # High-Z reads back as something far above the 10 kOhm maximum.
    assert sim.ch1.get_load_ohm() > 10000.0


def test_polarity_and_sync_round_trip(sim):
    sim.ch1.set_polarity(True)
    assert sim.ch1.get_polarity() == "INV"
    sim.ch1.set_sync(True)
    assert sim.ch1.get_sync() is True


def test_arbitrary_upload_counts_points(sim):
    sim.ch1.upload_arbitrary([0.0, 0.5, 1.0, 0.5, 0.0, -0.5])
    assert sim.ch1.get_arbitrary_points() == 6
    assert sim.ch2.get_arbitrary_points() == 0


def test_arbitrary_upload_travels_as_a_dac16_block(sim):
    """The DG952 takes waveforms only as a binary block, so the fake must too."""
    sim.ch1.upload_arbitrary([-1.0, 0.0, 1.0], normalise=False)
    assert ":SOUR1:DATA:DAC16 VOLATILE,END,#<3 x H>" in sim.simulator.history
    codes = sim.simulator.last_binary
    assert codes[0] == 0
    assert codes[-1] == ARB_DAC_FULL_SCALE
    assert all(0 <= code <= ARB_DAC_FULL_SCALE for code in codes)


def test_a_full_length_waveform_uploads(sim):
    sim.ch1.upload_arbitrary([0.0] * MAX_ARB_POINTS)
    assert sim.ch1.get_arbitrary_points() == MAX_ARB_POINTS


def test_reset_restores_defaults(sim):
    sim.ch1.apply_square(frequency_hz=1e6, amplitude_vpp=3.0)
    sim.ch1.output_on()
    sim.reset()
    assert sim.ch1.get_output() is False
    assert sim.ch1.get_shape() == "SIN"
    assert sim.ch1.get_frequency_hz() == 1000.0
    assert sim.ch1.get_amplitude_vpp() == 5.0


def test_burst_and_sweep_state_round_trip(sim):
    sim.ch1.configure_burst(cycles=5, mode="triggered", period_s=0.02)
    assert sim.ch1.get_burst() is False
    sim.ch1.set_burst(True)
    assert sim.ch1.get_burst() is True
    sim.ch2.configure_sweep(100.0, 1e3, 2.0)
    sim.ch2.set_sweep(True)
    assert sim.ch2.get_sweep() is True


def test_history_records_traffic(sim):
    sim.ch1.set_frequency_hz(1234.0)
    assert ":SOUR1:FREQ 1234" in sim.simulator.history


def test_reconnect_keeps_state(sim):
    sim.ch1.set_frequency_hz(4321.0)
    sim.close()
    sim.open()
    assert sim.ch1.get_frequency_hz() == 4321.0
