"""Cut validation allows frame rounding without accepting arbitrary duration drift."""
import unittest

from errors import MediaOperationError
from media_processing import ConfiguredOutput


class CutDurationValidationTests(unittest.TestCase):
    def probe(self, duration, **video):
        return {'format': {'duration': str(duration)},
                'streams': [{'codec_type': 'video', **video}]}

    def test_low_fps_rounding_within_one_frame_is_accepted(self):
        for rate, duration in (('1/1', 2), ('2/1', 1.5), ('1/2', 2)):
            with self.subTest(rate=rate):
                ConfiguredOutput.verify_cut_duration(self.probe(duration, avg_frame_rate=rate), 1.2, 2.8)

    def test_low_fps_does_not_allow_more_than_one_frame_of_drift(self):
        for duration in (.5, 3):
            with self.subTest(duration=duration):
                with self.assertRaisesRegex(MediaOperationError, 'does not match'):
                    ConfiguredOutput.verify_cut_duration(self.probe(duration, avg_frame_rate='1/1'), 1.2, 2.8)

    def test_normal_fps_and_audio_keep_the_existing_strict_limit(self):
        for stream in ({'codec_type': 'video', 'avg_frame_rate': '25/1'},
                       {'codec_type': 'audio', 'avg_frame_rate': '1/1'},
                       {'codec_type': 'video', 'avg_frame_rate': '1/1', 'disposition': {'attached_pic': 1}}):
            with self.subTest(stream=stream):
                with self.assertRaisesRegex(MediaOperationError, 'does not match'):
                    ConfiguredOutput.verify_cut_duration({'format': {'duration': '2'}, 'streams': [stream]}, 1.2, 2.8)

    def test_invalid_rates_never_relax_the_limit(self):
        for rate in (None, '', '0/0', '1/0', '-1/1', '1/-1', 'NaN', 'inf', 'inf/1', '1/inf',
                     '1e-999', [], {}, 'unknown'):
            with self.subTest(rate=rate):
                with self.assertRaisesRegex(MediaOperationError, 'does not match'):
                    ConfiguredOutput.verify_cut_duration(self.probe(2, avg_frame_rate=rate), 1.2, 2.8)

    def test_missing_average_rate_falls_back_to_the_reported_frame_rate(self):
        ConfiguredOutput.verify_cut_duration(self.probe(2, avg_frame_rate='0/0', r_frame_rate='1/1'), 1.2, 2.8)

    def test_nonpositive_or_nonfinite_output_is_always_rejected(self):
        for duration in (0, -1, 'NaN', 'inf'):
            with self.subTest(duration=duration):
                with self.assertRaisesRegex(MediaOperationError, 'positive finite duration'):
                    ConfiguredOutput.verify_cut_duration(self.probe(duration, avg_frame_rate='1/1'), 1.2, 2.8)
