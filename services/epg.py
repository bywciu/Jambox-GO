import hashlib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import helpers
from helpers import INFO, log


class GuideService:
    EPG_CHUNK_SECONDS = 90 * 60
    EPG_CACHE_SECONDS = 600

    def _restore_guide(self):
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

    @staticmethod
    def _first_epg_chunk(timestamp=None):
        if timestamp is None:
            timestamp = int(time.time())

        return timestamp - (timestamp % GuideService.EPG_CHUNK_SECONDS)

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
