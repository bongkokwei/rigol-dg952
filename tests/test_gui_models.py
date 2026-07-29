"""Tests for the Qt-free state layer under :mod:`rigol_dg952.gui.models`."""

import pytest

from rigol_dg952.driver import RigolDG952Error
from rigol_dg952.gui.models import (
    ChannelReader,
    ChannelState,
    frequency_limit_hz,
    read_channel_fast,
    read_channel_full,
    shape_from_mnemonic,
)
from rigol_dg952.gui.simulator import SimulatedDG952


@pytest.fixture
def sim():
    with SimulatedDG952() as generator:
        yield generator


@pytest.mark.parametrize(
    "mnemonic,expected",
    [
        ("SIN", "sine"),
        ("sin", "sine"),
        (" SQU ", "square"),
        ("PULS", "pulse"),
        ("USER", "user"),
        ("DUALTONE", "dualtone"),
    ],
)
def test_shape_from_mnemonic(mnemonic, expected):
    assert shape_from_mnemonic(mnemonic) == expected


def test_unknown_mnemonic_is_passed_through_not_dropped():
    # A shape a future firmware adds should still be displayable.
    assert shape_from_mnemonic("WOBBLE") == "wobble"


def test_frequency_limit_is_shape_specific():
    assert frequency_limit_hz("sine") == 50e6
    assert frequency_limit_hz("ramp") == 1.5e6
    # Noise and DC have no frequency at all, so no limit either.
    assert frequency_limit_hz("noise") is None


def test_merged_ignores_none_so_a_partial_read_cannot_erase_known_values():
    state = ChannelState(1, frequency_hz=1e3, duty_pct=25.0)
    merged = state.merged(frequency_hz=None, duty_pct=40.0)
    assert merged.frequency_hz == 1e3
    assert merged.duty_pct == 40.0


def test_merged_does_not_mutate_the_original():
    state = ChannelState(1, frequency_hz=1e3)
    state.merged(frequency_hz=2e3)
    assert state.frequency_hz == 1e3


def test_read_channel_fast_populates_the_polled_fields(sim):
    sim.ch1.apply_square(frequency_hz=5e3, amplitude_vpp=2.0, offset_v=0.5, phase_deg=45)
    sim.ch1.output_on()

    state = read_channel_fast(sim.ch1)

    assert state.number == 1
    assert state.shape == "square"
    assert state.frequency_hz == 5e3
    assert state.amplitude_vpp == 2.0
    assert state.offset_v == 0.5
    assert state.phase_deg == 45.0
    assert state.output is True
    assert state.modulation is False
    assert state.sweep is False
    assert state.burst is False


def test_read_channel_fast_leaves_the_expensive_fields_alone(sim):
    state = read_channel_fast(sim.ch1)
    assert state.load_ohm is None
    assert state.polarity is None
    assert state.duty_pct is None


def test_read_channel_fast_costs_five_queries(sim):
    before = len(sim.simulator.history)
    read_channel_fast(sim.ch1)
    # :APPLy? plus the four state flags. Keeping this cheap is what makes a
    # once-a-second poll acceptable over USB-TMC.
    assert len(sim.simulator.history) - before == 5


def test_read_channel_full_adds_the_output_path(sim):
    sim.ch1.set_load_ohm(75.0)
    sim.ch1.set_polarity(True)
    sim.ch1.set_sync(True)

    state = read_channel_full(sim.ch1)

    assert state.load_ohm == 75.0
    assert state.polarity == "INV"
    assert state.sync is True
    assert state.voltage_unit == "VPP"
    assert state.arbitrary_points == 0


def test_read_channel_full_fetches_only_the_relevant_shape_parameter(sim):
    sim.ch1.set_shape("square")
    sim.ch1.set_square_duty_cycle_pct(30.0)
    square = read_channel_full(sim.ch1)
    assert square.duty_pct == 30.0
    assert square.symmetry_pct is None
    assert square.pulse_width_s is None

    sim.ch1.set_shape("ramp")
    sim.ch1.set_ramp_symmetry_pct(20.0)
    ramp = read_channel_full(sim.ch1)
    assert ramp.symmetry_pct == 20.0
    assert ramp.duty_pct is None


def test_read_channel_full_handles_pulse(sim):
    sim.ch1.set_shape("pulse")
    sim.ch1.set_pulse_width_s(1e-6)
    state = read_channel_full(sim.ch1)
    assert state.pulse_width_s == 1e-6


def _make_unsupported(channel, method, calls):
    """Replace a Channel getter with one that times out, as a rejected SCPI does."""

    def refuse():
        calls.append(method)
        raise RigolDG952Error(
            "Failed querying '...': VI_ERROR_TMO (-1073807339): Timeout expired"
        )

    setattr(channel, method, refuse)


def test_an_unanswered_query_does_not_take_the_whole_read_down(sim):
    """A command this instrument does not know must not blank the panel."""
    calls = []
    _make_unsupported(sim.ch1, "get_modulation_type", calls)

    state, notes = ChannelReader().read(sim.ch1, full=True)

    assert state.modulation_type is None
    # Everything either side of the failure still arrived.
    assert state.frequency_hz == 1000.0
    assert state.load_ohm == 50.0
    assert state.arbitrary_points == 0
    assert len(notes) == 1
    assert ":MOD:TYPe?" in notes[0]


def test_an_unanswered_query_is_only_attempted_once(sim):
    """Each retry costs a full VISA timeout, so retrying would stall the poll."""
    calls = []
    _make_unsupported(sim.ch1, "get_modulation_type", calls)
    reader = ChannelReader()

    for _ in range(4):
        _, notes = reader.read(sim.ch1, full=True)

    assert calls == ["get_modulation_type"]
    # And the explanation is given once, not on every poll.
    assert notes == []


def test_each_channel_learns_independently(sim):
    calls = []
    _make_unsupported(sim.ch1, "get_modulation_type", calls)
    reader_one, reader_two = ChannelReader(), ChannelReader()

    reader_one.read(sim.ch1, full=True)
    state_two, notes_two = reader_two.read(sim.ch2, full=True)

    assert "get_modulation_type" in reader_one.unsupported
    assert reader_two.unsupported == set()
    assert state_two.modulation_type == "AM"
    assert notes_two == []


def test_a_polled_query_can_also_be_retired(sim):
    """The modulation state flag is polled every second; it must degrade too."""
    calls = []
    _make_unsupported(sim.ch1, "get_modulation", calls)
    reader = ChannelReader()

    state, notes = reader.read(sim.ch1)
    assert state.modulation is None
    assert state.sweep is False  # The reads after it still ran.
    assert len(notes) == 1

    reader.read(sim.ch1)
    assert calls == ["get_modulation"]


def test_a_failing_core_read_is_still_raised(sim):
    """:APPLy? is what the panel is built on, so its failure is a real fault."""
    calls = []
    _make_unsupported(sim.ch1, "get_applied", calls)
    with pytest.raises(RigolDG952Error):
        ChannelReader().read(sim.ch1)


def test_a_failing_output_read_is_still_raised(sim):
    calls = []
    _make_unsupported(sim.ch1, "get_output", calls)
    with pytest.raises(RigolDG952Error):
        ChannelReader().read(sim.ch1)


def test_read_channel_survives_shapes_with_no_frequency(sim):
    sim.ch1.apply_noise(amplitude_vpp=1.0)
    state = read_channel_fast(sim.ch1)
    assert state.shape == "noise"
    assert state.frequency_hz is None
    assert state.amplitude_vpp == 1.0
