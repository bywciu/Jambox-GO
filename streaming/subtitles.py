"""Overlay selectable subtitle packets without rewriting audio or video PES."""
from collections import deque
from datetime import datetime
import html
import re
import threading
from urllib.parse import urljoin

import requests

from helpers import DEBUG, log
from streaming import dvb


def segments(manifest, base):
    when = None
    for line in manifest.splitlines():
        if line.startswith('#EXT-X-PROGRAM-DATE-TIME:'):
            when = datetime.fromisoformat(line.split(':', 1)[1]).timestamp()
        elif line and not line.startswith('#') and when is not None:
            yield when, urljoin(base, line)
            when = None


def seconds(value):
    total = 0
    for part in value.split(':'):
        total = total * 60 + float(part)
    return total


def cues(vtt, when):
    local = re.search(r'LOCAL:([\d:.]+)', vtt)
    base = when - (seconds(local[1]) if local else 0)
    for block in re.split(r'\n\s*\n', vtt.replace('\r', '')):
        timing = re.search(r'([\d:.]+)\s+-->\s+([\d:.]+)[^\n]*\n', block)
        if timing:
            text = html.unescape(re.sub('<[^>]*>', '', block[timing.end():])).strip()
            if text:
                yield base + seconds(timing[1]), base + seconds(timing[2]), text


def poll(track, headers, pending, stop):
    seen = deque(maxlen=32)
    with requests.Session() as session:
        session.headers.update(headers)
        while not stop.is_set():
            try:
                response = session.get(track['URI'], timeout=4)
                response.raise_for_status()
                for when, url in list(segments(response.text, response.url))[-6:]:
                    if stop.is_set():
                        return
                    if when in seen:
                        continue
                    part = session.get(url, timeout=4)
                    part.raise_for_status()
                    pending.extend(cues(part.content.decode('utf-8-sig'), when))
                    seen.append(when)
            except (requests.RequestException, ValueError, KeyError) as exc:
                log(DEBUG, 'TVP subtitles: {}'.format(type(exc).__name__))
            stop.wait(2)


def multiplex(chunks, start, languages, pending, face):
    counters = [0]*len(languages)
    current = [None]*len(languages)
    active = [[] for _ in languages]
    versions = [0]*len(languages)
    buffer = b''
    origin = None
    elapsed = 0
    last_pmt = None
    for chunk in chunks:
        buffer += chunk
        size = len(buffer)//188*188
        output = bytearray()
        for i in range(0, size, 188):
            packet = buffer[i:i+188]
            pid = (packet[1] & 31)<<8 | packet[2]
            if pid == 0x1000 and packet[1] & 64:
                if last_pmt != packet[4:]:
                    last_pmt = packet[4:]
                    modified = dvb.add_tracks(packet, languages)[4:]
                packet = packet[:4] + modified
            output.extend(packet)
            if pid != 0x100 or not packet[1] & 64:
                continue
            offset = 4 + (packet[4]+1 if packet[3] & 32 else 0)
            if offset+14 > 188 or not packet[offset+7] & 128:
                continue
            clock = dvb.pts(packet[offset+9:offset+14])
            if origin is None:
                origin = clock
            # Reordered B frames can arrive with an earlier presentation time.
            elapsed = max(elapsed, ((clock-origin+(1<<32)) % (1<<33))-(1<<32))
            now = start + elapsed/90000
            for index, queue in enumerate(pending):
                while queue:
                    active[index].append(queue.popleft())
                active[index] = [cue for cue in active[index] if cue[1] > now]
                text = '\n'.join(dict.fromkeys(t for a,b,t in active[index] if a <= now < b))
                if text == current[index]:
                    continue
                current[index] = text
                versions[index] += 1
                try:
                    data = dvb.display(text, versions[index], face)
                    for ts in dvb.packets(index, origin + elapsed, data, counters):
                        output.extend(ts)
                except Exception as exc:
                    log(DEBUG, 'Caption rendering failed: {}'.format(type(exc).__name__))
        buffer = buffer[size:]
        if output:
            yield bytes(output)
    if buffer:
        yield buffer


def with_subtitles(chunks, manifest, tracks, headers, language):
    try:
        # Match the HLS demuxer's default live start three segments from the end.
        start = list(segments(manifest, ''))[-3][0]
        face = dvb.font()
        languages = [(language(t.get('LANGUAGE')) or 'und').encode('ascii') for t in tracks]
    except (ValueError, IndexError, OSError):
        yield from chunks
        return
    stop = threading.Event()
    pending = [deque(maxlen=128) for _ in tracks]
    try:
        for track, queue in zip(tracks, pending):
            threading.Thread(target=poll, args=(track, headers, queue, stop), daemon=True).start()
        yield from multiplex(chunks, start, languages, pending, face)
    finally:
        stop.set()
        if hasattr(chunks, 'close'):
            chunks.close()
