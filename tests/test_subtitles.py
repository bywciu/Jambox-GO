from collections import deque
import json
import shutil
import subprocess
import unittest

from streaming import dvb, subtitles


class SubtitleTests(unittest.TestCase):
    def test_cue_clock(self):
        text = ('WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:01.000,MPEGTS:90000\n\n'
                '00:00:01.500 --> 00:00:03.000 align:center\n<b>Test</b> &amp; test\n')
        self.assertEqual(list(subtitles.cues(text, 100)), [(100.5, 102, 'Test & test')])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg needed')
    def test_selectable_captions_preserve_av(self):
        source = subprocess.check_output(
            'ffmpeg -v error -f lavfi -i color=s=1280x720:r=25 -f lavfi -i anullsrc '
            '-t 4 -map 0:v -map 1:a -map 1:a -c:v libx264 -c:a aac -f mpegts pipe:1'.split(),
            timeout=30)
        chunks = (source[i:i+1001] for i in range(0, len(source), 1001))
        queue = deque([(0.5, 2, 'Za\u017c\u00f3\u0142\u0107')])
        output = b''.join(subtitles.multiplex(chunks, 0, [b'pol'], [queue], dvb.font()))
        # Compare whole TS packets, including PTS, DTS, PCR and both audio streams.
        def av(data):
            for i in range(0, len(data), 188):
                packet = data[i:i+188]
                self.assertEqual(packet[0], 71)
                if ((packet[1] & 31)<<8 | packet[2]) not in (0x1000, 0x800):
                    yield packet
        self.assertEqual(list(av(source)), list(av(output)))
        probe = subprocess.check_output(
            'ffprobe -v error -show_entries stream=codec_name:stream_tags=language -of json pipe:0'.split(),
            input=output, timeout=15)
        tracks = json.loads(probe)['streams']
        self.assertEqual([t['codec_name'] for t in tracks], ['h264','aac','aac','dvb_subtitle'])
        self.assertEqual(tracks[-1]['tags']['language'], 'pol')
        # Render only in the test. The delivered video stays untouched.
        decoded = subprocess.run([
            'ffmpeg','-v','error','-i','pipe:0','-filter_complex',
            '[0:v][0:s]overlay,scale=160:90','-t','3','-pix_fmt','gray','-f','rawvideo','pipe:1'
        ], input=output, capture_output=True, check=True, timeout=20)
        self.assertFalse(decoded.stderr)
        def brightness(frame):
            return max(decoded.stdout[frame*14400:(frame+1)*14400])
        self.assertLessEqual(brightness(2), 2)
        self.assertGreater(brightness(25), 10)
        self.assertLessEqual(brightness(65), 2)
