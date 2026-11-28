"""Independent codec/container controls with explicit compatibility feedback."""
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLayout, QSizePolicy, QWidget

from media_options import (AUTOMATIC_AUDIO_BITRATES, AUDIO_CONTAINERS, CONTAINERS,
                           ENCODERS, VIDEO_CONTAINERS, allowed_codecs, validate_output_options)
from settings import DEFAULTS
from ui.i18n import register, tr, translate_combo
from ui.field_help import FieldHelpButton
from ui.profile_controls import ProfileControls
from ui.output_layout import build_output_widgets

QUICK_AUDIO_CONTAINERS = {'original': 'auto', 'mp3': 'mp3', 'aac': 'm4a',
                          'opus': 'opus', 'flac': 'flac', 'lpcm': 'wav'}


class OutputControls(QGroupBox):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__("Download options", parent)
        self.encoders = None
        self.help_buttons = {}
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.field_headers = {}
        build_output_widgets(self, QUICK_AUDIO_CONTAINERS)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        for group in (self.cover, self.chapters, self.cookies, self.subtitles, self.network, self.naming):
            group.changed.connect(self.changed.emit)
        for group in (self.cover, self.chapters, self.cookies, self.subtitles):
            group.changed.connect(self._refresh_summary)
        self.ranges.changed.connect(self._ranges_changed)
        self.source_file_check.toggled.connect(self._source_file_toggled)
        self.trim_start_edit.textChanged.connect(self.refresh)
        self.trim_end_edit.textChanged.connect(self.refresh)
        self.trim_download_combo.currentIndexChanged.connect(self.refresh)
        self._set_containers()
        self.format_combo.currentIndexChanged.connect(self._mode_changed)
        self.container_combo.currentIndexChanged.connect(self._container_changed)
        self.audio_format_combo.currentIndexChanged.connect(self._audio_format_selected)
        for combo in (self.codec_combo, self.audio_codec_combo,
                      self.bitrate_combo, self.bit_depth_combo, self.video_quality_combo, self.quality_combo):
            combo.currentIndexChanged.connect(self.refresh)
        self.refresh()
        self.profiles = ProfileControls(self)
        self.profile_layout.addWidget(self.profiles)
        register(self, self._retranslate)

    def _field_header(self, topic, label, field):
        header = QWidget(self)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        label.setWordWrap(True)
        layout.addWidget(label)
        button = FieldHelpButton(topic, field, header)
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        self.field_headers[topic] = header
        self.help_buttons[topic] = button
        return header

    def _retranslate(self):
        blocker = QSignalBlocker(self)
        self.refresh()
        del blocker

    def _toggle_advanced(self, expanded):
        self.advanced_widget.setVisible(expanded)
        self.summary_label.setVisible(True)
        self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _refresh_summary(self):
        container = (tr('Automatic') if self.container_combo.currentData() == 'auto' else
                     'Ogg Opus' if self.container_combo.currentData() == 'opus' else self.container_combo.currentText())
        video = self.mode() == 'video'
        codecs = ([self.codec_combo.currentText()] if video else []) + [self.audio_codec_combo.currentText()]
        if video and self.codec_combo.currentData() == self.audio_codec_combo.currentData() == 'original':
            codecs = [tr('Keep source codecs')]
        text = container if not video and container == codecs[0] else container + ' · ' + ' / '.join(codecs)
        if self.source_file_check.isChecked():
            text = tr('Download source file unchanged')
        if video and self.codec_combo.currentData() != 'original':
            text += ' · ' + self.video_quality_combo.currentText()
        if self.audio_codec_combo.currentData() in ('mp3', 'aac', 'opus'):
            bitrate = self.bitrate_combo.currentText()
            if self.bitrate_combo.currentData() == 'auto':
                bitrate += f" ({AUTOMATIC_AUDIO_BITRATES[self.audio_codec_combo.currentData()]})"
            text += ' · ' + bitrate
        if self.audio_codec_combo.currentData() in ('flac', 'lpcm') and self.bit_depth_combo.currentData() != 'original':
            text += f' · {self.bit_depth_combo.currentText()}'
        start, end = self.trim_start_edit.text().strip(), self.trim_end_edit.text().strip()
        ranges = self.ranges.values()['trim_ranges']
        if ranges:
            import re
            count = len([line for line in re.split(r'[;\n]', ranges) if line.strip()])
            text += ' · ' + tr('Time ranges: {count}', count=count)
        elif start or end:
            text += ' · ' + tr('Trim: {start} – {end}', start=start or '0', end=end or tr('end'))
        if video and (ranges or start or end):
            text += ' · ' + tr('Exact cut (re-encode)')
        if self.cookies.mode_combo.currentData() == 'file':
            text += ' · ' + tr('Cookie file')
        elif self.cookies.mode_combo.currentData() == 'browser':
            text += ' · ' + tr('Browser cookies') + ': ' + self.cookies.browser_combo.currentText()
        if self.subtitles.mode_combo.currentData() != 'none':
            text += ' · ' + tr('Subtitles') + ': ' + self.subtitles.mode_combo.currentText()
        if self.cover.enabled.isChecked():
            text += ' · ' + tr('Cover artwork')
        if self.chapters.mode.currentData() != 'none':
            text += ' · ' + self.chapters.mode.currentText()
        self.summary_label.setText(text)

    def _audio_format_selected(self):
        codec = self.audio_format_combo.currentData()
        if self.mode() != 'audio' or codec not in QUICK_AUDIO_CONTAINERS:
            return
        blockers = [QSignalBlocker(widget) for widget in (self.container_combo, self.audio_codec_combo)]
        self.container_combo.setCurrentIndex(self.container_combo.findData(QUICK_AUDIO_CONTAINERS[codec]))
        self.audio_codec_combo.setCurrentIndex(self.audio_codec_combo.findData(codec))
        del blockers
        self._container_changed()

    def _sync_audio_format(self):
        blocker = QSignalBlocker(self.audio_format_combo)
        codec, container = self.audio_codec_combo.currentData(), self.container_combo.currentData()
        standard = codec in QUICK_AUDIO_CONTAINERS and (container == QUICK_AUDIO_CONTAINERS[codec]
                                                       or (codec != 'original' and container == 'auto'))
        custom = self.audio_format_combo.findData(None)
        if standard:
            if custom >= 0:
                self.audio_format_combo.removeItem(custom)
            self.audio_format_combo.setCurrentIndex(self.audio_format_combo.findData(codec))
        else:
            if custom < 0:
                self.audio_format_combo.addItem('Custom (advanced)', None)
                custom = self.audio_format_combo.count() - 1
                self.audio_format_combo.model().item(custom).setEnabled(False)
            self.audio_format_combo.setCurrentIndex(custom)
        for index in range(self.audio_format_combo.count()):
            value = self.audio_format_combo.itemData(index)
            if value is None:
                continue
            available = value not in ENCODERS or self.encoders is None or any(
                encoder in self.encoders for encoder in ENCODERS[value])
            item = self.audio_format_combo.model().item(index)
            item.setEnabled(available)
            item.setToolTip('No encoder is available in this FFmpeg installation.' if not available else '')
        del blocker

    def mode(self):
        return {"MP4": "video", "MP3": "audio"}[self.format_combo.currentData()]

    def _set_containers(self):
        previous = self.container_combo.currentData()
        blocker = QSignalBlocker(self.container_combo)
        self.container_combo.clear()
        for key in AUDIO_CONTAINERS if self.mode() == "audio" else VIDEO_CONTAINERS:
            self.container_combo.addItem(CONTAINERS[key], key)
        self.container_combo.setCurrentIndex(max(0, self.container_combo.findData(previous)))
        del blocker

    def _mode_changed(self):
        if self.mode() == 'audio':
            self.source_file_check.setChecked(False)
        self._set_containers()
        self._container_changed()

    def _source_file_toggled(self, checked):
        blocker = QSignalBlocker(self)
        if checked:
            widgets = (self.container_combo, self.codec_combo, self.audio_codec_combo,
                       self.bit_depth_combo, self.trim_start_edit, self.trim_end_edit)
            blockers = [QSignalBlocker(widget) for widget in widgets]
            for combo, value in ((self.container_combo, 'auto'), (self.codec_combo, 'original'),
                                 (self.audio_codec_combo, 'original'), (self.bit_depth_combo, 'original')):
                combo.setCurrentIndex(combo.findData(value))
            self.trim_start_edit.clear()
            self.trim_end_edit.clear()
            self.subtitles.restore({})
            self.cover.restore({})
            self.chapters.restore({})
            self.ranges.restore({})
            del blockers
        del blocker
        self.refresh()

    def _container_changed(self):
        allowed_video, allowed_audio = allowed_codecs(self.mode(), self.container_combo.currentData())
        reset = []
        for combo, allowed, label in ((self.codec_combo, allowed_video, "Video codec"),
                                      (self.audio_codec_combo, allowed_audio, "Audio codec")):
            if combo.currentData() not in allowed:
                reset.append(f"{tr(label)} ({combo.currentText()})")
                blocker = QSignalBlocker(combo)
                combo.setCurrentIndex(combo.findData("original"))
                del blocker
        self.refresh()
        if reset:
            self.hint.setText(tr('{choices} reset to Keep source codec to match the selected output profile. ', choices='; '.join(reset))
                              + self.hint.text())

    def values(self):
        mode = self.mode()
        return dict(**self.cookies.values(), **self.subtitles.values(), **self.network.values(), **self.naming.values(), **self.cover.values(), **self.chapters.values(), **self.ranges.values(), output_mode=mode,
                    output_handling='source' if self.source_file_check.isChecked() else 'processed',
                    container=self.container_combo.currentData(),
                    video_codec=self.codec_combo.currentData() if mode == "video" else "original",
                    audio_codec=self.audio_codec_combo.currentData(),
                    audio_bit_depth=self.bit_depth_combo.currentData(),
                    video_quality=self.video_quality_combo.currentData(), audio_bitrate=self.bitrate_combo.currentData(),
                    trim_download_mode=self.trim_download_combo.currentData(),
                    quality=self.quality_combo.currentText())

    def restore(self, data):
        combos = (self.format_combo, self.container_combo, self.codec_combo, self.audio_codec_combo,
                  self.video_quality_combo, self.bitrate_combo, self.bit_depth_combo, self.quality_combo, self.workers_spin,
                  self.video_workers_spin, self.ffmpeg_threads_spin)
        combos += (self.fragment_downloads_spin, self.network_connections_spin, self.trim_download_combo, self.source_file_check)
        blockers = [QSignalBlocker(widget) for widget in combos]
        self.source_file_check.setChecked(data.get('output_handling', 'processed') == 'source')
        self.format_combo.setCurrentIndex(self.format_combo.findData(
            {"video": "MP4", "audio": "MP3"}[data["output_mode"]]))
        self._set_containers()
        for combo, key in ((self.container_combo, "container"), (self.codec_combo, "video_codec"),
                           (self.audio_codec_combo, "audio_codec"), (self.video_quality_combo, "video_quality"),
                           (self.bit_depth_combo, "audio_bit_depth")):
            combo.setCurrentIndex(combo.findData(data[key]))
        self.bitrate_combo.setCurrentIndex(self.bitrate_combo.findData(data["audio_bitrate"]))
        self.quality_combo.setCurrentText(data["quality"])
        self.workers_spin.setValue(data["workers"])
        self.video_workers_spin.setValue(data.get("video_workers", DEFAULTS["video_workers"]))
        self.ffmpeg_threads_spin.setValue(data.get("ffmpeg_threads", DEFAULTS["ffmpeg_threads"]))
        self.fragment_downloads_spin.setValue(data.get("fragment_downloads", DEFAULTS["fragment_downloads"]))
        self.network_connections_spin.setValue(data.get("network_connections", DEFAULTS["network_connections"]))
        self.trim_download_combo.setCurrentIndex(self.trim_download_combo.findData(data.get('trim_download_mode', 'section')))
        del blockers
        self.cookies.restore(data)
        self.subtitles.restore(data)
        self.network.restore(data)
        self.naming.restore(data)
        self.cover.restore(data)
        self.chapters.restore(data)
        self.ranges.restore(data)
        self._ranges_changed()
        self.refresh()

    def apply_profile(self, options):
        from saved_profiles import profile_options
        from task_manager import TaskOptions
        selected = profile_options(options)
        # Validate against the live range/connection context before changing widgets.
        TaskOptions(folder='.', **{**self.values(), **selected}, **self.trim_values())
        if self.encoders is not None:
            for key in ('video_codec', 'audio_codec'):
                codec = selected[key]
                if key == 'video_codec' and selected['output_mode'] == 'audio':
                    continue
                if codec in ENCODERS and not any(encoder in self.encoders for encoder in ENCODERS[codec]):
                    raise ValueError(f'This profile requires an unavailable encoder: {codec}.')
        data = {**DEFAULTS, **self.values(), **selected, 'workers': self.workers_spin.value(),
                'video_workers': self.video_workers_spin.value(), 'ffmpeg_threads': self.ffmpeg_threads_spin.value(),
                'fragment_downloads': self.fragment_downloads_spin.value(),
                'network_connections': self.network_connections_spin.value()}
        blocker = QSignalBlocker(self)
        self.restore(data)
        del blocker
        self.changed.emit()

    def trim_values(self):
        active = bool(self.ranges.values()['trim_ranges'])
        return {'trim_start': '' if active else self.trim_start_edit.text().strip(),
                'trim_end': '' if active else self.trim_end_edit.text().strip()}

    def _ranges_changed(self):
        active = bool(self.ranges.values()['trim_ranges'])
        self.trim_start_edit.setEnabled(not active and not self.source_file_check.isChecked())
        self.trim_end_edit.setEnabled(not active and not self.source_file_check.isChecked())
        self.refresh()

    def set_encoders(self, encoders):
        self.encoders = set(encoders)
        blocker = QSignalBlocker(self)
        self.refresh()
        del blocker

    def refresh(self):
        mode = self.mode()
        source_file = self.source_file_check.isChecked()
        exact_cut = mode == 'video' and bool(self.trim_start_edit.text().strip() or self.trim_end_edit.text().strip()
                                           or self.ranges.values()['trim_ranges'])
        self.source_file_check.setVisible(mode == 'video')
        self.subtitles.set_video_supported(mode == 'video')
        video = mode != "audio"
        self.quality_combo.setEnabled(video)
        self.quality_combo.setVisible(video)
        self.audio_format_combo.setVisible(not video)
        self.selection_label.setText(tr('Resolution limit' if video else 'Audio format'))
        self.selection_label.setBuddy(self.quality_combo if video else self.audio_format_combo)
        self.help_buttons['Resolution limit'].set_topic(
            'Resolution limit' if video else 'Audio format', self.quality_combo if video else self.audio_format_combo)
        if not video:
            self._sync_audio_format()
        self.container_combo.setEnabled(not source_file)
        self.codec_combo.setEnabled(mode == "video" and not source_file)
        self.audio_codec_combo.setEnabled(not source_file)
        self.video_quality_combo.setEnabled(mode == "video" and (self.codec_combo.currentData() != "original" or exact_cut))
        self.bitrate_combo.setEnabled(self.audio_codec_combo.currentData() in ("mp3", "aac", "opus"))
        lossless = self.audio_codec_combo.currentData() in ("flac", "lpcm")
        self.bit_depth_combo.setVisible(lossless)
        self.bit_depth_label.setVisible(lossless)
        self.bit_depth_header.setVisible(lossless)
        for widget in (self.subtitles, self.cover, self.chapters, self.ranges, self.trim_download_combo):
            widget.setEnabled(not source_file)
        ranges_active = bool(self.ranges.values()['trim_ranges'])
        self.trim_start_edit.setEnabled(not source_file and not ranges_active)
        self.trim_end_edit.setEnabled(not source_file and not ranges_active)
        allowed_video, allowed_audio = allowed_codecs(mode, self.container_combo.currentData())
        for combo, allowed in ((self.codec_combo, allowed_video), (self.audio_codec_combo, allowed_audio)):
            for index in range(combo.count()):
                value = combo.itemData(index)
                available = value not in ENCODERS or self.encoders is None or any(
                    encoder in self.encoders for encoder in ENCODERS[value])
                item = combo.model().item(index)
                item.setEnabled(value in allowed and available)
                item.setToolTip(tr("No encoder is available in this FFmpeg installation." if not available else
                                "Not supported by the selected output profile." if value not in allowed else ""))
        for combo in (self.format_combo, self.audio_format_combo, self.container_combo, self.codec_combo,
                      self.audio_codec_combo, self.video_quality_combo, self.bitrate_combo, self.bit_depth_combo):
            translate_combo(combo)
        try:
            validate_output_options(self.values())
        except ValueError as error:
            self.hint.setText(tr(str(error)))
        else:
            if source_file:
                text = 'Only a combined source file is downloaded. Its container and bytes are preserved without merging or re-encoding. If no suitable file exists, the task stops.'
            elif exact_cut:
                text = 'Timed video cuts are re-encoded for precise boundaries. Keep source codec preserves the codec, not the compressed frames during trimming.'
            elif lossless:
                text = "Lossless output does not restore quality lost in the source. Original preserves known bit depth; otherwise 24-bit is used."
            elif ((self.codec_combo.currentData() != "original" and mode == "video")
                  or self.audio_codec_combo.currentData() not in ("original", "none")):
                text = "Matching codecs are copied except for exact video cuts. Quality and bitrate apply when re-encoding is needed (slower, potentially lossy)."
            else:
                text = "Original streams are copied. An incompatible container requires another container or explicit codec conversion."
            self.hint.setText(tr(text))
        self._refresh_summary()
        self.changed.emit()
