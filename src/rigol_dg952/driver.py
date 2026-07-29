"""PyVISA driver for the Rigol DG952 function/arbitrary waveform generator.

The DG952 is the two-channel, 50 MHz member of the Rigol DG900 series and speaks
the DG900-series SCPI command set over USB-TMC or LAN.

Typical use::

    from rigol_dg952 import RigolDG952

    with RigolDG952("USB0::0x1AB1::0x0643::DG9XXXXXXXXXX::INSTR") as dg:
        dg.ch1.apply_sine(frequency_hz=1e3, amplitude_vpp=2.0)
        dg.ch1.output_on()

Every method maps onto a documented DG900 SCPI command, and the command string
is named in the docstring so behaviour can be checked against the programming
guide. :meth:`RigolDG952.write` and :meth:`RigolDG952.query` are available as
escape hatches for anything this driver does not wrap.
"""

from __future__ import annotations

from typing import Iterable, Sequence

import pyvisa

from .utils import (
    BURST_MODES,
    BURST_TRIGGER_SOURCES,
    MODULATION_TYPES,
    SWEEP_SPACINGS,
    VOLTAGE_UNITS,
    format_number,
    normalise_waveform,
    parse_apply,
    parse_bool,
    resolve_shape,
    scpi_bool,
    validate_channel,
)

#: Rigol's USB vendor ID, useful when hunting for the instrument in a resource list.
RIGOL_VENDOR_ID = "0x1AB1"

#: Largest arbitrary waveform the DG952 will accept into volatile memory.
MAX_ARB_POINTS = 16384

#: DAC code the DG952 maps to the positive amplitude peak; 0 maps to the
#: negative peak and half of this to the centre.
#:
#: The DG900 series has 14-bit vertical resolution, so 16383 is full scale. A
#: DG952 on firmware 00.02.06 also accepts codes up to 65535 without complaint,
#: which is not proof either way — the instrument reports no error for a code it
#: silently masks. This has not been checked on a scope. If an uploaded waveform
#: comes out at a quarter of the amplitude it should have, this constant is the
#: reason and 65535 is the answer.
ARB_DAC_FULL_SCALE = 16383


class RigolDG952Error(RuntimeError):
    """Raised when the generator reports an error or cannot be reached."""


class Channel:
    """One output channel of the DG952.

    Instances are created by :class:`RigolDG952`; construct the generator and use
    its :attr:`~RigolDG952.ch1` / :attr:`~RigolDG952.ch2` attributes rather than
    instantiating this class directly.
    """

    def __init__(self, generator: "RigolDG952", channel: int):
        self._generator = generator
        self._channel = validate_channel(channel)

    @property
    def number(self) -> int:
        """The channel number, 1 or 2."""
        return self._channel

    def __repr__(self) -> str:
        return f"<Channel {self._channel} of {self._generator!r}>"

    # ---------------------------------------------------------------- plumbing

    def _write(self, command: str) -> None:
        self._generator.write(command)

    def _query(self, command: str) -> str:
        return self._generator.query(command)

    @property
    def _src(self) -> str:
        """SCPI prefix for this channel's source subsystem."""
        return f":SOUR{self._channel}"

    # ------------------------------------------------------- one-shot configure

    def apply_sine(
        self,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        phase_deg: float = 0.0,
    ) -> None:
        """Output a sine wave. ``[:SOURce<n>]:APPLy:SINusoid``.

        Args:
            frequency_hz: Output frequency in Hz (1 uHz to 50 MHz on the DG952).
            amplitude_vpp: Peak-to-peak amplitude in volts.
            offset_v: DC offset in volts.
            phase_deg: Start phase in degrees.
        """
        self._apply("SIN", frequency_hz, amplitude_vpp, offset_v, phase_deg)

    def apply_square(
        self,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        phase_deg: float = 0.0,
    ) -> None:
        """Output a square wave. ``[:SOURce<n>]:APPLy:SQUare``.

        The DG952 tops out at 15 MHz for square waves, well below its 50 MHz
        sine limit. Above that the instrument clamps to the ceiling.

        Duty cycle is left at its current value; set it with
        :meth:`set_square_duty_cycle_pct`.
        """
        self._apply("SQU", frequency_hz, amplitude_vpp, offset_v, phase_deg)

    def apply_ramp(
        self,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        phase_deg: float = 0.0,
    ) -> None:
        """Output a ramp. ``[:SOURce<n>]:APPLy:RAMP``.

        This command resets symmetry to 50%, so call
        :meth:`set_ramp_symmetry_pct` *after* it, not before.

        The DG952 tops out at 1.5 MHz for ramps — by far the lowest ceiling of
        any shape. Above that the instrument clamps to the ceiling.

        ``phase_deg`` sets the start phase, 0 to 360 degrees on the DG952.
        """
        self._apply("RAMP", frequency_hz, amplitude_vpp, offset_v, phase_deg)

    def apply_pulse(
        self,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        phase_deg: float = 0.0,
    ) -> None:
        """Output a pulse train. ``[:SOURce<n>]:APPLy:PULSe``.

        The DG952 tops out at 15 MHz for pulses.

        Pulse width and edge times are left at their current values; set them
        with :meth:`set_pulse_width_s` and :meth:`set_pulse_transition_s`.
        """
        self._apply("PULS", frequency_hz, amplitude_vpp, offset_v, phase_deg)

    def apply_noise(self, amplitude_vpp: float, offset_v: float = 0.0) -> None:
        """Output broadband noise. ``[:SOURce<n>]:APPLy:NOISe``.

        Noise has no frequency or phase, so only amplitude and offset apply.
        """
        self._write(
            f"{self._src}:APPL:NOIS "
            f"{format_number(amplitude_vpp)},{format_number(offset_v)}"
        )

    def apply_dc(self, offset_v: float) -> None:
        """Output a DC level. ``[:SOURce<n>]:APPLy:DC``.

        Args:
            offset_v: The DC level in volts.
        """
        # The DG900 syntax keeps placeholder frequency and amplitude fields for
        # DC; the instrument ignores them but expects them to be present.
        self._write(f"{self._src}:APPL:DC 1,1,{format_number(offset_v)}")

    def apply_arbitrary(
        self,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float = 0.0,
        phase_deg: float = 0.0,
    ) -> None:
        """Output the waveform currently in volatile memory.

        ``[:SOURce<n>]:APPLy:USER``. Load samples first with
        :meth:`upload_arbitrary`.
        """
        self._apply("USER", frequency_hz, amplitude_vpp, offset_v, phase_deg)

    def _apply(
        self,
        shape: str,
        frequency_hz: float,
        amplitude_vpp: float,
        offset_v: float,
        phase_deg: float,
    ) -> None:
        self._write(
            f"{self._src}:APPL:{shape} "
            f"{format_number(frequency_hz)},"
            f"{format_number(amplitude_vpp)},"
            f"{format_number(offset_v)},"
            f"{format_number(phase_deg)}"
        )

    def get_applied(self) -> dict[str, object]:
        """Read back the current waveform configuration. ``[:SOURce<n>]:APPLy?``.

        Returns:
            Dict with ``shape``, ``frequency_hz``, ``amplitude_vpp``,
            ``offset_v`` and ``phase_deg``.
        """
        return parse_apply(self._query(f"{self._src}:APPL?"))

    # ------------------------------------------------------ individual settings

    def set_shape(self, shape: str) -> None:
        """Set the waveform shape without touching its parameters.

        ``[:SOURce<n>]:FUNCtion``.

        Args:
            shape: One of ``sine``, ``square``, ``ramp``, ``pulse``, ``noise``,
                ``dc``, ``user``/``arbitrary``, ``harmonic``, ``dualtone``,
                ``prbs``.
        """
        self._write(f"{self._src}:FUNC {resolve_shape(shape)}")

    def get_shape(self) -> str:
        """Return the current waveform shape. ``[:SOURce<n>]:FUNCtion?``."""
        return self._query(f"{self._src}:FUNC?").strip()

    def set_frequency_hz(self, frequency_hz: float) -> None:
        """Set the output frequency. ``[:SOURce<n>]:FREQuency[:FIXed]``."""
        self._write(f"{self._src}:FREQ {format_number(frequency_hz)}")

    def get_frequency_hz(self) -> float:
        """Return the output frequency in Hz. ``[:SOURce<n>]:FREQuency?``."""
        return float(self._query(f"{self._src}:FREQ?"))

    def set_amplitude_vpp(self, amplitude_vpp: float) -> None:
        """Set the output amplitude. ``[:SOURce<n>]:VOLTage[:LEVel][:IMMediate][:AMPLitude]``.

        The value is interpreted in whatever unit :meth:`set_voltage_unit` last
        selected, which is Vpp by default.
        """
        self._write(f"{self._src}:VOLT {format_number(amplitude_vpp)}")

    def get_amplitude_vpp(self) -> float:
        """Return the output amplitude. ``[:SOURce<n>]:VOLTage?``."""
        return float(self._query(f"{self._src}:VOLT?"))

    def set_offset_v(self, offset_v: float) -> None:
        """Set the DC offset. ``[:SOURce<n>]:VOLTage[:LEVel][:IMMediate]:OFFSet``."""
        self._write(f"{self._src}:VOLT:OFFS {format_number(offset_v)}")

    def get_offset_v(self) -> float:
        """Return the DC offset in volts. ``[:SOURce<n>]:VOLTage:OFFSet?``."""
        return float(self._query(f"{self._src}:VOLT:OFFS?"))

    def set_high_level_v(self, high_v: float) -> None:
        """Set the waveform high level. ``[:SOURce<n>]:VOLTage[:LEVel][:IMMediate]:HIGH``."""
        self._write(f"{self._src}:VOLT:HIGH {format_number(high_v)}")

    def get_high_level_v(self) -> float:
        """Return the waveform high level in volts."""
        return float(self._query(f"{self._src}:VOLT:HIGH?"))

    def set_low_level_v(self, low_v: float) -> None:
        """Set the waveform low level. ``[:SOURce<n>]:VOLTage[:LEVel][:IMMediate]:LOW``."""
        self._write(f"{self._src}:VOLT:LOW {format_number(low_v)}")

    def get_low_level_v(self) -> float:
        """Return the waveform low level in volts."""
        return float(self._query(f"{self._src}:VOLT:LOW?"))

    def set_voltage_unit(self, unit: str) -> None:
        """Set the amplitude unit. ``[:SOURce<n>]:VOLTage:UNIT``.

        Args:
            unit: ``VPP``, ``VRMS`` or ``DBM``. DBM is only valid into a finite
                load impedance.

        Raises:
            ValueError: If the unit is not recognised.
        """
        token = unit.strip().upper()
        if token not in VOLTAGE_UNITS:
            raise ValueError(f"Unit must be one of {VOLTAGE_UNITS}, got {unit!r}")
        self._write(f"{self._src}:VOLT:UNIT {token}")

    def get_voltage_unit(self) -> str:
        """Return the current amplitude unit."""
        return self._query(f"{self._src}:VOLT:UNIT?").strip()

    def set_phase_deg(self, phase_deg: float) -> None:
        """Set the start phase. ``[:SOURce<n>]:PHASe``.

        The DG900 user guide gives the range as 0 to 360 degrees, and notes the
        phase carries over when the waveform shape changes.
        """
        self._write(f"{self._src}:PHAS {format_number(phase_deg)}")

    def get_phase_deg(self) -> float:
        """Return the start phase in degrees. ``[:SOURce<n>]:PHASe?``."""
        return float(self._query(f"{self._src}:PHAS?"))

    def align_phase(self) -> None:
        """Align the two channels' phases. ``[:SOURce<n>]:PHASe:INITiate``.

        Resets the phase accumulators of both channels so their relative phase
        matches the configured start phases. Needed after changing either
        channel's frequency if the relative phase matters.
        """
        self._write(f"{self._src}:PHAS:INIT")

    def set_square_duty_cycle_pct(self, duty_pct: float) -> None:
        """Set square-wave duty cycle. ``[:SOURce<n>]:FUNCtion:SQUare:DCYCle``.

        Args:
            duty_pct: Duty cycle in percent, 0.01 to 99.99. The usable range
                narrows further as frequency rises.

        Raises:
            ValueError: If the duty cycle is outside 0.01 to 99.99 percent.
        """
        if not 0.01 <= duty_pct <= 99.99:
            raise ValueError(
                f"Square duty cycle must be 0.01 to 99.99 percent, got {duty_pct!r}"
            )
        self._write(f"{self._src}:FUNC:SQU:DCYC {format_number(duty_pct)}")

    def get_square_duty_cycle_pct(self) -> float:
        """Return the square-wave duty cycle in percent."""
        return float(self._query(f"{self._src}:FUNC:SQU:DCYC?"))

    def set_ramp_symmetry_pct(self, symmetry_pct: float) -> None:
        """Set ramp symmetry. ``[:SOURce<n>]:FUNCtion:RAMP:SYMMetry``.

        Args:
            symmetry_pct: 0 to 100. 0 for a falling sawtooth, 100 for a rising
                sawtooth, 50 for a triangle.

        Raises:
            ValueError: If the symmetry is outside 0 to 100 percent.
        """
        if not 0.0 <= symmetry_pct <= 100.0:
            raise ValueError(
                f"Ramp symmetry must be 0 to 100 percent, got {symmetry_pct!r}"
            )
        self._write(f"{self._src}:FUNC:RAMP:SYMM {format_number(symmetry_pct)}")

    def get_ramp_symmetry_pct(self) -> float:
        """Return the ramp symmetry in percent."""
        return float(self._query(f"{self._src}:FUNC:RAMP:SYMM?"))

    def set_pulse_width_s(self, width_s: float) -> None:
        """Set pulse width. ``[:SOURce<n>]:PULSe:WIDTh``.

        Args:
            width_s: Pulse width in seconds, measured at the 50% level.
        """
        self._write(f"{self._src}:PULS:WIDT {format_number(width_s)}")

    def get_pulse_width_s(self) -> float:
        """Return the pulse width in seconds."""
        return float(self._query(f"{self._src}:PULS:WIDT?"))

    def set_pulse_duty_cycle_pct(self, duty_pct: float) -> None:
        """Set pulse duty cycle. ``[:SOURce<n>]:PULSe:DCYCle``."""
        self._write(f"{self._src}:PULS:DCYC {format_number(duty_pct)}")

    def get_pulse_duty_cycle_pct(self) -> float:
        """Return the pulse duty cycle in percent."""
        return float(self._query(f"{self._src}:PULS:DCYC?"))

    def set_pulse_transition_s(
        self, leading_s: float, trailing_s: float | None = None
    ) -> None:
        """Set pulse edge times.

        ``[:SOURce<n>]:PULSe:TRANsition[:LEADing]`` and
        ``[:SOURce<n>]:PULSe:TRANsition:TRAiling``.

        Args:
            leading_s: Rising edge time in seconds.
            trailing_s: Falling edge time in seconds. Defaults to matching the
                leading edge.
        """
        self._write(f"{self._src}:PULS:TRAN:LEAD {format_number(leading_s)}")
        if trailing_s is None:
            trailing_s = leading_s
        self._write(f"{self._src}:PULS:TRAN:TRA {format_number(trailing_s)}")

    # -------------------------------------------------------------- output path

    def output_on(self) -> None:
        """Enable the output. ``:OUTPut<n>[:STATe] ON``."""
        self.set_output(True)

    def output_off(self) -> None:
        """Disable the output. ``:OUTPut<n>[:STATe] OFF``."""
        self.set_output(False)

    def set_output(self, enabled: bool) -> None:
        """Enable or disable the output. ``:OUTPut<n>[:STATe]``."""
        self._write(f":OUTP{self._channel} {scpi_bool(enabled)}")

    def get_output(self) -> bool:
        """Return True if the output is enabled. ``:OUTPut<n>[:STATe]?``."""
        return parse_bool(self._query(f":OUTP{self._channel}?"))

    def set_load_ohm(self, load_ohm: float | str) -> None:
        """Set the assumed load impedance. ``:OUTPut<n>:IMPedance``.

        This does not change the 50 ohm source impedance; it tells the generator
        what load to assume so the displayed amplitude matches what the load
        actually sees. Set it to ``"INF"`` when driving a high-impedance input
        such as a scope at 1 Mohm, otherwise the delivered amplitude is double
        the setting.

        Args:
            load_ohm: Load in ohms (1 to 10000), or ``"INF"``/``"INFinity"`` for
                high impedance.
        """
        if isinstance(load_ohm, str):
            token = load_ohm.strip().upper()
            if not token.startswith("INF"):
                raise ValueError(
                    f"Load must be a number or 'INF', got {load_ohm!r}"
                )
            self._write(f":OUTP{self._channel}:IMP INF")
            return
        self._write(f":OUTP{self._channel}:IMP {format_number(load_ohm)}")

    def get_load_ohm(self) -> float:
        """Return the assumed load impedance in ohms.

        High impedance reads back as a very large number rather than infinity.
        """
        return float(self._query(f":OUTP{self._channel}:IMP?"))

    def set_polarity(self, inverted: bool) -> None:
        """Set output polarity. ``:OUTPut<n>:POLarity``.

        Args:
            inverted: True for inverted, False for normal. Inversion is about the
                offset level, so the DC offset is unchanged.
        """
        self._write(
            f":OUTP{self._channel}:POL {'INV' if inverted else 'NORM'}"
        )

    def get_polarity(self) -> str:
        """Return ``NORM`` or ``INV``. ``:OUTPut<n>:POLarity?``."""
        return self._query(f":OUTP{self._channel}:POL?").strip()

    def set_sync(self, enabled: bool) -> None:
        """Enable or disable the sync output. ``:OUTPut<n>:SYNC[:STATe]``."""
        self._write(f":OUTP{self._channel}:SYNC {scpi_bool(enabled)}")

    def get_sync(self) -> bool:
        """Return True if the sync output is enabled."""
        return parse_bool(self._query(f":OUTP{self._channel}:SYNC?"))

    # ------------------------------------------------------ arbitrary waveforms

    def upload_arbitrary(
        self,
        samples: Sequence[float] | Iterable[float],
        normalise: bool = True,
    ) -> None:
        """Load an arbitrary waveform into volatile memory.

        ``[:SOURce<n>]:DATA:DAC16 VOLATILE,END,<block>``, where the block is an
        IEEE 488.2 definite-length block of little-endian unsigned 16-bit DAC
        codes.

        The DG952 takes arbitrary waveforms in this binary form only: every
        ASCII spelling probed against firmware 00.02.06 was rejected, including
        the ``:DATA VOLATILE,<value>,...`` form this driver used to send. See
        ``scripts/probe_scpi.py``.

        Samples are mapped onto DAC codes so -1.0 becomes 0 and +1.0 becomes
        :data:`ARB_DAC_FULL_SCALE`. Whether that constant is right has not been
        confirmed on a scope; see its documentation.

        The samples define shape only. Vertical scale comes from the channel
        amplitude and offset, and the playback rate from the channel frequency,
        so call :meth:`apply_arbitrary` (or :meth:`set_shape` with ``"user"``)
        afterwards to play it.

        Args:
            samples: Waveform samples, at most :data:`MAX_ARB_POINTS` of them.
            normalise: Scale the samples to span -1.0 to +1.0 using the full DAC
                range. Set False to send values through unchanged, in which case
                they must already lie within -1.0 to +1.0.

        Raises:
            ValueError: If the waveform is empty, too long, or contains
                out-of-range samples when ``normalise`` is False.
        """
        data = list(samples)
        if not data:
            raise ValueError("Arbitrary waveform needs at least one sample")
        if len(data) > MAX_ARB_POINTS:
            raise ValueError(
                f"Waveform has {len(data)} points, DG952 volatile memory holds "
                f"at most {MAX_ARB_POINTS}"
            )

        if normalise:
            data = normalise_waveform(data)
        else:
            data = [float(sample) for sample in data]
            out_of_range = [s for s in data if not -1.0 <= s <= 1.0]
            if out_of_range:
                raise ValueError(
                    "With normalise=False all samples must be within -1.0 to "
                    f"+1.0; {len(out_of_range)} sample(s) are outside, first "
                    f"offender {out_of_range[0]!r}"
                )

        # -1.0 to +1.0 onto 0 to full scale, clamped so a sample sitting exactly
        # on +1.0 cannot round past the top code.
        codes = [
            min(
                ARB_DAC_FULL_SCALE,
                max(0, round((sample + 1.0) / 2.0 * ARB_DAC_FULL_SCALE)),
            )
            for sample in data
        ]
        # END marks this as the final block; the DG952 also accepts CON for
        # chunked transfers, which this driver has no need of at 16384 points.
        self._generator.write_binary(
            f"{self._src}:DATA:DAC16 VOLATILE,END,", codes
        )

    def get_arbitrary_points(self) -> int:
        """Return the number of points in volatile memory.

        ``[:SOURce<n>]:DATA:POINts? VOLATILE``.
        """
        return int(float(self._query(f"{self._src}:DATA:POIN? VOLATILE")))

    # ------------------------------------------------------------- modulation

    def set_modulation(self, enabled: bool) -> None:
        """Enable or disable modulation. ``[:SOURce<n>]:MOD[:STATe]``."""
        self._write(f"{self._src}:MOD {scpi_bool(enabled)}")

    def get_modulation(self) -> bool:
        """Return True if modulation is enabled."""
        return parse_bool(self._query(f"{self._src}:MOD?"))

    def set_modulation_type(self, mod_type: str) -> None:
        """Set the modulation type. ``[:SOURce<n>]:MOD:TYPe``.

        Args:
            mod_type: One of ``AM``, ``FM``, ``PM``, ``ASK``, ``FSK``, ``PSK``,
                ``PWM``. PWM is only available when the carrier is a pulse.

        Raises:
            ValueError: If the modulation type is not recognised.
        """
        token = mod_type.strip().upper()
        if token not in MODULATION_TYPES:
            raise ValueError(
                f"Modulation type must be one of {MODULATION_TYPES}, got {mod_type!r}"
            )
        self._write(f"{self._src}:MOD:TYP {token}")

    def get_modulation_type(self) -> str:
        """Return the current modulation type."""
        return self._query(f"{self._src}:MOD:TYP?").strip()

    def configure_am(
        self,
        depth_pct: float,
        modulating_frequency_hz: float,
        modulating_shape: str = "sine",
        source: str = "internal",
    ) -> None:
        """Configure amplitude modulation and select it as the modulation type.

        Uses ``[:SOURce<n>]:MOD:AM:SOURce``, ``:MOD:AM[:DEPTh]``,
        ``:MOD:AM:INTernal:FREQuency`` and ``:MOD:AM:INTernal:FUNCtion``.

        Args:
            depth_pct: Modulation depth in percent (0 to 120). Above 100% the
                carrier is over-modulated and the envelope inverts.
            modulating_frequency_hz: Internal modulating frequency in Hz.
            modulating_shape: Shape of the internal modulating waveform.
            source: ``internal`` or ``external``. With ``external`` the depth and
                modulating frequency come from the rear-panel input and the
                internal settings are ignored.

        Switches modulation on as part of configuring it: the DG952 will not
        accept the depth while modulation is off.
        """
        self._begin_modulation("AM")
        self._write(f"{self._src}:MOD:AM:SOUR {self._modulation_source(source)}")
        self._write(f"{self._src}:MOD:AM {format_number(depth_pct)}")
        self._write(
            f"{self._src}:MOD:AM:INT:FREQ {format_number(modulating_frequency_hz)}"
        )
        self._write(
            f"{self._src}:MOD:AM:INT:FUNC {resolve_shape(modulating_shape)}"
        )

    def configure_fm(
        self,
        deviation_hz: float,
        modulating_frequency_hz: float,
        modulating_shape: str = "sine",
        source: str = "internal",
    ) -> None:
        """Configure frequency modulation and select it as the modulation type.

        Uses ``[:SOURce<n>]:MOD:FM:SOURce``, ``:MOD:FM[:DEViation]``,
        ``:MOD:FM:INTernal:FREQuency`` and ``:MOD:FM:INTernal:FUNCtion``.

        Args:
            deviation_hz: Peak frequency deviation in Hz. Must not push the
                carrier past the channel's maximum frequency.
            modulating_frequency_hz: Internal modulating frequency in Hz.
            modulating_shape: Shape of the internal modulating waveform.
            source: ``internal`` or ``external``.
        """
        self._begin_modulation("FM")
        self._write(f"{self._src}:MOD:FM:SOUR {self._modulation_source(source)}")
        self._write(f"{self._src}:MOD:FM {format_number(deviation_hz)}")
        self._write(
            f"{self._src}:MOD:FM:INT:FREQ {format_number(modulating_frequency_hz)}"
        )
        self._write(
            f"{self._src}:MOD:FM:INT:FUNC {resolve_shape(modulating_shape)}"
        )

    def configure_pm(
        self,
        deviation_deg: float,
        modulating_frequency_hz: float,
        modulating_shape: str = "sine",
        source: str = "internal",
    ) -> None:
        """Configure phase modulation and select it as the modulation type.

        Uses ``[:SOURce<n>]:MOD:PM:SOURce``, ``:MOD:PM[:DEViation]``,
        ``:MOD:PM:INTernal:FREQuency`` and ``:MOD:PM:INTernal:FUNCtion``.

        Args:
            deviation_deg: Peak phase deviation in degrees (0 to 360).
            modulating_frequency_hz: Internal modulating frequency in Hz.
            modulating_shape: Shape of the internal modulating waveform.
            source: ``internal`` or ``external``.
        """
        self._begin_modulation("PM")
        self._write(f"{self._src}:MOD:PM:SOUR {self._modulation_source(source)}")
        self._write(f"{self._src}:MOD:PM {format_number(deviation_deg)}")
        self._write(
            f"{self._src}:MOD:PM:INT:FREQ {format_number(modulating_frequency_hz)}"
        )
        self._write(
            f"{self._src}:MOD:PM:INT:FUNC {resolve_shape(modulating_shape)}"
        )

    def configure_fsk(
        self,
        hop_frequency_hz: float,
        rate_hz: float,
        source: str = "internal",
    ) -> None:
        """Configure frequency-shift keying and select it as the modulation type.

        Uses ``[:SOURce<n>]:MOD:FSKey:SOURce``, ``:MOD:FSKey[:FREQuency]`` and
        ``:MOD:FSKey:RATE``.

        Args:
            hop_frequency_hz: The alternate ("hop") frequency in Hz. The output
                alternates between the carrier frequency and this one.
            rate_hz: Rate at which the output alternates, in Hz. Ignored when the
                source is external.
            source: ``internal`` or ``external``.
        """
        self._begin_modulation("FSK")
        self._write(f"{self._src}:MOD:FSK:SOUR {self._modulation_source(source)}")
        self._write(f"{self._src}:MOD:FSK {format_number(hop_frequency_hz)}")
        self._write(f"{self._src}:MOD:FSK:RATE {format_number(rate_hz)}")

    def _begin_modulation(self, mod_type: str) -> None:
        """Select a modulation type and switch modulation on.

        The DG952 rejects a modulation parameter with -220 while modulation is
        off, so the subsystem has to be running before depth, deviation or rate
        can be written. That makes enabling it part of configuring it rather
        than a separate step the caller could sensibly defer.
        """
        self.set_modulation_type(mod_type)
        self.set_modulation(True)

    @staticmethod
    def _modulation_source(source: str) -> str:
        token = source.strip().lower()
        if token in ("internal", "int"):
            return "INT"
        if token in ("external", "ext"):
            return "EXT"
        raise ValueError(
            f"Modulation source must be 'internal' or 'external', got {source!r}"
        )

    # ------------------------------------------------------------------ sweep

    def configure_sweep(
        self,
        start_frequency_hz: float,
        stop_frequency_hz: float,
        sweep_time_s: float,
        spacing: str = "linear",
        return_time_s: float = 0.0,
        hold_start_s: float = 0.0,
        hold_stop_s: float = 0.0,
    ) -> None:
        """Configure a frequency sweep.

        Uses ``[:SOURce<n>]:FREQuency:STARt``/``:STOP``,
        ``[:SOURce<n>]:SWEep:TIME``, ``:SWEep:SPACing``, ``:SWEep:RTIMe`` and
        ``:SWEep:HTIMe:STARt``/``:STOP``.

        Args:
            start_frequency_hz: Sweep start frequency in Hz.
            stop_frequency_hz: Sweep stop frequency in Hz. May be below the start
                frequency for a downward sweep.
            sweep_time_s: Time to sweep from start to stop, in seconds.
            spacing: ``linear``, ``log`` or ``step``.
            return_time_s: Time to return from stop back to start, in seconds.
            hold_start_s: Dwell at the start frequency, in seconds.
            hold_stop_s: Dwell at the stop frequency, in seconds.

        Does not start the sweep; call :meth:`set_sweep` for that.

        Raises:
            ValueError: If the spacing mode is not recognised.
        """
        key = spacing.strip().lower()
        if key not in SWEEP_SPACINGS:
            raise ValueError(
                f"Sweep spacing must be one of {sorted(SWEEP_SPACINGS)}, got {spacing!r}"
            )
        self._write(f"{self._src}:FREQ:STAR {format_number(start_frequency_hz)}")
        self._write(f"{self._src}:FREQ:STOP {format_number(stop_frequency_hz)}")
        self._write(f"{self._src}:SWE:SPAC {SWEEP_SPACINGS[key]}")
        self._write(f"{self._src}:SWE:TIME {format_number(sweep_time_s)}")
        self._write(f"{self._src}:SWE:RTIM {format_number(return_time_s)}")
        self._write(f"{self._src}:SWE:HTIM:STAR {format_number(hold_start_s)}")
        self._write(f"{self._src}:SWE:HTIM:STOP {format_number(hold_stop_s)}")

    def set_sweep(self, enabled: bool) -> None:
        """Start or stop sweeping. ``[:SOURce<n>]:SWEep[:STATe]``."""
        self._write(f"{self._src}:SWE:STAT {scpi_bool(enabled)}")

    def get_sweep(self) -> bool:
        """Return True if sweep mode is active."""
        return parse_bool(self._query(f"{self._src}:SWE:STAT?"))

    def set_sweep_trigger_source(self, source: str) -> None:
        """Set the sweep trigger source. ``[:SOURce<n>]:SWEep:TRIGger:SOURce``.

        Args:
            source: ``internal``, ``external`` or ``manual``.
        """
        self._write(f"{self._src}:SWE:TRIG:SOUR {self._trigger_source(source)}")

    def trigger_sweep(self) -> None:
        """Issue a manual sweep trigger. ``:TRIGger<n>[:IMMediate]``.

        Only has an effect when the trigger source is ``manual``.

        Note the asymmetry with :meth:`trigger_burst`: the DG952 rejects
        ``:SOURce<n>:SWEep:TRIGger`` even with a manual source armed, though it
        accepts ``:SOURce<n>:SWEep:TRIGger:SOURce`` for selecting that source.
        The trigger *action* lives at the top level, on ``:TRIGger<n>``.
        """
        self._write(f":TRIG{self._channel}")

    # ------------------------------------------------------------------ burst

    def configure_burst(
        self,
        cycles: int,
        mode: str = "triggered",
        period_s: float | None = None,
        phase_deg: float | None = None,
        trigger_source: str = "internal",
    ) -> None:
        """Configure burst output.

        Uses ``[:SOURce<n>]:BURSt:MODE``, ``:BURSt:NCYCles``,
        ``:BURSt:INTernal:PERiod``, ``:BURSt:PHASe`` and
        ``:BURSt:TRIGger:SOURce``.

        Args:
            cycles: Number of carrier cycles per burst. Ignored in gated and
                infinity modes.
            mode: ``triggered``, ``gated`` or ``infinity``.
            period_s: Burst period in seconds, i.e. the interval between the
                starts of consecutive bursts. Must exceed
                ``cycles / carrier_frequency`` plus about 1 us of dead time.
                Only applies with an internal trigger; omit to leave unchanged.
            phase_deg: Starting phase of the burst, -360 to 360 degrees. Omit
                to leave it unchanged.
            trigger_source: ``internal``, ``external`` or ``manual``.

        Does not start the burst; call :meth:`set_burst` for that.

        ``phase_deg`` is only sent when given, so this method never disturbs a
        phase set earlier by ``:APPLy`` or :meth:`set_phase_deg`. A DG952
        running firmware 00.02.06 accepts ``:BURSt:PHASe``, so it is not the
        DG900 *Pro* extension it was once thought to be; whether it is distinct
        from ``:PHASe`` in effect, rather than merely accepted, has not been
        measured on a scope.

        Raises:
            ValueError: If the mode is not recognised.
        """
        key = mode.strip().lower()
        if key not in BURST_MODES:
            raise ValueError(
                f"Burst mode must be one of {sorted(BURST_MODES)}, got {mode!r}"
            )
        source = self._trigger_source(trigger_source)
        allowed = BURST_TRIGGER_SOURCES[key]
        if source not in allowed:
            raise ValueError(
                f"{key.capitalize()} burst cannot be driven by a "
                f"{trigger_source!r} trigger; the DG900 allows "
                f"{sorted(allowed)} for this burst type"
            )

        limit = 500_000 if source == "INT" else 1_000_000
        if key == "triggered" and not 1 <= int(cycles) <= limit:
            raise ValueError(
                f"Burst count must be 1 to {limit:,} with a {source} trigger, "
                f"got {cycles!r}"
            )

        self._write(f"{self._src}:BURS:MODE {BURST_MODES[key]}")
        self._write(f"{self._src}:BURS:NCYC {int(cycles)}")
        if phase_deg is not None:
            self._write(f"{self._src}:BURS:PHAS {format_number(phase_deg)}")
        self._write(f"{self._src}:BURS:TRIG:SOUR {source}")
        if period_s is not None:
            self._write(f"{self._src}:BURS:INT:PER {format_number(period_s)}")

    def set_burst_phase_deg(self, phase_deg: float) -> None:
        """Set the burst start phase. ``[:SOURce<n>]:BURSt:PHASe``.

        Accepted by a DG952 on firmware 00.02.06 (range -360 to 360 degrees per
        the DG900 Pro guide). Accepted is not the same as effective: whether the
        burst actually starts at this phase has not been checked on a scope.
        """
        self._write(f"{self._src}:BURS:PHAS {format_number(phase_deg)}")

    def get_burst_phase_deg(self) -> float:
        """Return the burst start phase in degrees. ``[:SOURce<n>]:BURSt:PHASe?``."""
        return float(self._query(f"{self._src}:BURS:PHAS?"))

    def set_burst(self, enabled: bool) -> None:
        """Enable or disable burst mode. ``[:SOURce<n>]:BURSt[:STATe]``."""
        self._write(f"{self._src}:BURS:STAT {scpi_bool(enabled)}")

    def get_burst(self) -> bool:
        """Return True if burst mode is active."""
        return parse_bool(self._query(f"{self._src}:BURS:STAT?"))

    def trigger_burst(self) -> None:
        """Issue a manual burst trigger. ``[:SOURce<n>]:BURSt:TRIGger[:IMMediate]``.

        Only has an effect when the trigger source is ``manual``; the DG952
        rejects it otherwise. Unlike the sweep, burst does accept its own
        ``:BURSt:TRIGger`` form once armed.
        """
        self._write(f"{self._src}:BURS:TRIG")

    @staticmethod
    def _trigger_source(source: str) -> str:
        token = source.strip().lower()
        if token in ("internal", "int", "immediate"):
            return "INT"
        if token in ("external", "ext"):
            return "EXT"
        if token in ("manual", "man", "bus"):
            return "MAN"
        raise ValueError(
            "Trigger source must be 'internal', 'external' or 'manual', "
            f"got {source!r}"
        )


class RigolDG952:
    """Rigol DG952 function/arbitrary waveform generator.

    Args:
        resource: VISA resource string, e.g.
            ``"USB0::0x1AB1::0x0643::DG9XXXXXXXXXX::INSTR"`` or
            ``"TCPIP0::192.168.1.50::INSTR"``.
        timeout: I/O timeout in seconds.
        visa_library: VISA backend to use. Empty string selects the system
            NI-VISA install; pass ``"@py"`` to force the pure-Python pyvisa-py
            backend.

    The connection is not opened until :meth:`open` is called, so prefer the
    context manager::

        with RigolDG952(resource) as dg:
            ...
    """

    def __init__(
        self,
        resource: str,
        timeout: float = 5.0,
        visa_library: str = "",
    ):
        self._resource_name = resource
        self._timeout_s = timeout
        self._visa_library = visa_library
        self._rm: pyvisa.ResourceManager | None = None
        self._resource = None
        self.ch1 = Channel(self, 1)
        self.ch2 = Channel(self, 2)

    def __repr__(self) -> str:
        state = "open" if self._resource is not None else "closed"
        return f"RigolDG952({self._resource_name!r}, {state})"

    # ------------------------------------------------------------- connection

    def open(self) -> "RigolDG952":
        """Open the VISA session.

        Returns:
            This instance, so the call can be chained.

        Raises:
            RigolDG952Error: If the resource cannot be opened, with the visible
                resource list included to help track down a wrong address.
        """
        if self._resource is not None:
            return self

        self._rm = pyvisa.ResourceManager(self._visa_library)
        try:
            self._resource = self._rm.open_resource(self._resource_name)
        except pyvisa.VisaIOError as exc:
            available = self._safe_list_resources()
            self._rm = None
            raise RigolDG952Error(
                f"Could not open {self._resource_name!r}: {exc}. "
                f"Visible resources: {available}"
            ) from exc

        self._resource.timeout = int(self._timeout_s * 1000)  # pyvisa wants ms
        self._resource.write_termination = "\n"
        self._resource.read_termination = "\n"
        return self

    def _safe_list_resources(self) -> tuple[str, ...]:
        """List VISA resources, tolerating a backend that cannot enumerate."""
        if self._rm is None:
            return ()
        try:
            return self._rm.list_resources()
        except pyvisa.VisaIOError:
            return ()

    def close(self) -> None:
        """Close the VISA session. Safe to call when already closed.

        Leaves the outputs in whatever state they are in; call
        :meth:`all_outputs_off` first if the channels should be quiet.
        """
        if self._resource is not None:
            self._resource.close()
            self._resource = None
        if self._rm is not None:
            self._rm.close()
            self._rm = None

    def __enter__(self) -> "RigolDG952":
        self.open()
        return self

    def __exit__(self, *args) -> None:
        self.close()

    @property
    def is_open(self) -> bool:
        """True while the VISA session is open."""
        return self._resource is not None

    # ------------------------------------------------------------------- I/O

    def write(self, command: str) -> None:
        """Send a command with no response expected.

        Args:
            command: Complete SCPI command string.

        Raises:
            RigolDG952Error: If the session is closed or the write fails.
        """
        resource = self._require_open()
        try:
            resource.write(command)
        except pyvisa.VisaIOError as exc:
            raise RigolDG952Error(f"Failed writing {command!r}: {exc}") from exc

    def write_binary(
        self, command: str, values: Sequence[int], datatype: str = "H"
    ) -> None:
        """Send a command followed by an IEEE 488.2 definite-length block.

        Args:
            command: Command header, ending where the block begins, e.g.
                ``":SOUR1:DATA:DAC16 VOLATILE,END,"``.
            values: Integers to pack into the block.
            datatype: :mod:`struct` code for each value. ``"H"`` is unsigned
                16-bit, which is what the DG952's DAC16 upload takes.

        Raises:
            RigolDG952Error: If the session is closed or the write fails.
        """
        resource = self._require_open()
        try:
            resource.write_binary_values(
                command, list(values), datatype=datatype, is_big_endian=False
            )
        except pyvisa.VisaIOError as exc:
            raise RigolDG952Error(
                f"Failed writing {len(values)} binary values to {command!r}: {exc}"
            ) from exc

    def query(self, command: str) -> str:
        """Send a query and return the stripped response.

        Args:
            command: Complete SCPI query string, including the ``?``.

        Returns:
            The response text with surrounding whitespace removed.

        Raises:
            RigolDG952Error: If the session is closed or the query fails. A
                timeout here usually means the command was rejected, since a
                rejected command produces no response; check
                :meth:`get_error` for the reason.
        """
        resource = self._require_open()
        try:
            return resource.query(command).strip()
        except pyvisa.VisaIOError as exc:
            raise RigolDG952Error(f"Failed querying {command!r}: {exc}") from exc

    def _require_open(self):
        if self._resource is None:
            raise RigolDG952Error(
                "Connection is not open; call open() or use the context manager"
            )
        return self._resource

    # -------------------------------------------------------------- instrument

    def identify(self) -> str:
        """Return the instrument identification string. ``*IDN?``."""
        return self.query("*IDN?")

    def reset(self) -> None:
        """Restore the factory default state. ``*RST``.

        Turns both outputs off and returns every channel to a 1 kHz, 5 Vpp sine.
        """
        self.write("*RST")

    def clear_status(self) -> None:
        """Clear the status registers and error queue. ``*CLS``."""
        self.write("*CLS")

    def wait_for_complete(self) -> None:
        """Block until pending operations finish. ``*OPC?``.

        Useful after uploading a long arbitrary waveform, which can take longer
        than the default timeout to process.
        """
        self.query("*OPC?")

    def get_error(self) -> tuple[int, str]:
        """Pop the oldest entry from the error queue. ``:SYSTem:ERRor?``.

        Returns:
            ``(code, message)``. ``(0, "No error")`` means the queue is empty.
        """
        response = self.query(":SYST:ERR?")
        code_text, _, message = response.partition(",")
        try:
            code = int(float(code_text))
        except ValueError:
            # Unexpected format; surface the whole response rather than guessing.
            return (-1, response)
        return (code, message.strip().strip('"'))

    def raise_on_error(self) -> None:
        """Drain the error queue, raising if the generator reported anything.

        Call after a batch of configuration commands to catch out-of-range values
        the generator silently clipped or rejected.

        Raises:
            RigolDG952Error: Listing every queued error.
        """
        errors: list[str] = []
        # Bounded so a stuck queue cannot spin forever.
        for _ in range(32):
            code, message = self.get_error()
            if code == 0:
                break
            errors.append(f"{code}: {message}")
        if errors:
            raise RigolDG952Error("; ".join(errors))

    def channel(self, number: int) -> Channel:
        """Return a channel by number.

        Args:
            number: 1 or 2.

        Raises:
            ValueError: If the channel does not exist.
        """
        return self.ch1 if validate_channel(number) == 1 else self.ch2

    @property
    def channels(self) -> tuple[Channel, Channel]:
        """Both channels, in order."""
        return (self.ch1, self.ch2)

    def all_outputs_off(self) -> None:
        """Disable both outputs. Worth calling before disconnecting."""
        for channel in self.channels:
            channel.output_off()

    def set_beeper(self, enabled: bool) -> None:
        """Enable or disable the beeper. ``:SYSTem:BEEPer:STATe``."""
        self.write(f":SYST:BEEP:STAT {scpi_bool(enabled)}")

    def local(self) -> None:
        """Return the instrument to front-panel control. ``:SYSTem:KLOCk:STATe OFF``.

        Remote commands leave the front panel locked out; this releases it.
        """
        self.write(":SYST:KLOC:STAT OFF")
