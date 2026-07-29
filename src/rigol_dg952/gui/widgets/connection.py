"""The connection bar across the top of the window."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)


class ConnectionBar(QWidget):
    """Resource selection, connect/disconnect, and the identity readout."""

    connect_requested = pyqtSignal(str, float, bool)  # resource, timeout, simulated
    disconnect_requested = pyqtSignal()
    scan_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._connected = False

        self.resource = QComboBox()
        self.resource.setEditable(True)
        self.resource.setMinimumWidth(340)
        self.resource.lineEdit().setPlaceholderText(
            "USB0::0x1AB1::0x0643::DG9XXXXXXXXXX::INSTR"
        )

        self.scan_button = QPushButton("Scan")
        self.scan_button.setToolTip("List the VISA resources this machine can see")
        self.scan_button.clicked.connect(self.scan_requested)

        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(0.5, 60.0)
        self.timeout.setValue(5.0)
        self.timeout.setSuffix(" s")
        self.timeout.setDecimals(1)
        self.timeout.setToolTip("VISA I/O timeout")

        self.simulate = QCheckBox("Simulate")
        self.simulate.setToolTip(
            "Run against an in-process fake DG952 -- no hardware needed"
        )
        self.simulate.toggled.connect(self._on_simulate_toggled)

        self.connect_button = QPushButton("Connect")
        self.connect_button.setDefault(True)
        self.connect_button.clicked.connect(self._on_connect_clicked)

        self.identity = QLabel("Not connected")
        self.identity.setStyleSheet("color: palette(mid);")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Resource"))
        layout.addWidget(self.resource)
        layout.addWidget(self.scan_button)
        layout.addWidget(QLabel("Timeout"))
        layout.addWidget(self.timeout)
        layout.addWidget(self.simulate)
        layout.addWidget(self.connect_button)
        layout.addStretch(1)
        layout.addWidget(self.identity)

    # ---------------------------------------------------------------- events

    def _on_connect_clicked(self) -> None:
        if self._connected:
            self.disconnect_requested.emit()
            return
        self.connect_requested.emit(
            self.resource.currentText().strip(),
            self.timeout.value(),
            self.simulate.isChecked(),
        )

    def _on_simulate_toggled(self, simulated: bool) -> None:
        self.resource.setEnabled(not simulated)
        self.scan_button.setEnabled(not simulated)

    # ----------------------------------------------------------------- state

    def set_resources(self, resources: tuple[str, ...]) -> None:
        """Repopulate the resource menu, keeping whatever is currently typed."""
        current = self.resource.currentText()
        self.resource.clear()
        self.resource.addItems(resources)
        self.resource.setCurrentText(current)
        if not resources:
            self.resource.lineEdit().setPlaceholderText(
                "No VISA resources visible -- type an address or tick Simulate"
            )

    def set_connected(self, connected: bool, identity: str = "") -> None:
        """Switch the bar between its connected and disconnected appearance."""
        self._connected = connected
        self.connect_button.setText("Disconnect" if connected else "Connect")
        self.resource.setEnabled(not connected and not self.simulate.isChecked())
        self.scan_button.setEnabled(not connected and not self.simulate.isChecked())
        self.timeout.setEnabled(not connected)
        self.simulate.setEnabled(not connected)
        self.identity.setText(identity if connected else "Not connected")
        self.identity.setStyleSheet(
            "color: palette(text);" if connected else "color: palette(mid);"
        )
