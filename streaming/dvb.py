"""DVB bitmap captions for the single-program MPEG-TS emitted by FFmpeg."""
from itertools import groupby
from struct import pack
import textwrap

from PIL import Image, ImageDraw, ImageFont


def font():
    for path in ('/usr/share/fonts/dejavu/DejaVuSans.ttf', 'DejaVuSans.ttf', 'arial.ttf'):
        try:
            return ImageFont.truetype(path, 32)
        except OSError:
            continue
    raise OSError('Install DejaVu Sans for TVP captions')


def field(image, parity):
    # EN 300 743, 8-bit pixel code strings, interlaced top/bottom fields.
    raw = image.tobytes()
    data = bytearray()
    for y in range(parity, image.height, 2):
        data.append(0x12)
        for pixel, run in groupby(raw[y*image.width:(y+1)*image.width]):
            count = sum(1 for _ in run)
            while count:
                size = min(count, 127)
                if size < 4:
                    data.extend(bytes([pixel]) * size)
                else:
                    data.extend((0, 128 | size, pixel))
                count -= size
        data.extend((0, 0, 0xf0))
    return bytes(data)


def display(text, version, face):
    def segment(kind, payload=b''):
        return pack('>BBHH', 15, kind, 1, len(payload)) + payload

    v = (version & 15) << 4
    page = bytes([15, v | 7])
    result = segment(0x14, pack('>BHH', v | 7, 1279, 719))
    if text:
        lines = [line for row in text.splitlines() for line in textwrap.wrap(row, 45)][:4]
        height = 44 * len(lines) + 12
        image = Image.new('L', (1120, height), 1)
        draw = ImageDraw.Draw(image)
        for i, line in enumerate(lines):
            draw.text((560, 28 + i*44), line, font=face, anchor='mm', fill=255)
        image = image.point([1 if x < 128 else 2 for x in range(256)])
        result += segment(0x10, page + pack('>BBHH', 0, 255, 80, 660-height))
        result += segment(0x12, bytes([0, v | 15, 1, 0x3f, 16, 128, 128, 60,
                                       2, 0x3f, 235, 128, 128, 0]))
        # Leave two background pixels for decoders that check bounds before EOL.
        result += segment(0x11, pack('>BBHHBBBBHHH', 0, v | 15, 1122, height,
                                      0x6f, 0, 1, 3, 0, 0, 0xf000))
        top, bottom = field(image, 0), field(image, 1)
        result += segment(0x13, pack('>HBHH', 0, v | 1, len(top), len(bottom)) + top + bottom)
    else:
        result += segment(0x10, page)
    return b'\x20\x00' + result + segment(0x80) + b'\xff'


def crc32_mpeg(data):
    crc = 0xffffffff
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    return pack('>I', crc)


def add_tracks(packet, languages):
    # FFmpeg defaults to PMT PID 0x1000, elementary streams starting at 0x100.
    if packet[3] & 0x30 != 0x10 or packet[4:6] != b'\x00\x02':
        return packet
    end = 8 + ((packet[6] & 15) << 8 | packet[7])
    if end + 15*len(languages) > 188:
        return packet
    section = bytearray(packet[5:end-4])
    for i, lang in enumerate(languages):
        section.extend(pack('>BHHBB3sBHH', 6, 0xe000 | (0x800+i), 0xf00a,
                            0x59, 8, lang, 0x10, 1, 1))
    section[1:3] = pack('>H', 0xb000 | (len(section)+1))
    return (packet[:5] + section + crc32_mpeg(section)).ljust(188, b'\xff')


def pts(data):
    return ((data[0] & 14)<<29 | data[1]<<22 | (data[2]>>1)<<15 |
            data[3]<<7 | data[4]>>1)


def packets(index, clock, payload, counters):
    if len(payload) > 65527:
        return
    stamp = pack('>BHH', 0x21 | ((clock >> 29) & 14),
                 ((clock >> 14) & 0xfffe) | 1, ((clock << 1) & 0xfffe) | 1)
    pes = b'\x00\x00\x01\xbd' + pack('>H', len(payload)+8) + b'\x84\x80\x05' + stamp + payload
    for offset in range(0, len(pes), 184):
        part = pes[offset:offset+184]
        pad = 184-len(part)
        extra = (bytes([pad-1]) + b'\x00'*(pad>1)).ljust(pad, b'\xff') if pad else b''
        pid = 0x800 + index
        yield pack('>BHB', 71, pid | (0 if offset else 0x4000),
                   (0x30 if pad else 0x10) | counters[index]) + extra + part
        counters[index] = (counters[index]+1) % 16
