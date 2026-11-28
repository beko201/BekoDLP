"""Keep the options form readable when the task preview needs vertical space."""
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QSize, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QFrame, QScrollArea, QSizePolicy, QTabBar, QWidget


class OptionsScrollArea(QScrollArea):
    def __init__(self, controls, parent=None):
        super().__init__(parent)
        self._reveal_target = None
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.setInterval(0)
        self._reveal_timer.timeout.connect(self._reveal_after_layout)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setWidget(controls)
        controls.sections.currentChanged.connect(self._section_changed)
        self.verticalScrollBar().rangeChanged.connect(self._schedule_reveal)
        self.horizontalScrollBar().rangeChanged.connect(self._schedule_reveal)
        self.verticalScrollBar().installEventFilter(self)
        self.horizontalScrollBar().installEventFilter(self)
        controls.installEventFilter(self)
        for widget in controls.findChildren(QWidget):
            widget.installEventFilter(self)

    def sizeHint(self):
        # QScrollArea's cached hint otherwise keeps the collapsed form's height.
        return self.widget().sizeHint() if self.widget() is not None else super().sizeHint()

    def minimumSizeHint(self):
        return QSize(0, 80)

    def reveal_widget(self, target):
        """Keep an error field visible through reflow until the user navigates."""
        self._reveal_target = target
        self._schedule_reveal()

    def _section_changed(self, index):
        self._reveal_target = None
        self.verticalScrollBar().setValue(0)

    def _schedule_reveal(self, *args):
        if self._reveal_target is not None and not self._reveal_timer.isActive():
            self._reveal_timer.start()

    def _reveal_after_layout(self):
        target = self._reveal_target
        if target is not None:
            if target.isVisible():
                self.ensureWidgetVisible(target, 20, 20)
            else:
                self._reveal_target = None

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ChildAdded:
            event.child().installEventFilter(self)
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Show):
            # The theme and nested layouts can resize a page again after the
            # initial tab change. Recheck using the resulting scroll geometry.
            self._schedule_reveal()
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel, QEvent.Type.TouchBegin):
            self._reveal_target = None
        if event.type() == QEvent.Type.Wheel and isinstance(watched, QWidget):
            field = watched
            while field is not None and field is not self.widget():
                if isinstance(field, (QComboBox, QAbstractSpinBox, QTabBar)):
                    # An open dropdown retains normal list scrolling. Closed
                    # fields, including focused spin-box editors, scroll the form.
                    if isinstance(field, QComboBox) and field.view().isVisible():
                        break
                    if event.angleDelta().isNull() and not event.pixelDelta().isNull():
                        # Windows scroll bars may ignore pixel-only touchpad gestures.
                        delta = event.pixelDelta()
                        bar = self.verticalScrollBar() if delta.y() else self.horizontalScrollBar()
                        bar.setValue(bar.value() - (delta.y() or delta.x()))
                        event.accept()
                        return True
                    position = self.viewport().mapFromGlobal(event.globalPosition().toPoint())
                    forwarded = QWheelEvent(QPointF(position), event.globalPosition(),
                        event.pixelDelta(), event.angleDelta(), event.buttons(), event.modifiers(),
                        event.phase(), event.inverted(), event.source(), event.pointingDevice())
                    QCoreApplication.sendEvent(self.viewport(), forwarded)
                    event.accept()
                    return True
                field = field.parentWidget()
        return super().eventFilter(watched, event)
