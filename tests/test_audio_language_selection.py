"""Automatic queue downloads keep original audio ahead of dubbed track quality."""
from dataclasses import asdict
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import wave

from engine_metadata import YTInfo
from media_sources import SourcePreparer
from task_types import TaskOptions
from task_manager import TaskManager
from task_state import TaskState
from runtime_tools import which_executable
from process_utils import NO_WINDOW


def audio(identifier, language, preference, bitrate, codec='aac'):
    return dict(format_id=identifier, url='https://example.com/'+identifier+'.m4a', ext='m4a',
                vcodec='none', acodec=codec, language=language,
                language_preference=preference, abr=bitrate, protocol='https')


def video(identifier='video', height=720, language=None, preference=0):
    return dict(format_id=identifier, url='https://example.com/'+identifier+'.mp4', ext='mp4',
                vcodec='h264', acodec='aac' if language else 'none', height=height,
                language=language, language_preference=preference, protocol='https')


class AudioLanguageSelectionTests(unittest.TestCase):
    def select(self, formats, *, language='tr', **changes):
        info=YTInfo('https://example.com/watch',dict(id='sample',title='Audio',language=language,formats=formats))
        options=TaskOptions(folder='.',**changes)
        return SourcePreparer.select_sources(info,asdict(options))

    def test_normal_video_queue_prefers_original_audio_over_equal_or_higher_bitrate_dub(self):
        for bitrate in (128,320):
            with self.subTest(dub_bitrate=bitrate):
                streams=self.select([video(),audio('english','en-US',-1,bitrate),audio('original','tr',10,128)])
                self.assertEqual([s.format_id for s in streams],['video','original'])

    def test_codec_preference_never_switches_to_another_audio_language(self):
        streams=self.select([video(),audio('dub-mp3','en',-1,320,'mp3'),audio('original-opus','tr',10,96,'opus')],
                            audio_codec='mp3')
        self.assertEqual(streams[1].format_id,'original-opus')

    def test_audio_only_queue_uses_the_original_language_too(self):
        streams=self.select([audio('dub','en',-1,320),audio('original','tr',10,64)],output_mode='audio')
        self.assertEqual(streams[0].format_id,'original')

    def test_original_english_is_not_replaced_with_a_turkish_dub(self):
        streams=self.select([video(),audio('turkish','tr',-1,320),audio('english-original','en',10,64)],language='en')
        self.assertEqual(streams[1].format_id,'english-original')

    def test_metadata_language_breaks_ties_without_hardcoding_a_language(self):
        streams=self.select([video(),audio('dub','en',None,320),audio('original','tr',None,64)])
        self.assertEqual(streams[1].format_id,'original')

    def test_without_language_metadata_audio_quality_still_decides(self):
        streams=self.select([video(),audio('low',None,None,64),audio('high',None,None,128)],language=None)
        self.assertEqual(streams[1].format_id,'high')

    def test_dubbed_combined_video_does_not_override_original_separate_audio(self):
        streams=self.select([video('combined',language='en',preference=-1),video(),audio('original','tr',10,128)])
        self.assertEqual([s.format_id for s in streams],['video','original'])

    def test_combined_dub_can_supply_picture_with_original_audio_from_another_source(self):
        streams=self.select([video('combined',language='en',preference=-1),audio('original','tr',10,128)])
        self.assertEqual([s.format_id for s in streams],['combined','original'])

    def test_original_combined_source_wins_when_original_separate_audio_is_unavailable(self):
        streams=self.select([video('dub',height=1080,language='en',preference=-1),
                             video('original',height=720,language='tr',preference=10),video(height=1080)])
        self.assertEqual([s.format_id for s in streams],['original'])

    def test_manual_audio_choice_remains_explicit(self):
        streams=self.select([video(),audio('dub','en',-1,320),audio('original','tr',10,128)],
                            source_selection='manual',source_video_id='video',source_audio_id='dub')
        self.assertEqual(streams[1].format_id,'dub')


@unittest.skipUnless(which_executable(['ffmpeg']) and which_executable(['ffprobe']), 'media tools required')
class AutomaticQueueAudioTests(unittest.TestCase):
    def test_plain_queue_download_preserves_original_sound_instead_of_dubbed_combined_audio(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary)
            ffmpeg=which_executable(['ffmpeg'])
            combined=base/'dub.mp4'
            original=base/'original.wav'
            subprocess.run([ffmpeg,'-y','-loglevel','error','-f','lavfi','-i','testsrc2=s=128x96:r=10:d=1',
                            '-f','lavfi','-i','sine=frequency=880:duration=1','-c:v','libx264','-threads','2',
                            '-c:a','aac',str(combined)],check=True,timeout=30,**NO_WINDOW)
            subprocess.run([ffmpeg,'-y','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=1',
                            '-c:a','pcm_s16le',str(original)],check=True,timeout=30,**NO_WINDOW)
            with wave.open(str(original),'rb') as reader:
                expected=reader.readframes(reader.getnframes())
            requested=[]
            class Handler(SimpleHTTPRequestHandler):
                def do_GET(self):
                    requested.append(self.path)
                    super().do_GET()
                def log_message(self,*args):
                    pass
            server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,directory=str(base)))
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                raw=dict(id='audio-test',title='Automatic audio',duration=1,language='tr',formats=[
                    dict(video('combined',language='en',preference=-1),url=url+'/dub.mp4',height=96,
                         protocol='http',filesize=combined.stat().st_size,abr=320),
                    dict(audio('original','tr',10,128,'pcm_s16le'),url=url+'/original.wav',ext='wav',
                         protocol='http',filesize=original.stat().st_size)])
                output=base/'output'
                output.mkdir()
                manager=TaskManager()
                try:
                    tid=manager.add_urls([url+'/watch'],TaskOptions(folder=str(output),proxy_mode='direct'),
                                         resolved_info={url+'/watch':raw})[0]
                    manager._process_task((tid,url+'/watch'),1)
                    task=manager.get_task(tid)
                    self.assertEqual(task['state'],TaskState.COMPLETED,task['status'])
                    self.assertIn('/original.wav',requested)
                    decoded=subprocess.check_output([ffmpeg,'-v','error','-i',task['output_path'],
                        '-map','0:a:0','-f','s16le','-acodec','pcm_s16le','-'],**NO_WINDOW)
                    self.assertEqual(decoded,expected)
                finally:
                    manager.close()
            finally:
                server.shutdown()
                thread.join(2)
                server.server_close()
