import time

import helpers
from helpers import INFO, log


def load_channels(jambox, tvp, config, refresh=True):
    if refresh or helpers.check_channels():
        try:
            helpers.export_channels(jambox, config.get('hls', True))
        except Exception as exc:
            if helpers.check_channels():
                raise
            helpers.log(helpers.INFO, 'Using cached Jambox lineup: {}'.format(type(exc).__name__))
    channels = helpers.load_json(helpers.channels_file)
    tvp_cache = helpers.DATA_DIR / 'tvp_channels.json'
    try:
        tvp_channels = tvp.get_channels()
        if not tvp_channels:
            raise ValueError('Empty TVP lineup')
        helpers.save_json(tvp_cache, tvp_channels)
    except Exception as exc:
        if not tvp_cache.exists():
            raise
        helpers.log(helpers.INFO, 'Using cached TVP lineup: {}'.format(type(exc).__name__))
        tvp_channels = helpers.load_json(tvp_cache)
    helpers.assign_tvp_channel_numbers(tvp_channels, channels)
    return channels + tvp_channels


class ChannelRegistry:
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
