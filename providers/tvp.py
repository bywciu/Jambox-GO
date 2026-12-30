"""Public TVP VOD live channel, stream and programme API."""

from datetime import datetime, timedelta
import re
from urllib.parse import urljoin

import requests


class TVP:
    API_URL = 'https://vod.tvp.pl/api'
    HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36',
        'Referer': 'https://vod.tvp.pl/na-zywo',
    }

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)

    def get_channels(self):
        response = self.session.get(
            self.API_URL + '/products/lives',
            params={'platform': 'BROWSER', 'maxResults': 0},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        items = payload.get('items', []) if isinstance(payload, dict) else payload
        channels = []
        for item in items:
            if not item.get('visibleOnEpg') or item.get('loginRequired') or item.get('payable'):
                continue
            channel_id = item.get('id')
            name = (item.get('title') or '').strip()
            if not channel_id or not name:
                continue
            images = item.get('logoImages') or {}
            candidates = images.get('16x9') or images.get('1x1') or []
            # `source` frequently points at a stale TVP image variant. The
            # catalogue's `url` is the directly served thumbnail Plex can use.
            logo = next((image.get('url') or image.get('source') for image in candidates if image.get('url') or image.get('source')), None)
            if logo and logo.startswith('//'):
                logo = 'https:' + logo
            channels.append({
                'name': name,
                'number': None,
                'source': 'tvp',
                'provider_id': str(channel_id),
                'epg_id': 'tvp-{}'.format(channel_id),
                'video_quality': 'HDTV',
                'logo': logo,
            })
        return channels

    def get_playlist(self, channel_id, include_video_codec=False):
        response = self.session.get(
            '{}/products/{}/videos/playlist'.format(self.API_URL, channel_id),
            params={'platform': 'BROWSER', 'videoType': 'LIVE'},
            timeout=30,
        )
        response.raise_for_status()
        sources = response.json().get('sources') or {}
        hls = sources.get('HLS') or []
        if not hls or not hls[0].get('src'):
            raise ValueError('TVP did not return an HLS stream')
        response = self.session.get(hls[0]['src'], timeout=20)
        response.raise_for_status()
        lines = response.text.splitlines()
        # Pick the highest bandwidth variant and turn the master into a media playlist.
        variants = []
        rendition_groups = {}
        for line in lines:
            if line.startswith('#EXT-X-MEDIA:'):
                attrs = self._hls_attributes(line)
                if attrs.get('TYPE') in ('AUDIO', 'SUBTITLES') and attrs.get('URI'):
                    rendition_groups.setdefault((attrs.get('TYPE'), attrs.get('GROUP-ID')), []).append(attrs)
        for index, line in enumerate(lines[:-1]):
            if line.startswith('#EXT-X-STREAM-INF:'):
                attrs = self._hls_attributes(line)
                try:
                    bandwidth = int(attrs.get('BANDWIDTH', 0))
                except ValueError:
                    bandwidth = 0
                variants.append((bandwidth, urljoin(response.url, lines[index + 1].strip()), attrs))
        audio_tracks = []
        subtitle_tracks = []
        video_codec = None
        if variants:
            _, video_url, variant = max(variants, key=lambda item: item[0])
            codecs = [codec.strip().lower() for codec in variant.get('CODECS', '').split(',')]
            if any(codec.startswith(('avc1', 'avc3')) for codec in codecs):
                video_codec = 'h264'
            elif any(codec.startswith(('hvc1', 'hev1')) for codec in codecs):
                video_codec = 'hevc'
            def tracks(kind, group):
                return [dict(item, URI=urljoin(response.url, item['URI']))
                        for item in rendition_groups.get((kind, group), [])]
            audio_tracks = tracks('AUDIO', variant.get('AUDIO'))
            subtitle_tracks = tracks('SUBTITLES', variant.get('SUBTITLES'))
            response = self.session.get(video_url, timeout=20)
            response.raise_for_status()
            lines = response.text.splitlines()
        result = '\n'.join(
            line if not line and index == len(lines) - 1 else line
            for index, line in enumerate(lines)
        ) + '\n', response.url, audio_tracks, subtitle_tracks
        return (*result, video_codec) if include_video_codec else result

    @staticmethod
    def _hls_attributes(line):
        return {
            key: value.strip('"')
            for key, value in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line)
        }

    def get_programmes(self, channel_ids, days=3):
        if not channel_ids:
            return {}
        start = datetime.now().astimezone()
        end = start + timedelta(days=days)
        result = {str(channel_id): [] for channel_id in channel_ids}
        cursor = start
        while cursor < end:
            till = min(cursor + timedelta(hours=5, minutes=50), end)
            params = [
                ('platform', 'BROWSER'),
                ('since', cursor.strftime('%Y-%m-%dT%H:%M%z')),
                ('till', till.strftime('%Y-%m-%dT%H:%M%z')),
            ] + [('liveId[]', str(channel_id)) for channel_id in channel_ids]
            response = self.session.get(
                self.API_URL + '/products/lives/programmes',
                params=params,
                timeout=30,
            )
            response.raise_for_status()
            for item in response.json():
                live = item.get('live') or {}
                channel_id = str(live.get('id', ''))
                if channel_id not in result:
                    continue
                try:
                    start_time = datetime.fromisoformat(item['since']).timestamp()
                    end_time = datetime.fromisoformat(item['till']).timestamp()
                except (KeyError, TypeError, ValueError):
                    continue
                result[channel_id].append({
                    'programme_id': str(item.get('id')) if item.get('id') is not None else None,
                    'start': int(start_time),
                    'end': int(end_time),
                    'name': item.get('title') or '',
                    'description': item.get('description') or item.get('lead') or '',
                })
            cursor = till
        return result
