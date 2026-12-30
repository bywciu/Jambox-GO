from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import helpers
from flask import request
import html
import json
import logging
import re
import shutil
import subprocess
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urljoin
import requests
from Crypto.Cipher import AES
from flask import Flask, Response, abort
from helpers import DEBUG, INFO, log

class TVLineupServer:
    EPG_CHUNK_SECONDS = 90 * 60
    MAX_EPG_DAYS = 7
    EPG_CACHE_SECONDS = 600

    def __init__(
        self,
        jambox,
        tvp,
        channels,
        host,
        public_host,
        port,
        tuners,
        threaded,
        cookie,
        debug,
        epg_days=7,
        channel_refresh=None,
        channel_refresh_hours=24,
    ):
        self.jambox = jambox
        self.tvp = tvp
        self.token = ''
        self.user = ''
        self.auth_lock = threading.Lock()
        self._publish(channels)
        self.public_host = public_host
        self.port = int(port)
        self.tuners = int(tuners)
        self.cookie = cookie
        try:
            self.epg_days = int(epg_days)
        except (TypeError, ValueError, OverflowError):
            self.epg_days = self.MAX_EPG_DAYS
        self.epg_days = max(1, min(self.MAX_EPG_DAYS, self.epg_days))
        self.channel_refresh = channel_refresh
        try:
            self.channel_refresh_seconds = max(1, min(168, int(channel_refresh_hours))) * 60 * 60
        except (TypeError, ValueError, OverflowError):
            self.channel_refresh_seconds = 24 * 60 * 60
        self.session = requests.Session()
        self.guide_event = threading.Event()
        self.guide = None
        self.providers = {}
        for provider in ('jambox', 'tvp'):
            try:
                cached = helpers.load_json(helpers.DATA_DIR / (provider + '-epg.json'))
                if isinstance(cached, dict) and all(isinstance(v, list) for v in cached.values()):
                    self.providers[provider] = cached
            except (OSError, ValueError):
                pass
        self._render_cache()
        self.host = host
        self.workers = max(8, self.tuners + 4) if threaded else 4
        self.app = Flask('TV Lineup Server')

        logging.getLogger('werkzeug').setLevel(
            logging.INFO if debug else logging.WARNING
        )

        self.app.route('/<int:channel_id>')(self.channel)
        self.app.route('/stream/<int:channel_id>')(self.channel)
        self.app.route('/auto/v<int:vchannel>')(self.auto_channel)
        self.app.route('/tvp/hls/<int:vchannel>.m3u8')(self.tvp_hls_master)
        self.app.route('/tvp/hls/<int:vchannel>/<string:kind>/<int:track_index>.m3u8')(self.tvp_hls_track)
        self.app.route('/playlist.m3u')(self.playlist)
        self.app.route('/discover.json')(self.discover)
        self.app.route('/lineup.json')(self.lineup)
        self.app.route('/lineup_status.json')(self.lineup_status)
        self.app.route('/device.xml')(self.device_xml)
        self.app.route('/xmltv.xml')(self.xmltv)

        self.app.route('/health')(lambda: ('ok', 200) if self.channels else ('empty', 503))

    def serve(self):
        from waitress import serve
        threading.Thread(target=self._guide_loop, daemon=True).start()
        if self.channel_refresh is not None:
            threading.Thread(target=self._channel_refresh_loop, daemon=True).start()
        serve(self.app, host=self.host, port=self.port, threads=self.workers,
              expose_tracebacks=False)

    def _publish(self, channels):
        path = helpers.DATA_DIR / 'tuner_ids.json'
        ids = helpers.load_json(path) if path.exists() else {}
        if (not isinstance(ids, dict) or any(type(i) is not int or i < 1 for i in ids.values())
                or len(set(ids.values())) != len(ids)):
            raise ValueError('Invalid persistent tuner IDs')
        lineup = {}
        next_id = max(ids.values(), default=0) + 1
        for channel in sorted(channels, key=self._channel_sort_key):
            key = self._identity(channel)
            if key not in ids:
                ids[key] = next_id
                next_id += 1
            lineup[ids[key]] = dict(channel, tuner_id=ids[key])
        if not lineup:
            raise ValueError('Empty lineup')
        helpers.save_json(path, ids)
        self._lineup = lineup

    @property
    def channels(self):
        return tuple(self._lineup.values())

    def _identity(self, channel):
        provider = 'tvp' if channel.get('source') == 'tvp' else 'jambox'
        return provider + ':' + self._channel_key(channel)

    def _channel_refresh_loop(self):
        while True:
            time.sleep(self.channel_refresh_seconds)
            try:
                channels = self.channel_refresh()
                if not channels:
                    raise ValueError('refresh returned an empty channel list')
                self._publish(channels)
                self.guide_event.set()
                log(INFO, 'Channel list refreshed: {} channels'.format(len(self.channels)))
            except Exception as exc:
                log(INFO, 'Channel list refresh failed; keeping current lineup: {}'.format(type(exc).__name__))

    def _credentials(self, rejected=None):
        with self.auth_lock:
            if not self.token or self.token == rejected:
                self.token = self.jambox.get_token()
                self.user = self.cookie.get('id', '').strip(chr(92))
            if not self.user:
                raise ValueError('Missing Jambox user')
            return self.token, self.user

    def _channel_name(self, channel):
        return channel['name']

    def _channel_url(self, channel):
        return channel['url']

    def _channel_sgtid(self, channel):
        return channel.get('sgtid')

    @staticmethod
    def _channel_key(channel):
        if channel.get('source') == 'tvp':
            return str(channel.get('provider_id'))
        return str(channel.get('sgtid'))

    @staticmethod
    def _channel_sort_key(channel):
        try:
            return (0, int(channel.get('number')))
        except (AttributeError, TypeError, ValueError):
            return (1, 0)

    def _channel_number(self, channel, index):
        try:
            return int(channel.get('number'))
        except (AttributeError, TypeError, ValueError):
            return index + 1

    def _channel_epg_id(self, channel, index=None, channels=None):
        if channel.get('source') == 'tvp':
            return channel.get('epg_id') or 'tvp-{}'.format(channel.get('provider_id'))
        epg_mapping_id = channel.get('epg_mapping_id')
        if epg_mapping_id is not None:
            epg_mapping_id = str(epg_mapping_id).strip()
            if epg_mapping_id and epg_mapping_id != '0':
                sgtid = self._channel_sgtid(channel)
                owners = []
                for candidate_index, candidate in enumerate(channels or self.channels):
                    candidate_sgtid = self._channel_sgtid(candidate)
                    candidate_epg_id = str(
                        candidate.get('epg_mapping_id', '')
                    ).strip()
                    if candidate_epg_id == epg_mapping_id and candidate_sgtid is not None:
                        owners.append((
                            self._channel_number(candidate, candidate_index),
                            candidate_index,
                            str(candidate_sgtid),
                        ))
                owner_sgtids = {owner[2] for owner in owners}
                if len(owner_sgtids) > 1:
                    canonical_sgtid = min(owners)[2]
                    if str(sgtid) != canonical_sgtid:
                        return 'jambox-{}'.format(sgtid)
                return epg_mapping_id

        return 'jambox-{}'.format(self._channel_sgtid(channel))

    def get_channel_playlist(self, channel):
        url = self._channel_url(channel).split('?')[0].replace('playlist.m3u8', 'high/playlist.m3u8', 1)
        rejected = None
        for attempt in range(3):
            try:
                token, user = self._credentials(rejected)
                signed = url + '?' + urlencode({'token': token, 'hash': user})
                response = self.session.get(signed, timeout=(4, 10))
                status = response.status_code
                if status == 200:
                    lines = response.text.splitlines()
                    if not lines or not lines[0].startswith('#EXTM3U'):
                        return None, 502, [], []
                    for i, line in enumerate(lines):
                        if line and not line.startswith('#'):
                            lines[i] = urljoin(response.url, line.strip())
                        elif line.startswith(('#EXT-X-KEY:', '#EXT-X-MAP:')):
                            lines[i] = re.sub(r'URI="([^"]*)"', lambda m: 'URI="{}"'.format(
                                urljoin(response.url, m.group(1))), line)
                    return chr(10).join(lines), 200, [], []
                if status in (401, 403) and rejected is None:
                    rejected = token
                    continue
                if status not in (404, 429) and status < 500:
                    break
            except (requests.RequestException, ValueError) as exc:
                status = 504 if isinstance(exc, requests.Timeout) else 502
            if attempt < 2:
                time.sleep(0.25 * 2 ** attempt)
        log(INFO, 'Playlist failed for {} ({})'.format(channel['name'], status))
        return None, status, [], []

    def _base_url(self):
        return 'http://{}:{}'.format(self.public_host, self.port)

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

    def discover(self):
        base_url = self._base_url()

        return Response(
            json.dumps({
                'FriendlyName': 'TV Lineup Server',
                'Manufacturer': 'TV Lineup Server',
                'ModelNumber': 'TV-LINEUP',
                'FirmwareName': 'TV Lineup Server',
                'FirmwareVersion': '1.0',
                'DeviceID': '103B33B0',
                'DeviceAuth': 'none',
                'TunerCount': self.tuners,
                'UpgradeAvailable': 0,
                'BaseURL': base_url,
                'LineupURL': '{}/lineup.json'.format(base_url),
            }),
            mimetype='application/json',
        )

    def lineup(self):
        lineup = []
        for index, channel in enumerate(self.channels):
            item = {
                'GuideNumber': str(self._channel_number(channel, index)),
                'GuideName': self._channel_name(channel),
                'URL': '{}/auto/v{}'.format(self._base_url(), channel['tuner_id']),
            }
            if channel.get('video_quality') == 'HDTV':
                item['HD'] = 1
            lineup.append(item)

        return Response(
            json.dumps(lineup, ensure_ascii=False),
            mimetype='application/json',
        )

    def auto_channel(self, vchannel):
        return self.channel(vchannel - 1)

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
        lines = ['#EXTM3U', '#EXT-X-VERSION:6']
        for kind, group, tracks in (('AUDIO', 'audio', audio), ('SUBTITLES', 'subs', subtitles)):
            for index, track in enumerate(tracks):
                attrs = [
                    'TYPE=' + kind, 'GROUP-ID="' + group + '"',
                    'NAME="' + track.get('NAME', str(index)).replace('"', '') + '"',
                    'URI="/tvp/hls/{}/{}/{}.m3u8"'.format(vchannel, group, index),
                ]
                for key in ('LANGUAGE', 'CHARACTERISTICS'):
                    if track.get(key):
                        attrs.append('{}="{}"'.format(key, track[key].replace('"', '')))
                for key in ('DEFAULT', 'AUTOSELECT', 'FORCED'):
                    if track.get(key) in ('YES', 'NO'):
                        attrs.append(key + '=' + track[key])
                lines.append('#EXT-X-MEDIA:' + ','.join(attrs))
        variant = '#EXT-X-STREAM-INF:BANDWIDTH=20000000'
        if audio:
            variant += ',AUDIO="audio"'
        if subtitles:
            variant += ',SUBTITLES="subs"'
        lines.extend([variant, '/tvp/hls/{}/video/0.m3u8'.format(vchannel)])
        return Response('\n'.join(lines) + '\n', mimetype='application/vnd.apple.mpegurl')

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

    def lineup_status(self):
        return Response(
            json.dumps({
                'ScanInProgress': 0,
                'ScanPossible': 0,
                'Source': 'Cable',
                'SourceList': ['Cable'],
            }),
            mimetype='application/json',
        )

    def device_xml(self):
        base_url = self._base_url()
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<root xmlns="urn:schemas-upnp-org:device-1-0">'
            '<specVersion><major>1</major><minor>0</minor></specVersion>'
            '<device>'
            '<deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>'
            '<friendlyName>TV Lineup Server</friendlyName>'
            '<manufacturer>TV Lineup Server</manufacturer>'
            '<modelName>TV-LINEUP</modelName>'
            '<modelNumber>TV-LINEUP</modelNumber>'
            '<serialNumber>TVLINEUP0001</serialNumber>'
            '<UDN>uuid:TVLINEUP0001</UDN>'
            '<presentationURL>{}</presentationURL>'
            '</device>'
            '</root>'
        ).format(base_url)

        return Response(xml, mimetype='application/xml')

    @staticmethod
    def _first_epg_chunk(timestamp=None):
        if timestamp is None:
            timestamp = int(time.time())

        return timestamp - (timestamp % TVLineupServer.EPG_CHUNK_SECONDS)

    def _guide_loop(self):
        while True:
            self.guide_event.clear()
            try:
                self.refresh_guide()
            except Exception as exc:
                log(INFO, 'Guide refresh failed: {}'.format(type(exc).__name__))
            self.guide_event.wait(self.EPG_CACHE_SECONDS if self.guide else 30)

    def refresh_guide(self):
        channels = self.channels
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {}
            for provider in ('jambox', 'tvp'):
                ids = [self._channel_key(c) for c in channels
                       if self._identity(c).startswith(provider + ':')]
                if not ids:
                    continue
                if provider == 'tvp':
                    job = pool.submit(self.tvp.get_programmes, ids, self.epg_days)
                else:
                    job = pool.submit(self._jambox_guide, ids)
                jobs[job] = provider
            cold_start = self.guide is None
            for job in as_completed(jobs):
                provider = jobs[job]
                try:
                    rows = job.result()
                    if not any(rows.values()):
                        raise ValueError('Empty guide')
                    helpers.save_json(helpers.DATA_DIR / (provider + '-epg.json'), rows)
                    self.providers[provider] = rows
                except Exception as exc:
                    log(INFO, '{} guide refresh failed: {}'.format(provider, type(exc).__name__))

                if not cold_start:
                    self._render_cache()
            if cold_start:
                self._render_cache()

    def _render_cache(self):
        now = int(time.time())
        limit = now + self.epg_days * 86400
        programs = {}
        for provider, rows in self.providers.items():
            for key, entries in rows.items():
                valid = []
                for item in entries:
                    try:
                        if int(item['end']) > now and int(item['start']) < limit and item.get('name'):
                            valid.append(item)
                    except (KeyError, TypeError, ValueError):
                        continue
                if valid:
                    programs[provider + ':' + key] = valid
        channels = self.channels
        if not any(self._identity(c) in programs for c in channels):
            self.guide = None
            return
        body = self._xml_bytes(programs, channels)
        self.guide = body, hashlib.sha256(body).hexdigest()

    def _jambox_guide(self, asset_ids):
        now = time.time()
        window_start = int(now)
        window_end = window_start + self.epg_days * 24 * 60 * 60
        chunk = self._first_epg_chunk(window_start)
        programs = {str(asset_id): [] for asset_id in asset_ids}
        boundary = None
        seen_chunks = set()

        while asset_ids and chunk not in seen_chunks:
            seen_chunks.add(chunk)
            response = self.jambox.get_epg_chunk(chunk, asset_ids)
            response.raise_for_status()
            data = response.json()

            boundary = data.get('boundary')

            for asset_id, entries in (data.get('chunk') or {}).items():
                if asset_id not in programs:
                    continue
                for entry in entries or []:
                    try:
                        start = int(entry.get('start'))
                        end = int(entry.get('end'))
                    except (AttributeError, TypeError, ValueError):
                        continue

                    if end > window_start and start < window_end:
                        programs[asset_id].append(entry)

            next_chunk = data.get('end')
            if not isinstance(next_chunk, int) or next_chunk <= chunk:
                raise ValueError('Invalid guide cursor')

            chunk = next_chunk

            if chunk >= window_end:
                break

            if boundary is not None and chunk >= boundary:
                break

        return programs

    @staticmethod
    def _strip_html(value):
        if not value:
            return ''
        value = re.sub(r'<br\s*/?>', '\n', value, flags=re.IGNORECASE)
        value = re.sub(r'<[^>]+>', '', value)
        return html.unescape(value).strip()

    @staticmethod
    def _xml_escape(value):
        return html.escape(str(value), quote=True)

    @staticmethod
    def _xmltv_time(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y%m%d%H%M%S +0000')

    def xmltv(self):
        snapshot = self.guide
        if snapshot is None:
            return Response('Guide initializing', status=503, headers={'Retry-After': '30'})
        body, etag = snapshot
        response = Response(body, mimetype='application/xml')
        response.set_etag(etag)
        return response.make_conditional(request)

    def _xml_bytes(self, programs, channels):
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<tv generator-info-name="TV Lineup Server">',
        ]

        channel_groups = {}
        for index, channel in enumerate(channels):
            channel_id = self._channel_epg_id(channel, index, channels)
            channel_groups.setdefault(channel_id, []).append((index, channel))

        for channel_id, group in channel_groups.items():
            lines.extend([
                '  <channel id="{}">'.format(self._xml_escape(channel_id)),
                *[
                    '    <display-name>{}</display-name>'.format(
                        self._xml_escape(name)
                    )
                    for name in dict.fromkeys(
                        self._channel_name(channel)
                        for _, channel in group
                    )
                ],
                *[
                    '    <icon src="{}" />'.format(self._xml_escape(logo))
                    for logo in dict.fromkeys(
                        channel.get('logo')
                        for _, channel in group
                        if channel.get('logo')
                    )
                ],
                *[
                    '    <lcn>{}</lcn>'.format(
                        self._channel_number(channel, index)
                    )
                    for index, channel in group
                ],
                '  </channel>',
            ])

        seen_programmes = set()
        ordered_programmes = []
        for index, channel in enumerate(channels):
            sgtid = self._identity(channel)
            channel_id = self._channel_epg_id(channel, index, channels)

            normalized_entries = []
            for entry in programs.get(sgtid, []):
                try:
                    start = int(entry.get('start'))
                    end = int(entry.get('end'))
                except (TypeError, ValueError):
                    continue

                name = entry.get('name')
                if end <= start or not name:
                    continue

                normalized_entry = dict(entry)
                normalized_entry['start'] = start
                normalized_entry['end'] = end
                normalized_entries.append(normalized_entry)

            entries = sorted(
                normalized_entries,
                key=lambda entry: entry['start'],
            )

            for entry in entries:
                start = entry['start']
                end = entry['end']
                name = entry.get('name')

                key = (channel_id, start, end, name)
                if key in seen_programmes:
                    continue
                seen_programmes.add(key)

                ordered_programmes.append((
                    start,
                    channel_id,
                    end,
                    name,
                    self._strip_html(entry.get('description')),
                    channel.get('video_quality'),
                    str(entry.get('programme_id') or ''),
                ))

        # Keep programme records in a single chronological order across all
        # channels. Some guide importers associate records incorrectly when
        # each channel's full schedule is emitted as a separate block.
        for start, channel_id, end, name, description, video_quality, programme_id in sorted(ordered_programmes):
            lines.append(
                '  <programme channel="{}" start="{}" stop="{}">'.format(
                    self._xml_escape(channel_id),
                    self._xmltv_time(start),
                    self._xmltv_time(end),
                )
            )
            lines.append('    <title>{}</title>'.format(self._xml_escape(name)))
            if description:
                lines.append('    <desc>{}</desc>'.format(self._xml_escape(description)))
            if programme_id:
                lines.append(
                    '    <episode-num system="https://vod.tvp.pl/">{}</episode-num>'.format(
                        self._xml_escape(programme_id)
                    )
                )
            if video_quality:
                lines.extend([
                    '    <video>',
                    '      <quality>{}</quality>'.format(self._xml_escape(video_quality)),
                    '    </video>',
                ])
            lines.append('  </programme>')

        lines.append('</tv>')

        return ('\n'.join(lines) + '\n').encode('utf-8')

    @staticmethod
    def _hls_attribute(line, name):
        match = re.search(r'{}=([^,]+)'.format(re.escape(name)), line)
        if not match:
            return None
        value = match.group(1).strip()
        if value.startswith('"') and value.endswith('"'):
            return value[1:-1]
        return value

    @staticmethod
    def _hls_iv(value, sequence):
        if value:
            value = value.strip()
            if value.lower().startswith('0x'):
                value = value[2:]
            value = value.zfill(32)
            return bytes.fromhex(value)
        return int(sequence).to_bytes(16, 'big')

    def _hls_segments(self, channel, initial_manifest=None):
        channel_id = self._identity(channel)
        last_data = time.monotonic()
        stream_session = self.tvp.session if channel.get('source') == 'tvp' else self.session
        seen = deque(maxlen=200)
        key_cache = {}
        last_init = None
        media_sequence = 0

        while True:
            if time.monotonic() - last_data > 45:
                log(INFO, 'Stream stalled for {}'.format(channel_id))
                return
            if initial_manifest is not None:
                manifest, status = initial_manifest, 200
                initial_manifest = None
            else:
                manifest, status, _, _ = self.get_channel_playlist(channel)
            if manifest is None:
                log(DEBUG, 'HLS manifest failed for channel {}: {}'.format(channel_id, status))
                time.sleep(1)
                continue

            lines = manifest.splitlines()
            key_uri = None
            key_iv = None
            init_uri = None
            sequence = media_sequence
            segment_urls = []

            for line in lines:
                line = line.strip()
                if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
                    try:
                        sequence = int(line.split(':', 1)[1])
                    except ValueError:
                        sequence = media_sequence
                elif line.startswith('#EXT-X-KEY:'):
                    method = self._hls_attribute(line, 'METHOD')
                    if method == 'NONE':
                        key_uri = key_iv = None
                    elif method == 'AES-128':
                        key_uri = self._hls_attribute(line, 'URI')
                        key_iv = self._hls_attribute(line, 'IV')
                elif line.startswith('#EXT-X-MAP:'):
                    init_uri = self._hls_attribute(line, 'URI')
                elif line and not line.startswith('#'):
                    segment_urls.append((sequence, line, key_uri, key_iv, init_uri))
                    sequence += 1

            if not segment_urls:
                time.sleep(0.5)
                continue

            for segment_sequence, segment_url, segment_key_uri, segment_iv, segment_init in segment_urls:
                if time.monotonic() - last_data > 45:
                    return
                if segment_url in seen:
                    continue

                try:
                    response = stream_session.get(segment_url, timeout=15)
                    response.raise_for_status()
                    data = response.content
                    if not data:
                        continue

                    if segment_key_uri:
                        if segment_key_uri not in key_cache:
                            key_response = stream_session.get(segment_key_uri, timeout=15)
                            key_response.raise_for_status()
                            key_cache[segment_key_uri] = key_response.content

                        key = key_cache[segment_key_uri]
                        if len(key) != 16:
                            raise ValueError('Invalid AES-128 key length')

                        iv = self._hls_iv(segment_iv, segment_sequence)
                        data = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
                        padding = data[-1] if data else 0
                        if 0 < padding <= 16 and data.endswith(bytes([padding]) * padding):
                            data = data[:-padding]

                    if segment_init and segment_init != last_init:
                        init_response = stream_session.get(segment_init, timeout=15)
                        init_response.raise_for_status()
                        last_init = segment_init
                        yield init_response.content
                    seen.append(segment_url)
                    last_data = time.monotonic()
                    yield data
                except requests.RequestException as exc:
                    log(DEBUG, 'HLS segment failed: {}'.format(type(exc).__name__))
                except (ValueError, TypeError) as exc:
                    log(DEBUG, 'HLS segment decode failed: {}'.format(exc))

            media_sequence = max(sequence, media_sequence)
            time.sleep(0.2)

    def _remux_tvp_hls(self, video_url, audio_tracks, video_codec=None):
        # A single HLS demuxer keeps the rendition timestamps on one timeline.
        master = ['#EXTM3U', '#EXT-X-VERSION:6']
        for index, track in enumerate(audio_tracks):
            attrs = [
                'TYPE=AUDIO', 'GROUP-ID="audio"',
                'NAME="{}"'.format(track.get('NAME', str(index)).replace('"', '')),
                'URI="{}"'.format(track['URI']),
            ]
            for key in ('LANGUAGE', 'CHARACTERISTICS'):
                if track.get(key):
                    attrs.append('{}="{}"'.format(key, track[key].replace('"', '')))
            for key in ('DEFAULT', 'AUTOSELECT'):
                if track.get(key) in ('YES', 'NO'):
                    attrs.append(key + '=' + track[key])
            master.append('#EXT-X-MEDIA:' + ','.join(attrs))
        variant = '#EXT-X-STREAM-INF:BANDWIDTH=20000000'
        if audio_tracks:
            variant += ',AUDIO="audio"'
        master.extend([variant, video_url])
        body = ('\n'.join(master) + '\n').encode('utf-8')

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
                    if process.poll() is None:
                        process.terminate()
                    process.stdout.close()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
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

    def _remux_mp4(self, chunks, audio_tracks=None, fragmented_mp4=True):
        audio_tracks = audio_tracks or []
        command = [
            'ffmpeg', '-hide_banner', '-loglevel', 'error',
            '-f', 'mov' if fragmented_mp4 else 'mpegts', '-i', 'pipe:0',
        ]
        for track in audio_tracks:
            command.extend([
                '-user_agent', self.tvp.HEADERS['User-Agent'],
                '-referer', self.tvp.HEADERS['Referer'], '-i', track['URI'],
            ])
        command.extend(['-map', '0:v:0?'])
        if audio_tracks:
            for index, track in enumerate(audio_tracks):
                command.extend(['-map', '{}:a:0'.format(index + 1)])
                language = track.get('LANGUAGE', '').lower().split('-')[0]
                language = {'pl': 'pol', 'en': 'eng', 'de': 'deu', 'fr': 'fra'}.get(language, language)
                if len(language) == 3:
                    command.extend(['-metadata:s:a:{}'.format(index), 'language=' + language])
                disposition = 'default' if track.get('DEFAULT') == 'YES' else '0'
                if 'describes-video' in track.get('CHARACTERISTICS', ''):
                    disposition = 'visual_impaired' if disposition == '0' else 'default+visual_impaired'
                command.extend(['-disposition:a:{}'.format(index), disposition])
        else:
            command.extend(['-map', '0:a?'])
        command.extend(['-c', 'copy', '-f', 'mpegts', '-muxdelay', '0', '-flush_packets', '1', 'pipe:1'])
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
            if process.poll() is None:
                process.terminate()
            process.stdout.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            if process.returncode:
                log(DEBUG, 'FFmpeg remux exited with code {}'.format(process.returncode))

    def channel(self, channel_id):
        channel = self._lineup.get(channel_id + 1)
        if channel is None:
            abort(404)

        if channel.get('source') == 'tvp':
            if not shutil.which('ffmpeg'):
                return Response('FFmpeg is required for TVP streams\n', status=503, mimetype='text/plain')
            try:
                _, video_url, audio_tracks, _, video_codec = self.tvp.get_playlist(
                    channel['provider_id'], include_video_codec=True
                )
            except (requests.RequestException, ValueError, KeyError) as exc:
                log(DEBUG, 'TVP playlist failed for {}: {}'.format(self._channel_name(channel), type(exc).__name__))
                return Response('Channel playlist unavailable\n', status=502, mimetype='text/plain')
            return self._stream_response(self._remux_tvp_hls(video_url, audio_tracks, video_codec))

        manifest, status, audio_tracks, _ = self.get_channel_playlist(channel)
        if manifest is None:
            return Response('Channel playlist unavailable\n', status=status, mimetype='text/plain')

        fragmented_mp4 = any(line.strip().startswith('#EXT-X-MAP:') for line in manifest.splitlines())
        if (fragmented_mp4 or audio_tracks) and not shutil.which('ffmpeg'):
            return Response('FFmpeg is required for this stream\n', status=503, mimetype='text/plain')

        chunks = self._hls_segments(channel, manifest)
        if fragmented_mp4 or audio_tracks:
            chunks = self._remux_mp4(chunks, audio_tracks, fragmented_mp4)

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
