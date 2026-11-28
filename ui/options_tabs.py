"""Settings sections whose hidden pages do not reserve vertical space."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QTabBar, QVBoxLayout, QWidget

from ui.i18n import register, tr


class OptionsTabs(QWidget):
    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('advancedSettingsTabs')
        self._pages = []
        self._titles = []
        self._bar = QTabBar(self)
        self._bar.setAccessibleName('Advanced settings sections')
        self._bar.setExpanding(False)
        self._bar.setDrawBase(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._bar)
        self._bar.currentChanged.connect(self._show_page)
        register(self, self._retranslate)

    def addTab(self, page, title):
        self._pages.append(page)
        self._titles.append(title)
        page.setObjectName('settingsPage')
        self.layout().addWidget(page)
        index = self._bar.addTab(tr(title))
        page.setVisible(index == self.currentIndex())
        return index

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index]

    def currentIndex(self):
        return self._bar.currentIndex()

    def setCurrentIndex(self, index):
        self._bar.setCurrentIndex(index)

    def tabBar(self):
        return self._bar

    def show_section_for(self, widget):
        for index, page in enumerate(self._pages):
            if page is widget or page.isAncestorOf(widget):
                self.setCurrentIndex(index)
                return

    def _show_page(self, index):
        for position, page in enumerate(self._pages):
            page.setVisible(position == index)
        self.layout().invalidate()
        self.updateGeometry()
        self.currentChanged.emit(index)

    def _retranslate(self):
        for index, title in enumerate(self._titles):
            self._bar.setTabText(index, tr(title))
