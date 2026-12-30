from streaming.manifest import master_playlist
import re
from urllib.parse import urljoin

import requests
from flask import Response, abort


class PlaylistRoutes:
    def playlist(self):
        lines = ['#EXTM3U']

        for index, channel in enumerate(self.channels):
            name = self._channel_name(channel)
            epg_id = self._channel_epg_id(channel, index)
            logo = channel.get('logo')
            logo_attribute = ''
            if logo:
                logo_attribute = ' tvg-logo="{}"'.format(
                    self._xml_escape(logo)
                )

            lines.append(
                '#EXTINF:-1 tvg-id="{}" tvg-name="{}" tvg-chno="{}"{},{}'.format(
                    self._xml_escape(epg_id),
                    self._xml_escape(name),
                    self._channel_number(channel, index),
                    logo_attribute,
                    name,
                )
            )
            lines.append('{}/{}'.format(self._base_url(), channel['tuner_id'] - 1))

        return Response(
            '\n'.join(lines) + '\n',
            mimetype='audio/x-mpegurl',
        )

    def _tvp_hls_info(self, vchannel):
        channel = self._lineup.get(vchannel)
        if channel is None:
            abort(404)
        if channel.get('source') != 'tvp':
            abort(404)
        try:
            return self.tvp.get_playlist(channel['provider_id'])
        except (requests.RequestException, ValueError, KeyError):
            abort(502)

    def tvp_hls_master(self, vchannel):
        _, _, audio, subtitles = self._tvp_hls_info(vchannel)

        def local_url(group, index, track):
            return f'/tvp/hls/{vchannel}/{group}/{index}.m3u8'

        body = master_playlist(f'/tvp/hls/{vchannel}/video/0.m3u8', audio, subtitles, local_url)
        return Response(body, mimetype='application/vnd.apple.mpegurl')

    def tvp_hls_track(self, vchannel, kind, track_index):
        manifest, final_url, audio, subtitles = self._tvp_hls_info(vchannel)
        if kind == 'video' and track_index == 0:
            base_url = final_url
        else:
            tracks = {'audio': audio, 'subs': subtitles}.get(kind, [])
            if track_index >= len(tracks):
                abort(404)
            try:
                response = self.tvp.session.get(tracks[track_index]['URI'], timeout=20)
                response.raise_for_status()
            except requests.RequestException:
                abort(502)
            manifest, base_url = response.text, response.url
        lines = []
        for line in manifest.splitlines():
            if line and not line.startswith('#'):
                line = urljoin(base_url, line.strip())
            elif 'URI="' in line:
                line = re.sub(r'URI="([^"]*)"', lambda m: 'URI="{}"'.format(urljoin(base_url, m.group(1))), line)
            lines.append(line)
        return Response('\n'.join(lines) + '\n', mimetype='application/vnd.apple.mpegurl')
