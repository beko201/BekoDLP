"""Settings navigation preserves options and keeps the main screen compact."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.i18n import set_language
from ui.output_controls import OutputControls


class OptionsSectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        set_language('en')
        self.controls = OutputControls()
        self.controls.resize(1000, 500)
        self.controls.show()
        self.app.processEvents()

    def tearDown(self):
        self.controls.close()
        set_language('en')
        self.app.processEvents()

    def test_collapsed_screen_exposes_quick_controls_and_hides_special_settings(self):
        c = self.controls
        for field in (c.format_combo, c.quality_combo, c.summary_label, c.advanced_toggle):
            self.assertTrue(field.isVisible())
        for field in (c.profiles, c.source_file_check, c.trim_start_edit, c.cookies,
                      c.subtitles, c.workers_spin):
            self.assertFalse(field.isVisible())
        c.format_combo.setCurrentIndex(c.format_combo.findData('MP3'))
        self.assertTrue(c.audio_format_combo.isVisible())
        self.assertFalse(c.quality_combo.isVisible())

    def test_switching_sections_and_language_preserves_all_options(self):
        c = self.controls
        c.advanced_toggle.setChecked(True)
        c.trim_start_edit.setText('1:12')
        c.trim_end_edit.setText('1:21')
        c.cover.enabled.setChecked(True)
        before = c.values()
        changes = []
        c.changed.connect(lambda: changes.append(True))
        for language, titles in (('tr', ['Biçim', 'Kesit', 'Ekler', 'Bağlantı', 'Performans']),
                                 ('en', ['Format', 'Trim', 'Extras', 'Connection', 'Performance'])):
            set_language(language)
            for index, title in enumerate(titles):
                c.sections.setCurrentIndex(index)
                self.app.processEvents()
                self.assertEqual(c.sections.tabBar().tabText(index), title)
                self.assertEqual([c.sections.widget(i).isVisible() for i in range(5)],
                                 [i == index for i in range(5)])
                self.assertEqual(c.values(), before)
        self.assertEqual(changes, [])
        c.advanced_toggle.setChecked(False)
        self.assertIn('1:12', c.summary_label.text())
        self.assertIn('Cover artwork', c.summary_label.text())

    def test_tabs_support_keyboard_navigation_and_focusable_fields(self):
        c = self.controls
        c.advanced_toggle.setChecked(True)
        bar = c.sections.tabBar()
        bar.setFocus()
        QTest.keyClick(bar, Qt.Key.Key_Right)
        self.assertEqual(c.sections.currentIndex(), 1)
        self.assertTrue(c.trim_start_edit.isVisible())
        c.trim_start_edit.setFocus()
        QTest.keyClicks(c.trim_start_edit, '0:15')
        self.assertEqual(c.trim_start_edit.text(), '0:15')
        c.sections.show_section_for(c.cookies.mode_combo)
        self.assertEqual(c.sections.currentIndex(), 3)
