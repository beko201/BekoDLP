"""Source-file mode must preserve downloaded bytes and never merge or encode."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from dataclasses import asdict, replace
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from engine_metadata import YTInfo
from media_sources import SourcePreparer
from process_utils import NO_WINDOW
from queue_store import QueueStore
from runtime_tools import which_executable
from settings import DEFAULTS, SettingsStore
from source_formats import selected_sources, source_file_available
from task_manager import TaskManager, TaskOptions
from task_state import TaskState
from ui.i18n import set_language
from ui.output_controls import OutputControls
from ui.source_formats_dialog import SourceFormatsDialog
from ytdlp_process import YtDlpProcess


def metadata():
    return dict(id='sample', title='Source test', duration=1, webpage_url='https://example.com/video', formats=[
        dict(format_id='combined', url='https://example.com/source.mp4', ext='mp4', height=720,
             vcodec='avc1', acodec='mp4a', protocol='https'),
        dict(format_id='video', url='https://example.com/video.mp4', ext='mp4', height=1080,
             vcodec='avc1', acodec='none', protocol='https'),
        dict(format_id='audio', url='https://example.com/audio.m4a', ext='m4a',
             vcodec='none', acodec='mp4a', protocol='https')])


class SourceFileModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        set_language('en')
        self.addCleanup(set_language, 'en')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.options = TaskOptions(folder=str(self.folder), output_handling='source')
        self.info = YTInfo('https://example.com/video', metadata())

    def test_default_stays_processed_and_conflicting_processing_is_rejected(self):
        self.assertEqual(TaskOptions(folder='.').output_handling, 'processed')
        for change in (dict(output_mode='audio'), dict(container='mp4'), dict(video_codec='h264'),
                       dict(audio_codec='aac'), dict(subtitle_mode='files'), dict(embed_cover='on'),
                       dict(chapter_mode='embed'), dict(trim_start='1'), dict(trim_ranges='1 - 2'),
                       dict(audio_bit_depth='16'), dict(output_handling='unknown')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.options, **change)

    def test_automatic_selection_chooses_combined_file_over_higher_separate_video(self):
        streams = SourcePreparer.select_sources(self.info, asdict(self.options))
        self.assertEqual([stream.format_id for stream in streams], ['combined'])
        with self.assertRaisesRegex(RuntimeError, 'No combined'):
            SourcePreparer.select_sources(self.info, asdict(replace(self.options, quality='360p')))

    def test_unavailable_combined_source_never_falls_back_to_merging(self):
        raw = metadata()
        raw['formats'] = raw['formats'][1:]
        with self.assertRaisesRegex(RuntimeError, 'No combined'):
            SourcePreparer.select_sources(YTInfo(self.info.url, raw), asdict(self.options))

    def test_fragmented_unknown_drm_and_live_sources_are_rejected(self):
        for change in (dict(protocol='m3u8_native'), dict(protocol='http_dash_segments'),
                       dict(fragments=[{'url':'https://example.com/part'}]), dict(vcodec=None),
                       dict(acodec='none'), dict(has_drm=True), dict(is_live=True),
                       dict(manifest_url='https://example.com/list.mpd')):
            with self.subTest(change=change):
                fmt = dict(metadata()['formats'][0], **change)
                self.assertFalse(source_file_available(fmt))
        raw = dict(metadata(), is_live=True)
        with self.assertRaisesRegex(RuntimeError, 'No combined'):
            SourcePreparer.select_sources(YTInfo(self.info.url, raw), asdict(self.options))

    def test_manual_selection_accepts_only_one_combined_file(self):
        options = replace(self.options, source_selection='manual', source_video_id='combined', quality='144p')
        self.assertEqual(selected_sources(self.info, asdict(options))[0].format_id, 'combined')
        for changes in (dict(source_video_id='video'), dict(source_audio_id='audio')):
            with self.subTest(changes=changes), self.assertRaisesRegex(RuntimeError, 'No combined'):
                selected_sources(self.info, asdict(replace(options, **changes)))

    def test_settings_and_queue_roundtrip_preserve_the_mode(self):
        store = SettingsStore(self.folder/'settings.json')
        store.save(dict(DEFAULTS, output_handling='source'))
        self.assertEqual(store.load()[0]['output_handling'], 'source')
        manager = TaskManager(engine_factory=lambda manager: Mock())
        self.addCleanup(manager.close)
        manager.add_urls([self.info.url], self.options)
        _, document = manager.queue_snapshot()
        queue = QueueStore(self.folder/'queue.json')
        queue.save(document)
        loaded, warnings = queue.load()
        self.assertFalse(warnings)
        self.assertEqual(loaded['tasks'][0]['options']['output_handling'], 'source')

    def test_ui_disables_and_clears_processing_and_reenables_it_when_unchecked(self):
        controls = OutputControls()
        self.addCleanup(controls.close)
        controls.container_combo.setCurrentIndex(controls.container_combo.findData('mp4'))
        controls.trim_start_edit.setText('1')
        controls.subtitles.restore({'subtitle_mode':'both'})
        controls.chapters.restore({'chapter_mode':'embed'})
        controls.cover.restore({'embed_cover':'on'})
        snapshots = []
        controls.changed.connect(lambda: snapshots.append(TaskOptions(folder='.', **controls.values(), **controls.trim_values())))
        controls.source_file_check.setChecked(True)
        self.assertTrue(snapshots)
        self.assertTrue(all(task.output_handling=='source' for task in snapshots))
        self.assertEqual(controls.values()['subtitle_mode'], 'none')
        self.assertEqual(controls.values()['chapter_mode'], 'none')
        self.assertEqual(controls.values()['embed_cover'], 'off')
        self.assertEqual(controls.trim_values()['trim_start'], '')
        for widget in (controls.container_combo, controls.codec_combo, controls.audio_codec_combo,
                       controls.trim_start_edit, controls.subtitles, controls.cover, controls.chapters, controls.ranges):
            self.assertFalse(widget.isEnabled())
        controls.source_file_check.setChecked(False)
        self.assertTrue(controls.container_combo.isEnabled())
        self.assertTrue(controls.subtitles.isEnabled())

    def test_mode_and_translation_switches_keep_valid_options(self):
        controls = OutputControls()
        self.addCleanup(controls.close)
        controls.restore(dict(DEFAULTS, output_handling='source'))
        self.assertTrue(controls.source_file_check.isChecked())
        set_language('tr')
        self.assertEqual(controls.codec_combo.currentText(), 'Kaynak codec’i koru')
        self.assertEqual(controls.container_combo.currentText(), 'Otomatik')
        self.assertEqual(controls.source_file_check.text(), 'Kaynak dosyayı aynen indir')
        controls.format_combo.setCurrentIndex(controls.format_combo.findData('MP3'))
        self.assertFalse(controls.source_file_check.isChecked())
        TaskOptions(folder='.', **controls.values())

    def test_dialog_filters_unavailable_sources_and_explains_no_combined_file(self):
        manager = TaskManager(engine_factory=lambda manager: Mock())
        self.addCleanup(manager.close)
        dialog = SourceFormatsDialog(manager, self.info.url, self.options)
        self.addCleanup(dialog.reject)
        dialog._receive(0, self.info, '')
        self.assertEqual(dialog.video_combo.count(), 1)
        self.assertEqual(dialog.video_combo.currentData(), 'combined')
        self.assertFalse(dialog.audio_combo.isEnabled())
        self.assertTrue(dialog.add_button.isEnabled())
        raw = metadata()
        raw['formats'] = raw['formats'][1:]
        dialog._receive(0, YTInfo(self.info.url, raw), '')
        self.assertFalse(dialog.add_button.isEnabled())
        self.assertIn('No combined', dialog.status.text())

    def test_source_download_cli_disables_automatic_fixups(self):
        args = YtDlpProcess({'fixup':'never'})._arguments()
        index = args.index('--fixup')
        self.assertEqual(args[index+1], 'never')


@unittest.skipUnless(which_executable(['ffmpeg']) and which_executable(['ffprobe']), 'media tools required')
class SourceFileDownloadTests(unittest.TestCase):
    def test_real_download_preserves_original_file_bytes_without_ffmpeg(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base/'source.mp4'
            subprocess.run([which_executable(['ffmpeg']), '-y', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'testsrc2=s=128x96:r=10:d=1',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
                            '-c:v', 'libx264', '-threads', '2', '-c:a', 'aac', str(source)],
                           check=True, timeout=30, **NO_WINDOW)
            original = source.read_bytes()
            class Handler(SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass
            server = ThreadingHTTPServer(('127.0.0.1',0), partial(Handler, directory=str(base)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            url = f'http://127.0.0.1:{server.server_port}/source.mp4'
            raw = metadata()
            raw.update(webpage_url=url, title='Preserved source')
            raw['formats'] = [dict(raw['formats'][0], url=url, protocol='http', height=96,
                                   filesize=len(original), vcodec='h264', acodec='aac')]
            folder = base/'output'
            folder.mkdir()
            manager = TaskManager()
            try:
                tid = manager.add_urls([url], TaskOptions(folder=str(folder), output_handling='source',
                                        proxy_mode='direct'), resolved_info={url:raw})[0]
                with patch.object(manager.engine, '_run_ffmpeg', side_effect=AssertionError('Unexpected FFmpeg')):
                    manager._process_task((tid,url),1)
                task = manager.get_task(tid)
                self.assertEqual(task['state'], TaskState.COMPLETED, task['status'])
                self.assertEqual(Path(task['output_path']).suffix, '.mp4')
                self.assertEqual(Path(task['output_path']).read_bytes(), original)
                self.assertFalse(task.get('warnings'))
            finally:
                manager.close()
