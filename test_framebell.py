import io
import json
import subprocess
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

import media
import server


def generate(label=''):
    return np.frombuffer(subprocess.check_output([
        'node', '-e', "process.stdout.write(Buffer.from(require('./docs/signal.js')(1735689600,process.argv[1]).buffer))",
        '--', label
    ]), '<f4')


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        server.DB = str(cls.root/'test.sqlite')
        cls.client = TestClient(server.app)
        cls.audio = generate()
        cls.wav = cls.root/'test.wav'
        with wave.open(str(cls.wav), 'wb') as f:
            f.setparams((1, 2, 48000, 0, 'NONE', 'NONE'))
            noisy = np.pad(generate('A-12 /Z009'), (24000, 48000))+np.random.default_rng(2).normal(0,.014,216000)
            f.writeframes(np.clip(noisy*32000, -32768, 32767).astype('<i2').tobytes())
        cls.file = ('clips', ('input.wav', cls.wav.read_bytes(), 'audio/wav'))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_click_levels(self):
        for offset in (0, 134400, 143520):
            click = self.audio[offset:offset+480]
            self.assertEqual(abs(click).max(), 1)
            self.assertGreater(np.sqrt(np.mean(click**2)), .65)
            np.testing.assert_array_equal(click, self.audio[:480])
        self.assertAlmostEqual(float(abs(self.audio[9600:124800]).max()), .24)

    def test_labels(self):
        self.assertIsNone(media.decode_label(self.audio[::3]))
        for label in ('A', '  A /-  ', '0123456789', 'Z-99/TAKE1', '----------'):
            samples = generate(label)
            self.assertEqual(len(samples), len(self.audio))
            np.testing.assert_array_equal(samples[:9600], self.audio[:9600])
            np.testing.assert_array_equal(samples[124800:], self.audio[124800:])
            signal = samples[::3].copy()
            signal[3200:16000] = 0
            self.assertEqual(media.decode_label(signal), label)
            self.assertEqual(str(media.decode(signal)), '2025-01-01 00:00:00')

    def test_signal(self):
        self.assertEqual(len(self.audio), 144000)
        samples = self.audio[::3].copy()
        samples[3200:16000] = 0
        start, stamp, method = media.detect_audio(samples)
        self.assertEqual(start, 0)
        self.assertEqual(str(stamp), '2025-01-01 00:00:00')
        samples[3200:41600] = 0
        self.assertIsNone(media.detect_audio(samples))

    def test_free(self):
        response = self.client.post('/api/trim', files=[self.file])
        self.assertEqual(response.status_code, 200, response.content[:250])
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            meta = json.loads(z.read('metadata.json'))[0]
            self.assertEqual(meta['cut'], 3.5)
            self.assertEqual(meta['date'], '2025-01-01')
            self.assertEqual(meta['label'], 'A-12 /Z009')
            self.assertTrue(z.read(meta['output']).startswith(b'fLaC'))
        self.assertEqual(self.client.post('/api/trim', files=[self.file]*2).status_code, 403)
        self.assertEqual(self.client.post('/api/trim', files=[self.file],data={'embed':'true'}).status_code,403)
        self.assertEqual(self.client.post('/api/trim', files={'clips':('bad.wav',b'bad')}).status_code,422)

    def test_account(self):
        data = dict(email='user@example.org',password='test password 123')
        self.client.post('/api/auth/register',json=data).raise_for_status()
        token = self.client.post('/api/auth/login',json=data).json()['token']
        headers = {'Authorization':'Bearer '+token}
        self.assertFalse(self.client.get('/api/me',headers=headers).json()['pro'])
        with server.database() as db:
            db.execute("UPDATE users SET customer='cus_test'")
        with patch.object(server,'PRICE','price_test'), patch.object(server.stripe,'api_key','test'), \
                patch.object(server.stripe.Subscription,'list') as subscriptions:
            subscriptions.return_value.data = [object()]
            response = self.client.post('/api/trim', headers=headers, files=[self.file]*2,
                                        data={'embed':'true','edge':'start'})
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as z:
                self.assertEqual(len(z.namelist()),3)
                self.assertIn(b'2025-01-01', z.read('clip-2.flac'))
        self.client.post('/api/logout',headers=headers).raise_for_status()
        self.assertEqual(self.client.get('/api/me',headers=headers).status_code,401)

    def test_mp4(self):
        path = self.root/'video.input'
        media.run('ffmpeg','-v','error','-f','lavfi','-i','color=size=320x240:rate=30:duration=4.5',
                  '-i',str(self.wav),'-c:a','aac','-b:a','64k','-f','mp4',str(path))
        out, meta = media.process(path,'start',True)
        self.assertAlmostEqual(meta['cut'],.5,places=3)
        self.assertEqual(meta['label'], 'A-12 /Z009')
        info = json.loads(media.run('ffprobe','-v','error','-show_format','-of','json',str(out)))['format']
        self.assertAlmostEqual(float(info['duration']),4,delta=.04)
        self.assertEqual(json.loads(info['tags']['comment']),meta)

    def test_silent(self):
        path = self.root/'silent.mp4'
        video = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 25, (800, 480))
        frame = np.zeros((480,800,3),np.uint8)
        for x,text in [(80,'2025-01-01'),(520,'00:00:00')]:
            code = cv2.QRCodeEncoder_create().encode(text)
            frame[50:250,x:x+200] = cv2.resize(code,(200,200),interpolation=cv2.INTER_NEAREST)[:,:,None]
        for i in range(-25,100):
            frame[300:] = 0
            if 0<=i<75:
                value = (i%25)*256//25
                for j in range(8):
                    center = (85+90*j,390)
                    cv2.circle(frame,center,40,(255,255,255),3)
                    cv2.circle(frame,center,35,(66,218,255) if value&(128>>j) else (255,139,65),-1)
            video.write(frame)
        video.release()
        start,stamp,method = media.detect_video(path)
        self.assertAlmostEqual(start,1,delta=.01)
        self.assertEqual(str(stamp),'2025-01-01 00:00:00')
