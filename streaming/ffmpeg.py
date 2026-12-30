import re
import subprocess
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import DEBUG, log
from streaming.manifest import master_playlist


def _stop_process(process):
    if process.poll() is None:
        process.terminate()
    process.stdout.close()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class FFmpegRemux:
    def _remux_tvp_hls(self, video_url, audio_tracks, video_codec=None):
        # A single HLS demuxer keeps the rendition timestamps on one timeline.
        body = master_playlist(
            video_url, audio_tracks, [], lambda group, index, track: track['URI']
        ).encode('utf-8')

        class MasterHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != '/master.m3u8':
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), MasterHandler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            command = [
                'ffmpeg', '-hide_banner', '-loglevel', 'error', '-copyts', '-start_at_zero',
                '-rw_timeout', '15000000', '-user_agent', self.tvp.HEADERS['User-Agent'],
                '-referer', self.tvp.HEADERS['Referer'],
                '-i', 'http://127.0.0.1:{}/master.m3u8'.format(server.server_port),
                '-map', '0:v:0', '-map', '0:a?',
            ]
            for index, track in enumerate(audio_tracks):
                language = self._mpegts_language(track.get('LANGUAGE'))
                if language:
                    command.extend(['-metadata:s:a:{}'.format(index), 'language=' + language])
                if 'describes-video' in track.get('CHARACTERISTICS', ''):
                    command.extend(['-disposition:a:{}'.format(index), 'visual_impaired'])
            if video_codec in ('h264', 'hevc'):
                command.extend(['-bsf:v', '{}_mp4toannexb,dump_extra=freq=keyframe'.format(video_codec)])
            command.extend([
                '-c', 'copy', '-f', 'mpegts', '-mpegts_flags', '+resend_headers',
                '-muxdelay', '0', '-flush_packets', '1', 'pipe:1',
            ])
            process = None
            errors = deque(maxlen=12)
            try:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

                def read_errors():
                    for line in process.stderr:
                        message = line.decode('utf-8', errors='replace').strip()
                        errors.append(re.sub(r'https?://\S+', '[URL]', message))

                reader = threading.Thread(target=read_errors, daemon=True)
                reader.start()
                while True:
                    data = process.stdout.read1(65536)
                    if not data:
                        break
                    yield data
            finally:
                if process is not None:
                    _stop_process(process)
                    reader.join(timeout=1)
                    process.stderr.close()
                    if process.returncode:
                        log(DEBUG, 'TVP HLS remux exited with code {}: {}'.format(
                            process.returncode, ' | '.join(errors)
                        ))
                server.shutdown()

    @staticmethod
    def _mpegts_language(language):
        # MPEG-TS uses a three-letter ISO 639 language descriptor.
        primary = (language or '').lower().split('-')[0]
        codes = {
            'pl': 'pol', 'en': 'eng', 'de': 'deu', 'fr': 'fra',
            'uk': 'ukr', 'ru': 'rus', 'cs': 'ces', 'sk': 'slk',
            'es': 'spa', 'it': 'ita', 'pt': 'por', 'be': 'bel',
            'lt': 'lit', 'lv': 'lav',
        }
        return codes.get(primary, primary if len(primary) == 3 and primary.isalpha() else None)

    def _remux_mp4(self, chunks):
        # Only Jambox uses the pipe. TVP uses one HLS input for synchronized audio.
        command = [
            'ffmpeg', '-hide_banner', '-loglevel', 'error',
            '-f', 'mov', '-i', 'pipe:0', '-map', '0:v:0?', '-map', '0:a?',
            '-c', 'copy', '-f', 'mpegts', '-muxdelay', '0', '-flush_packets', '1', 'pipe:1',
        ]
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        stopped = threading.Event()

        def feed():
            try:
                for chunk in chunks:
                    if stopped.is_set():
                        break
                    process.stdin.write(chunk)
                    process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    pass

        threading.Thread(target=feed, daemon=True).start()
        try:
            while True:
                data = process.stdout.read1(65536)
                if not data:
                    break
                yield data
        finally:
            stopped.set()
            _stop_process(process)
            if process.returncode:
                log(DEBUG, 'FFmpeg remux exited with code {}'.format(process.returncode))
