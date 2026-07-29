"""Unit tests for the DG952 driver, mocked at the PyVISA boundary."""

from unittest.mock import patch

import pytest

from conftest import MOCK_RESOURCE, all_writes, last_write
from rigol_dg952 import RigolDG952, RigolDG952Error
from rigol_dg952.driver import ARB_DAC_FULL_SCALE, MAX_ARB_POINTS


# ------------------------------------------------------------------ connection


def test_identify_queries_idn(dg):
    idn = dg.identify()
    assert "DG952" in idn
    dg._resource.query.assert_called_with("*IDN?")


def test_timeout_converted_to_milliseconds(mock_resource):
    with patch("rigol_dg952.driver.pyvisa.ResourceManager") as mock_rm:
        mock_rm.return_value.open_resource.return_value = mock_resource
        with RigolDG952(MOCK_RESOURCE, timeout=2.5) as generator:
            assert generator._resource.timeout == 2500


def test_terminations_set_on_open(dg):
    assert dg._resource.write_termination == "\n"
    assert dg._resource.read_termination == "\n"


def test_context_manager_closes(mock_resource):
    with patch("rigol_dg952.driver.pyvisa.ResourceManager") as mock_rm:
        mock_rm.return_value.open_resource.return_value = mock_resource
        with RigolDG952(MOCK_RESOURCE) as generator:
            assert generator.is_open
        assert not generator.is_open
        mock_resource.close.assert_called_once()


def test_write_before_open_raises():
    generator = RigolDG952(MOCK_RESOURCE)
    with pytest.raises(RigolDG952Error, match="not open"):
        generator.write("*RST")


def test_open_is_idempotent(dg):
    resource = dg._resource
    dg.open()
    assert dg._resource is resource


# -------------------------------------------------------------- apply commands


def test_apply_sine_encoding(dg):
    dg.ch1.apply_sine(frequency_hz=1e3, amplitude_vpp=2.0, offset_v=0.5, phase_deg=90.0)
    assert last_write(dg) == ":SOUR1:APPL:SIN 1000,2,0.5,90"


def test_apply_uses_requested_channel(dg):
    dg.ch2.apply_square(frequency_hz=5e6, amplitude_vpp=1.0)
    assert last_write(dg) == ":SOUR2:APPL:SQU 5000000,1,0,0"


def test_apply_noise_omits_frequency_and_phase(dg):
    dg.ch1.apply_noise(amplitude_vpp=0.5, offset_v=-0.1)
    assert last_write(dg) == ":SOUR1:APPL:NOIS 0.5,-0.1"


def test_apply_dc_sends_offset_in_third_field(dg):
    dg.ch1.apply_dc(offset_v=2.5)
    assert last_write(dg) == ":SOUR1:APPL:DC 1,1,2.5"


def test_small_frequency_keeps_precision(dg):
    dg.ch1.set_frequency_hz(1e-6)
    assert last_write(dg) == ":SOUR1:FREQ 1E-06"


def test_get_applied_parses_record(dg):
    dg._resource.query.return_value = (
        '"SIN,1.000000E+03,5.000000E+00,0.000000E+00,9.000000E+01"'
    )
    applied = dg.ch1.get_applied()
    assert applied == {
        "shape": "SIN",
        "frequency_hz": 1000.0,
        "amplitude_vpp": 5.0,
        "offset_v": 0.0,
        "phase_deg": 90.0,
    }


def test_get_applied_tolerates_non_numeric_fields(dg):
    dg._resource.query.return_value = '"DC,DEF,DEF,2.000000E+00,DEF"'
    applied = dg.ch1.get_applied()
    assert applied["shape"] == "DC"
    assert applied["frequency_hz"] is None
    assert applied["offset_v"] == 2.0


# ------------------------------------------------------------------- settings


def test_set_shape_accepts_friendly_name(dg):
    dg.ch1.set_shape("ramp")
    assert last_write(dg) == ":SOUR1:FUNC RAMP"


def test_set_shape_accepts_raw_mnemonic(dg):
    dg.ch2.set_shape("PULS")
    assert last_write(dg) == ":SOUR2:FUNC PULS"


def test_set_shape_rejects_unknown(dg):
    with pytest.raises(ValueError, match="Unknown waveform shape"):
        dg.ch1.set_shape("triangle")


def test_get_frequency_parses_float(dg):
    dg._resource.query.return_value = "1.000000E+03"
    assert dg.ch1.get_frequency_hz() == 1000.0
    dg._resource.query.assert_called_with(":SOUR1:FREQ?")


def test_voltage_unit_validated(dg):
    dg.ch1.set_voltage_unit("vrms")
    assert last_write(dg) == ":SOUR1:VOLT:UNIT VRMS"
    with pytest.raises(ValueError, match="Unit must be"):
        dg.ch1.set_voltage_unit("volts")


def test_pulse_transition_defaults_trailing_to_leading(dg):
    dg.ch1.set_pulse_transition_s(leading_s=1e-8)
    writes = all_writes(dg)
    assert writes[-2] == ":SOUR1:PULS:TRAN:LEAD 1E-08"
    assert writes[-1] == ":SOUR1:PULS:TRAN:TRA 1E-08"


def test_align_phase(dg):
    dg.ch1.align_phase()
    assert last_write(dg) == ":SOUR1:PHAS:INIT"


# ---------------------------------------------------------------- output path


def test_output_on_off(dg):
    dg.ch1.output_on()
    assert last_write(dg) == ":OUTP1 ON"
    dg.ch2.output_off()
    assert last_write(dg) == ":OUTP2 OFF"


def test_get_output_parses_one_and_zero(dg):
    dg._resource.query.return_value = "1"
    assert dg.ch1.get_output() is True
    dg._resource.query.return_value = "OFF"
    assert dg.ch1.get_output() is False


def test_get_output_rejects_nonsense(dg):
    dg._resource.query.return_value = "MAYBE"
    with pytest.raises(ValueError, match="as a boolean"):
        dg.ch1.get_output()


def test_set_load_numeric_and_infinite(dg):
    dg.ch1.set_load_ohm(50)
    assert last_write(dg) == ":OUTP1:IMP 50"
    dg.ch1.set_load_ohm("INF")
    assert last_write(dg) == ":OUTP1:IMP INF"


def test_set_load_rejects_other_strings(dg):
    with pytest.raises(ValueError, match="number or 'INF'"):
        dg.ch1.set_load_ohm("high")


def test_polarity(dg):
    dg.ch1.set_polarity(inverted=True)
    assert last_write(dg) == ":OUTP1:POL INV"
    dg.ch1.set_polarity(inverted=False)
    assert last_write(dg) == ":OUTP1:POL NORM"


def test_all_outputs_off_hits_both_channels(dg):
    dg.all_outputs_off()
    assert all_writes(dg)[-2:] == [":OUTP1 OFF", ":OUTP2 OFF"]


# --------------------------------------------------------- arbitrary waveforms


def last_binary(dg_instance) -> tuple[str, list[int]]:
    """Return the header and DAC codes of the most recent binary block write."""
    call = dg_instance._resource.write_binary_values.call_args
    return call[0][0], list(call[0][1])


def test_upload_arbitrary_sends_a_dac16_block(dg):
    """The DG952 takes arbitrary waveforms as binary DAC codes, not ASCII."""
    dg.ch1.upload_arbitrary([0.0, 0.25, -0.5])
    header, codes = last_binary(dg)
    assert header == ":SOUR1:DATA:DAC16 VOLATILE,END,"
    # Normalised to -1, 0.5, 0 then mapped onto 0 to full scale.
    assert codes == [8192, 12287, 0]
    assert dg._resource.write_binary_values.call_args[1]["datatype"] == "H"
    assert dg._resource.write_binary_values.call_args[1]["is_big_endian"] is False


def test_upload_arbitrary_maps_the_endpoints_onto_the_dac_range(dg):
    dg.ch1.upload_arbitrary([-1.0, 0.0, 1.0], normalise=False)
    assert last_binary(dg)[1] == [0, ARB_DAC_FULL_SCALE // 2 + 1, ARB_DAC_FULL_SCALE]


def test_upload_arbitrary_never_exceeds_the_dac_range(dg):
    dg.ch1.upload_arbitrary([-1.0, 1.0] * 8)
    codes = last_binary(dg)[1]
    assert min(codes) >= 0
    assert max(codes) <= ARB_DAC_FULL_SCALE


def test_upload_arbitrary_targets_the_right_channel(dg):
    dg.ch2.upload_arbitrary([0.0, 1.0])
    assert last_binary(dg)[0] == ":SOUR2:DATA:DAC16 VOLATILE,END,"


def test_upload_arbitrary_without_normalising(dg):
    dg.ch1.upload_arbitrary([0.0, 0.25, -0.5], normalise=False)
    # Passed through unscaled: 0, 0.25 and -0.5 of full scale.
    assert last_binary(dg)[1] == [8192, 10239, 4096]


def test_upload_arbitrary_rejects_out_of_range_when_not_normalising(dg):
    with pytest.raises(ValueError, match="within -1.0 to"):
        dg.ch1.upload_arbitrary([0.0, 1.5], normalise=False)


def test_upload_arbitrary_rejects_empty(dg):
    with pytest.raises(ValueError, match="at least one sample"):
        dg.ch1.upload_arbitrary([])


def test_upload_arbitrary_rejects_oversized(dg):
    with pytest.raises(ValueError, match="at most"):
        dg.ch1.upload_arbitrary([0.0] * (MAX_ARB_POINTS + 1))


def test_upload_arbitrary_scales_constant_input_to_full_scale(dg):
    dg.ch1.upload_arbitrary([2.0, 2.0, 2.0])
    assert last_binary(dg)[1] == [ARB_DAC_FULL_SCALE] * 3


def test_upload_arbitrary_passes_all_zeros_through(dg):
    dg.ch1.upload_arbitrary([0.0, 0.0, 0.0])
    # All-zero has no peak to scale by, so it stays mid-scale.
    assert last_binary(dg)[1] == [ARB_DAC_FULL_SCALE // 2 + 1] * 3


def test_upload_arbitrary_accepts_generator(dg):
    dg.ch1.upload_arbitrary(float(i) for i in range(3))
    # 0, 1, 2 normalised by the peak of 2 gives 0, 0.5, 1.0.
    assert last_binary(dg)[1] == [8192, 12287, ARB_DAC_FULL_SCALE]


# ------------------------------------------------------------------ modulation


def test_configure_am_sequence(dg):
    dg.ch1.configure_am(depth_pct=80.0, modulating_frequency_hz=100.0)
    assert all_writes(dg) == [
        ":SOUR1:MOD:TYP AM",
        # The DG952 will not accept a depth while modulation is off.
        ":SOUR1:MOD ON",
        ":SOUR1:MOD:AM:SOUR INT",
        ":SOUR1:MOD:AM 80",
        ":SOUR1:MOD:AM:INT:FREQ 100",
        ":SOUR1:MOD:AM:INT:FUNC SIN",
    ]


def test_configure_fm_external_source(dg):
    dg.ch2.configure_fm(
        deviation_hz=1e3, modulating_frequency_hz=10.0, source="external"
    )
    assert ":SOUR2:MOD:FM:SOUR EXT" in all_writes(dg)


def test_configure_fsk(dg):
    dg.ch1.configure_fsk(hop_frequency_hz=2e3, rate_hz=50.0)
    writes = all_writes(dg)
    assert writes[-2] == ":SOUR1:MOD:FSK 2000"
    assert writes[-1] == ":SOUR1:MOD:FSK:RATE 50"


def test_modulation_type_validated(dg):
    with pytest.raises(ValueError, match="Modulation type must be"):
        dg.ch1.set_modulation_type("QAM")


def test_modulation_source_validated(dg):
    with pytest.raises(ValueError, match="internal.*external"):
        dg.ch1.configure_am(
            depth_pct=50.0, modulating_frequency_hz=100.0, source="remote"
        )


# ----------------------------------------------------------------------- sweep


def test_configure_sweep_sequence(dg):
    dg.ch1.configure_sweep(
        start_frequency_hz=1e3,
        stop_frequency_hz=1e5,
        sweep_time_s=0.5,
        spacing="log",
    )
    assert all_writes(dg) == [
        ":SOUR1:FREQ:STAR 1000",
        ":SOUR1:FREQ:STOP 100000",
        ":SOUR1:SWE:SPAC LOG",
        ":SOUR1:SWE:TIME 0.5",
        ":SOUR1:SWE:RTIM 0",
        ":SOUR1:SWE:HTIM:STAR 0",
        ":SOUR1:SWE:HTIM:STOP 0",
    ]


def test_sweep_spacing_validated(dg):
    with pytest.raises(ValueError, match="Sweep spacing must be"):
        dg.ch1.configure_sweep(1e3, 1e4, 1.0, spacing="exponential")


def test_sweep_state_and_trigger(dg):
    dg.ch1.set_sweep(True)
    assert last_write(dg) == ":SOUR1:SWE:STAT ON"
    dg.ch1.set_sweep_trigger_source("manual")
    assert last_write(dg) == ":SOUR1:SWE:TRIG:SOUR MAN"
    dg.ch1.trigger_sweep()
    # The DG952 rejects :SOURce<n>:SWEep:TRIGger even when armed; the trigger
    # action lives at the top level.
    assert last_write(dg) == ":TRIG1"


# ----------------------------------------------------------------------- burst


def test_configure_burst_sequence(dg):
    dg.ch1.configure_burst(
        cycles=5, period_s=0.01, phase_deg=180, trigger_source="manual"
    )
    assert all_writes(dg) == [
        ":SOUR1:BURS:MODE TRIG",
        ":SOUR1:BURS:NCYC 5",
        ":SOUR1:BURS:PHAS 180",
        ":SOUR1:BURS:TRIG:SOUR MAN",
        ":SOUR1:BURS:INT:PER 0.01",
    ]


def test_configure_burst_leaves_phase_alone_when_not_given(dg):
    dg.ch1.configure_burst(cycles=5)
    assert not any("BURS:PHAS" in write for write in all_writes(dg))


def test_set_burst_phase(dg):
    dg.ch1.set_burst_phase_deg(180)
    assert all_writes(dg) == [":SOUR1:BURS:PHAS 180"]


def test_configure_burst_omits_period_when_not_given(dg):
    dg.ch1.configure_burst(cycles=3)
    assert not any("BURS:INT:PER" in write for write in all_writes(dg))


def test_burst_mode_validated(dg):
    with pytest.raises(ValueError, match="Burst mode must be"):
        dg.ch1.configure_burst(cycles=1, mode="continuous")


def test_gated_burst_rejects_manual_trigger(dg):
    with pytest.raises(ValueError, match="cannot be driven by"):
        dg.ch1.configure_burst(cycles=1, mode="gated", trigger_source="manual")


def test_infinite_burst_rejects_internal_trigger(dg):
    with pytest.raises(ValueError, match="cannot be driven by"):
        dg.ch1.configure_burst(cycles=1, mode="infinity", trigger_source="internal")


def test_gated_burst_accepts_external_trigger(dg):
    dg.ch1.configure_burst(cycles=1, mode="gated", trigger_source="external")
    assert ":SOUR1:BURS:MODE GAT" in all_writes(dg)


def test_burst_count_limited_by_internal_trigger(dg):
    with pytest.raises(ValueError, match="1 to 500,000"):
        dg.ch1.configure_burst(cycles=600_000, trigger_source="internal")
    dg.ch1.configure_burst(cycles=600_000, trigger_source="manual")


def test_ramp_symmetry_validated(dg):
    with pytest.raises(ValueError, match="0 to 100 percent"):
        dg.ch1.set_ramp_symmetry_pct(120)


def test_square_duty_cycle_validated(dg):
    with pytest.raises(ValueError, match="0.01 to 99.99 percent"):
        dg.ch1.set_square_duty_cycle_pct(0)


def test_trigger_source_validated(dg):
    with pytest.raises(ValueError, match="Trigger source must be"):
        dg.ch1.configure_burst(cycles=1, trigger_source="timer")


# ---------------------------------------------------------------- housekeeping


def test_get_error_parses_code_and_message(dg):
    dg._resource.query.return_value = '-222,"Data out of range"'
    assert dg.get_error() == (-222, "Data out of range")


def test_raise_on_error_is_quiet_when_queue_empty(dg):
    dg._resource.query.return_value = '0,"No error"'
    dg.raise_on_error()


def test_raise_on_error_reports_queued_errors(dg):
    dg._resource.query.side_effect = [
        '-222,"Data out of range"',
        '-113,"Undefined header"',
        '0,"No error"',
    ]
    with pytest.raises(RigolDG952Error, match="Data out of range.*Undefined header"):
        dg.raise_on_error()


def test_channel_lookup(dg):
    assert dg.channel(1) is dg.ch1
    assert dg.channel(2) is dg.ch2
    with pytest.raises(ValueError, match="channels"):
        dg.channel(3)


def test_local_releases_front_panel(dg):
    dg.local()
    assert last_write(dg) == ":SYST:KLOC:STAT OFF"


# ------------------------------------------------------------ hardware smoke


@pytest.mark.hw
def test_real_instrument_responds():
    """Smoke test against a connected DG952. Run with ``pytest --hw``."""
    import os

    resource = os.environ.get("DG952_RESOURCE")
    if not resource:
        pytest.skip("set DG952_RESOURCE to the instrument's VISA address")

    with RigolDG952(resource) as generator:
        idn = generator.identify()
        assert "DG9" in idn
        generator.raise_on_error()
