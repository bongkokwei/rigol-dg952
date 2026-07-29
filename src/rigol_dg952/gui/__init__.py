"""PyQt6 control panel for the Rigol DG952.

Launch it with ``rigol-dg952-gui`` (or ``python -m rigol_dg952.gui``). Pass
``--simulate`` to drive an in-process fake instrument when no DG952 is on the
bench.

Importing this package pulls in PyQt6, which the base install does not require;
install the GUI extra with ``pip install "rigol-dg952[gui]"``.
"""

from __future__ import annotations


def main(argv: list[str] | None = None) -> int:
    """Launch the control panel. See :func:`rigol_dg952.gui.app.main`.

    Imported lazily so the console entry point can report a missing PyQt6
    clearly rather than failing at import time.
    """
    try:
        from .app import main as _main
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise SystemExit(
            f"The DG952 GUI needs PyQt6 ({exc}). Install it with:\n"
            '    pip install "rigol-dg952[gui]"'
        ) from exc
    return _main(argv)


__all__ = ["main"]
