"""An in-process stand-in for a DG952, so the GUI runs with no hardware.

The simulator sits at the same boundary the tests mock: it implements the small
slice of a PyVISA resource the driver actually uses (``write``, ``query``,
``close`` plus the termination attributes), so every command still travels
through :class:`~rigol_dg952.driver.RigolDG952` unchanged. Nothing in the GUI
knows whether it is talking to silicon or to this.

It is a state store, not a signal generator: it remembers what it was told and
plays it back, and models only the instrument behaviour the GUI needs to react
to -- the per-shape frequency ceiling, and the error queue.
"""

from __future__ import annotations

from ..driver import RigolDG952
from ..utils import format_number
from .models import MAX_FREQUENCY_HZ, shape_from_mnemonic

SIMULATED_RESOURCE = "SIM::DG952::INSTR"

SIMULATED_IDENTITY = "RIGOL TECHNOLOGIES,DG952,DG9SIMULATED,00.02.06"

#: Power-on defaults, keyed by the command head they answer. Channel-specific
#: entries carry an ``{n}`` placeholder filled in per channel.
_CHANNEL_DEFAULTS = {
    ":SOUR{n}:FUNC": "SIN",
    ":SOUR{n}:FREQ": "1000",
    ":SOUR{n}:VOLT": "5",
    ":SOUR{n}:VOLT:OFFS": "0",
    ":SOUR{n}:VOLT:HIGH": "2.5",
    ":SOUR{n}:VOLT:LOW": "-2.5",
    ":SOUR{n}:VOLT:UNIT": "VPP",
    ":SOUR{n}:PHAS": "0",
    ":SOUR{n}:FUNC:SQU:DCYC": "50",
    ":SOUR{n}:FUNC:RAMP:SYMM": "50",
    ":SOUR{n}:PULS:WIDT": "5e-07",
    ":SOUR{n}:PULS:DCYC": "50",
    ":SOUR{n}:PULS:TRAN:LEAD": "8.4e-09",
    ":SOUR{n}:PULS:TRAN:TRA": "8.4e-09",
    ":OUTP{n}": "0",
    ":OUTP{n}:IMP": "50",
    ":OUTP{n}:POL": "NORM",
    ":OUTP{n}:SYNC": "0",
    ":SOUR{n}:MOD": "0",
    ":SOUR{n}:MOD:TYP": "AM",
    ":SOUR{n}:SWE:STAT": "0",
    ":SOUR{n}:BURS:STAT": "0",
    ":SOUR{n}:BURS:MODE": "TRIG",
    ":SOUR{n}:BURS:NCYC": "1",
    ":SOUR{n}:BURS:PHAS": "0",
    ":SOUR{n}:BURS:INT:PER": "0.01",
    ":SOUR{n}:BURS:TRIG:SOUR": "INT",
    ":SOUR{n}:FREQ:STAR": "100",
    ":SOUR{n}:FREQ:STOP": "1000",
    ":SOUR{n}:SWE:TIME": "1",
    ":SOUR{n}:SWE:SPAC": "LIN",
}

#: Tokens the instrument accepts for a true boolean.
_TRUE_TOKENS = frozenset({"ON", "1", "TRUE"})


class SimulatedResource:
    """A fake PyVISA resource backed by a dictionary of SCPI settings."""

    def __init__(self) -> None:
        self.timeout = 5000
        self.write_termination = "\n"
        self.read_termination = "\n"
        #: Every command written, in order -- handy when debugging the GUI.
        self.history: list[str] = []
        self._state: dict[str, str] = {}
        self._errors: list[tuple[int, str]] = []
        self._arb_points: dict[int, int] = {1: 0, 2: 0}
        #: DAC codes from the most recent binary upload.
        self.last_binary: list[int] = []
        self._closed = False
        self.reset()

    # ------------------------------------------------------------- lifecycle

    def reset(self) -> None:
        """Restore power-on defaults, as ``*RST`` does."""
        self._state = {
            head.format(n=channel): value
            for channel in (1, 2)
            for head, value in _CHANNEL_DEFAULTS.items()
        }
        self._arb_points = {1: 0, 2: 0}

    def close(self) -> None:
        self._closed = True

    # ----------------------------------------------------------------- I/O

    def write_binary_values(
        self, command: str, values, datatype: str = "H", is_big_endian: bool = False
    ) -> None:
        """Accept a binary block, as the DAC16 arbitrary upload sends."""
        self.history.append(f"{command}#<{len(values)} x {datatype}>")
        #: Kept so a test can check the DAC codes that were sent.
        self.last_binary = list(values)
        if ":DAC16" in command.upper():
            self._arb_points[self._channel_of(command.upper())] = len(values)

    def write(self, command: str) -> None:
        """Record a command and apply it to the stored state."""
        self.history.append(command)
        head, _, argument = command.strip().partition(" ")
        head = head.upper()
        argument = argument.strip()

        if head in ("*RST", "*CLS"):
            if head == "*RST":
                self.reset()
            self._errors.clear()
            return
        if ":APPL:" in head:
            self._apply(head, argument)
            return
        if head.endswith(":DATA"):
            self._store_arbitrary(head, argument)
            return
        if head.endswith((":PHAS:INIT", ":SWE:TRIG", ":BURS:TRIG")):
            return  # Action commands with nothing to remember.

        self._state[head] = argument
        if head.endswith(":FREQ"):
            self._clamp_frequency(head)

    def query(self, command: str) -> str:
        """Answer a query from the stored state."""
        self.history.append(command)
        head, _, argument = command.strip().partition(" ")
        head = head.upper().rstrip("?")

        if head == "*IDN":
            return SIMULATED_IDENTITY
        if head == "*OPC":
            return "1"
        if head == ":SYST:ERR":
            if not self._errors:
                return '0,"No error"'
            code, message = self._errors.pop(0)
            return f'{code},"{message}"'
        if head.endswith(":APPL"):
            return self._applied(self._channel_of(head))
        if head.endswith(":DATA:POIN"):
            return str(self._arb_points[self._channel_of(head)])

        value = self._state.get(head, "0")
        if self._is_boolean(head):
            return "1" if value.strip().upper() in _TRUE_TOKENS else "0"
        return value

    # ------------------------------------------------------------- internals

    @staticmethod
    def _channel_of(head: str) -> int:
        """Pull the channel number out of a ``:SOURn:`` or ``:OUTPn`` head."""
        return 2 if ":SOUR2" in head or ":OUTP2" in head else 1

    def _is_boolean(self, head: str) -> bool:
        if head.startswith(":OUTP") and head.count(":") == 1:
            return True  # ":OUTP1", the output state itself.
        return head.endswith((":SYNC", ":MOD", ":SWE:STAT", ":BURS:STAT"))

    def _apply(self, head: str, argument: str) -> None:
        """Handle ``:SOURn:APPL:<shape> f,a,o,p``."""
        channel = self._channel_of(head)
        mnemonic = head.rsplit(":", 1)[-1]
        fields = [field.strip() for field in argument.split(",") if field.strip()]
        self._state[f":SOUR{channel}:FUNC"] = mnemonic

        if mnemonic == "NOIS":
            # Noise takes amplitude and offset only.
            names = [f":SOUR{channel}:VOLT", f":SOUR{channel}:VOLT:OFFS"]
        elif mnemonic == "DC":
            # DC's frequency and amplitude fields are placeholders.
            names = ["", "", f":SOUR{channel}:VOLT:OFFS"]
        else:
            names = [
                f":SOUR{channel}:FREQ",
                f":SOUR{channel}:VOLT",
                f":SOUR{channel}:VOLT:OFFS",
                f":SOUR{channel}:PHAS",
            ]

        for name, value in zip(names, fields):
            if name:
                self._state[name] = value
        if mnemonic == "RAMP":
            # The real instrument resets symmetry on :APPLy:RAMP.
            self._state[f":SOUR{channel}:FUNC:RAMP:SYMM"] = "50"
        self._clamp_frequency(f":SOUR{channel}:FREQ")

    def _applied(self, channel: int) -> str:
        """Build the ``:APPLy?`` record for a channel."""
        mnemonic = self._state[f":SOUR{channel}:FUNC"]
        if mnemonic in ("NOIS", "DC"):
            # The instrument reports placeholders for fields the shape ignores.
            frequency = "DEF"
            phase = "DEF"
        else:
            frequency = format_number(float(self._state[f":SOUR{channel}:FREQ"]))
            phase = format_number(float(self._state[f":SOUR{channel}:PHAS"]))
        amplitude = format_number(float(self._state[f":SOUR{channel}:VOLT"]))
        offset = format_number(float(self._state[f":SOUR{channel}:VOLT:OFFS"]))
        return f'"{mnemonic},{frequency},{amplitude},{offset},{phase}"'

    def _store_arbitrary(self, head: str, argument: str) -> None:
        """Handle ``:SOURn:DATA VOLATILE,<samples>``."""
        channel = self._channel_of(head)
        fields = [field for field in argument.split(",") if field.strip()]
        if fields and fields[0].strip().upper() == "VOLATILE":
            fields = fields[1:]
        self._arb_points[channel] = len(fields)

    def _clamp_frequency(self, head: str) -> None:
        """Clamp to the per-shape ceiling and queue an error, as the DG952 does."""
        channel = self._channel_of(head)
        shape = shape_from_mnemonic(self._state[f":SOUR{channel}:FUNC"])
        ceiling = MAX_FREQUENCY_HZ.get(shape)
        if ceiling is None:
            return
        try:
            requested = float(self._state[head])
        except ValueError:
            return
        if requested > ceiling:
            self._state[head] = format_number(ceiling)
            self._errors.append((-222, "Data out of range"))


class SimulatedDG952(RigolDG952):
    """A :class:`RigolDG952` wired to a :class:`SimulatedResource`.

    Overrides only the connection lifecycle, so every command still goes through
    the real driver's formatting and parsing code.
    """

    def __init__(self, timeout: float = 5.0):
        super().__init__(SIMULATED_RESOURCE, timeout=timeout)
        self.simulator = SimulatedResource()

    def __repr__(self) -> str:
        state = "open" if self._resource is not None else "closed"
        return f"SimulatedDG952({state})"

    def open(self) -> "SimulatedDG952":
        """Attach the simulator in place of a VISA session."""
        self._resource = self.simulator
        return self

    def close(self) -> None:
        """Detach the simulator, leaving its state intact for a reconnect."""
        self._resource = None
