"""Wheel gestures scroll the options form without changing download settings."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox

from ui.options_scroll import OptionsScrollArea
from ui.output_controls import OutputControls


class OptionsScrollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.controls = OutputControls()
        self.scroll = OptionsScrollArea(self.controls)
        self.addCleanup(self.scroll.close)
        self.scroll.resize(1000, 220)
        self.controls.advanced_toggle.setChecked(True)
        self.scroll.show()
        self.app.processEvents()
        self.bar = self.scroll.verticalScrollBar()
        self.assertGreater(self.bar.maximum(), 0)

    def wheel(self, field, *, angle=-120, pixels=0):
        local = QPointF(field.rect().center())
        global_position = QPointF(field.mapToGlobal(local.toPoint()))
        event = QWheelEvent(local, global_position, QPoint(0, pixels), QPoint(0, angle),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QCoreApplication.sendEvent(field, event)
        self.app.processEvents()

    def test_wheel_over_closed_selectors_and_spin_boxes_scrolls_without_editing(self):
        controls = self.controls
        fields = (controls.container_combo, controls.codec_combo, controls.audio_codec_combo,
                  controls.bitrate_combo, controls.workers_spin, controls.workers_spin.lineEdit(),
                  controls.ffmpeg_threads_spin, controls.cookies.mode_combo,
                  controls.subtitles.mode_combo, controls.chapters.mode, controls.sections.tabBar())
        changes = []
        controls.changed.connect(lambda: changes.append(True))
        for focused in (False, True):
            for field in fields:
                with self.subTest(field=field, focused=focused):
                    controls.sections.show_section_for(field)
                    self.app.processEvents()
                    controls.setFocus()
                    if focused:
                        field.setFocus()
                    self.bar.setValue(self.bar.maximum() // 2)
                    before = self.bar.value()
                    values = controls.values()
                    workers = controls.workers_spin.value()
                    threads = controls.ffmpeg_threads_spin.value()
                    section = controls.sections.currentIndex()
                    changes.clear()
                    self.wheel(field)
                    self.assertEqual(controls.values(), values)
                    self.assertEqual(controls.workers_spin.value(), workers)
                    self.assertEqual(controls.ffmpeg_threads_spin.value(), threads)
                    self.assertEqual(controls.sections.currentIndex(), section)
                    self.assertFalse(changes)
                    self.assertGreater(self.bar.value(), before)

    def test_reverse_and_pixel_scrolls_leave_the_selection_unchanged(self):
        combo = self.controls.codec_combo
        for angle, pixels, direction in ((120, 0, -1), (0, -40, 1)):
            with self.subTest(angle=angle, pixels=pixels):
                self.bar.setValue(self.bar.maximum() // 2)
                before = self.bar.value()
                index = combo.currentIndex()
                self.wheel(combo, angle=angle, pixels=pixels)
                self.assertEqual(combo.currentIndex(), index)
                self.assertGreater((self.bar.value() - before) * direction, 0)

    def test_later_added_fields_are_protected_and_keyboard_editing_still_works(self):
        combo = QComboBox(self.controls.advanced_widget)
        combo.addItems(['First', 'Second', 'Third'])
        self.bar.setValue(self.bar.maximum() // 2)
        before = self.bar.value()
        self.wheel(combo)
        self.assertEqual(combo.currentIndex(), 0)
        self.assertGreater(self.bar.value(), before)
        combo.setFocus()
        QTest.keyClick(combo, Qt.Key.Key_Down)
        self.assertEqual(combo.currentIndex(), 1)
        spin = self.controls.workers_spin
        self.controls.sections.show_section_for(spin)
        self.app.processEvents()
        value = spin.value()
        QTest.keyClick(spin, Qt.Key.Key_Up)
        self.assertEqual(spin.value(), value + 1)

    def test_open_dropdown_keeps_its_normal_list_scrolling(self):
        combo = self.controls.quality_combo
        combo.showPopup()
        self.app.processEvents()
        self.assertTrue(combo.view().isVisible())
        self.bar.setValue(self.bar.maximum() // 2)
        before = self.bar.value()
        self.wheel(combo.view().viewport())
        self.assertEqual(self.bar.value(), before)
        combo.hidePopup()
