import re
import time
from collections import deque
from urllib.parse import urlencode, urljoin

import requests
from Crypto.Cipher import AES

from helpers import DEBUG, INFO, log


class JamboxHLS:
    def _credentials(self, rejected=None):
        with self.auth_lock:
            if not self.token or self.token == rejected:
                self.token = self.jambox.get_token()
                self.user = self.cookie.get('id', '').strip('\\')
            if not self.user:
                raise ValueError('Missing Jambox user')
            return self.token, self.user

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
                    return '\n'.join(lines), 200, [], []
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
