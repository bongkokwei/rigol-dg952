"""The main window and the ``rigol-dg952-gui`` entry point."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QCloseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..driver import RigolDG952
from .models import ChannelState
from .widgets.channel import ChannelPanel
from .widgets.connection import ConnectionBar
from .worker import InstrumentClient

#: Lines of history kept in the log pane.
LOG_LINES = 500

_PANIC_STYLE = "background: #c62828; color: white; font-weight: bold;"


class MainWindow(QMainWindow):
    """Two channel panels, a connection bar, and a log."""

    def __init__(self, client: InstrumentClient | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Rigol DG952")
        self.client = client or InstrumentClient(self)
        self._connected = False
        #: Last known output state per channel, so closing only asks for
        #: confirmation when there is actually a live signal to interrupt.
        self._outputs_on: dict[int, bool] = {1: False, 2: False}
        #: Cleared by tests, which cannot answer a modal dialog.
        self.ask_before_closing = True
        #: VISA backend for every connection this window makes, so a reconnect
        #: from the button keeps whatever ``--visa-library`` selected.
        self.visa_library = ""

        self.connection = ConnectionBar()
        self.connection.connect_requested.connect(self._on_connect_requested)
        self.connection.disconnect_requested.connect(self._on_disconnect_requested)
        self.connection.scan_requested.connect(self.scan_for_resources)

        self.panels = {
            number: ChannelPanel(number, self.client) for number in (1, 2)
        }

        splitter = QSplitter(Qt.Orientation.Horizontal)
        for number in (1, 2):
            splitter.addWidget(self.panels[number])
        splitter.setChildrenCollapsible(False)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setMaximumHeight(140)
        self.log.setStyleSheet("font-family: monospace; font-size: 11px;")

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.connection)
        layout.addWidget(self._build_action_bar())
        layout.addWidget(splitter, 1)
        layout.addWidget(self.log)
        self.setCentralWidget(central)

        self._build_menu()
        self.status = self.statusBar()
        self.busy = QLabel("")
        self.status.addPermanentWidget(self.busy)
        self.status.showMessage("Not connected")

        self._connect_client_signals()
        self._set_connected(False)
        # The first scan is left to main(), which knows which VISA backend was
        # asked for; scanning here would use the wrong one.
        self.resize(1180, 820)

    def refresh_everything(self) -> None:
        """Re-read the instrument, retrying queries it previously refused.

        A query can start answering once its subsystem has been used, so an
        explicit refresh is the right moment to try again -- unlike the
        background poll, where each retry would cost a VISA timeout.
        """
        self.client.refresh(full=True, retry=True)

    def scan_for_resources(self) -> None:
        """List the VISA resources visible through the selected backend."""
        self.client.list_resources(self.visa_library)

    # ------------------------------------------------------------- building

    def _build_action_bar(self) -> QWidget:
        self.panic_button = QPushButton("All outputs OFF")
        self.panic_button.setStyleSheet(_PANIC_STYLE)
        self.panic_button.setMinimumHeight(32)
        self.panic_button.setToolTip("Disable both outputs immediately")
        self.panic_button.clicked.connect(self._on_all_outputs_off)

        self.reset_button = QPushButton("Reset (*RST)")
        self.reset_button.setToolTip(
            "Restore factory defaults: outputs off, both channels 1 kHz 5 Vpp sine"
        )
        self.reset_button.clicked.connect(self._on_reset)

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setToolTip(
            "Re-read every setting, including any query that was dropped "
            "earlier for going unanswered"
        )
        self.refresh_button.clicked.connect(self.refresh_everything)

        self.polling = QCheckBox("Poll instrument")
        self.polling.setChecked(True)
        self.polling.setToolTip(
            "Re-read the instrument once a second. Turn off if the link is "
            "shared with another program"
        )
        self.polling.toggled.connect(self.client.set_polling)

        self.local_button = QPushButton("Local")
        self.local_button.setToolTip(
            "Unlock the front panel, which remote commands lock out"
        )
        self.local_button.clicked.connect(
            lambda: self.client.execute("local", lambda dg: dg.local())
        )

        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panic_button)
        layout.addWidget(self.reset_button)
        layout.addWidget(self.refresh_button)
        layout.addWidget(self.local_button)
        layout.addWidget(self.polling)
        layout.addStretch(1)
        return bar

    def _build_menu(self) -> None:
        instrument_menu = self.menuBar().addMenu("&Instrument")
        for title, shortcut, handler in (
            ("&Refresh", "F5", self.refresh_everything),
            ("All outputs &off", "Ctrl+0", self._on_all_outputs_off),
            ("&Reset", "Ctrl+R", self._on_reset),
            ("&Disconnect", "Ctrl+D", self._on_disconnect_requested),
        ):
            action = QAction(title, self)
            action.setShortcut(shortcut)
            action.triggered.connect(handler)
            instrument_menu.addAction(action)

        instrument_menu.addSeparator()
        beeper_on = QAction("Beeper on", self)
        beeper_on.triggered.connect(
            lambda: self.client.execute("beeper on", lambda dg: dg.set_beeper(True))
        )
        beeper_off = QAction("Beeper off", self)
        beeper_off.triggered.connect(
            lambda: self.client.execute("beeper off", lambda dg: dg.set_beeper(False))
        )
        instrument_menu.addAction(beeper_on)
        instrument_menu.addAction(beeper_off)

        instrument_menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        instrument_menu.addAction(quit_action)

    def _connect_client_signals(self) -> None:
        self.client.connected.connect(self._on_connected)
        self.client.disconnected.connect(self._on_disconnected)
        self.client.failed.connect(self._on_failed)
        self.client.channel_read.connect(self._on_channel_read)
        self.client.instrument_error.connect(self._on_instrument_error)
        self.client.busy_changed.connect(self._on_busy_changed)
        self.client.logged.connect(self._append_log)
        self.client.resources_found.connect(self.connection.set_resources)

    # ---------------------------------------------------------------- events

    def _on_connect_requested(
        self, resource: str, timeout_s: float, simulated: bool
    ) -> None:
        if not resource and not simulated:
            self._append_log("Enter a VISA resource, or tick Simulate")
            self.status.showMessage("No resource selected", 5000)
            return
        self.status.showMessage("Connecting...")
        self.client.open(resource, timeout_s, self.visa_library, simulated)

    def _on_disconnect_requested(self) -> None:
        if self._connected:
            self.client.close(outputs_off=True)

    def _on_connected(self, resource: str, identity: str, simulated: bool) -> None:
        self.connection.set_connected(True, identity)
        self._set_connected(True)
        suffix = " [simulated]" if simulated else ""
        self.setWindowTitle(f"Rigol DG952 - {resource}{suffix}")
        self.status.showMessage(f"Connected to {resource}{suffix}")

    def _on_disconnected(self) -> None:
        self.connection.set_connected(False)
        self._set_connected(False)
        self.setWindowTitle("Rigol DG952")
        self.status.showMessage("Not connected")

    def _on_failed(self, context: str, message: str) -> None:
        self._append_log(f"FAILED {context}: {message}")
        self.status.showMessage(f"{context} failed: {message}", 10_000)

    def _on_instrument_error(self, message: str) -> None:
        # The generator clips out-of-range values rather than refusing them, so
        # its error queue is the only place a rejected setting shows up.
        self._append_log(f"INSTRUMENT {message}")
        self.status.showMessage(message, 10_000)

    def _on_channel_read(self, state: ChannelState) -> None:
        panel = self.panels.get(state.number)
        if panel is None:
            return
        panel.apply_state(state)
        if state.output is not None:
            self._outputs_on[state.number] = state.output

    def _on_busy_changed(self, busy: bool) -> None:
        self.busy.setText("busy" if busy else "")

    def _on_all_outputs_off(self) -> None:
        self.client.execute("all outputs off", _all_outputs_off)

    def _on_reset(self) -> None:
        answer = QMessageBox.question(
            self,
            "Reset instrument",
            "Send *RST? This turns both outputs off and returns every setting "
            "to its factory default.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.client.execute("reset", lambda dg: dg.reset())
        self.client.refresh(True)

    def _set_connected(self, connected: bool) -> None:
        self._connected = connected
        for panel in self.panels.values():
            panel.set_enabled(connected)
        for widget in (
            self.panic_button,
            self.reset_button,
            self.refresh_button,
            self.local_button,
        ):
            widget.setEnabled(connected)

    def _append_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log.appendPlainText(f"{stamp}  {message}")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt's naming
        """Quieten the outputs and stop the worker thread before closing.

        Closing always turns the outputs off, so the only thing worth asking
        about is an output that is currently live -- shutting one down by
        accident mid-measurement is the mistake this catches.
        """
        live = [number for number, on in self._outputs_on.items() if on]
        if self._connected and live and self.ask_before_closing:
            channels = " and ".join(f"channel {number}" for number in live)
            answer = QMessageBox.question(
                self,
                "Close",
                f"The output on {channels} is still on. "
                "Close and turn it off?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
        self.client.shutdown(outputs_off=True)
        event.accept()


def _all_outputs_off(dg: RigolDG952) -> None:
    """Module-level so the panic button holds no reference to the window."""
    dg.all_outputs_off()


def build_parser() -> argparse.ArgumentParser:
    """Command-line options for the GUI entry point."""
    parser = argparse.ArgumentParser(
        prog="rigol-dg952-gui",
        description="Control panel for the Rigol DG952 waveform generator.",
    )
    parser.add_argument(
        "-r",
        "--resource",
        default="",
        help="VISA resource to connect to on startup, e.g. TCPIP0::192.168.1.50::INSTR",
    )
    parser.add_argument(
        "-s",
        "--simulate",
        action="store_true",
        help="run against an in-process fake DG952 instead of real hardware",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="VISA I/O timeout in seconds (default: 5)",
    )
    parser.add_argument(
        "--visa-library",
        default="",
        help="VISA backend; empty for the system NI-VISA, '@py' for pyvisa-py",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Launch the control panel.

    Args:
        argv: Command-line arguments, defaulting to ``sys.argv[1:]``.

    Returns:
        The Qt exit code.
    """
    arguments = build_parser().parse_args(argv)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Rigol DG952")
    window = MainWindow()
    window.visa_library = arguments.visa_library
    window.connection.timeout.setValue(arguments.timeout)
    window.show()

    if arguments.simulate:
        window.connection.simulate.setChecked(True)
        window.client.open("", arguments.timeout, "", True)
    else:
        window.scan_for_resources()
        if arguments.resource:
            window.connection.resource.setCurrentText(arguments.resource)
            window.client.open(
                arguments.resource, arguments.timeout, arguments.visa_library, False
            )

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
