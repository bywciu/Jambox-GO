import datetime
import json
import time
from pathlib import Path
import requests
import const

DEBUG = 'debug'
INFO = 'info'
ERROR = 'error'

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / 'data'

files = [
    DATA_DIR / 'config.json',
    DATA_DIR / 'credentials.json',
    DATA_DIR / 'cookie.json',
]
channels_file = DATA_DIR / 'channels.list'
tvp_channel_numbers_file = DATA_DIR / 'tvp_channel_numbers.json'

CHANNEL_LOGO_URL = 'https://static.sgtsa.pl/channels/logos/{}.png'

CONFIG = {
    'host': '127.0.0.1',
    'port': 8080,
    'debug': False,
    'quality': 'high',
    'threaded': True,
    'hls': True,
    'tuners': 4,
    'epg_days': 7,
    'channel_refresh_hours': 24,
}

CREDENTIALS = {
    'username': '',
    'password': '',
}

debug = False

def normalize_epg_days(value):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = 7
    return max(1, min(7, value))

def normalize_channel_refresh_hours(value):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = 24
    return max(1, min(168, value))

def assign_tvp_channel_numbers(tvp_channels, jambox_channels):
    try:
        stored = load_json(tvp_channel_numbers_file)
        if not isinstance(stored, dict):
            stored = {}
    except (OSError, ValueError, TypeError):
        stored = {}

    used = set()
    for channel in jambox_channels:
        try:
            used.add(int(channel.get('number')))
        except (AttributeError, TypeError, ValueError):
            continue

    BASE_TVP_NUMBER = 1001
    current_ids = [str(channel.get('provider_id')) for channel in tvp_channels]
    current_numbers = []
    for channel_id in current_ids:
        try:
            current_numbers.append(int(stored.get(channel_id)))
        except (TypeError, ValueError):
            current_numbers.append(None)

    valid_existing_map = (
        all(number is not None and number >= BASE_TVP_NUMBER for number in current_numbers)
        and len(set(current_numbers)) == len(current_numbers)
        and not any(number in used for number in current_numbers)
    )
    if not valid_existing_map:
        stored = {}

    mapped_numbers = set()
    for value in stored.values():
        try:
            mapped_numbers.add(int(value))
        except (TypeError, ValueError):
            continue
    next_number = max(
        [BASE_TVP_NUMBER - 1, *used, *mapped_numbers]
    ) + 1
    assigned = set()

    for offset, channel in enumerate(tvp_channels):
        channel_id = str(channel.get('provider_id'))
        try:
            number = int(stored.get(channel_id))
        except (TypeError, ValueError):
            number = None
        if number is None or number in used or number in assigned:
            number = BASE_TVP_NUMBER + offset if not mapped_numbers else next_number
            while number in used or number in assigned:
                number += 1
            next_number = max(next_number, number + 1)
            stored[channel_id] = number
        else:
            stored[channel_id] = number
        channel['number'] = number
        assigned.add(number)

    save_json(tvp_channel_numbers_file, stored)

def set_debug(value):
    global debug
    debug = bool(value)

def log(level, message):
    now = datetime.datetime.now()
    if level in (ERROR, INFO) or debug:
        print(now.strftime('%Y-%m-%d %H:%M:%S'), '|   ', message)

def load_json(file_path):
    with open(file_path, 'r', encoding='utf-8') as file:
        return json.load(file)

def save_json(file_path, value):
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    with open(file_path, 'w', encoding='utf-8') as file:
        json.dump(value, file, indent=4, ensure_ascii=False)
        file.write('\n')

def check_files():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    created = False

    if not files[0].exists():
        save_json(files[0], CONFIG)
        created = True

    if not files[1].exists():
        save_json(files[1], CREDENTIALS)
        created = True

    if not files[2].exists():
        save_json(files[2], {})
        created = True

    if created:
        return False, False

    credentials = load_json(files[1])

    if not credentials.get('username') or not credentials.get('password'):
        return True, False

    return True, True

def get_channel_logo(sgtid):
    url = CHANNEL_LOGO_URL.format(sgtid)

    try:
        response = requests.head(
            url,
            timeout=5,
            allow_redirects=True,
        )

        if response.status_code == 200:
            content_type = response.headers.get('Content-Type', '').lower()
            if content_type.startswith('image/'):
                return url
    except requests.RequestException:
        pass

    return None

def export_channels(api, hls):
    channels_by_sgtid = {}
    channel_not_found = []
    channel_not_entitled = 0
    asset = api.get_asset().json()

    for counter, channel in enumerate(asset, start=1):
        try:
            if channel.get('entitled') is False:
                channel_not_entitled += 1
                continue

            name = channel['name']
            sgtid = channel['sgtid']
            number = channel.get('number')
            try:
                number = int(number)
            except (TypeError, ValueError):
                number = counter
            epg_mapping_id = channel.get('epg_mapping_id')
            logo = get_channel_logo(sgtid)

            live = (channel.get('url') or {}).get('hlsAac') if hls else None
            if not live:
                alternate_id = channel.get('alternate_id') or {}
                if not isinstance(alternate_id, dict):
                    alternate_id = {}
                endpoint_id = (
                    alternate_id.get('vectra_uuid')
                    or alternate_id.get('dune_id')
                )
                if not endpoint_id:
                    raise KeyError('missing HLS URL and channel endpoint ID')

                response = api.get_channel(endpoint_id)
                response.raise_for_status()
                live = response.json().get('url')
                if not live:
                    raise KeyError('channel response has no URL')
                live = live.split('?')[0]
                time.sleep(0.3)

            exported_channel = {
                'name': name,
                'url': live,
                'sgtid': sgtid,
                'epg_mapping_id': epg_mapping_id,
                'number': number,
                'logo': logo,
            }
            existing = channels_by_sgtid.get(sgtid)
            if existing is None or number < existing['number']:
                channels_by_sgtid[sgtid] = exported_channel
            log(
                INFO,
                const.CHANNEL_FOUND.format(name, live),
            )
        except (KeyError, TypeError, ValueError, AttributeError, requests.RequestException) as exc:
            channel_not_found.append(channel.get('name', '<unknown>'))
            log(DEBUG, 'Channel lookup failed for {}: {}'.format(
                channel.get('name', '<unknown>'), exc
            ))

    for channel in channel_not_found:
        log(DEBUG, const.CHANNEL_NOT_FOUND.format(channel))

    channel_list = list(channels_by_sgtid.values())
    log(INFO, 'Exported {} unique channels; skipped {} duplicate rows, {} not entitled and {} without stream data'.format(
        len(channel_list),
        len(asset) - channel_not_entitled - len(channel_not_found) - len(channel_list),
        channel_not_entitled,
        len(channel_not_found),
    ))

    save_json(channels_file, channel_list)

def check_channels():
    if not channels_file.exists():
        return True

    try:
        channels = load_json(channels_file)
    except (OSError, ValueError, TypeError):
        return True

    if not isinstance(channels, list) or not channels:
        return True

    return any(
        not isinstance(channel, dict)
        or not channel.get('name')
        or not channel.get('url')
        or channel.get('sgtid') is None
        for channel in channels
    )
