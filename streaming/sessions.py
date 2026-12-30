import shutil

import requests
from flask import Response, abort

from helpers import DEBUG, log
from streaming.ffmpeg import FFmpegRemux
from streaming.hls import JamboxHLS
from streaming.subtitles import with_subtitles


class PlaybackSessions(JamboxHLS, FFmpegRemux):
    def channel(self, channel_id):
        channel = self._lineup.get(channel_id + 1)
        if channel is None:
            abort(404)

        if channel.get('source') == 'tvp':
            if not shutil.which('ffmpeg'):
                return Response('FFmpeg is required for TVP streams\n', status=503, mimetype='text/plain')
            try:
                manifest, video_url, audio_tracks, subtitles, video_codec = self.tvp.get_playlist(
                    channel['provider_id'], include_video_codec=True
                )
            except (requests.RequestException, ValueError, KeyError) as exc:
                log(DEBUG, 'TVP playlist failed for {}: {}'.format(self._channel_name(channel), type(exc).__name__))
                return Response('Channel playlist unavailable\n', status=502, mimetype='text/plain')
            chunks = self._remux_tvp_hls(video_url, audio_tracks, video_codec)
            if subtitles:
                chunks = with_subtitles(chunks, manifest, subtitles, self.tvp.HEADERS, self._mpegts_language)
            return self._stream_response(chunks)

        manifest, status, _, _ = self.get_channel_playlist(channel)
        if manifest is None:
            return Response('Channel playlist unavailable\n', status=status, mimetype='text/plain')

        fragmented_mp4 = any(line.strip().startswith('#EXT-X-MAP:') for line in manifest.splitlines())
        if fragmented_mp4 and not shutil.which('ffmpeg'):
            return Response('FFmpeg is required for this stream\n', status=503, mimetype='text/plain')

        chunks = self._hls_segments(channel, manifest)
        if fragmented_mp4:
            chunks = self._remux_mp4(chunks)

        return self._stream_response(chunks)

    @staticmethod
    def _stream_response(chunks):
        try:
            first = next(chunks, None)
        except OSError:
            first = None
        if not first:
            if hasattr(chunks, 'close'):
                chunks.close()
            return Response('No stream data', status=502)

        def output():
            yield first
            yield from chunks

        response = Response(
            output(),
            mimetype='video/mpeg',
            headers={
                'Cache-Control': 'no-cache',
            },
        )
        if hasattr(chunks, 'close'):
            response.call_on_close(chunks.close)
        return response
