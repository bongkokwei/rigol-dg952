"""Background VISA thread and the GUI-thread handle that drives it.

PyVISA calls block: a USB-TMC round trip is a few milliseconds, an arbitrary
waveform upload can be seconds. Running those on the Qt event loop would freeze
the window on every knob turn, so all instrument I/O happens on a worker thread
and the widgets talk to it through queued signals.

Widgets never touch the driver directly. They hand
:meth:`InstrumentClient.execute` a callable taking the generator, which the
worker runs in its own thread::

    client.execute("CH1 frequency", lambda dg: dg.ch1.set_frequency_hz(1e3))

Ordering is guaranteed: Qt's queued connections deliver in order, so commands
land on the instrument in the order the user issued them.
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot

from ..driver import RigolDG952, RigolDG952Error
from .models import ChannelReader, ChannelState
from .simulator import SIMULATED_RESOURCE, SimulatedDG952

#: How often to re-read the instrument, in milliseconds. Re-armed after each
#: cycle finishes rather than free-running, so a slow link cannot pile up polls.
POLL_INTERVAL_MS = 1000

#: A command taking the open generator and doing something with it.
Action = Callable[[RigolDG952], None]


class InstrumentWorker(QObject):
    """Owns the generator and performs every instrument call.

    Lives on the worker thread; do not call its methods directly from the GUI
    thread, go through :class:`InstrumentClient`.
    """

    connected = pyqtSignal(str, str, bool)  # resource, identity, simulated
    disconnected = pyqtSignal()
    failed = pyqtSignal(str, str)  # context, message
    channel_read = pyqtSignal(object)  # ChannelState
    instrument_error = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    logged = pyqtSignal(str)
    resources_found = pyqtSignal(tuple)

    def __init__(self) -> None:
        super().__init__()
        self._generator: RigolDG952 | None = None
        #: One per channel, so a query this instrument rejects is asked for
        #: once rather than on every poll. Reset on each new connection.
        self._readers: dict[int, ChannelReader] = {}
        self._timer: QTimer | None = None
        self._polling = True
        self._check_errors = True

    # ------------------------------------------------------------- lifecycle

    @pyqtSlot()
    def start(self) -> None:
        """Create the poll timer. Runs once, on the worker thread."""
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)

    @pyqtSlot(str, float, str, bool)
    def open_connection(
        self, resource: str, timeout_s: float, visa_library: str, simulated: bool
    ) -> None:
        """Open a VISA session, or attach the simulator."""
        self.close_connection(False)
        self.busy_changed.emit(True)
        try:
            generator: RigolDG952 = (
                SimulatedDG952(timeout=timeout_s)
                if simulated
                else RigolDG952(resource, timeout=timeout_s, visa_library=visa_library)
            )
            generator.open()
            identity = generator.identify()
        except (RigolDG952Error, OSError, ValueError) as exc:
            self.failed.emit("Connect", str(exc))
            self.busy_changed.emit(False)
            return

        self._generator = generator
        self._readers = {number: ChannelReader() for number in (1, 2)}
        name = SIMULATED_RESOURCE if simulated else resource
        self.logged.emit(f"Connected to {identity}")
        self.connected.emit(name, identity, simulated)
        self.busy_changed.emit(False)
        self.refresh(True)

    @pyqtSlot(bool)
    def close_connection(self, outputs_off: bool = False) -> None:
        """Close the session, optionally quietening the outputs first."""
        if self._generator is None:
            return
        if self._timer is not None:
            self._timer.stop()
        try:
            if outputs_off:
                self._generator.all_outputs_off()
                self._generator.local()
        except (RigolDG952Error, OSError) as exc:
            # Worth reporting, but never worth blocking the disconnect.
            self.failed.emit("Disconnect", str(exc))
        finally:
            self._generator.close()
            self._generator = None
            self.logged.emit("Disconnected")
            self.disconnected.emit()

    @pyqtSlot(str)
    def list_resources(self, visa_library: str = "") -> None:
        """Enumerate visible VISA resources for the connection bar.

        Args:
            visa_library: VISA backend to scan with, matching whatever the
                connection will use. Empty selects the system NI-VISA.
        """
        manager = None
        try:
            import pyvisa

            # Not a context manager before pyvisa 1.12, and NI-VISA installs
            # commonly ship an older one, so open and close it by hand.
            manager = pyvisa.ResourceManager(visa_library)
            self.resources_found.emit(tuple(manager.list_resources()))
        except Exception as exc:  # noqa: BLE001 - backend failures vary wildly
            # A missing or broken VISA backend must not take the GUI down; the
            # user can still type a resource string by hand.
            self.failed.emit("List resources", str(exc))
            self.resources_found.emit(())
        finally:
            if manager is not None:
                try:
                    manager.close()
                except Exception:  # noqa: BLE001 - nothing useful to do here
                    pass

    # -------------------------------------------------------------- commands

    @pyqtSlot(str, object)
    def execute(self, label: str, action: Action) -> None:
        """Run ``action`` against the generator and report anything it raises.

        Args:
            label: Human description used in log and error messages.
            action: Callable taking the open generator.
        """
        if self._generator is None:
            self.failed.emit(label, "Not connected")
            return
        self.busy_changed.emit(True)
        try:
            action(self._generator)
        except (RigolDG952Error, ValueError, OSError) as exc:
            self.failed.emit(label, str(exc))
        else:
            self.logged.emit(label)
            self._drain_errors(label)
        finally:
            self.busy_changed.emit(False)

    @pyqtSlot(bool, bool)
    def refresh(self, full: bool = False, retry: bool = False) -> None:
        """Read the instrument now and emit a state for each channel.

        Args:
            full: Also read the settings left out of the continuous poll.
            retry: Ask again for queries previously found unsupported. Some are
                only answered once their subsystem has been used --
                ``:MOD:TYPe?`` is one -- so an explicit refresh gives them
                another chance. Never set on the background poll, where a
                retry would cost a VISA timeout every cycle.
        """
        if self._generator is None:
            return
        try:
            for channel in self._generator.channels:
                reader = self._readers[channel.number]
                if retry:
                    reader.unsupported.clear()
                state, notes = reader.read(channel, full=full)
                self.channel_read.emit(state)
                for note in notes:
                    self.instrument_error.emit(note)
        except (RigolDG952Error, ValueError, OSError) as exc:
            self.failed.emit("Refresh", str(exc))
            return
        if self._polling and self._timer is not None:
            self._timer.start()

    @pyqtSlot(bool)
    def set_polling(self, enabled: bool) -> None:
        """Turn background polling on or off."""
        self._polling = enabled
        if self._timer is None:
            return
        if enabled:
            self._timer.start()
        else:
            self._timer.stop()

    @pyqtSlot(bool)
    def set_error_checking(self, enabled: bool) -> None:
        """Turn the post-command ``:SYSTem:ERRor?`` drain on or off."""
        self._check_errors = enabled

    # ------------------------------------------------------------- internals

    def _poll(self) -> None:
        self.refresh(False)

    def _drain_errors(self, label: str) -> None:
        """Report anything the generator queued in response to the last command.

        The DG952 clips out-of-range settings rather than refusing them, so
        without this a rejected value looks like it was accepted.
        """
        if not self._check_errors or self._generator is None:
            return
        try:
            for _ in range(8):
                code, message = self._generator.get_error()
                if code == 0:
                    return
                self.instrument_error.emit(f"{label}: [{code}] {message}")
        except (RigolDG952Error, ValueError, OSError):
            # The error queue itself is unreachable; the next real command will
            # surface the underlying problem with a better message.
            return


class InstrumentClient(QObject):
    """GUI-thread handle onto an :class:`InstrumentWorker`.

    Owns the worker thread, forwards requests into it, and re-emits the
    worker's signals so widgets have a single object to connect to.
    """

    # Requests, connected to the matching worker slots.
    _open_requested = pyqtSignal(str, float, str, bool)
    _close_requested = pyqtSignal(bool)
    _execute_requested = pyqtSignal(str, object)
    _refresh_requested = pyqtSignal(bool, bool)
    _resources_requested = pyqtSignal(str)
    _polling_requested = pyqtSignal(bool)

    # Mirrors of the worker's signals.
    connected = pyqtSignal(str, str, bool)
    disconnected = pyqtSignal()
    failed = pyqtSignal(str, str)
    channel_read = pyqtSignal(object)
    instrument_error = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    logged = pyqtSignal(str)
    resources_found = pyqtSignal(tuple)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.worker = InstrumentWorker()
        self.thread = QThread()
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.start)
        self._open_requested.connect(self.worker.open_connection)
        self._close_requested.connect(self.worker.close_connection)
        self._execute_requested.connect(self.worker.execute)
        self._refresh_requested.connect(self.worker.refresh)
        self._resources_requested.connect(self.worker.list_resources)
        self._polling_requested.connect(self.worker.set_polling)

        self.worker.connected.connect(self.connected)
        self.worker.disconnected.connect(self.disconnected)
        self.worker.failed.connect(self.failed)
        self.worker.channel_read.connect(self.channel_read)
        self.worker.instrument_error.connect(self.instrument_error)
        self.worker.busy_changed.connect(self.busy_changed)
        self.worker.logged.connect(self.logged)
        self.worker.resources_found.connect(self.resources_found)

        self.thread.start()

    # ------------------------------------------------------------ public API

    def open(
        self,
        resource: str,
        timeout_s: float = 5.0,
        visa_library: str = "",
        simulated: bool = False,
    ) -> None:
        """Ask the worker to connect."""
        self._open_requested.emit(resource, timeout_s, visa_library, simulated)

    def close(self, outputs_off: bool = True) -> None:
        """Ask the worker to disconnect."""
        self._close_requested.emit(outputs_off)

    def execute(self, label: str, action: Action) -> None:
        """Queue ``action`` for the worker thread."""
        self._execute_requested.emit(label, action)

    def refresh(self, full: bool = False, retry: bool = False) -> None:
        """Ask the worker to re-read the instrument.

        Args:
            full: Also read the settings left out of the continuous poll.
            retry: Give previously unsupported queries another attempt.
        """
        self._refresh_requested.emit(full, retry)

    def list_resources(self, visa_library: str = "") -> None:
        """Ask the worker to enumerate VISA resources."""
        self._resources_requested.emit(visa_library)

    def set_polling(self, enabled: bool) -> None:
        """Turn background polling on or off."""
        self._polling_requested.emit(enabled)

    def shutdown(self, outputs_off: bool = True) -> None:
        """Disconnect and stop the worker thread. Blocks until it has stopped."""
        self.close(outputs_off)
        self.thread.quit()
        # Generous enough for a disconnect that has to wait out a VISA timeout.
        self.thread.wait(10_000)


__all__ = ["Action", "InstrumentClient", "InstrumentWorker", "ChannelState"]
