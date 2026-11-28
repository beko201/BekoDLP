"""Validation exposes the relevant settings section without changing task options."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from task_manager import TaskManager
from ui.i18n import set_language
from ui.main_window import MainWindow
from ui.task_controller import TaskController
from ui.theme import apply_theme
from qt_support import finish_window_close


class ValidationNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        old_style = cls.app.style().objectName()
        old_font, old_palette, old_sheet = cls.app.font(), cls.app.palette(), cls.app.styleSheet()
        cls.addClassCleanup(cls.app.setStyleSheet, old_sheet)
        cls.addClassCleanup(cls.app.setPalette, old_palette)
        cls.addClassCleanup(cls.app.setFont, old_font)
        cls.addClassCleanup(cls.app.setStyle, old_style)
        apply_theme(cls.app)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        manager = TaskManager(engine_factory=lambda _: Mock())
        with patch.object(TaskController, 'start'), patch.object(TaskController, 'load_encoders'):
            self.window = MainWindow(manager, settings_path=Path(self.temporary.name, 'settings.json'))
        self.window.resize(900, 680)
        self.window.options_scroll.setMaximumHeight(240)
        self.window.show()
        self.controls = self.window.output_controls
        self.app.processEvents()

    def tearDown(self):
        finish_window_close(self.window)
        set_language('en')

    def warn(self, title):
        with patch.object(self.window, '_show_message') as message:
            self.window._validation_warning(title, 'Validation message', 'Provider details')
        self.assertEqual(message.call_args.args, ('warning', title, 'Validation message', 'Provider details'))
        for _ in range(5):
            self.app.processEvents()

    def assert_field_in_view(self, field):
        self.assertTrue(field.isVisible())
        viewport = self.window.options_scroll.viewport()
        self.assertTrue(viewport.rect().contains(field.mapTo(viewport, field.rect().center())))

    def test_errors_reveal_the_correct_section_in_both_languages(self):
        c = self.controls
        cases = (('Invalid trim range', 1, c.trim_start_edit),
                 ('Invalid output profile', 0, c.container_combo),
                 ('Cookie settings', 3, c.cookies.mode_combo),
                 ('Subtitle settings', 2, c.subtitles.mode_combo),
                 ('Network settings', 3, c.network),
                 ('File and folder naming', 0, c.naming.filename))
        before = c.values()
        for language in ('en', 'tr'):
            set_language(language)
            for title, section, field in cases:
                with self.subTest(language=language, title=title):
                    c.sections.setCurrentIndex(4)
                    c.advanced_toggle.setChecked(False)
                    self.warn(title)
                    self.assertTrue(c.advanced_toggle.isChecked())
                    self.assertEqual(c.sections.currentIndex(), section)
                    self.assert_field_in_view(field)
                    self.assertEqual(c.values(), before)

    def test_invalid_multiple_ranges_are_scrolled_into_view(self):
        c = self.controls
        c.ranges.editor.setPlainText('1 -')
        c.advanced_toggle.setChecked(True)
        c.sections.setCurrentIndex(0)
        self.app.processEvents()
        bar = self.window.options_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.warn('Invalid trim range')
        self.assertEqual(c.sections.currentIndex(), 1)
        self.assert_field_in_view(c.ranges.editor)
        self.assertEqual(c.ranges.editor.toPlainText(), '1 -')

    def test_repeated_error_in_the_same_section_reveals_the_field_again(self):
        c = self.controls
        self.warn('File and folder naming')
        self.window.options_scroll.verticalScrollBar().setValue(0)
        self.warn('File and folder naming')
        self.assert_field_in_view(c.naming.filename)

    def test_cookie_field_stays_visible_through_later_page_reflow(self):
        c = self.controls
        for language in ('en', 'tr'):
            set_language(language)
            self.warn('Cookie settings')
            for height, width, mode in ((180, 1220, 'browser'), (300, 900, 'file'), (240, 900, 'none')):
                with self.subTest(language=language, height=height, mode=mode):
                    self.window.options_scroll.setMaximumHeight(height)
                    self.window.resize(width, 680)
                    c.cookies.mode_combo.setCurrentIndex(c.cookies.mode_combo.findData(mode))
                    for _ in range(8):
                        self.app.processEvents()
                    self.assert_field_in_view(c.cookies.mode_combo)

    def test_reveal_does_not_override_later_mouse_or_wheel_navigation(self):
        scroll = self.window.options_scroll
        c = self.controls
        for interaction in ('mouse', 'wheel'):
            with self.subTest(interaction=interaction):
                self.warn('File and folder naming')
                if interaction == 'mouse':
                    bar = c.sections.tabBar()
                    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
                else:
                    field = c.naming.filename
                    position = QPointF(field.rect().center())
                    event = QWheelEvent(position, QPointF(field.mapToGlobal(position.toPoint())),
                        QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
                    QCoreApplication.sendEvent(field, event)
                self.window.url_edit.setFocus()
                scroll.verticalScrollBar().setValue(0)
                self.window.resize(1220 if interaction == 'mouse' else 900, 800)
                for _ in range(8):
                    self.app.processEvents()
                self.assertEqual(scroll.verticalScrollBar().value(), 0)

    def test_url_and_folder_errors_keep_the_selected_settings_section(self):
        c = self.controls
        c.sections.setCurrentIndex(4)
        for title in ('Missing URL', 'Download folder'):
            self.warn(title)
            self.assertFalse(c.advanced_toggle.isChecked())
            self.assertEqual(c.sections.currentIndex(), 4)

    def test_queue_validation_reveals_the_missing_cookie_file_input(self):
        c = self.controls
        self.window.folder = self.temporary.name
        c.cookies.mode_combo.setCurrentIndex(c.cookies.mode_combo.findData('file'))
        c.cookies.file_edit.setText(str(Path(self.temporary.name, 'missing-cookies.txt')))
        c.sections.setCurrentIndex(2)
        with patch.object(self.window, '_show_message') as message, \
                patch.object(self.window.controller.manager, 'submit_link') as submit:
            self.assertFalse(self.window._submit_links(['https://example.com/video'], expand_playlist=False))
        submit.assert_not_called()
        self.assertEqual(message.call_args.args[1], 'Cookie settings')
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(c.sections.currentIndex(), 3)
        self.assert_field_in_view(c.cookies.file_edit)

    def test_queue_validation_reveals_invalid_subtitle_languages(self):
        c = self.controls
        self.window.folder = self.temporary.name
        c.subtitles.mode_combo.setCurrentIndex(c.subtitles.mode_combo.findData('files'))
        c.subtitles.languages_edit.setText('???')
        c.sections.setCurrentIndex(3)
        with patch.object(self.window, '_show_message') as message, \
                patch.object(self.window.controller.manager, 'submit_link') as submit:
            self.assertFalse(self.window._submit_links(['https://example.com/video'], expand_playlist=False))
        submit.assert_not_called()
        self.assertEqual(message.call_args.args[1], 'Subtitle settings')
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(c.sections.currentIndex(), 2)
        self.assert_field_in_view(c.subtitles.languages_edit)
