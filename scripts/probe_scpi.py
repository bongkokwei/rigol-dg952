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
"""

from __future__ import annotations

import argparse
import sys

import pyvisa

#: (label, command) pairs. Each group probes one spelling of the same idea; the
#: winner is whichever comes back clean.
PROBES: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "output load / impedance",
        [
            ("driver uses", ":OUTP1:IMP 50"),
            ("DG900 Pro spelling", ":OUTP1:LOAD 50"),
        ],
    ),
    (
        "high-Z load",
        [
            ("driver uses", ":OUTP1:IMP INF"),
            ("DG900 Pro spelling", ":OUTP1:LOAD INF"),
        ],
    ),
    (
        "arbitrary shape token",
        [
            ("driver uses", ":SOUR1:FUNC USER"),
            ("DG900 Pro spelling", ":SOUR1:FUNC ARB"),
        ],
    ),
    (
        "align phase",
        [
            ("driver uses", ":SOUR1:PHAS:INIT"),
            ("DG900 Pro spelling", ":SOUR1:PHAS:SYNC"),
        ],
    ),
    (
        "pulse width",
        [
            ("driver uses", ":SOUR1:PULS:WIDT 1e-6"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:WIDT 1e-6"),
        ],
    ),
    (
        "pulse duty cycle",
        [
            ("driver uses", ":SOUR1:PULS:DCYC 50"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:DCYC 50"),
        ],
    ),
    (
        "pulse edge times",
        [
            ("driver uses", ":SOUR1:PULS:TRAN:LEAD 1e-8"),
            ("DG900 Pro spelling", ":SOUR1:FUNC:PULS:TRAN:LEAD 1e-8"),
        ],
    ),
    (
        "burst start phase",
        [
            ("driver uses", ":SOUR1:BURS:PHAS 180"),
            ("waveform start phase", ":SOUR1:PHAS 180"),
        ],
    ),
    (
        "burst trigger source",
        [
            ("driver uses", ":SOUR1:BURS:TRIG:SOUR MAN"),
            ("DG900 Pro spelling", ":TRIG1:SOUR MAN"),
        ],
    ),
    (
        "manual trigger",
        [
            ("driver uses", ":SOUR1:BURS:TRIG"),
            ("DG900 Pro spelling", ":TRIG1"),
        ],
    ),
    (
        "infinite burst mode",
        [
            ("driver uses", ":SOUR1:BURS:MODE INF"),
            ("via cycle count", ":SOUR1:BURS:NCYC INF"),
        ],
    ),
    (
        "sweep trigger source",
        [
            ("driver uses", ":SOUR1:SWE:TRIG:SOUR MAN"),
            ("DG900 Pro spelling", ":TRIG1:SOUR MAN"),
        ],
    ),
    (
        "modulation type select",
        [
            ("driver uses", ":SOUR1:MOD:TYP AM"),
            ("DG900 Pro spelling", ":SOUR1:AM:STAT ON"),
        ],
    ),
    (
        "modulation on/off",
        [
            ("driver uses", ":SOUR1:MOD ON"),
            ("DG900 Pro spelling", ":SOUR1:AM:STAT ON"),
        ],
    ),
    (
        "AM depth",
        [
            ("driver uses", ":SOUR1:MOD:AM 50"),
            ("DG900 Pro spelling", ":SOUR1:AM:DEPT 50"),
        ],
    ),
    (
        "arbitrary upload",
        [
            ("driver uses", ":SOUR1:DATA VOLATILE,0,0.5,1,0.5"),
            ("DG900 Pro spelling", ":MMEM:TRAC:ARB:DATA VOLATILE,0,0.5,1,0.5"),
        ],
    ),
    (
        "arbitrary point count",
        [
            ("driver uses", ":SOUR1:DATA:POIN? VOLATILE"),
        ],
    ),
]


def drain_errors(inst) -> None:
    """Empty the error queue so the next probe starts clean."""
    for _ in range(32):
        if inst.query(":SYST:ERR?").strip().startswith(("0,", "+0,")):
            return


def probe(inst, command: str) -> tuple[bool, str]:
    """Send one command and report whether the instrument accepted it."""
    drain_errors(inst)
    try:
        if "?" in command:
            inst.query(command)
        else:
            inst.write(command)
            inst.query("*OPC?")
    except Exception as exc:  # pragma: no cover - depends on live hardware
        return False, f"VISA error: {type(exc).__name__}: {exc}"

    error = inst.query(":SYST:ERR?").strip()
    drain_errors(inst)
    if error.startswith(("0,", "+0,")):
        return True, "accepted"
    return False, error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource", help="VISA resource string for the DG952")
    parser.add_argument(
        "--visa-library",
        default="",
        help="Pass '@py' to use pyvisa-py instead of the system VISA backend",
    )
    args = parser.parse_args(argv)

    rm = pyvisa.ResourceManager(args.visa_library)
    inst = rm.open_resource(args.resource)
    inst.timeout = 5000

    print(inst.query("*IDN?").strip())
    print()

    inst.write(":OUTP1 OFF")
    inst.write(":OUTP2 OFF")
    drain_errors(inst)

    for title, variants in PROBES:
        print(f"{title}:")
        for label, command in variants:
            ok, detail = probe(inst, command)
            mark = "OK  " if ok else "FAIL"
            print(f"  [{mark}] {command:<48} ({label})")
            if not ok:
                print(f"         {detail}")
        print()

    inst.write(":OUTP1 OFF")
    inst.write(":OUTP2 OFF")
    inst.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
