"""Single-pass configured trimming with real media and recoverable failures."""
from dataclasses import asdict
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import download_engine
from errors import MediaOperationError
from media_processing import ConfiguredOutput
from media_sources import SourcePreparer
from task_manager import TaskManager, TaskOptions
from errors import DownloadCancelled, InsufficientDiskSpace
from process_utils import NO_WINDOW


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
class ConfiguredTrimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.root = Path(cls.fixtures.name)
        cls.video = cls.root / "video.mp4"
        cls.audio = cls.root / "audio.wav"
        cls.dash_audio = cls.root / "dash.m4a"
        cls.vp8_video = cls.root / 'vp8.webm'
        cls.low_fps_video = cls.root / 'low-fps.mp4'
        cls.ffmpeg = shutil.which("ffmpeg")
        for args, output in (
            (["-f", "lavfi", "-i", "testsrc2=s=128x96:r=10:d=4", "-c:v", "libx264",
              "-threads", "2", "-g", "10", "-pix_fmt", "yuv420p"], cls.video),
            (["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
              "-c:a", "pcm_s16le"], cls.audio),
            (["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
              "-c:a", "aac", "-movflags", "dash+frag_keyframe+empty_moov",
              "-brand", "dash"], cls.dash_audio),
            (['-f', 'lavfi', '-i', 'testsrc2=s=128x96:r=25:d=4',
              '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
              '-c:v', 'libvpx', '-threads', '2', '-g', '75', '-c:a', 'libopus'], cls.vp8_video),
            (['-f', 'lavfi', '-i', 'testsrc2=s=128x96:r=1:d=4',
              '-c:v', 'libx264', '-threads', '2', '-g', '4'], cls.low_fps_video),
        ):
            subprocess.run([cls.ffmpeg, "-y", *args, str(output)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **NO_WINDOW)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.manager = TaskManager()
        self.engine = self.manager.engine
        self.addCleanup(self.manager.close)

    def prepare(self, *, inputs=None, **profile):
        options = TaskOptions(folder=str(self.folder), output_mode=profile.pop("output_mode", "audio"), **profile)
        tid = self.manager.add_urls(["https://example.com/trim"], options)[0]
        self.manager.tid_to_workerid[tid] = 1
        self.manager.update_metadata(tid, duration=4)
        private = self.folder / "private"
        private.mkdir()
        paths = []
        for index, source in enumerate(inputs or (self.audio,)):
            target = private / f"source{index}{source.suffix}"
            shutil.copyfile(source, target)
            paths.append(target)
        sources = SourcePreparer(self.engine).inspect_sources(paths, 4)
        configured = ConfiguredOutput(self.engine)
        configured.sources.prepare = lambda *args: sources
        return configured, tid, asdict(options), sources, private

    def process(self, configured, tid, task, sources, private):
        return Path(configured.process(tid, 1, "offline", SimpleNamespace(duration=4),
                                       task, str(private), "Output"))

    def duration(self, path):
        return self.engine._ffprobe_duration(str(path), self.engine.ffprobe)

    def test_audio_conversion_cuts_once_and_verifies_the_final_codec(self):
        args = self.prepare(audio_codec="mp3", trim_start="1", trim_end="2")
        with patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        self.assertEqual(runner.call_count, 1)
        self.assertAlmostEqual(runner.call_args.kwargs["duration"], 1)
        self.assertAlmostEqual(self.duration(output), 1, delta=.1)
        self.assertEqual(self.engine._ffprobe_media(str(output))["streams"][0]["codec_name"], "mp3")
        self.assertTrue(all(path.exists() for path in args[3].paths))
        self.assertFalse(self.manager.get_task(args[1]).get("warnings"))

    def test_automatic_original_m4a_cut_accepts_remuxed_brand_without_encoding(self):
        args = self.prepare(inputs=(self.dash_audio,), trim_start='1', trim_end='2')
        sources = args[3]
        self.assertEqual(sources.major_brands, ('dash',))
        with patch.object(self.engine, 'available_encoders', side_effect=AssertionError('copy needs no encoder')), \
                patch.object(self.engine, '_run_ffmpeg', wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        self.assertEqual(output.suffix, '.m4a')
        self.assertEqual(runner.call_count, 1)
        command = runner.call_args.args[2]
        self.assertEqual(command[command.index('-c:a') + 1], 'copy')
        probe = self.engine._ffprobe_media(str(output))
        self.assertEqual(probe['streams'][0]['codec_name'], 'aac')
        self.assertNotEqual(probe['format']['tags']['major_brand'].strip().lower(), 'dash')
        self.assertAlmostEqual(float(probe['format']['duration']), 1, delta=.1)
        self.assertTrue(sources.paths[0].exists())
        self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_automatic_original_m4a_without_cut_keeps_source_bytes(self):
        args = self.prepare(inputs=(self.dash_audio,))
        original = args[3].paths[0].read_bytes()
        with patch.object(self.engine, '_run_ffmpeg', side_effect=AssertionError('unchanged file needs no remux')):
            output = self.process(*args)
        self.assertEqual(output.read_bytes(), original)

    def test_original_vp8_cut_preserves_codecs_and_respects_the_requested_range(self):
        args = self.prepare(inputs=(self.vp8_video,), output_mode='video',
                            trim_start='1.23', trim_end='2.57')
        for quality in ('high', 'balanced', 'small'):
            with self.subTest(quality=quality):
                task = {**args[2], 'video_quality': quality}
                with patch.object(self.engine, '_run_ffmpeg', wraps=self.engine._run_ffmpeg) as runner:
                    output = self.process(args[0], args[1], task, *args[3:])
                self.assertEqual(runner.call_count, 1)
                command = runner.call_args.args[2]
                self.assertEqual(command[command.index('-c:v') + 1], 'libvpx')
                self.assertEqual(command[command.index('-c:a') + 1], 'copy')
                self.assertEqual(output.suffix, '.webm')
                probe = self.engine._ffprobe_media(str(output))
                self.assertEqual([s['codec_name'] for s in probe['streams']], ['vp8', 'opus'])
                self.assertAlmostEqual(float(probe['format']['duration']), 1.34, delta=.1)
                self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_original_theora_cut_preserves_codecs_and_frame_boundaries(self):
        if not {'libtheora', 'libvorbis'} <= self.engine.available_encoders():
            self.skipTest('libtheora/libvorbis required')
        source = self.folder / 'theora.ogv'
        ffmpeg = self.engine.ffmpeg
        subprocess.run([ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=128x96:r=25:d=4',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
            '-c:v', 'libtheora', '-q:v', '8', '-c:a', 'libvorbis', '-threads', '2', str(source)],
            check=True, stderr=subprocess.PIPE, **NO_WINDOW)
        args = self.prepare(inputs=(source,), output_mode='video', trim_start='1.23', trim_end='2.57')
        for quality in ('high', 'balanced', 'small'):
            with self.subTest(quality=quality):
                task = {**args[2], 'video_quality': quality}
                with patch.object(self.engine, '_run_ffmpeg', wraps=self.engine._run_ffmpeg) as runner:
                    output = self.process(args[0], args[1], task, *args[3:])
                self.assertEqual(runner.call_count, 1)
                command = runner.call_args.args[2]
                self.assertEqual(command[command.index('-c:v') + 1], 'libtheora')
                self.assertEqual(command[command.index('-c:a') + 1], 'copy')
                probe = self.engine._ffprobe_media(str(output))
                self.assertEqual([s['codec_name'] for s in probe['streams']], ['theora', 'vorbis'])
                self.assertEqual(output.suffix, '.mkv')
                self.assertAlmostEqual(float(probe['format']['duration']), 1.34, delta=.1)
                def frame(path, timestamp):
                    return subprocess.check_output([ffmpeg, '-v', 'error', '-xerror', '-i', str(path),
                        '-ss', str(timestamp), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], **NO_WINDOW)
                for output_time, source_time in ((0, 1.24), (1.28, 2.52)):
                    actual, expected = frame(output, output_time), frame(source, source_time)
                    self.assertEqual(len(actual), 128 * 96 * 3)
                    self.assertEqual(len(actual), len(expected))
                    self.assertLess(sum(abs(a - b) for a, b in zip(actual, expected)) / len(actual), 8)
                self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_unknown_source_duration_and_final_cut_need_only_two_probe_processes(self):
        args = self.prepare(audio_codec="mp3", trim_start="1", trim_end="2")
        configured, _, _, sources, _ = args
        configured.sources.prepare = lambda *unused: configured.sources.inspect_sources(sources.paths, 0)
        with patch('engine_conversion.run_cmd_capture', wraps=download_engine.run_cmd_capture) as run, \
                patch.object(self.engine, "_ffprobe_duration", side_effect=AssertionError("separate duration query")):
            output = self.process(*args)
        probes = [call.args[0] for call in run.call_args_list if call.args[0][0] == self.engine.ffprobe]
        self.assertEqual(len(probes), 2)
        self.assertEqual(Path(probes[0][-1]), sources.paths[0])
        self.assertEqual(Path(probes[1][-1]), output)
        self.assertAlmostEqual(self.duration(output), 1, delta=.1)

    def test_start_only_and_end_only_cuts_use_the_requested_interval(self):
        args = self.prepare(audio_codec="mp3", trim_start="3")
        output = self.process(*args)
        self.assertAlmostEqual(self.duration(output), 1, delta=.1)
        task = {**args[2], "trim_start": "", "trim_end": "0.75"}
        output = self.process(args[0], args[1], task, args[3], args[4])
        self.assertAlmostEqual(self.duration(output), .75, delta=.1)

    def test_original_audio_is_cut_with_stream_copy_without_encoder_probe(self):
        args = self.prepare(trim_start="1", trim_end="2")
        with patch.object(self.engine, "available_encoders", side_effect=AssertionError("copy needs no encoder")), \
                patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        self.assertEqual(runner.call_count, 1)
        cmd = runner.call_args.args[2]
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "copy")
        self.assertAlmostEqual(self.duration(output), 1, delta=.05)
        self.assertTrue(args[3].paths[0].exists())

    def test_separate_inputs_seek_together_with_exact_video_and_audio_conversion(self):
        args = self.prepare(inputs=(self.video, self.audio), output_mode="video", container="mp4",
                            audio_codec="aac", trim_start="1", trim_end="2")
        with patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        self.assertEqual(runner.call_count, 1)
        cmd = runner.call_args.args[2]
        for index, value in enumerate(cmd):
            if value == "-i":
                self.assertEqual(cmd[index - 2:index], ["-ss", "1.0"])
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertAlmostEqual(self.duration(output), 1, delta=.3)
        probe = self.engine._ffprobe_media(str(output))
        self.assertEqual([s["codec_name"] for s in probe["streams"]], ["h264", "aac"])

    def test_failed_cut_never_saves_uncut_output(self):
        args = self.prepare(audio_codec="mp3", trim_start="1", trim_end="2")
        original = self.engine._run_ffmpeg
        commands = []
        def fail_cut(tid, worker, cmd, **kwargs):
            commands.append(cmd)
            if "-t" in cmd:
                Path(cmd[-1]).write_bytes(b"partial")
                raise MediaOperationError("cut failed")
            return original(tid, worker, cmd, **kwargs)
        with patch.object(self.engine, "_run_ffmpeg", side_effect=fail_cut):
            with self.assertRaisesRegex(MediaOperationError, 'cut failed'):
                self.process(*args)
        self.assertEqual(len(commands), 1)
        self.assertTrue(args[3].paths[0].exists())
        self.assertFalse(list(args[4].glob('Output*')))
        self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_video_is_encoded_only_for_the_cut_range(self):
        args = self.prepare(inputs=(self.video,), output_mode="video", container="webm",
                            video_codec="vp9", audio_codec="none", trim_start="1", trim_end="2")
        with patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(runner.call_args.kwargs["duration"], 1)
        self.assertAlmostEqual(self.duration(output), 1, delta=.15)
        self.assertEqual(self.engine._ffprobe_media(str(output))["streams"][0]["codec_name"], "vp9")

    def test_explicit_matching_video_codec_reencodes_for_an_exact_cut(self):
        args = self.prepare(inputs=(self.video,), output_mode='video', container='mp4',
                            video_codec='h264', audio_codec='none', trim_start='0.25', trim_end='1.25')
        with patch.object(self.engine, '_run_ffmpeg', wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        cmd = runner.call_args.args[2]
        self.assertEqual(cmd[cmd.index('-c:v') + 1], 'libx264')
        self.assertAlmostEqual(self.duration(output), 1, delta=.1)
        self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_source_codec_video_cut_has_exact_first_and_last_frames(self):
        args = self.prepare(inputs=(self.video,), output_mode='video', container='mp4',
                            audio_codec='none', trim_start='0.25', trim_end='1.25')
        with patch.object(self.engine, '_run_ffmpeg', wraps=self.engine._run_ffmpeg) as runner:
            output = self.process(*args)
        cmd = runner.call_args.args[2]
        self.assertEqual(cmd[cmd.index('-c:v')+1], 'libx264')
        self.assertAlmostEqual(self.duration(output), 1, delta=.05)
        def frame(path, timestamp):
            return subprocess.check_output([self.ffmpeg,'-v','error','-ss',str(timestamp),'-i',str(path),
                '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'],**NO_WINDOW)
        for output_time, source_time in ((0,.3),(.9,1.2)):
            actual, expected = frame(output,output_time), frame(self.video,source_time)
            self.assertEqual(len(actual),len(expected))
            self.assertLess(sum(abs(a-b) for a,b in zip(actual,expected))/len(actual),5)
        self.assertFalse(self.manager.get_task(args[1]).get('warnings'))

    def test_low_fps_fractional_cut_allows_frame_rounding_and_still_removes_overlong_output(self):
        args = self.prepare(inputs=(self.low_fps_video,), output_mode='video', audio_codec='none',
                            trim_start='1.2', trim_end='2.8')
        output = self.process(*args)
        probe = self.engine._ffprobe_media(str(output))
        self.assertEqual(probe['streams'][0]['avg_frame_rate'], '1/1')
        self.assertAlmostEqual(float(probe['format']['duration']), 1, delta=.05)
        # Only the frame at source second 2 lies inside [1.2, 2.8]. Resetting
        # timestamps before filtering must not admit the frame at second 3.
        raw = subprocess.check_output([self.ffmpeg, '-v', 'error', '-i', str(output),
            '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], **NO_WINDOW)
        reference = subprocess.check_output([self.ffmpeg, '-v', 'error', '-ss', '2',
            '-i', str(self.low_fps_video), '-frames:v', '1', '-f', 'rawvideo',
            '-pix_fmt', 'rgb24', '-'], **NO_WINDOW)
        self.assertEqual(len(raw), len(reference))
        self.assertLess(sum(abs(a - b) for a, b in zip(raw, reference)) / len(reference), 5)
        self.assertFalse(self.manager.get_task(args[1]).get('warnings'))
        original_probe = self.engine._ffprobe_media
        def overlong(path, **kwargs):
            result = original_probe(path, **kwargs)
            result['format']['duration'] = '4'
            return result
        with patch.object(self.engine, '_ffprobe_media', side_effect=overlong):
            with self.assertRaisesRegex(MediaOperationError, 'does not match'):
                self.process(*args)
        self.assertEqual(list(args[4].glob('Output*')), [output])

    def test_invalid_cut_codec_is_rejected_without_saving_full_output(self):
        args = self.prepare(audio_codec="mp3", trim_end="1")
        original_probe = self.engine._ffprobe_media
        calls = []
        def wrong_first(path, **kwargs):
            probe = original_probe(path, **kwargs)
            calls.append(path)
            if len(calls) == 1:
                probe["streams"][0]["codec_name"] = "aac"
            return probe
        with patch.object(self.engine, "_ffprobe_media", side_effect=wrong_first), \
                patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            with self.assertRaises(MediaOperationError):
                self.process(*args)
        self.assertEqual(runner.call_count, 1)
        self.assertFalse(list(args[4].glob('Output*')))

    def test_invalid_cut_duration_or_start_never_saves_uncut_output(self):
        args = self.prepare(audio_codec="mp3", trim_start="1", trim_end="2")
        original_media = self.engine._ffprobe_media
        calls = []
        def empty_first(path, **kwargs):
            probe = original_media(path, **kwargs)
            calls.append(path)
            if len(calls) == 1:
                probe["format"]["duration"] = "0"
            return probe
        with patch.object(self.engine, "_ffprobe_media", side_effect=empty_first), \
                patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            with self.assertRaises(MediaOperationError):
                self.process(*args)
        self.assertEqual(runner.call_count, 1)
        self.assertFalse(list(args[4].glob('Output*')))
        task = {**args[2], "trim_start": "10", "trim_end": "12"}
        with patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            with self.assertRaises(MediaOperationError):
                self.process(args[0], args[1], task, args[3], args[4])
        runner.assert_not_called()

    def test_longer_than_requested_cut_is_rejected_and_removed(self):
        args = self.prepare(audio_codec='mp3',trim_start='1',trim_end='2')
        probe = self.engine._ffprobe_media
        def too_long(path, **kwargs):
            result = probe(path, **kwargs)
            result['format']['duration'] = '3'
            return result
        with patch.object(self.engine,'_ffprobe_media',side_effect=too_long):
            with self.assertRaisesRegex(MediaOperationError,'does not match the requested time range'):
                self.process(*args)
        self.assertFalse(list(args[4].glob('Output*')))

    def test_cancel_and_disk_exhaustion_never_start_full_output_fallback(self):
        args = self.prepare(audio_codec="mp3", trim_end="1")
        for error in (DownloadCancelled(), InsufficientDiskSpace("disk full")):
            with self.subTest(error=type(error).__name__), \
                    patch.object(self.engine, "_run_ffmpeg", side_effect=error) as runner:
                with self.assertRaises(type(error)):
                    self.process(*args)
                self.assertEqual(runner.call_count, 1)
        self.assertFalse(self.manager.get_task(args[1]).get("warnings"))

    def test_engine_publishes_the_cut_without_trimming_it_twice(self):
        args = self.prepare(audio_codec="mp3", trim_start="1", trim_end="2")
        _, tid, _, sources, _ = args
        info = SimpleNamespace(title="Published", duration=4, thumbnail_url=None)
        with patch('engine_metadata.fetch_ytinfo_with_retry', return_value=info), \
                patch.object(SourcePreparer, "prepare", return_value=sources), \
                patch.object(self.engine, "_maybe_trim", side_effect=AssertionError("already cut")), \
                patch.object(self.engine, "_run_ffmpeg", wraps=self.engine._run_ffmpeg) as runner:
            self.manager._process_task((tid, "https://example.com/trim"), 1)
        task = self.manager.get_task(tid)
        self.assertTrue(task["status"].startswith("Completed"), task["status"])
        self.assertEqual(task["progress"], 100)
        self.assertEqual(runner.call_count, 1)
        self.assertAlmostEqual(self.duration(task["output_path"]), 1, delta=.1)


if __name__ == "__main__":
    unittest.main()
