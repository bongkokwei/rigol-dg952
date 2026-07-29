"""Arbitrary-waveform loading and upload for one channel."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...driver import MAX_ARB_POINTS
from ..models import ChannelState
from ..waveforms import BUILTIN_WAVEFORMS, generate, load_samples
from .base import ChannelTab
from .common import group
from .preview import WaveformPreview


class ArbitraryTab(ChannelTab):
    """Build or load samples, preview them, and upload to volatile memory."""

    def __init__(self, channel: int, client, parent: QWidget | None = None) -> None:
        super().__init__(channel, client, parent)
        self._samples: list[float] = []

        self.builtin = QComboBox()
        for label, key in BUILTIN_WAVEFORMS:
            self.builtin.addItem(label, key)

        self.points = QSpinBox()
        self.points.setRange(2, MAX_ARB_POINTS)
        self.points.setValue(1024)
        self.points.setToolTip(f"DG952 volatile memory holds {MAX_ARB_POINTS} points")

        self.generate_button = QPushButton("Generate")
        self.generate_button.clicked.connect(self._on_generate)

        self.load_button = QPushButton("Load from file...")
        self.load_button.setToolTip(
            "One sample per line, or CSV. With several columns the last is used, "
            "so a time,voltage export works"
        )
        self.load_button.clicked.connect(self._on_load)

        self.normalise = QCheckBox("Normalise to full scale")
        self.normalise.setChecked(True)
        self.normalise.setToolTip(
            "Scale the samples so the largest magnitude is exactly full scale. "
            "Off, every sample must already lie within -1.0 to +1.0"
        )

        self.upload_button = QPushButton("Upload to volatile memory")
        self.upload_button.setEnabled(False)
        self.upload_button.clicked.connect(self._on_upload)

        self.play_button = QPushButton("Upload and play")
        self.play_button.setEnabled(False)
        self.play_button.setToolTip(
            "Upload, then switch the channel to the arbitrary waveform"
        )
        self.play_button.clicked.connect(self._on_upload_and_play)

        self.preview = WaveformPreview()
        self.summary = QLabel("No waveform loaded")
        self.summary.setWordWrap(True)
        self.on_instrument = QLabel("In volatile memory: --")
        self.on_instrument.setStyleSheet("color: palette(mid);")

        # The upload itself is confirmed working on firmware 00.02.06, but the
        # vertical scaling behind it has only been checked against the error
        # queue, which cannot see a waveform come out at the wrong height.
        self.caveat = QLabel(
            "Uploaded as 16-bit DAC codes. If the output comes back at a "
            "quarter of the amplitude you asked for, ARB_DAC_FULL_SCALE in "
            "driver.py needs to be 65535 — that mapping has not been checked "
            "on a scope."
        )
        self.caveat.setWordWrap(True)
        self.caveat.setStyleSheet("color: palette(mid);")

        source_form = QFormLayout()
        builtin_row = QWidget()
        builtin_layout = QHBoxLayout(builtin_row)
        builtin_layout.setContentsMargins(0, 0, 0, 0)
        builtin_layout.addWidget(self.builtin, 1)
        builtin_layout.addWidget(self.points)
        builtin_layout.addWidget(self.generate_button)
        source_form.addRow("Built-in", builtin_row)
        source_form.addRow("File", self.load_button)
        source_widget = QWidget()
        source_widget.setLayout(source_form)

        buttons = QWidget()
        button_layout = QHBoxLayout(buttons)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.addWidget(self.upload_button)
        button_layout.addWidget(self.play_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(group("Source", source_widget))
        layout.addWidget(group("Preview", self.preview, self.summary))
        layout.addWidget(
            group("Upload", self.normalise, buttons, self.on_instrument, self.caveat)
        )
        layout.addStretch(1)

    # ---------------------------------------------------------------- events

    def _on_generate(self) -> None:
        kind = self.builtin.currentData()
        try:
            samples = generate(kind, self.points.value())
        except ValueError as exc:
            self.summary.setText(str(exc))
            return
        self._set_samples(samples, f"{self.builtin.currentText()} generated")

    def _on_load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load waveform samples",
            "",
            "Data files (*.csv *.txt *.dat);;All files (*)",
        )
        if not path:
            return
        try:
            samples = load_samples(path)
        except (OSError, ValueError) as exc:
            self.summary.setText(str(exc))
            self.summary.setStyleSheet("color: #b00020;")
            return
        self._set_samples(samples, f"Loaded {path}")

    def _set_samples(self, samples: list[float], origin: str) -> None:
        self._samples = samples
        self.preview.set_samples(samples)
        peak = max(abs(min(samples)), abs(max(samples)))
        self.summary.setStyleSheet("")
        self.summary.setText(
            f"{origin}: {len(samples)} points, "
            f"range {min(samples):.4g} to {max(samples):.4g} (peak {peak:.4g})"
        )
        self.upload_button.setEnabled(True)
        self.play_button.setEnabled(True)

    def _on_upload(self) -> None:
        self._upload(play=False)

    def _on_upload_and_play(self) -> None:
        self._upload(play=True)

    def _upload(self, play: bool) -> None:
        if not self._samples:
            return
        number = self.channel_number
        samples = list(self._samples)
        normalise = self.normalise.isChecked()

        def action(dg):
            channel = dg.channel(number)
            channel.upload_arbitrary(samples, normalise=normalise)
            # A long upload can outlast the I/O timeout, so wait it out before
            # anything else is sent.
            dg.wait_for_complete()
            if play:
                channel.set_shape("user")

        self.send(
            f"upload {len(samples)} points" + (" and play" if play else ""), action
        )
        self.client.refresh(True)

    # ----------------------------------------------------------------- state

    def apply_state(self, state: ChannelState) -> None:
        super().apply_state(state)
        if state.arbitrary_points is not None:
            self.on_instrument.setText(
                f"In volatile memory: {state.arbitrary_points} points"
            )
