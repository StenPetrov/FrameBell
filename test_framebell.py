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


def generate(label='',duration=3):
    return np.frombuffer(subprocess.check_output([
        'node', '-e', "process.stdout.write(Buffer.from(require('./docs/signal.js')(1735689600,process.argv[1],Number(process.argv[2])).buffer))",
        '--', label,str(duration)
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

    def test_clap_delays(self):
        for delay in (.5, 2, 5, 10, 15):
            with self.subTest(delay=delay):
                raw = subprocess.check_output(['node', '-e',
                    "const a=require('./docs/signal.js').clapAudio(1735689600,'',Number(process.argv[1]));"
                    "process.stdout.write(Buffer.from(a.buffer))", str(delay)])
                samples = np.frombuffer(raw, '<f4')
                onset = int(delay*48000)
                np.testing.assert_array_equal(samples[onset:], self.audio)
                self.assertGreater(abs(samples[:2400]).max(), .2)
                if delay <= 2:
                    self.assertFalse(samples[3000:onset].any())
                else:
                    for lead, duration, hz in [(1.5,.1,330),(1,.1,330),(.5,.35,660)]:
                        i = onset - int(lead*48000)
                        tone = samples[i:i+int(duration*48000)]
                        self.assertEqual(abs(np.fft.rfft(tone)).argmax()/duration, hz)
                    self.assertFalse(samples[onset-7000:onset].any())
                self.assertEqual(media.detect_audio(samples[::3].copy())[0], delay)
                countdown = media.Countdown()
                self.assertFalse(countdown.precedes(delay))
                countdown.transition = 0
                self.assertTrue(countdown.precedes(delay))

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

    def test_weak_high_tone_with_echo(self):
        samples = self.audio[::3].copy()
        blocks = samples[3200:41600].reshape(-1,640)
        # Simulate a speaker attenuating 2800 Hz and a reflection of the
        # preceding symbol that exceeds the direct sound in each repetition.
        bins = np.array([40,64,88,112])
        tones = bins[abs(np.fft.rfft(blocks))[:,bins].argmax(axis=1)]
        for i in np.flatnonzero(tones == 112):
            blocks[i] *= .25
            blocks[i] += .09*np.sin(2*np.pi*tones[i-1]*np.arange(640)/640)
        start, stamp, _ = media.detect_audio(samples)
        self.assertEqual(start, 0)
        self.assertEqual(str(stamp), '2025-01-01 00:00:00')

    def test_compact_portrait(self):
        for border in (0,2):
            with self.subTest(extra_border=border):
                self.check_compact_portrait(border)

    def test_dark_blue_portrait(self):
        self.check_compact_portrait(0,blue=(104,43,9))

    def test_compact_landscape(self):
        path = self.root/'landscape.avi'
        video = cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'MJPG'),25,(360,240))
        base = np.full((240,360,3),25,np.uint8)
        for x,y,text in [(105,55,'2026-12-19'),(205,58,'17:13:59')]:
            code = cv2.QRCodeEncoder_create().encode(text)
            base[y:y+66,x:x+50] = cv2.resize(code,(50,66),interpolation=cv2.INTER_AREA)[:,:,None]
        for i in range(-25,100):
            frame = base.copy()
            # The recorder holds the last active frame for one extra frame.
            value = min(i,74)*256//25%256 if 0<=i<=75 else 0x5A
            for j in range(8):
                color = (90,215,245) if value & (128>>j) else (235,125,65)
                cv2.ellipse(frame,(132+13*j,143+j//3),(5,8),0,0,360,color,-1)
            if 76<=i<=78:
                frame[45:180,80:280] = 225 if i<78 else 25
            video.write(frame)
        video.release()
        cues = media.video_cues(path,0,True)
        self.assertEqual(len(cues),1)
        self.assertEqual(cues[0]['start'],1)
        self.assertEqual(cues[0]['time'],'17:13:59')
        self.assertEqual(media.take_bounds(cues[0],None,'end')[0],4.04)
        _,meta = media.process(path,'end',False)
        self.assertEqual(meta['cut'],4.04)

    def test_overexposed_portrait(self):
        self.check_compact_portrait(2, washed=True)

    def test_noisy_rotated_slate_without_flash_or_readable_metadata(self):
        for blue in ((235,125,65),(104,43,9)):
            with self.subTest(blue=blue):
                self.check_rotated_slate(blue)

    def check_rotated_slate(self, blue):
        path = self.root/'rotated.avi'
        writer = cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'MJPG'),25,(320,240))
        rng = np.random.default_rng(1)
        base = np.full((140,220,3),24,np.uint8)
        for x in (35,135):
            base[20:86,x:x+50] = 235
            base[26:80,x+6:x+44] = rng.integers(0,2,(54,38,1))*220
        transform = cv2.getRotationMatrix2D((110,70),123,.72)
        transform[:,2] += [114,52]
        for i in range(-25,100):
            frame = base.copy()
            value = i*256//25%256 if 0<=i<75 else 0x5A
            for j in range(8):
                color = (60,215,245) if value & (128>>j) else blue
                cv2.ellipse(frame,(65+13*j,108),(5,8),0,0,360,color,-1)
            frame = cv2.warpAffine(frame,transform,(320,240))
            writer.write(cv2.add(frame,rng.normal(0,10,frame.shape).astype(np.int16),dtype=cv2.CV_8U))
        writer.release()
        cues = media.video_cues(path,0,True)
        self.assertEqual(len(cues),1)
        self.assertTrue(cues[0]['video_dots'])
        self.assertAlmostEqual(cues[0]['start'],1,delta=.041)
        self.assertEqual(cues[0]['duration'],3)
        self.assertNotIn('date',cues[0])
        self.assertFalse(media.timed_dots([(i/25,.35) for i in range(75)],0,3))

    def test_flash_without_tracking(self):
        # No decoded dots, no known QR locations and only part of the black frame.
        path = self.flash_clip('unreadable')
        video = cv2.VideoCapture(str(path))
        for mode in ('partial','plain','cut'):
            video.set(cv2.CAP_PROP_POS_FRAMES,90)
            detector = media.FlashSearch(25)
            found = []
            for i in range(90,115):
                _,frame = video.read()
                if i==99:
                    before = frame.copy()
                if i>102:
                    frame = before.copy()
                if mode=='plain' and i<100:
                    frame[:] = 110
                if i==102:
                    frame[:,370:] = 125
                if mode=='cut' and i>102:
                    frame[:] = 0
                frame = cv2.rotate(cv2.resize(frame,(320,180)),cv2.ROTATE_90_CLOCKWISE)
                end = detector.scan(frame,i/25)
                if end is not None:
                    found.append(end)
            self.assertEqual(found,[4.] if mode=='partial' else [])
        video.release()

    def check_compact_portrait(self, border, washed=False, blue=(255,135,50)):
        path = self.root/'compact.avi'
        video = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 25, (320, 240))
        base = np.zeros((240,320,3), np.uint8)
        for y,text in [(12,'2026-12-19'), (96,'15:54:58')]:
            code = cv2.QRCodeEncoder_create().encode(text)
            tile = np.pad(code, border, constant_values=255)
            base[y:y+68,133:187] = cv2.resize(tile, (54,68), interpolation=cv2.INTER_AREA)[:,:,None]
        for i in range(-10,85):
            frame = base.copy()
            bits = int(i*256/25)%256 if 0<=i<75 else 0x5A
            for j in range(8):
                color = (95,220,225) if bits & (128>>j) else blue
                if washed:
                    color = (255,255,255) if bits & (128>>j) else (255,245,185)
                center = (117+14*j,198) if washed else (111+14*j,191)
                cv2.circle(frame, center, 6 if washed else 5, color, -1)
            if washed and i not in (33,57):
                # Keep the panel but obscure its data except on isolated frames.
                frame[106:152,140:180] = 255
            video.write(frame)
        video.release()
        cues = media.video_cues(path,0,True)
        self.assertEqual(len(cues),1)
        self.assertEqual(cues[0]['start'],.4)
        self.assertEqual(cues[0]['time'],'15:54:58')

    def flash_clip(self, mode='partial', fps=25):
        path = self.root/f'flash-{mode}.avi'
        video = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), fps, (640,360))
        slate = np.full((180,320,3),20,np.uint8)
        for x in (24,196):
            code = cv2.QRCodeEncoder_create().encode('2026-12-19')
            if x==196 or mode=='unreadable':
                code[4:-4,4:-4] = np.random.default_rng(42).integers(0,2,code[4:-4,4:-4].shape)*255
            slate[12:112,x:x+100] = cv2.resize(code,(100,100),interpolation=cv2.INTER_NEAREST)[:,:,None]
        # Two missing dots prevent the ordinary binary decoder from working.
        for i in (0,1,3,4,6,7):
            cv2.circle(slate,(34+36*i,150),14,(66,218,255) if i%2 else (255,139,65),-1)
        for i in range(5*fps):
            frame = np.full((360,640,3),110,np.uint8)
            screen = frame[80:260,160:480]
            if 1<=i/fps<4:
                screen[:] = slate
            elif 4<=i/fps<4.1:
                target = frame[:70,:] if mode=='outside' else screen
                target[:] = 255 if i/fps<4.05 or mode=='white' else 0
            video.write(frame)
        video.release()
        return path

    def test_flash_fallback(self):
        path = self.flash_clip()
        out, meta = media.process(path,'end',True)
        self.assertEqual((meta['start'],meta['cut']), (1,4))
        self.assertTrue(meta['video_flash'])
        self.assertEqual(meta['date'],'2026-12-19')
        self.assertNotIn('time',meta)
        self.assertTrue(out.is_file())
        missing = self.flash_clip('unreadable',60)
        self.assertEqual(media.detect_video(missing),(1,None,'video'))
        self.assertEqual(len(media.video_cues(missing,0,True)),1)

    def test_ignore_unrelated_flash(self):
        for mode in ('outside','white'):
            self.assertEqual(media.video_cues(self.flash_clip(mode),0,True),[])

    def test_dark_blue_exposure(self):
        for gain in (.65,1,2,4):
            frame = np.full((100,720,3),(18,15,13),np.uint8)
            for i in range(8):
                center = (45+90*i,50)
                color = (66,218,255) if 0xB2 & (128>>i) else (104,43,9)
                cv2.circle(frame,center,40,(255,255,255),3)
                cv2.circle(frame,center,35,color,-1)
            frame = cv2.convertScaleAbs(frame,alpha=gain)
            _,jpeg = cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,60])
            self.assertEqual(media.read_bits(cv2.imdecode(jpeg,1)),0xB2,gain)

    def test_washed_out_dots(self):
        frame = np.zeros((90, 720, 3), np.uint8)
        for i in range(8):
            center = (45+90*i,45)
            color = (147,185,205) if i%2 else (255,139,65)
            cv2.circle(frame, center, 35, color, -1)
        self.assertIsNone(media.read_bits(frame))
        for i in range(8):
            cv2.circle(frame, (45+90*i,45), 40, (255,255,255), 3)
        self.assertEqual(media.read_bits(frame), 0x55)

    def test_free(self):
        response = self.client.post('/api/trim', files=[self.file])
        self.assertEqual(response.status_code, 200, response.content[:250])
        self.assertEqual(response.headers['X-FrameBell-Filename'], 'input-A-12__Z009.zip')
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            meta = json.loads(z.read('input-A-12__Z009.json'))
            self.assertEqual(meta['output'],'input-A-12__Z009.flac')
            self.assertEqual(meta['cut'], 3.5)
            self.assertEqual(meta['date'], '2025-01-01')
            self.assertEqual(meta['label'], 'A-12 /Z009')
            self.assertTrue(z.read(meta['output']).startswith(b'fLaC'))
        self.assertEqual(self.client.post('/api/trim', files=[self.file]*2).status_code, 403)
        self.assertEqual(self.client.post('/api/trim', files=[self.file],data={'embed':'true'}).status_code,403)
        self.assertEqual(self.client.post('/api/trim', files=[self.file],data={'split':'true'}).status_code,403)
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
                self.assertEqual(len(z.namelist()),4)
                self.assertIn(b'2025-01-01', z.read('input-2-A-12__Z009.flac'))
                self.assertIn('input-2-A-12__Z009.json',z.namelist())
        self.client.post('/api/logout',headers=headers).raise_for_status()
        self.assertEqual(self.client.get('/api/me',headers=headers).status_code,401)

    def test_local_pro(self):
        email = 'local@example.org'
        with patch.object(server, 'LOCAL_PRO_HASH', server.digest(email).hex()), \
                patch.object(server, 'SITE', 'http://127.0.0.1:8080/'), \
                patch.dict(server.os.environ, {'ENABLE_LOCAL_PRO': '1'}):
            for address in [email.upper(), 'other@example.org']:
                data = dict(email=address, password='local test password')
                result = self.client.post('/api/auth/register', json=data)
                result.raise_for_status()
                headers = {'Authorization': 'Bearer '+result.json()['token']}
                expected = address.lower() == email
                profile = self.client.get('/api/me', headers=headers).json()
                self.assertEqual(profile['pro'], expected)
                self.assertEqual(profile['local_pro'], expected)
                response = self.client.post('/api/trim', headers=headers, files=[self.file]*2,
                                            data={'embed':'true','split':'true'})
                self.assertEqual(response.status_code, 200 if expected else 403)
                if expected:
                    self.assertEqual(self.client.post('/api/billing', headers=headers).status_code, 409)
                    with patch.dict(server.os.environ, {'ENABLE_LOCAL_PRO': '0'}):
                        self.assertFalse(self.client.get('/api/me', headers=headers).json()['pro'])
                    with patch.object(server, 'SITE', 'https://example.org/'):
                        self.assertFalse(self.client.get('/api/me', headers=headers).json()['pro'])

    def test_media_only(self):
        response = self.client.post('/api/trim',files=[self.file],data={'media_only':'true'})
        response.raise_for_status()
        self.assertEqual(response.headers['X-FrameBell-Filename'],'input-A-12__Z009.flac')
        self.assertTrue(response.content.startswith(b'fLaC'))
        with patch.object(server,'pro',return_value=True):
            response = self.client.post('/api/trim',files=[self.file]*2,data={'media_only':'true'})
        response.raise_for_status()
        self.assertTrue(response.headers['content-type'].startswith('multipart/form-data'))
        self.assertEqual(response.content.count(b'fLaC'),2)
        self.assertIn(b'filename="input-2-A-12__Z009.flac"', response.content)

    def test_unknown_label(self):
        path = self.root/'unknown.mp4'
        self.make_slate(path)
        files = {'clips':('folder/Scene 12.V1.mov',path.read_bytes())}
        with patch.object(server,'pro',return_value=True):
            response = self.client.post('/api/trim',files=files,data={'embed':'true'})
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            self.assertEqual(set(z.namelist()),{'Scene 12.V1.mp4','Scene 12.V1.json'})
            self.assertEqual(json.loads(z.read('Scene 12.V1.json'))['label'],'?')
            out = self.root/'embedded.mp4'
            out.write_bytes(z.read('Scene 12.V1.mp4'))
        info = json.loads(media.run('ffprobe','-v','error','-show_format','-of','json',str(out)))
        self.assertEqual(json.loads(info['format']['tags']['comment'])['label'],'?')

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

    def test_durations(self):
        for duration in (2,5):
            with self.subTest(duration=duration):
                audio = generate('CAM09',duration)
                self.assertEqual(len(audio),duration*48000)
                np.testing.assert_array_equal(audio[-480:],audio[:480])
                samples = np.pad(audio[::3],(16000,64000))
                peaks = list(media.audio_peaks(samples))
                self.assertEqual([(pos,d) for pos,stamp,d in peaks],[(16000,duration)])
                self.assertEqual(media.decode_label(samples[16000:],duration),'CAM09')
                path = self.root/f'silent-{duration}.mp4'
                self.make_slate(path,True,duration=duration)
                _,meta = media.process(path,'end',False)
                self.assertEqual(meta['duration'],duration)
                self.assertEqual(meta['label'],'CAM09')
                self.assertAlmostEqual(meta['cut'],1+duration,delta=.01)
                self.make_slate(path,duration=duration)
                self.assertEqual(media.video_cues(path,0,False)[0]['duration'],duration)

    def make_slate(self, path, live=False, countdown=False, duration=3):
        video = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 25, (800, 480))
        frame = np.zeros((480,800,3),np.uint8)
        for x,text in [(80,'2025-01-01'),(520,'00:00:00')]:
            code = cv2.QRCodeEncoder_create().encode(text)
            frame[50:250,x:x+200] = cv2.resize(code,(200,200),interpolation=cv2.INTER_NEAREST)[:,:,None]
        for i in range(-25,25*(duration+1)):
            frame[300:] = 0
            if countdown and i < 0:
                cv2.circle(frame,(80,280),6,(0,210,255) if i >= -12 else (0,190,30),-1)
                for j in range(8):
                    color = (66,218,255) if 0x5A & (128>>j) else (255,139,65)
                    cv2.circle(frame,(85+90*j,390),35,color,-1)
            if 0<=i<25*duration:
                if live and i%25 == 0:
                    prefix = 'L' if duration==3 else str(duration)
                    for x,text,size in [(325,prefix+':000:CAM09',150),(520,f'00:00:0{4+i//25}',200)]:
                        code = cv2.QRCodeEncoder_create().encode(text)
                        frame[50:50+size,x:x+size] = cv2.resize(code,(size,size),interpolation=cv2.INTER_NEAREST)[:,:,None]
                value = (i%25)*256//25
                for j in range(8):
                    center = (85+90*j,390)
                    cv2.circle(frame,center,40,(255,255,255),3)
                    cv2.circle(frame,center,35,(66,218,255) if value&(128>>j) else (255,139,65),-1)
            video.write(frame)
        video.release()

    def test_silent(self):
        path = self.root/'silent.mp4'
        self.make_slate(path)
        start,stamp,method = media.detect_video(path)
        self.assertAlmostEqual(start,1,delta=.01)
        self.assertEqual(str(stamp),'2025-01-01 00:00:00')

    def test_independent_metadata(self):
        video = self.root/'live.mp4'
        self.make_slate(video, True)
        path = self.root/'merged.input'
        media.run('ffmpeg','-v','error','-i',str(video),'-i',str(self.wav),
                  '-c:v','copy','-c:a','aac','-f','mp4',str(path))
        out, meta = media.process(path,'end',True)
        self.assertEqual(meta['sources'], ['audio','video'])
        self.assertEqual(meta['video_time'], '00:00:04')
        self.assertEqual(meta['time'], meta['audio_time'])
        self.assertEqual(meta['label'], meta['audio_label'])
        self.assertEqual(meta['video_label'], 'CAM09')
        self.assertAlmostEqual(meta['video_start'], 1, delta=.01)
        self.assertAlmostEqual(meta['audio_start'], .5, delta=.001)
        self.assertNotIn('audio_date', meta)

    def test_split(self):
        # Include a marker spanning the first scan window and one after it.
        samples = np.zeros(70*48000, dtype='<i2')
        for i, start in enumerate([1,58,65]):
            samples[start*48000:(start+3)*48000] = generate(f'TAKE{i}')*30000
        path = self.root/'long.wav'
        with wave.open(str(path),'wb') as f:
            f.setparams((1,2,48000,0,'NONE','NONE'))
            f.writeframes(samples.tobytes())
        with patch.object(server,'pro',return_value=True):
            response = self.client.post('/api/trim',files={'clips':('long.wav',path.read_bytes())},
                                        data={'split':'true','edge':'end','embed':'true'})
        response.raise_for_status()
        self.assertEqual(response.headers['X-FrameBell-Filename'], 'framebell-split.zip')
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            manifest = [json.loads(z.read(name)) for name in z.namelist() if name.endswith('.json')]
            self.assertEqual([m['cut'] for m in manifest],[4,61,68])
            self.assertEqual([m.get('stop') for m in manifest],[58,65,None])
            for i, (m,seconds) in enumerate(zip(manifest,[54,4,2])):
                self.assertEqual(m['output'],f'long-take-{i+1:03d}-TAKE{i}.flac')
                clip = self.root/m['output']
                clip.write_bytes(z.read(m['output']))
                duration = media.run('ffprobe','-v','error','-show_entries','format=duration',
                                     '-of','csv=p=0',str(clip))
                self.assertAlmostEqual(float(duration),seconds,places=3)

    def test_split_boundaries(self):
        first = dict(start=1., video_start=1.06)
        second = dict(start=9., video_start=8.9, countdown_start=8.4)
        for edge in ('start','end'):
            cut, stop = media.take_bounds(first, second, edge)
            next_cut, _ = media.take_bounds(second, None, edge)
            self.assertEqual(cut, 1 if edge=='start' else 4.06)
            self.assertEqual(stop, 8.4)
            self.assertLessEqual(stop, next_cut)
        del second['countdown_start']
        self.assertEqual(media.take_bounds(first, second, 'end')[1], 8.9)

    def test_split_video(self):
        slate = self.root/'repeat.mp4'
        self.make_slate(slate, True, countdown=True)
        path = self.root/'two.input'
        media.run('ffmpeg','-v','error','-stream_loop','1','-i',str(slate),
                  '-c:v','copy','-f','mp4',str(path))
        segments = list(media.process_segments(path,'start',False,True))
        self.assertEqual(len(segments),2)
        for i,(out,meta) in enumerate(segments):
            self.assertEqual(meta['label'],'CAM09')
            self.assertAlmostEqual(meta['cut'],1+5*i,delta=.01)
            duration = media.run('ffprobe','-v','error','-show_entries','format=duration',
                                 '-of','csv=p=0',str(out))
            self.assertAlmostEqual(float(duration),4.52 if i==0 else 4,delta=.05)
            if i == 0:
                self.assertAlmostEqual(meta['stop'],5.52,delta=.01)
                # Check actual exported frames, not only the manifest.
                frames = cv2.VideoCapture(str(out))
                while frames.grab():
                    _, last = frames.retrieve()
                frames.release()
                self.assertGreater(int(last[280,80,1]), int(last[280,80,2])+80)

    def test_exclusive_stop_between_output_frames(self):
        source = self.root/'fractional.mp4'
        self.make_slate(source, countdown=True)
        output = self.root/'fractional-cut.mp4'
        # At 25 fps the frame at .520 starts the yellow countdown. After
        # seeking to .035 it would round to .480, inside the .485 duration.
        media.transcode(['-v','error','-i',str(source)], output, True,
                        dict(cut=.035,stop=.520), False)
        frames = cv2.VideoCapture(str(output))
        while frames.grab():
            _, last = frames.retrieve()
        frames.release()
        self.assertGreater(int(last[280,80,1]), int(last[280,80,2])+80)
