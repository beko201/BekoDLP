"""Source selection, managed downloads and inspection of actual downloaded media."""
from pathlib import Path
from dataclasses import replace
import math
import os
import re
import traceback

from media_options import canonical_codec, resolution_height
from media_plan import MediaSources, SourceStream, read_bit_depth
from media_probe import probe_duration
from errors import DownloadCancelled
from download_support import _check_cancelled, _network_options
from file_utils import safe_filesize
from errors import MediaOperationError
from source_formats import selected_sources, source_file_available, SOURCE_FILE_UNAVAILABLE


MAX_EBML_HEADER_BYTES = 64 * 1024
MAX_MP4_ATOMS = 1024


def read_mp4_faststart(path):
    """Check moov-before-mdat using bounded atom headers and seeks, never payload reads."""
    try:
        with open(path, "rb") as stream:
            file_size = os.fstat(stream.fileno()).st_size
            offset = 0
            moov = False
            for _ in range(MAX_MP4_ATOMS):
                stream.seek(offset)
                header = stream.read(8)
                if len(header) != 8:
                    return False
                size, kind = int.from_bytes(header[:4], "big"), header[4:]
                header_size = 8
                if size == 1:
                    extended = stream.read(8)
                    if len(extended) != 8:
                        return False
                    size = int.from_bytes(extended, "big")
                    header_size = 16
                elif size == 0:
                    size = file_size - offset
                if size < header_size or offset + size > file_size:
                    return False
                if kind == b"mdat":
                    return moov
                if kind == b"moov":
                    if moov:
                        return False
                    moov = True
                offset += size
    except OSError:
        pass
    return False


def _ebml_vint(data, offset, *, element_id=False):
    if offset >= len(data) or data[offset] == 0:
        raise ValueError("Missing or invalid EBML variable-length integer.")
    first = data[offset]
    width = 8 - first.bit_length() + 1
    if width > (4 if element_id else 8) or offset + width > len(data):
        raise ValueError("Invalid or truncated EBML variable-length integer.")
    value = int.from_bytes(data[offset:offset + width], "big")
    if not element_id:
        value &= (1 << (7 * width)) - 1
        if value == (1 << (7 * width)) - 1:
            raise ValueError("Unknown-sized elements cannot identify the EBML header.")
    return value, offset + width


def parse_ebml_doctype(data):
    """Inspect only the bounded EBML header, not payload strings or the media body."""
    if data[:4] != b"\x1a\x45\xdf\xa3":
        raise ValueError("Missing EBML header.")
    size, offset = _ebml_vint(data, 4)
    if size > MAX_EBML_HEADER_BYTES:
        raise ValueError("EBML header exceeds the inspection limit.")
    end = offset + size
    if end > len(data):
        raise ValueError("Truncated EBML header.")
    header = data[:end]
    doctype = None
    while offset < end:
        element_id, offset = _ebml_vint(header, offset, element_id=True)
        size, offset = _ebml_vint(header, offset)
        if offset + size > end:
            raise ValueError("EBML element extends beyond its header.")
        if element_id == 0x4282:
            if doctype is not None:
                raise ValueError("Duplicate EBML DocType.")
            doctype = header[offset:offset + size].rstrip(b"\x00").decode("ascii")
            if not doctype:
                raise ValueError("Empty EBML DocType.")
        offset += size
    if doctype is None:
        raise ValueError("Missing EBML DocType.")
    return doctype


def read_ebml_doctype(path):
    """Read enough for the header plus its maximum 12-byte ID/size prefix."""
    try:
        with open(path, "rb") as stream:
            return parse_ebml_doctype(stream.read(MAX_EBML_HEADER_BYTES + 12))
    except (OSError, ValueError) as error:
        raise MediaOperationError(f"EBML DocType could not be verified: {error}") from error


class SourcePreparer:
    def __init__(self, engine):
        self.engine = engine
        self.manager = engine.manager

    def prepare(self, tid, worker, url, info, task, folder):
        selection = self.select_sources(info, task)
        section = task.get('trim_download_mode', 'full') == 'section' and bool(task.get('trim_start') or task.get('trim_end'))
        if section:
            from section_download import download_section
            paths = download_section(self, tid, worker, url, info, selection, task, folder)
        else:
            paths = self.download_sources(tid, worker, url, info, selection, task, folder)
        if self.manager.is_cancelled(tid):
            raise DownloadCancelled()
        sources = self.inspect_sources(paths, info.duration)
        if section:
            probe = self.engine._ffprobe_media(paths[0])
            origin = float(probe['format'].get('start_time') or 0)
            from time_utils import validate_trim_range
            start, end = validate_trim_range(task.get('trim_start', ''), task.get('trim_end', ''))
            if not math.isfinite(origin) or origin < -.1 or origin > (start or 0) + .1:
                raise MediaOperationError('The section timeline could not be verified. Select full download and trim.')
            if end is not None and info.duration:
                end = min(end, info.duration)
            # Providers such as YouTube round the full duration up to a second.
            # Only a cut reaching that advertised EOF gets the rounding allowance.
            rounded_eof = (end is not None and info.duration and end == info.duration
                           and float(info.duration).is_integer())
            tolerance = 1.0 if rounded_eof else .25
            if end is not None and sources.duration and origin + sources.duration < end - tolerance:
                raise MediaOperationError('The downloaded section ended before the requested end time.')
            sources = replace(sources, timeline_origin=origin, section_downloaded=True)
        if sources.duration and sources.duration != info.duration:
            info.duration = sources.duration
            self.manager.update_metadata(tid, duration=info.duration)
        return sources

    @staticmethod
    def select_sources(info, task):
        explicit = selected_sources(info, task) if task.get('source_selection', 'auto') == 'manual' else None
        if explicit is not None:
            return explicit
        if task.get('output_handling') == 'source':
            raw = info._media_info.info
            allowed = {fmt['format_id'] for fmt in raw.get('formats', []) if source_file_available(fmt)}
            candidates = [stream for stream in info.progressive_formats(max_height=resolution_height(task['quality']))
                          if stream.format_id in allowed]
            if raw.get('is_live') or not candidates:
                raise MediaOperationError(SOURCE_FILE_UNAVAILABLE)
            return (candidates[0],)
        want_video, want_audio = task.get("video_codec", "original"), task.get("audio_codec", "original")
        audio_sources = info.audio_only_formats()
        if task["output_mode"] == "audio":
            stream = SourcePreparer._prefer([*audio_sources, *info.progressive_formats()], want_audio, "audio_codec")
            return (stream,) if stream else ()
        height = resolution_height(task["quality"])
        progressive = info.progressive_formats(max_height=height)
        videos = info.video_only_formats(max_height=height)
        preferred_complete = {id(stream) for stream in progressive}
        if want_audio != 'none':
            preferred = SourcePreparer._preferred_audio([*audio_sources, *progressive])
            preferred_ids = {id(stream) for stream in preferred}
            audio_sources = [stream for stream in audio_sources if id(stream) in preferred_ids]
            preferred_complete = {id(stream) for stream in progressive if id(stream) in preferred_ids}
            original_progressive = [stream for stream in progressive if id(stream) in preferred_complete]
            if original_progressive:
                progressive = original_progressive
            elif videos:
                progressive = []
            if preferred and not audio_sources:
                # The original audio exists only in a combined source. Keep it
                # rather than selecting a higher-resolution dubbed alternative.
                videos = []
        def quality(stream):
            return getattr(stream, 'quality_height', stream.height)
        best = max((quality(s) for s in progressive + videos), default=None)
        progressive = [s for s in progressive if quality(s) == best]
        videos = [s for s in videos if quality(s) == best]
        candidates = progressive + videos
        if want_video != "original":
            matching = [s for s in candidates if canonical_codec(s.video_codec) == want_video]
            candidates = matching or candidates
        complete = next((s for s in candidates if s.is_progressive and id(s) in preferred_complete and want_audio != "none"
                         and (want_audio == "original" or canonical_codec(s.audio_codec) == want_audio)), None)
        video = complete or next((s for s in candidates if s.only_video), None) or next(iter(candidates), None)
        if video is None:
            return ()
        if want_audio != "none" and (video.only_video or id(video) not in preferred_complete):
            audio = SourcePreparer._prefer(audio_sources, want_audio, "audio_codec")
            if audio:
                return video, audio
        return (video,)

    def download_sources(self, tid, worker, url, info, selection, task, folder):
        if not selection:
            return (self._selector(tid, worker, url, info, task, folder),)
        source_bytes = sum(safe_filesize(stream) for stream in selection)
        if task['output_mode'] == 'audio' and task['audio_codec'] == 'mp3':
            output_bytes = self.engine._estimate_mp3_bytes(tid, source_bytes)
        else:
            encode_video = task['output_mode'] == 'video' and task['video_codec'] != 'original' and any(
                not stream.only_audio and canonical_codec(stream.video_codec) != task['video_codec']
                for stream in selection)
            output_bytes = source_bytes * (4 if encode_video else 1.1)
        self.engine._check_disk_space(folder, source_bytes, output_bytes=output_bytes)
        if len(selection) == 2:
            video, audio = selection
            self.engine._check_disk_space(folder, safe_filesize(video) + safe_filesize(audio))
            return tuple(self.engine._download_streams_parallel(
                tid, url, video, audio, "video." + self._extension(video.ext),
                "audio." + self._extension(audio.ext), folder=folder))
        stream = selection[0]
        self.engine._check_disk_space(folder, safe_filesize(stream))
        return (self.engine._download_format(
            tid, "audio" if task["output_mode"] == "audio" else "video", url, stream,
            "source." + self._extension(stream.ext), folder=folder),)

    def inspect_sources(self, paths, duration):
        probes = [self.engine._ffprobe_media(str(path)) for path in paths]
        if len(probes) == 2 and not any(stream.get('codec_type') == 'audio' for stream in probes[1]['streams']):
            raise MediaOperationError('The selected audio source contains no audio stream.')
        duration = probe_duration(probes[0]) or duration or 0
        streams = tuple(SourceStream(
            input_number, stream["index"], stream.get("codec_type", ""), canonical_codec(stream.get("codec_name")),
            read_bit_depth(stream), self._positive_int(stream.get("sample_rate")),
            self._positive_int(stream.get("channels")))
            for input_number, probe in enumerate(probes) for stream in probe["streams"]
            if not (len(paths) == 2 and input_number == 0 and stream.get('codec_type') == 'audio'))
        names = tuple(probe["format"].get("format_name", "") for probe in probes)
        doctype, faststart = None, False
        # Only a single video input can bypass processing. Missing optional
        # evidence conservatively keeps the normal remux/conversion path.
        if len(paths) == 1 and any(stream.kind == "video" for stream in streams):
            if {"matroska", "webm"}.intersection(names[0].split(",")):
                try:
                    doctype = read_ebml_doctype(paths[0])
                except MediaOperationError:
                    pass
            if "mp4" in names[0].split(","):
                faststart = read_mp4_faststart(paths[0])
        return MediaSources(tuple(Path(path) for path in paths), streams, duration,
                            names,
                            tuple((probe["format"].get("tags", {}).get("major_brand") or "").strip().lower()
                                  for probe in probes),
                            ebml_doctypes=(doctype,) if len(paths) == 1 else (),
                            mp4_faststart=(faststart,) if len(paths) == 1 else ())

    @staticmethod
    def _positive_int(value):
        try:
            value = int(value or 0)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    @staticmethod
    def _preferred_audio(streams):
        if not streams:
            return []
        def priority(stream):
            return getattr(stream, 'audio_language_priority', (0, False, False))
        best = max(priority(stream) for stream in streams)
        return [stream for stream in streams if priority(stream) == best]

    @staticmethod
    def _prefer(streams, codec, attribute):
        streams = SourcePreparer._preferred_audio(streams)
        return next((s for s in streams if (canonical_codec(getattr(s, attribute, "")) == codec
                    or codec == "lpcm" and canonical_codec(getattr(s, attribute, "")).startswith("pcm_"))),
                    None) or next(iter(streams), None)

    @staticmethod
    def _extension(value):
        return value if re.fullmatch(r"[a-zA-Z0-9_]{1,12}", value or "") else "bin"

    @staticmethod
    def selector_expression(task):
        height = 0 if task["output_mode"] == "audio" else resolution_height(task["quality"])
        return "ba/b" if task["output_mode"] == "audio" else (
            f"bv*[height<={height}]+ba/bv*[width<={height}]+ba/b[height<={height}]/b[width<={height}]" if task["audio_codec"] != "none"
            else f"bv[height<={height}]/bv[width<={height}]/b[height<={height}]/b[width<={height}]")

    def _selector(self, tid, worker, url, info, task, folder):
        selector = self.selector_expression(task)
        def hook(data):
            _check_cancelled(self.manager.task_control(tid)[0])
            if data.get("status") in ("downloading", "finished"):
                finished = data.get("status") == "finished"
                downloaded = data.get("downloaded_bytes") or 0
                total = downloaded if finished else data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                self.engine._check_download_disk_space(tid, folder, downloaded, total)
                self.manager.report_progress(tid, (data.get("info_dict") or {}).get("format_id") or "source",
                                             downloaded, total, force=finished)
        options = dict(quiet=True, noprogress=True, noplaylist=True, format=selector,
                       outtmpl=os.path.join(folder, "source.%(ext)s"), progress_hooks=[hook],
                       merge_output_format="mkv", ffmpeg_location=self.engine.ffmpeg)
        options.update(_network_options(self.manager.task_control(tid)[0]))
        try:
            streams = 2 if task["output_mode"] != "audio" and task["audio_codec"] != "none" else 1
            with self.engine.media_download_session(tid, streams=streams) as network:
                options.update(network)
                with self.engine.ytdlp_process(options, tid, folder=folder) as ydl:
                    result = self.engine._download_from_info(ydl, url, info._media_info,
                                                             self.manager.task_control(tid)[0], tid=tid)
        except BaseException as error:
            traceback.clear_frames(error.__traceback__)
            raise
        source = next((str(path) for path in Path(folder).glob("source.*")
                       if path.suffix not in (".part", ".ytdl", ".temp") and len(path.suffixes) == 1), None)
        if source is None:
            raise MediaOperationError("The downloaded source was not found in its private workspace.")
        if os.path.dirname(os.path.realpath(source)) != os.path.realpath(folder):
            raise RuntimeError("The downloaded source is outside the task workspace.")
        if (result or {}).get("duration"):
            self.manager.update_metadata(tid, duration=result["duration"])
            info.duration = result["duration"]
        return source
