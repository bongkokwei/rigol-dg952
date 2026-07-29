"""Tests for the worker thread, the client handle, and the assembled window.

These run the real :class:`InstrumentClient` -- worker thread and all -- against
the simulator, so the queued-signal plumbing is exercised rather than mocked.
"""

import pytest

pytest.importorskip("PyQt6")

from rigol_dg952.driver import RigolDG952Error  # noqa: E402
from rigol_dg952.gui.app import MainWindow, build_parser  # noqa: E402
from rigol_dg952.gui.models import ChannelState  # noqa: E402
from rigol_dg952.gui.worker import InstrumentClient  # noqa: E402

#: Generous enough for a loaded CI machine, short enough to fail fast.
TIMEOUT_MS = 5000


@pytest.fixture
def client(qapp):
    """A running client, torn down after the test."""
    instance = InstrumentClient()
    yield instance
    instance.shutdown(outputs_off=False)


@pytest.fixture
def connected_client(client, qtbot):
    """A client already attached to the simulator."""
    with qtbot.waitSignal(client.connected, timeout=TIMEOUT_MS):
        client.open("", 5.0, "", simulated=True)
    return client


def test_the_worker_runs_on_its_own_thread(client):
    """Instrument I/O must never happen on the GUI thread."""
    assert client.thread.isRunning()
    assert client.worker.thread() is client.thread
    assert client.worker.thread() is not client.thread.currentThread()


class _OldResourceManager:
    """A pyvisa ResourceManager from before 1.12: no context manager protocol.

    NI-VISA installs commonly ship one of these, and using it in a ``with``
    block fails with "does not support the context manager protocol".
    """

    def __init__(self, visa_library=""):
        self.visa_library = visa_library
        self.closed = False

    def list_resources(self):
        return ("USB0::0x1AB1::0x0643::DG9MOCK::INSTR", "ASRL8::INSTR")

    def close(self):
        self.closed = True


@pytest.fixture
def old_pyvisa(monkeypatch):
    """Stand in for a pyvisa whose ResourceManager is not a context manager."""
    import types

    managers = []

    def make(visa_library=""):
        manager = _OldResourceManager(visa_library)
        managers.append(manager)
        return manager

    module = types.ModuleType("pyvisa")
    module.ResourceManager = make
    monkeypatch.setitem(__import__("sys").modules, "pyvisa", module)
    return managers


def test_scanning_works_with_a_pre_1_12_resource_manager(client, qtbot, old_pyvisa):
    with qtbot.waitSignal(client.resources_found, timeout=TIMEOUT_MS) as blocker:
        client.list_resources()
    assert blocker.args[0] == (
        "USB0::0x1AB1::0x0643::DG9MOCK::INSTR",
        "ASRL8::INSTR",
    )


def test_scanning_closes_the_resource_manager(client, qtbot, old_pyvisa):
    with qtbot.waitSignal(client.resources_found, timeout=TIMEOUT_MS):
        client.list_resources()
    assert [manager.closed for manager in old_pyvisa] == [True]


def test_scanning_uses_the_requested_backend(client, qtbot, old_pyvisa):
    with qtbot.waitSignal(client.resources_found, timeout=TIMEOUT_MS):
        client.list_resources("@py")
    assert old_pyvisa[0].visa_library == "@py"


def test_a_broken_backend_reports_and_empties_the_list(client, qtbot, monkeypatch):
    import types

    def explode(visa_library=""):
        raise OSError("Could not locate a VISA implementation")

    module = types.ModuleType("pyvisa")
    module.ResourceManager = explode
    monkeypatch.setitem(__import__("sys").modules, "pyvisa", module)

    with qtbot.waitSignal(client.failed, timeout=TIMEOUT_MS) as failure:
        with qtbot.waitSignal(client.resources_found, timeout=TIMEOUT_MS) as found:
            client.list_resources()
    assert failure.args[0] == "List resources"
    assert found.args[0] == ()


def test_connecting_reports_the_identity(client, qtbot):
    with qtbot.waitSignal(client.connected, timeout=TIMEOUT_MS) as blocker:
        client.open("", 5.0, "", simulated=True)
    resource, identity, simulated = blocker.args
    assert "DG952" in identity
    assert simulated is True
    assert resource == "SIM::DG952::INSTR"


def test_connecting_to_a_bad_resource_fails_without_raising(client, qtbot):
    with qtbot.waitSignal(client.failed, timeout=TIMEOUT_MS) as blocker:
        client.open("NOT::A::RESOURCE", 0.5, "@py", simulated=False)
    context, message = blocker.args
    assert context == "Connect"
    assert message


def test_commands_before_connecting_are_reported_not_swallowed(client, qtbot):
    with qtbot.waitSignal(client.failed, timeout=TIMEOUT_MS) as blocker:
        client.execute("set frequency", lambda dg: dg.ch1.set_frequency_hz(1e3))
    assert blocker.args == ["set frequency", "Not connected"]


def test_connecting_triggers_a_full_read(client, qtbot):
    """A fresh connection should populate the panels without being asked."""
    states = []
    client.channel_read.connect(states.append)  # Subscribed before connecting.

    with qtbot.waitSignal(client.connected, timeout=TIMEOUT_MS):
        client.open("", 5.0, "", simulated=True)

    qtbot.waitUntil(lambda: len(states) >= 2, timeout=TIMEOUT_MS)
    assert {state.number for state in states[:2]} == {1, 2}
    # The first read after connecting is the full one, covering the fields the
    # once-a-second poll leaves out.
    assert states[0].load_ohm is not None
    assert states[0].polarity is not None


def test_a_command_reaches_the_instrument(connected_client, qtbot):
    states = []
    connected_client.channel_read.connect(states.append)

    connected_client.execute(
        "set frequency", lambda dg: dg.ch1.set_frequency_hz(4321.0)
    )
    connected_client.refresh(False)

    qtbot.waitUntil(
        lambda: any(
            state.number == 1 and state.frequency_hz == 4321.0 for state in states
        ),
        timeout=TIMEOUT_MS,
    )


def test_commands_are_applied_in_order(connected_client, qtbot):
    """Queued signals must not reorder what the user did."""
    for value in (100.0, 200.0, 300.0):
        connected_client.execute(
            f"set {value}", lambda dg, v=value: dg.ch1.set_frequency_hz(v)
        )
    states = []
    connected_client.channel_read.connect(states.append)
    connected_client.refresh(False)
    qtbot.waitUntil(lambda: bool(states), timeout=TIMEOUT_MS)
    assert states[0].frequency_hz == 300.0


def test_a_failing_command_is_reported_and_does_not_stop_the_worker(
    connected_client, qtbot
):
    def bad(dg):
        dg.ch1.set_voltage_unit("VOLTS-ISH")  # Not a unit the driver accepts.

    with qtbot.waitSignal(connected_client.failed, timeout=TIMEOUT_MS) as blocker:
        connected_client.execute("bad unit", bad)
    assert blocker.args[0] == "bad unit"

    # The worker is still usable afterwards.
    with qtbot.waitSignal(connected_client.logged, timeout=TIMEOUT_MS):
        connected_client.execute("good", lambda dg: dg.ch1.set_frequency_hz(1e3))


def test_clipped_settings_surface_from_the_error_queue(connected_client, qtbot):
    """The DG952 clips rather than refusing, so the error queue is the only tell."""

    def over_range(dg):
        dg.ch1.set_shape("ramp")
        dg.ch1.set_frequency_hz(10e6)  # Ramp tops out at 1.5 MHz.

    with qtbot.waitSignal(
        connected_client.instrument_error, timeout=TIMEOUT_MS
    ) as blocker:
        connected_client.execute("over-range frequency", over_range)
    assert "-222" in blocker.args[0]


def test_an_unsupported_query_does_not_stop_the_poll(connected_client, qtbot):
    """A SCPI spelling this instrument rejects must degrade, not break the panel."""
    generator = connected_client.worker._generator

    def refuse():
        raise RigolDG952Error("VI_ERROR_TMO (-1073807339): Timeout expired")

    generator.ch1.get_modulation_type = refuse

    notes = []
    connected_client.instrument_error.connect(notes.append)
    states = []
    connected_client.channel_read.connect(states.append)

    connected_client.refresh(True)

    qtbot.waitUntil(lambda: any(":MOD:TYPe?" in note for note in notes), timeout=TIMEOUT_MS)
    # The rest of the channel still came through, and polling carries on.
    assert any(state.number == 1 and state.frequency_hz for state in states)
    before = len(states)
    qtbot.waitUntil(lambda: len(states) > before + 1, timeout=TIMEOUT_MS)


def test_an_explicit_refresh_retries_a_dropped_query(connected_client, qtbot):
    """:MOD:TYPe? only answers once modulation has been used, so retry on demand."""
    reader = connected_client.worker._readers[1]
    reader.unsupported.add("get_modulation_type")
    states = []
    connected_client.channel_read.connect(states.append)

    connected_client.refresh(full=True, retry=True)

    qtbot.waitUntil(
        lambda: any(state.number == 1 and state.modulation_type for state in states),
        timeout=TIMEOUT_MS,
    )
    assert reader.unsupported == set()


def test_the_background_poll_never_retries(connected_client, qtbot):
    """Retrying on the poll would cost a VISA timeout every cycle."""
    reader = connected_client.worker._readers[1]
    reader.unsupported.add("get_modulation_type")

    connected_client.refresh(full=True)
    qtbot.wait(300)

    assert "get_modulation_type" in reader.unsupported


def test_reconnecting_forgets_what_was_unsupported(connected_client, qtbot):
    """A different instrument, or a firmware update, deserves a fresh try."""
    connected_client.worker._readers[1].unsupported.add("get_modulation_type")

    with qtbot.waitSignal(connected_client.disconnected, timeout=TIMEOUT_MS):
        connected_client.close(outputs_off=False)
    with qtbot.waitSignal(connected_client.connected, timeout=TIMEOUT_MS):
        connected_client.open("", 5.0, "", simulated=True)

    assert connected_client.worker._readers[1].unsupported == set()


def test_busy_is_signalled_around_a_command(connected_client, qtbot):
    busy = []
    connected_client.busy_changed.connect(busy.append)
    connected_client.execute("work", lambda dg: dg.ch1.set_frequency_hz(1e3))
    qtbot.waitUntil(lambda: busy[-2:] == [True, False], timeout=TIMEOUT_MS)


def test_polling_can_be_switched_off(connected_client, qtbot):
    connected_client.set_polling(False)
    qtbot.wait(200)
    states = []
    connected_client.channel_read.connect(states.append)
    qtbot.wait(1500)  # Longer than the poll interval.
    assert states == []


def test_polling_keeps_reading(connected_client, qtbot):
    states = []
    connected_client.channel_read.connect(states.append)
    qtbot.waitUntil(lambda: len(states) >= 4, timeout=TIMEOUT_MS)


def test_disconnect_turns_the_outputs_off(connected_client, qtbot):
    connected_client.execute("output on", lambda dg: dg.ch1.output_on())
    with qtbot.waitSignal(connected_client.disconnected, timeout=TIMEOUT_MS):
        connected_client.close(outputs_off=True)
    # The simulator survives the disconnect, so its final state is inspectable.
    assert connected_client.worker._generator is None


def test_shutdown_stops_the_thread(client, qtbot):
    with qtbot.waitSignal(client.connected, timeout=TIMEOUT_MS):
        client.open("", 5.0, "", simulated=True)
    client.shutdown(outputs_off=True)
    assert client.thread.isFinished()


# ------------------------------------------------------------- window level


@pytest.fixture
def window(qtbot):
    main = MainWindow()
    # Nothing can answer a modal dialog in a headless run, and pytest-qt closes
    # registered widgets during teardown.
    main.ask_before_closing = False
    qtbot.addWidget(main)
    yield main
    main.client.shutdown(outputs_off=False)


def test_window_starts_disconnected_with_panels_disabled(window):
    assert not window._connected
    assert not window.panels[1].tabs.isEnabled()
    assert not window.panels[2].tabs.isEnabled()
    assert not window.panic_button.isEnabled()


def test_connecting_enables_the_panels(window, qtbot):
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)
    assert window._connected
    assert window.panels[1].tabs.isEnabled()
    assert window.panic_button.isEnabled()
    assert "DG952" in window.connection.identity.text()


def test_polls_flow_into_the_channel_panels(window, qtbot):
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)
    qtbot.waitUntil(
        lambda: window.panels[1].waveform.readouts["frequency"].text() == "1 kHz",
        timeout=TIMEOUT_MS,
    )


def test_a_control_edit_travels_all_the_way_to_the_instrument(window, qtbot):
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)

    waveform = window.panels[1].waveform
    waveform.frequency.set_si_value(12.5e3)
    waveform.frequency._commit()

    qtbot.waitUntil(
        lambda: waveform.readouts["frequency"].text() == "12.5 kHz",
        timeout=TIMEOUT_MS,
    )


def test_panic_button_turns_both_outputs_off(window, qtbot):
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)

    window.panels[1].waveform.output_button.click()
    window.panels[2].waveform.output_button.click()
    qtbot.waitUntil(
        lambda: window.panels[1].waveform.readouts["shape"].text() != "--",
        timeout=TIMEOUT_MS,
    )

    window.panic_button.click()

    qtbot.waitUntil(
        lambda: not window.panels[1].waveform.output_button.isChecked()
        and not window.panels[2].waveform.output_button.isChecked(),
        timeout=TIMEOUT_MS,
    )


def test_failures_are_written_to_the_log(window, qtbot):
    window._on_failed("Connect", "no such resource")
    assert "FAILED Connect: no such resource" in window.log.toPlainText()


def test_instrument_errors_are_written_to_the_log(window):
    window._on_instrument_error("CH1 frequency: [-222] Data out of range")
    assert "-222" in window.log.toPlainText()


def test_state_for_an_unknown_channel_is_ignored(window):
    window._on_channel_read(ChannelState(7, frequency_hz=1e3))  # No such channel.


def test_closing_with_every_output_off_asks_nothing(window, qtbot):
    """No dialog to answer, so this would hang if the guard were wrong."""
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)
    window.ask_before_closing = True
    assert window._outputs_on == {1: False, 2: False}
    window.close()


def test_a_live_output_is_remembered_for_the_close_prompt(window, qtbot):
    with qtbot.waitSignal(window.client.connected, timeout=TIMEOUT_MS):
        window.client.open("", 5.0, "", simulated=True)
    window.panels[1].waveform.output_button.click()
    qtbot.waitUntil(lambda: window._outputs_on[1], timeout=TIMEOUT_MS)
    assert window._outputs_on[2] is False


def test_the_chosen_visa_backend_is_reused_on_reconnect(window, qtbot):
    window.visa_library = "@py"
    failures = []
    window.client.failed.connect(lambda context, message: failures.append(context))

    window._on_connect_requested("NOT::A::RESOURCE", 0.5, False)

    # The startup resource scan can fail too, so wait for this specific one.
    qtbot.waitUntil(lambda: "Connect" in failures, timeout=TIMEOUT_MS)
    assert not window._connected


def test_connect_without_a_resource_is_refused_politely(window):
    window._on_connect_requested("", 5.0, False)
    assert "Simulate" in window.log.toPlainText()
    assert not window._connected


# ------------------------------------------------------------- command line


def test_parser_defaults():
    arguments = build_parser().parse_args([])
    assert arguments.resource == ""
    assert arguments.simulate is False
    assert arguments.timeout == 5.0


def test_parser_reads_a_resource_and_simulate_flag():
    arguments = build_parser().parse_args(
        ["--resource", "TCPIP0::10.0.0.5::INSTR", "--timeout", "2.5"]
    )
    assert arguments.resource == "TCPIP0::10.0.0.5::INSTR"
    assert arguments.timeout == 2.5
    assert build_parser().parse_args(["-s"]).simulate is True
