"""A small waveform plot, painted directly so the GUI needs no plotting library."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

#: Never draw more line segments than this; a 16k-point waveform in a 400 px
#: wide widget is drawing dozens of points per pixel for no visible gain.
MAX_DRAWN_POINTS = 2000


class WaveformPreview(QWidget):
    """Plot a normalised waveform between -1 and +1."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._samples: list[float] = []
        self.setMinimumHeight(140)

    def set_samples(self, samples: list[float]) -> None:
        """Show ``samples``, scaled so the largest magnitude touches the edge."""
        self._samples = list(samples)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)

        painter.fillRect(rect, QColor(250, 250, 250))
        painter.setPen(QPen(QColor(210, 210, 210), 1))
        painter.drawRect(rect)
        # Zero line.
        middle = rect.center().y()
        painter.drawLine(rect.left(), middle, rect.right(), middle)

        if len(self._samples) < 2:
            painter.setPen(QColor(150, 150, 150))
            painter.drawText(
                rect, Qt.AlignmentFlag.AlignCenter, "No waveform loaded"
            )
            return

        samples = self._decimated()
        peak = max(abs(min(samples)), abs(max(samples))) or 1.0
        span = rect.height() / 2 - 6
        step = rect.width() / (len(samples) - 1)
        points = [
            QPointF(rect.left() + index * step, middle - (value / peak) * span)
            for index, value in enumerate(samples)
        ]

        painter.setPen(QPen(QColor(30, 110, 200), 1.4))
        painter.drawPolyline(*points)

    def _decimated(self) -> list[float]:
        """Thin the sample list down to something worth drawing."""
        count = len(self._samples)
        if count <= MAX_DRAWN_POINTS:
            return self._samples
        stride = count / MAX_DRAWN_POINTS
        return [self._samples[int(index * stride)] for index in range(MAX_DRAWN_POINTS)]
