"""Ask a DG952 which SCPI spellings it actually accepts.

This driver was written against a command set that does not match the only
Rigol programming guide we have on hand (the DG800 Pro/DG900 Pro one), and the
DG900 non-Pro programming guide is not published anywhere we can reach. Rather
than guess, this script sends each disputed command to the instrument and reads
:SYSTem:ERRor? afterwards. A command that clears the error queue is supported;
one that queues -113 "Undefined header" (or similar) is not.

Usage:

    python scripts/probe_scpi.py USB0::0x1AB1::0x0643::DG9A252400191::INSTR

Outputs are forced off first, but this DOES change channel settings — run it
when nothing downstream cares. Save your setup to a instrument state first if
it matters.

Reading the results
-------------------

The error code matters as much as pass/fail, so each failure is classified:

* **unknown header** (-113, -114, -110) — the instrument does not have this
  command. The spelling is wrong.
* **rejected here** (-221, -220 with a valid-looking parameter) — the header
  exists but the command is not allowed in the current state. Nearly always
  means the channel is in the wrong waveform: pulse width only applies while a
  pulse is selected. Not evidence against the spelling.
* **bad parameter** (-220) — the header exists and the value is wrong, which
  is how an invalid enum token like ``FUNC ARB`` shows up.
* **no response** — a query that timed out. A rejected query returns nothing at
  all, so this usually means the header is unknown, but it can also mean the
  query form of a settable command does not exist.

Groups carry their own setup commands so shape-specific probes run in the
shape they need. Without that, a pulse-width probe run while the channel is on
a sine reports -220 and looks like a spelling failure when it is not.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field

import pyvisa


@dataclass
class Binary:
    """A block-transfer probe, for commands that take raw samples.

    Some Rigol models accept arbitrary waveforms only as an IEEE 488.2
    definite-length block of 16-bit DAC codes, which no amount of comma-
    separated ASCII will reach.
    """

    header: str
    values: list[int]
    #: struct code for the block; 'H' is unsigned 16-bit, the usual DAC form.
    datatype: str = "H"

    def __str__(self) -> str:
        return f"{self.header} #<{len(self.values)} x {self.datatype}>"


@dataclass
class Group:
    """One idea, probed through several candidate spellings."""

    title: str
    #: (label, command) pairs; the winner is whichever comes back clean.
    variants: list[tuple[str, str]]
    #: Commands to run first, to put the channel in the state the probe needs.
    setup: tuple[str, ...] = ()
    #: Printed under the title, for context the result alone will not give.
    note: str = ""
    #: Extra commands to run afterwards, to undo anything disruptive.
    teardown: tuple[str, ...] = field(default_factory=tuple)


#: A 16-point ramp as 16-bit DAC codes, for the block-transfer probes.
_RAMP16 = [int(index * 65535 / 15) for index in range(16)]


PROBES: list[Group] = [
    Group(
        "output load / impedance",
        [
            ("driver uses", ":OUTP1:IMP 50"),
            ("DG900 Pro spelling", ":OUTP1:LOAD 50"),
        ],
    ),
    Group(
        "high-Z load",
        [
            ("driver uses", ":OUTP1:IMP INF"),
            ("DG900 Pro spelling", ":OUTP1:LOAD INF"),
        ],
        teardown=(":OUTP1:IMP 50",),
    ),
    Group(
        "arbitrary shape token",
        [
            ("driver uses", ":SOUR1:FUNC USER"),
            ("DG900 Pro spelling", ":SOUR1:FUNC ARB"),
        ],
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "align phase",
        [
            ("driver uses", ":SOUR1:PHAS:INIT"),
            ("DG900 Pro spelling", ":SOUR1:PHAS:SYNC"),
        ],
    ),
    Group(
        "pulse width",
        [
            ("driver uses", ":SOUR1:PULS:WIDT 1e-6"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:WIDT 1e-6"),
        ],
        setup=(":SOUR1:FUNC PULS", ":SOUR1:FREQ 1000"),
        note="pulse selected first; these are rejected in any other shape",
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "pulse duty cycle",
        [
            ("driver uses", ":SOUR1:PULS:DCYC 50"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:DCYC 50"),
        ],
        setup=(":SOUR1:FUNC PULS", ":SOUR1:FREQ 1000"),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "pulse edge times",
        [
            ("driver uses", ":SOUR1:PULS:TRAN:LEAD 1e-8"),
            ("without the LEADing leaf", ":SOUR1:PULS:TRAN 1e-8"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:TRAN:LEAD 1e-8"),
        ],
        setup=(":SOUR1:FUNC PULS", ":SOUR1:FREQ 1000"),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "square duty cycle",
        [
            ("driver uses", ":SOUR1:FUNC:SQU:DCYC 30"),
            ("without the FUNCtion leaf", ":SOUR1:SQU:DCYC 30"),
        ],
        setup=(":SOUR1:FUNC SQU",),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "ramp symmetry",
        [
            ("driver uses", ":SOUR1:FUNC:RAMP:SYMM 30"),
            ("without the FUNCtion leaf", ":SOUR1:RAMP:SYMM 30"),
        ],
        setup=(":SOUR1:FUNC RAMP",),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "burst start phase",
        [
            ("driver uses", ":SOUR1:BURS:PHAS 180"),
            ("waveform start phase", ":SOUR1:PHAS 180"),
        ],
        teardown=(":SOUR1:PHAS 0",),
    ),
    Group(
        "burst trigger source",
        [
            ("driver uses", ":SOUR1:BURS:TRIG:SOUR MAN"),
            ("DG900 Pro spelling", ":TRIG1:SOUR MAN"),
        ],
        teardown=(":SOUR1:BURS:TRIG:SOUR INT",),
    ),
    Group(
        "manual trigger",
        [
            ("driver uses", ":SOUR1:BURS:TRIG"),
            ("DG900 Pro spelling", ":TRIG1"),
        ],
    ),
    Group(
        "infinite burst mode",
        [
            ("driver uses", ":SOUR1:BURS:MODE INF"),
            ("via cycle count", ":SOUR1:BURS:NCYC INF"),
        ],
        teardown=(":SOUR1:BURS:MODE TRIG",),
    ),
    Group(
        "sweep trigger source",
        [
            ("driver uses", ":SOUR1:SWE:TRIG:SOUR MAN"),
            ("DG900 Pro spelling", ":TRIG1:SOUR MAN"),
        ],
        teardown=(":SOUR1:SWE:TRIG:SOUR INT",),
    ),
    Group(
        "modulation type select",
        [
            ("driver uses", ":SOUR1:MOD:TYP AM"),
            ("DG900 Pro spelling", ":SOUR1:AM:STAT ON"),
        ],
    ),
    Group(
        "modulation on/off",
        [
            ("driver uses", ":SOUR1:MOD ON"),
            ("DG900 Pro spelling", ":SOUR1:AM:STAT ON"),
        ],
        teardown=(":SOUR1:MOD OFF",),
    ),
    Group(
        "AM depth",
        [
            ("driver uses", ":SOUR1:MOD:AM 50"),
            ("with the DEPTh leaf", ":SOUR1:MOD:AM:DEPT 50"),
            ("DG900 Pro spelling", ":SOUR1:AM:DEPT 50"),
        ],
    ),
    # ---------------------------------------------------------------- round 2
    # The GUI polls the instrument, so every readback it depends on needs its
    # own probe: a command can be settable but not queryable.
    Group(
        "readbacks the control panel polls",
        [
            ("applied waveform", ":SOUR1:APPL?"),
            ("output state", ":OUTP1?"),
            ("shape", ":SOUR1:FUNC?"),
            ("frequency", ":SOUR1:FREQ?"),
            ("amplitude", ":SOUR1:VOLT?"),
            ("offset", ":SOUR1:VOLT:OFFS?"),
            ("phase", ":SOUR1:PHAS?"),
            ("amplitude unit", ":SOUR1:VOLT:UNIT?"),
            ("load", ":OUTP1:IMP?"),
            ("polarity", ":OUTP1:POL?"),
            ("sync", ":OUTP1:SYNC?"),
            ("sweep state", ":SOUR1:SWE:STAT?"),
            ("burst state", ":SOUR1:BURS:STAT?"),
        ],
        note="a query the instrument does not know returns nothing and times out",
    ),
    Group(
        "modulation readback",
        [
            ("modulation state", ":SOUR1:MOD?"),
            ("modulation state, STATe leaf", ":SOUR1:MOD:STAT?"),
            ("type, driver spelling", ":SOUR1:MOD:TYP?"),
            ("type, TYPE spelled out", ":SOUR1:MOD:TYPE?"),
            ("AM depth", ":SOUR1:MOD:AM?"),
            ("AM state, Pro spelling", ":SOUR1:AM:STAT?"),
            ("AM depth, Pro spelling", ":SOUR1:AM:DEPT?"),
        ],
        setup=(":SOUR1:MOD:TYP AM",),
        note="the write is known to work; this checks whether it reads back",
    ),
    Group(
        "modulation readback with modulation switched on",
        [
            ("type, driver spelling", ":SOUR1:MOD:TYP?"),
            ("modulation state", ":SOUR1:MOD?"),
        ],
        setup=(":SOUR1:MOD:TYP AM", ":SOUR1:MOD ON"),
        note="some queries are only answered while the subsystem is active",
        teardown=(":SOUR1:MOD OFF",),
    ),
    Group(
        "arbitrary upload",
        [
            ("driver uses", ":SOUR1:DATA VOLATILE,0,0.5,1,0.5"),
            ("with the DATA leaf", ":SOUR1:DATA:DATA VOLATILE,0,0.5,1,0.5"),
            ("no channel prefix", ":DATA VOLATILE,0,0.5,1,0.5"),
            ("TRACe tree", ":SOUR1:TRAC:DATA VOLATILE,0,0.5,1,0.5"),
            ("DAC integer form", ":SOUR1:DATA:DAC VOLATILE,0,8191,16383"),
            ("DG900 Pro spelling", ":MMEM:TRAC:ARB:DATA VOLATILE,0,0.5,1,0.5"),
        ],
        setup=(":SOUR1:FUNC USER",),
        note="-110/-113 means the header is wrong; -220 means it is right",
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "arbitrary point count",
        [
            ("driver uses", ":SOUR1:DATA:POIN? VOLATILE"),
            ("without the argument", ":SOUR1:DATA:POIN?"),
            ("ATTRibute tree", ":SOUR1:DATA:ATTR:POIN?"),
        ],
        setup=(":SOUR1:FUNC USER",),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    # ---------------------------------------------------------------- round 3
    # Round 2 left three commands reporting -220: the header exists, so the
    # value or the state was wrong. Each is retried here with the subsystem
    # actually running, which is the difference between "wrong spelling" and
    # "you cannot do that yet".
    Group(
        "AM depth, with modulation running",
        [
            ("driver uses", ":SOUR1:MOD:AM 50"),
            ("with the DEPTh leaf", ":SOUR1:MOD:AM:DEPT 50"),
            ("DG900 Pro spelling", ":SOUR1:AM:DEPT 50"),
            ("modulating frequency", ":SOUR1:MOD:AM:INT:FREQ 100"),
            ("modulating shape", ":SOUR1:MOD:AM:INT:FUNC SIN"),
            ("modulation source", ":SOUR1:MOD:AM:SOUR INT"),
        ],
        setup=(
            ":SOUR1:FUNC SIN",
            ":SOUR1:FREQ 10000",
            ":SOUR1:MOD:TYP AM",
            ":SOUR1:MOD ON",
        ),
        note="round 2 probed these with modulation off and got -220",
        teardown=(":SOUR1:MOD OFF",),
    ),
    Group(
        "burst manual trigger, armed",
        [
            ("driver uses", ":SOUR1:BURS:TRIG"),
            ("with the IMMediate leaf", ":SOUR1:BURS:TRIG:IMM"),
            ("DG900 Pro spelling", ":TRIG1"),
        ],
        setup=(
            ":SOUR1:FUNC SIN",
            ":SOUR1:BURS:MODE TRIG",
            ":SOUR1:BURS:NCYC 3",
            ":SOUR1:BURS:TRIG:SOUR MAN",
            ":SOUR1:BURS:STAT ON",
        ),
        note="round 2 triggered while the source was internal, hence -220",
        teardown=(":SOUR1:BURS:STAT OFF", ":SOUR1:BURS:TRIG:SOUR INT"),
    ),
    Group(
        "sweep manual trigger, armed",
        [
            ("driver uses", ":SOUR1:SWE:TRIG"),
            ("with the IMMediate leaf", ":SOUR1:SWE:TRIG:IMM"),
            ("DG900 Pro spelling", ":TRIG1"),
        ],
        setup=(
            ":SOUR1:FUNC SIN",
            ":SOUR1:FREQ:STAR 100",
            ":SOUR1:FREQ:STOP 1000",
            ":SOUR1:SWE:TIME 1",
            ":SOUR1:SWE:TRIG:SOUR MAN",
            ":SOUR1:SWE:STAT ON",
        ),
        teardown=(":SOUR1:SWE:STAT OFF", ":SOUR1:SWE:TRIG:SOUR INT"),
    ),
    # Every ASCII spelling of the arbitrary upload failed in round 2, so widen
    # the net: different leaves, a longer waveform in case four points is below
    # some minimum, and the binary block form ASCII cannot reach.
    Group(
        "arbitrary upload, further spellings",
        [
            ("VALue leaf", ":SOUR1:DATA:VAL VOLATILE,0,0.5,1,0.5"),
            ("TRACe VALue leaf", ":SOUR1:TRAC:DATA:VAL VOLATILE,0,0.5,1,0.5"),
            ("TRACe alone", ":SOUR1:TRAC VOLATILE,0,0.5,1,0.5"),
            ("VOLatile spelled out", ":SOUR1:DATA:VOL 0,0.5,1,0.5"),
            ("no VOLATILE argument", ":SOUR1:DATA 0,0.5,1,0.5"),
            (
                "16 points, in case 4 is too few",
                ":SOUR1:DATA VOLATILE," + ",".join(f"{i / 15:.3f}" for i in range(16)),
            ),
        ],
        setup=(":SOUR1:FUNC USER",),
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "arbitrary upload, binary block",
        [
            ("DAC16 under DATA", Binary(":SOUR1:DATA:DAC16 VOLATILE,END,", _RAMP16)),
            ("DAC16 under TRACe", Binary(":SOUR1:TRAC:DATA:DAC16 VOLATILE,END,", _RAMP16)),
            ("DAC under DATA", Binary(":SOUR1:DATA:DAC VOLATILE,", _RAMP16)),
        ],
        setup=(":SOUR1:FUNC USER",),
        note="16-bit DAC codes as an IEEE 488.2 block, which ASCII cannot reach",
        teardown=(":SOUR1:FUNC SIN",),
    ),
    Group(
        "what the arbitrary subsystem is actually called",
        [
            ("DATA catalogue", ":SOUR1:DATA:CAT?"),
            ("TRACe catalogue", ":SOUR1:TRAC:CAT?"),
            ("memory catalogue", ":MMEM:CAT?"),
            ("named arbitrary", ":SOUR1:FUNC:ARB?"),
            ("user waveform", ":SOUR1:FUNC:USER?"),
        ],
        note="a catalogue query that answers reveals the tree the others are under",
    ),
]

#: Error codes meaning the instrument does not have the command at all.
UNKNOWN_HEADER_CODES = (-113, -114, -110)

#: Error codes meaning the header exists but was not allowed just then.
WRONG_STATE_CODES = (-221,)


def drain_errors(inst) -> None:
    """Empty the error queue so the next probe starts clean."""
    for _ in range(32):
        if inst.query(":SYST:ERR?").strip().startswith(("0,", "+0,")):
            return


def error_code(response: str) -> int | None:
    """Pull the numeric code out of a :SYSTem:ERRor? response."""
    head = response.split(",", 1)[0].strip()
    try:
        return int(float(head))
    except ValueError:
        return None


def classify(response: str) -> str:
    """Say what a queued error implies about the spelling being probed."""
    code = error_code(response)
    if code in UNKNOWN_HEADER_CODES:
        return "unknown header -- wrong spelling"
    if code in WRONG_STATE_CODES:
        return "header exists, rejected in this state"
    if code == -220:
        return "header exists, parameter rejected"
    return "rejected"


def run(inst, commands) -> None:
    """Send setup or teardown commands, ignoring whatever they complain about."""
    for command in commands:
        try:
            inst.write(command)
            inst.query("*OPC?")
        except Exception:  # noqa: BLE001 - best effort, hardware varies
            recover(inst)
    drain_errors(inst)


def recover(inst) -> None:
    """Put the link back in a known state after a timeout."""
    try:
        inst.clear()
    except Exception:  # noqa: BLE001 - not every backend implements it
        pass


def probe(inst, command: str | Binary) -> tuple[bool, str]:
    """Send one command and report whether the instrument accepted it."""
    drain_errors(inst)
    try:
        if isinstance(command, Binary):
            inst.write_binary_values(
                command.header,
                command.values,
                datatype=command.datatype,
                is_big_endian=False,
            )
            inst.query("*OPC?")
        elif "?" in command:
            inst.query(command)
        else:
            inst.write(command)
            inst.query("*OPC?")
    except Exception as exc:  # pragma: no cover - depends on live hardware
        # A rejected query produces no response at all, so a timeout here is
        # itself the result, not a fault. Clear the link before moving on.
        recover(inst)
        drain_errors(inst)
        return False, f"no response -- {type(exc).__name__}: {exc}"

    error = inst.query(":SYST:ERR?").strip()
    drain_errors(inst)
    if error.startswith(("0,", "+0,")):
        return True, "accepted"
    return False, f"{error}  [{classify(error)}]"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource", help="VISA resource string for the DG952")
    parser.add_argument(
        "--visa-library",
        default="",
        help="Pass '@py' to use pyvisa-py instead of the system VISA backend",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="VISA timeout in seconds; a probed query that fails costs one of these",
    )
    args = parser.parse_args(argv)

    rm = pyvisa.ResourceManager(args.visa_library)
    inst = rm.open_resource(args.resource)
    inst.timeout = int(args.timeout * 1000)

    print(inst.query("*IDN?").strip())
    print()

    inst.write(":OUTP1 OFF")
    inst.write(":OUTP2 OFF")
    drain_errors(inst)

    for group in PROBES:
        print(f"{group.title}:")
        if group.note:
            print(f"  ({group.note})")
        # Each group starts from a known shape rather than inheriting whatever
        # the previous group left behind.
        run(inst, group.setup)
        for label, command in group.variants:
            ok, detail = probe(inst, command)
            mark = "OK  " if ok else "FAIL"
            print(f"  [{mark}] {str(command):<48} ({label})")
            if not ok:
                print(f"         {detail}")
        run(inst, group.teardown)
        print()

    inst.write(":OUTP1 OFF")
    inst.write(":OUTP2 OFF")
    inst.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
