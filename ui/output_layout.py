"""Widget construction for the quick download row and grouped advanced settings."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLayout, QLineEdit, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from media_options import AUDIO_BITRATES, AUDIO_CODECS, VIDEO_CODECS
from settings import (DEFAULTS, QUALITIES, MAX_WORKERS, MAX_VIDEO_WORKERS, MAX_FFMPEG_THREADS,
                      MAX_FRAGMENT_DOWNLOADS, MAX_NETWORK_CONNECTIONS)
from ui.field_help import FieldLabel
from ui.options_tabs import OptionsTabs
from ui.cookie_controls import CookieControls
from ui.subtitle_controls import SubtitleControls
from ui.naming_controls import NamingControls
from ui.cover_controls import CoverControls
from ui.chapter_controls import ChapterControls
from ui.range_controls import RangeControls
from ui.network_controls import NetworkControls


def build_output_widgets(controls, quick_audio_containers):
    c = controls
    grid = QGridLayout(c)
    grid.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    grid.setContentsMargins(12, 8, 12, 10)
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(8)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)

    def field(layout, row, column, title, widget, span=1):
        label = FieldLabel(title, c)
        label.setBuddy(widget)
        layout.addWidget(c._field_header(title, label, widget), row, column, 1, span)
        layout.addWidget(widget, row + 1, column, 1, span)
        return label

    c.format_combo = QComboBox(c)
    for label, value in (('Video', 'MP4'), ('Audio', 'MP3')):
        c.format_combo.addItem(label, value)
    c.quality_combo = QComboBox(c)
    c.quality_combo.addItems(QUALITIES)
    c.quality_combo.setCurrentText(DEFAULTS['quality'])
    c.audio_format_combo = QComboBox(c)
    c.audio_format_combo.setAccessibleName('Audio format')
    for codec in quick_audio_containers:
        c.audio_format_combo.addItem('WAV (LPCM)' if codec == 'lpcm' else AUDIO_CODECS[codec], codec)
    c.audio_format_combo.setToolTip('Choose an audio output format; codec and container are set together.')
    field(grid, 0, 0, 'Mode', c.format_combo)
    c.selection_label = field(grid, 0, 1, 'Resolution limit', c.quality_combo)
    grid.addWidget(c.audio_format_combo, 1, 1)
    c.advanced_toggle = QToolButton(c)
    c.advanced_toggle.setText('Advanced options')
    c.advanced_toggle.setAccessibleName('Advanced options')
    c.advanced_toggle.setToolTip('Codecs, conversion, trimming and download limits')
    c.advanced_toggle.setCheckable(True)
    c.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
    c.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    grid.addWidget(c.advanced_toggle, 1, 2, Qt.AlignmentFlag.AlignRight)
    c.summary_label = QLabel(c)
    c.summary_label.setObjectName('mutedLabel')
    c.summary_label.setWordWrap(True)
    grid.addWidget(c.summary_label, 2, 0, 1, 3)

    c.advanced_widget = QWidget(c)
    advanced = QVBoxLayout(c.advanced_widget)
    advanced.setContentsMargins(0, 6, 0, 0)
    advanced.setSpacing(8)
    c.sections = OptionsTabs(c.advanced_widget)
    advanced.addWidget(c.sections)
    c.advanced_widget.hide()
    grid.addWidget(c.advanced_widget, 3, 0, 1, 3)

    def page(title):
        widget = QWidget(c.sections)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        c.sections.addTab(widget, title)
        return widget, layout

    c.format_page, format_layout = page('Format')
    c.profile_layout = QVBoxLayout()
    c.profile_layout.setContentsMargins(0, 0, 0, 0)
    format_layout.addLayout(c.profile_layout)
    codec_grid = QGridLayout()
    codec_grid.setHorizontalSpacing(16)
    codec_grid.setVerticalSpacing(8)
    format_layout.addLayout(codec_grid)
    for column in range(3):
        codec_grid.setColumnStretch(column, 1)
    c.container_combo, c.codec_combo, c.audio_codec_combo = QComboBox(c), QComboBox(c), QComboBox(c)
    for value, label in VIDEO_CODECS.items():
        c.codec_combo.addItem(label, value)
    for value, label in AUDIO_CODECS.items():
        c.audio_codec_combo.addItem(label, value)
    c.video_quality_combo = QComboBox(c)
    for label, value in (('High quality', 'high'), ('Balanced', 'balanced'), ('Smaller file', 'small')):
        c.video_quality_combo.addItem(label, value)
    c.video_quality_combo.setCurrentIndex(1)
    c.video_quality_combo.setToolTip('Timed video cuts are always re-encoded for precise boundaries, including when keeping the source codec.')
    c.bitrate_combo = QComboBox(c)
    for value in AUDIO_BITRATES:
        c.bitrate_combo.addItem('Automatic' if value == 'auto' else value, value)
    c.bitrate_combo.setCurrentText(DEFAULTS['audio_bitrate'])
    c.bitrate_combo.setToolTip('Automatic uses 192k for MP3/AAC or 128k for Opus when conversion is needed. Matching codecs are copied and keep the source bitrate.')
    c.bit_depth_combo = QComboBox(c)
    for label, value in (('Original', 'original'), ('16-bit', '16'), ('24-bit', '24')):
        c.bit_depth_combo.addItem(label, value)
    c.bit_depth_combo.setToolTip('FLAC/LPCM only. Original keeps known source precision; unavailable precision uses 24-bit. Increasing depth does not restore lost quality.')
    for column, (title, widget) in enumerate((('Container', c.container_combo), ('Video codec', c.codec_combo),
                                             ('Audio codec', c.audio_codec_combo))):
        field(codec_grid, 0, column, title, widget)
    field(codec_grid, 2, 0, 'Conversion quality', c.video_quality_combo)
    field(codec_grid, 2, 1, 'Conversion bitrate', c.bitrate_combo)
    c.bit_depth_label = field(codec_grid, 2, 2, 'Bit depth', c.bit_depth_combo)
    c.bit_depth_header = c.field_headers['Bit depth']
    c.source_file_check = QCheckBox('Download source file unchanged', c)
    c.source_file_check.setToolTip('Requires a single HTTP file containing both video and audio. Keeps the source container and bytes; separate streams, live streams and processing options are unavailable.')
    c.format_actions = QHBoxLayout()
    c.format_actions.addWidget(c.source_file_check)
    c.format_actions.addStretch()
    format_layout.addLayout(c.format_actions)
    c.naming = NamingControls(c.format_page)
    format_layout.addWidget(c.naming)

    c.trim_page, trim_layout = page('Trim')
    single = QGroupBox('Single time range', c.trim_page)
    single_layout = QVBoxLayout(single)
    trim_row = QWidget(single)
    row_layout = QHBoxLayout(trim_row)
    row_layout.setContentsMargins(0, 0, 0, 0)
    c.trim_start_edit, c.trim_end_edit = QLineEdit(trim_row), QLineEdit(trim_row)
    for title, edit, placeholder in (('Trim start', c.trim_start_edit, 'Start: 1:30'),
                                      ('Trim end', c.trim_end_edit, 'End: 2:45')):
        edit.setAccessibleName(title)
        edit.setPlaceholderText(placeholder)
        edit.setToolTip(title + ' (e.g. 1:30). Leave blank for the full range.')
        row_layout.addWidget(edit)
    single_layout.addWidget(c._field_header('Trim start / end', FieldLabel('Trim start / end', single), trim_row))
    single_layout.addWidget(trim_row)
    c.trim_download_combo = QComboBox(single)
    c.trim_download_combo.setAccessibleName('Trim download mode')
    c.trim_download_combo.addItem('Download selected section only', 'section')
    c.trim_download_combo.addItem('Download full source and trim', 'full')
    c.trim_download_combo.setToolTip('Section mode never falls back to a full download. FFmpeg section downloads do not support SOCKS proxies or speed limits.')
    single_layout.addWidget(QLabel('Trim download mode', single))
    single_layout.addWidget(c.trim_download_combo)
    trim_layout.addWidget(single)
    c.ranges = RangeControls(c.trim_page)
    trim_layout.addWidget(c.ranges)

    c.extras_page, extras_layout = page('Extras')
    c.subtitles, c.cover, c.chapters = SubtitleControls(c.extras_page), CoverControls(c.extras_page), ChapterControls(c.extras_page)
    for widget in (c.subtitles, c.cover, c.chapters):
        extras_layout.addWidget(widget)

    c.connection_page, connection_layout = page('Connection')
    c.cookies, c.network = CookieControls(c.connection_page), NetworkControls(c.connection_page)
    connection_layout.addWidget(c.cookies)
    connection_layout.addWidget(c.network)

    c.performance_page, performance_layout = page('Performance')
    performance_grid = QGridLayout()
    performance_grid.setHorizontalSpacing(20)
    performance_grid.setVerticalSpacing(8)
    performance_layout.addLayout(performance_grid)
    performance_grid.setColumnStretch(0, 1)
    performance_grid.setColumnStretch(1, 1)
    for name, maximum, title in (('workers', MAX_WORKERS, 'Parallel downloads'),
                                 ('video_workers', MAX_VIDEO_WORKERS, 'Parallel video conversions'),
                                 ('ffmpeg_threads', MAX_FFMPEG_THREADS, 'FFmpeg threads'),
                                 ('fragment_downloads', MAX_FRAGMENT_DOWNLOADS, 'Parallel fragments'),
                                 ('network_connections', MAX_NETWORK_CONNECTIONS, 'Media download budget')):
        widget = QSpinBox(c.performance_page)
        widget.setRange(0 if name == 'ffmpeg_threads' else 2 if name == 'network_connections' else 1, maximum)
        widget.setValue(DEFAULTS[name])
        setattr(c, name + '_spin', widget)
    c.ffmpeg_threads_spin.setSpecialValueText('Automatic')
    c.video_workers_spin.setToolTip('Maximum videos encoded at once, within the parallel task limit. Active conversions finish when this limit is reduced.')
    c.ffmpeg_threads_spin.setToolTip('Threads per FFmpeg codec/filter pool. Automatic shares available CPU capacity across video conversions, up to 8 threads per pool. Running processes keep their current budget.')
    c.fragment_downloads_spin.setToolTip('Maximum parallel fragments for native DASH/HLS downloads. The shared media budget can lower this number. Applies to new download sessions.')
    c.network_connections_spin.setToolTip('Shared media-download capacity, including fragment workers and request overhead. Metadata and previews have separate limits. Existing downloads finish when the budget is reduced.')
    for index, (title, widget) in enumerate((('Parallel downloads', c.workers_spin),
        ('Parallel video conversions', c.video_workers_spin), ('FFmpeg threads', c.ffmpeg_threads_spin),
        ('Parallel fragments', c.fragment_downloads_spin), ('Media download budget', c.network_connections_spin))):
        row, column = divmod(index, 2)
        field(performance_grid, row * 2, column, title, widget)

    c.hint = QLabel(c.advanced_widget)
    c.hint.setObjectName('mutedLabel')
    c.hint.setWordWrap(True)
    advanced.addWidget(c.hint)
