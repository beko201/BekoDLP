"""Missing codec metadata must not discard X audio or combined HTTP media."""
from dataclasses import asdict
import unittest

from engine_metadata import YTInfo
from media_sources import SourcePreparer
from task_types import TaskOptions


class UnknownSourceCodecTests(unittest.TestCase):
    def select(self, formats, **options):
        info = YTInfo('https://example.com/video', dict(id='sample', formats=formats))
        return SourcePreparer.select_sources(info, asdict(TaskOptions(folder='.', **options)))

    def test_x_combined_http_format_is_not_discarded_when_codecs_are_unknown(self):
        streams = self.select([
            dict(format_id='http-832', url='https://example.com/video.mp4',
                 ext='mp4', protocol='https', width=576, height=576, vcodec=None, acodec=None),
            dict(format_id='hls-373', url='https://example.com/video.m3u8',
                 ext='mp4', protocol='m3u8_native', width=576, height=576,
                 vcodec='avc1.4D401E', acodec='none'),
            dict(format_id='hls-audio-64000-Audio', url='https://example.com/audio.m3u8',
                 ext='mp4', protocol='m3u8_native', vcodec='none', acodec=None, abr=64),
        ])
        self.assertEqual([s.format_id for s in streams], ['http-832'])

    def test_hls_audio_with_unknown_codec_is_selected_with_video(self):
        formats = [
            dict(format_id='video', url='https://example.com/video.m3u8', ext='mp4',
                 height=576, vcodec='avc1', acodec='none'),
            dict(format_id='audio', url='https://example.com/audio.m3u8', ext='mp4',
                 vcodec='none', abr=64),
        ]
        self.assertEqual([s.format_id for s in self.select(formats)], ['video', 'audio'])
        self.assertEqual([s.format_id for s in self.select(formats, output_mode='audio')], ['audio'])

    def test_non_media_and_drm_formats_are_never_selected(self):
        formats = [
            dict(format_id='storyboard', url='https://example.com/story', ext='mhtml', height=1080),
            dict(format_id='drm', url='https://example.com/drm.mp4', ext='mp4',
                 height=1080, vcodec='avc1', acodec='aac', has_drm=True),
        ]
        self.assertEqual(self.select(formats), ())

    def test_explicitly_silent_video_stays_video_only(self):
        streams = self.select([dict(format_id='silent', url='https://example.com/silent.mp4',
                                   ext='mp4', height=720, vcodec='avc1', acodec='none')])
        self.assertEqual([s.format_id for s in streams], ['silent'])
        self.assertTrue(streams[0].only_video)


if __name__ == '__main__':
    unittest.main()
