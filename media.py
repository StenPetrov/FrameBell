"""FB1 detection and accurate transcoding. All offsets are in seconds."""
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

RATE = 16000
SCAN = 60
EPOCH = datetime(1970, 1, 1)
cv2.setNumThreads(1)


def click():
    t = np.arange(160) / RATE
    fade = np.clip(np.minimum(t, 479/48000-t)/.0005, 0, 1)
    return (fade *
            np.sin(2*np.pi*(800*t + 300000*t*t))).astype('float32')


def decode_packet(power, bits_per_symbol):
    # Combine three hard decisions and use energy for ties.
    votes = power.argmax(axis=2)
    counts = np.eye(1 << bits_per_symbol)[votes].sum(axis=0)
    if (counts.max(axis=1) < 2).sum() > 2:
        return None
    symbols = (counts + power.sum(axis=0)/(power.sum(axis=(0, 2))[:, None]+1e-9)).argmax(axis=1)
    bits = (symbols[:, None] >> np.arange(bits_per_symbol-1, -1, -1)) & 1
    data = np.packbits(bits).tobytes()
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (7 if crc & 128 else 0)) & 255
    return None if crc else data[:-1]


def decode(samples):
    blocks = samples[3200:41600].reshape(3, 20, 640)[:, :, 80:-80]
    power = abs(np.fft.rfft(blocks))[:, :, [30, 48, 66, 84]]
    data = decode_packet(power, 2)
    if data is None:
        # Speaker response and room reflections can make a fading tone
        # louder than the next one. Partially equalize the four channels
        # and retry the same repetition and CRC checks. Limit noise gain
        # when a frequency is absent or rare in this timestamp.
        levels = np.percentile(power, 95, axis=(0, 1))
        relative = levels / (levels.max() + 1e-9)
        data = decode_packet(power / np.maximum(relative, .1)**.6, 2)
    if not data or not any(data):
        return None
    return EPOCH + timedelta(seconds=int.from_bytes(data, 'big'))


def decode_label(samples):
    alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ -/'
    # Each 800 ms repetition has 24 symbols of 32 ms and 32 ms of silence.
    repeats = samples[3200:41600].reshape(3, 12800)
    blocks = repeats[:, :12288].reshape(3, 24, 512)[:, :, 56:-56]
    power = abs(np.fft.rfft(blocks))[:, :, [30, 35, 45, 50, 60, 65, 75, 80]]
    data = decode_packet(power, 3)
    if not data or data[0] >> 4 != 10:
        return None
    packed = int.from_bytes(data, 'big')
    codes = [(packed >> shift) & 63 for shift in range(54, -1, -6)]
    while codes and codes[-1] == 0:
        codes.pop()
    if not codes or not all(1 <= code <= len(alphabet) for code in codes):
        return None
    return ''.join(alphabet[code-1] for code in codes)


def audio_peaks(samples):
    if len(samples) < 3 * RATE:
        return None
    # Normalized correlation tolerates gain changes between clicks.
    corr = abs(cv2.matchTemplate(samples.reshape(1, -1), click()[None], cv2.TM_CCORR_NORMED)[0])
    near = cv2.dilate(corr[None], np.ones((1, 97), np.uint8))[0]
    size = len(samples) - 3*RATE + 1
    score = corr[:size] + near[44800:44800+size] + near[47840:47840+size]
    peaks = np.flatnonzero((score > .65) & (corr[:size] > .16) &
                          (score == cv2.dilate(score[None], np.ones((1, 801), np.uint8))[0]))
    previous = -3*RATE
    for pos in peaks:
        if pos-previous < 2.9*RATE:
            continue
        stamp = decode(samples[pos:])
        if stamp:
            previous = pos
            yield int(pos), stamp


def detect_audio(samples):
    return next(((pos/RATE, stamp, 'audio') for pos, stamp in audio_peaks(samples)), None)


def cue(start, stamp, method, label=None):
    data = dict(start=round(max(0., start), 6), date=stamp.date().isoformat(),
                time=stamp.time().isoformat(), method=method)
    if label:
        data['label'] = label
    return data


def audio_cues(source, offset, split):
    # Overlap windows so an entire signal is available at each boundary.
    base = 0
    results = []
    while True:
        seek = ['-ss', str(base+offset)] if base else []
        raw = run('ffmpeg', '-nostdin', *seek, *source, '-map', '0:a:0', '-t', str(SCAN),
                  '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-')
        samples = np.frombuffer(raw, '<f4')
        for pos, stamp in audio_peaks(samples):
            start = base + offset + pos/RATE
            if not results or start-results[-1]['start'] >= 2.9:
                results.append(cue(start, stamp, 'audio', decode_label(samples[pos:])))
        if not split or len(samples) < (SCAN-1)*RATE:
            return results
        base += SCAN-4


def read_bits(frame, countdown=None, sec=0):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    # Camera exposure and screen refresh can desaturate individual dots.
    # Still require the complete row, white rings and animated bit pattern.
    mask = cv2.inRange(hsv, (95, 48, 105), (130, 255, 255)) | cv2.inRange(
        hsv, (16, 48, 110), (41, 255, 255))
    circles = []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w >= 9 and .72 < w/h < 1.35 and cv2.contourArea(c) > .56*w*h:
            circles.append((x+w//2, y+h//2, w))
    circles.sort()
    for x, y, w in circles[:100]:
        row = [(a,b) for a,b,d in circles if a >= x and abs(b-y)<.65*w and abs(w-d)<.3*w][:8]
        if len(row) != 8 or np.max(abs(np.diff([a for a,b in row])/w-1.28)) > .32:
            continue
        value = sum(int(hsv[b,a,0]<60) << (7-i) for i,(a,b) in enumerate(row))
        # The active slate has a bright outline around every bit.
        if sum(frame[max(0,b-int(.72*w)):b,a].min(axis=1).max(initial=0)>145 for a,b in row) >= 5:
            return value
        if countdown is not None and value == 0x5A:
            countdown.observe(hsv, sec, x, y, w)
    return None


class Countdown:
    """Track the ready indicator changing from green to yellow on an idle slate."""
    def __init__(self):
        self.green = []
        self.last_idle = self.transition = float('-inf')

    def precedes(self, start):
        elapsed = start - self.transition
        return any(-.18 <= elapsed-delay <= .3 for delay in (.5, 2, 5, 10, 15))

    def observe(self, hsv, sec, x, y, width):
        left = max(0, x-width)
        panel = hsv[:max(0,y-width), left:x+6*width]
        if not panel.size:
            return
        mask = cv2.inRange(panel, (16,60,110), (94,255,255))
        green = []
        for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            a,b,w,h = cv2.boundingRect(contour)
            if not (3 <= w <= width*.42 and .65 < w/h < 1.5 and cv2.contourArea(contour) >= .35*w*h):
                continue
            cx, cy = a+w//2, b+h//2
            hue = panel[cy,cx,0]
            if 42 <= hue <= 94:
                green.append((cx+left,cy))
            elif 16 <= hue <= 41 and sec-self.last_idle < .16:
                if any(abs(cx+left-u) <= w and abs(cy-v) <= h for u,v in self.green):
                    self.transition = sec
        self.green = green
        self.last_idle = sec


def slate_codes(frame):
    detector = cv2.QRCodeDetector()
    _, codes, _, _ = detector.detectAndDecodeMulti(frame)
    found = set(codes)
    if len(found) >= 3:
        return found
    # Multi-code detection often misses the smaller label. Retry isolated
    # white panels at a common resolution, including the quiet zone.
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    panels = cv2.findContours(cv2.threshold(gray, 170, 255, cv2.THRESH_BINARY)[1],
                              cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    for panel in sorted(panels, key=cv2.contourArea, reverse=True)[:16]:
        x, y, w, h = cv2.boundingRect(panel)
        if min(w,h) < 42 or not .7 < w/h < 1.4 or cv2.contourArea(panel) < .82*w*h:
            continue
        crop = gray[y:y+h,x:x+w]
        tile = cv2.resize(crop, (232,232), interpolation=cv2.INTER_LINEAR)
        text, _, _ = detector.detectAndDecode(tile)
        if not text and max(w,h) < 128:
            # Sample the version-1 grid (21 modules plus four on each side).
            grid = cv2.resize(crop, (29,29), interpolation=cv2.INTER_AREA)
            grid = cv2.threshold(grid, 128, 255, cv2.THRESH_BINARY)[1]
            tile = cv2.resize(grid, (232,232), interpolation=cv2.INTER_NEAREST)
            text, _, _ = detector.detectAndDecode(tile)
        if text:
            found.add(text)
    return found


def read_codes(frame):
    codes = slate_codes(frame)
    stamp = label = millis = None
    if codes:
        date = next((v for v in codes if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', v)), None)
        clock = next((v for v in codes if re.fullmatch(r'[0-9]{2}:[0-9]{2}:[0-9]{2}', v)), None)
        if date and clock:
            try:
                stamp = datetime.fromisoformat(date+'T'+clock)
            except ValueError:
                pass
        for text in codes:
            match = re.fullmatch(r'L:([0-9]{3}):([0-9A-Z /-]{1,10})', text)
            if match:
                millis, label = int(match[1]), match[2]
    return stamp, label, millis


def read_stamp(frame):
    return read_codes(frame)[0]


def video_cues(path, offset, split):
    video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    observations, stamps, results = [], [], []
    label = millis = None
    skip_until = next_read = 0
    countdown = Countdown() if split else None
    try:
        while video.grab():
            sec = video.get(cv2.CAP_PROP_POS_MSEC)/1000
            if not split and sec > SCAN:
                break
            if sec < skip_until:
                continue
            ok, frame = video.retrieve()
            if not ok:
                continue
            if frame.shape[1] > 960:
                frame = cv2.resize(frame, (960, round(960*frame.shape[0]/frame.shape[1])))
            bits = read_bits(frame, countdown, sec)
            if bits is None:
                if countdown is None or countdown.last_idle != sec:
                    skip_until = sec+.08
                continue
            if observations and sec-observations[-1][0] > .35:
                observations.clear()
                stamps.clear()
                label = millis = None
            observations.append((sec, bits/256))
            if sec >= next_read:
                stamp, text, ms = read_codes(frame)
                next_read = sec + (.3 if stamp else .1)
                if stamp:
                    stamps.append((sec, stamp))
                if text:
                    label, millis = text, ms
            if len(observations)<8 or sec-observations[0][0] < 2.65:
                continue
            first = observations[0][0]
            offsets = [s-v-round(s-v-first) for s,v in observations]
            start = float(np.median(offsets))
            if stamps and np.median(abs(np.array(offsets)-start)) < .055:
                # Old slates froze the clock. New ones advance through second
                # and day boundaries. A label QR supplies the onset fraction.
                stamp = stamps[0][1]
                if millis is not None and stamps[-1][1] != stamp:
                    estimates = [dt-timedelta(seconds=int(max(0, s-start+millis/1000)))
                                 for s,dt in stamps]
                    stamp = max(estimates, key=estimates.count)
                elif stamps[-1][1] != stamp:
                    stamp -= timedelta(seconds=int(max(0, stamps[0][0]-start)))
                item = cue(start+offset, stamp, 'video', label)
                if countdown and countdown.precedes(start):
                    item['countdown_start'] = round(max(0., countdown.transition+offset), 6)
                results.append(item)
                if not split:
                    break
                skip_until = start+2.99
                observations.clear()
                stamps.clear()
                label = millis = None
            elif sec-first > 3.1:
                observations.clear()
                stamps.clear()
                label = millis = None
    finally:
        video.release()
    return results


def detect_video(path):
    matches = video_cues(path, 0, False)
    if matches:
        item = matches[0]
        return item['start'], datetime.fromisoformat(item['date']+'T'+item['time']), 'video'


def merge_cues(audio, video):
    # Match by position in the recording, never by the clock being compared.
    merged = []
    a = v = 0
    while a < len(audio) or v < len(video):
        if a == len(audio) or (v < len(video) and video[v]['start'] < audio[a]['start']-1.45):
            merged.append(video[v])
            v += 1
        elif v == len(video) or audio[a]['start'] < video[v]['start']-1.45:
            merged.append(audio[a])
            a += 1
        else:
            item = {**video[v], **audio[a], 'sources': ['audio', 'video']}
            for key in ('date', 'time', 'start', 'label'):
                if key in audio[a] and key in video[v] and audio[a][key] != video[v][key]:
                    item['audio_'+key] = audio[a][key]
                    item['video_'+key] = video[v][key]
            merged.append(item)
            a += 1
            v += 1
    return merged


def run(*args, timeout=120):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout).stdout


def process(path: Path, edge: str, embed: bool):
    return next(process_segments(path, edge, embed, False))


def label_suffix(label):
    return '-'+label.replace('/', '_').replace(' ', '_') if label else ''


def take_bounds(item, following, edge):
    # A display can lag the audio. Exclude the whole marker across both
    # streams when trimming to its end, and never cross the next onset.
    visual = item.get('video_start', item['start'])
    cut = max(item['start'], visual)+3 if edge == 'end' else min(item['start'], visual)
    stop = None
    if following:
        stop = min(following.get(k, following['start'])
                   for k in ('start', 'video_start', 'countdown_start'))
    return round(cut, 6), stop


def process_segments(path: Path, edge: str, embed: bool, split: bool):
    formats = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,mp3,aac,wav,flac,avi,mpeg,mpegts,aiff'
    source = ['-v', 'error', '-protocol_whitelist', 'file', '-format_whitelist', formats, '-i', str(path)]
    probe = json.loads(run('ffprobe', *source, '-show_streams', '-show_format', '-of', 'json'))
    streams = {s['codec_type']: s for s in reversed(probe['streams'])
               if not s.get('disposition', {}).get('attached_pic')}
    video = 'video' in streams
    origin = float(probe['format'].get('start_time', 0))
    duration = float(probe['format'].get('duration', 'inf'))
    offsets = {k: float(s.get('start_time', origin))-origin for k,s in streams.items()}
    audio = audio_cues(source, offsets['audio'], split) if 'audio' in streams else []
    visual = video_cues(path, offsets['video'], split) if video else []
    cues = merge_cues(audio, visual)
    if not cues:
        raise ValueError('No complete FrameBell found.' if split else
                         'No complete FrameBell found in the first 60 seconds.')
    if not split:
        cues = cues[:1]
    emitted = False
    for i, item in enumerate(cues):
        cut = round(item['start'] + (3 if edge == 'end' else 0), 6)
        stop = None
        if split:
            cut, stop = take_bounds(item, cues[i+1] if i+1 < len(cues) else None, edge)
        if cut >= (stop if stop is not None else duration):
            continue
        metadata = dict(version=1, **item, duration=3, cut=cut, edge=edge)
        if split:
            metadata['take'] = i+1
            if stop is not None:
                metadata['stop'] = stop
        name = path.stem + (f'-take-{i+1:03d}' if split else '') + label_suffix(item.get('label'))
        output = path.with_name(name + ('.mp4' if video else '.flac'))
        transcode(source, output, video, metadata, embed)
        emitted = True
        yield output, metadata
    if not emitted:
        raise ValueError('No media remains after the cut.')


def transcode(source, output, video, metadata, embed):
    options = ['-map_metadata', '-1', '-map_chapters', '-1']
    length = round(metadata['stop']-metadata['cut'], 6) if 'stop' in metadata else None
    if video:
        # Trim before the encoder rounds timestamps to the output frame rate.
        # Otherwise a frame at the exclusive boundary can round into this take.
        filters = [f'trim=end={length:.6f}'] if length is not None else []
        filters.append('pad=ceil(iw/2)*2:ceil(ih/2)*2')
        options += ['-map', '0:V:0', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'veryfast',
                    '-vf', ','.join(filters), '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-movflags', '+faststart']
    else:
        options += ['-map', '0:a:0', '-c:a', 'flac']
    if embed:
        options += ['-metadata', 'comment='+json.dumps(metadata)]
    if length is not None:
        options += ['-t', f'{length:.6f}']
    run('ffmpeg', '-nostdin', '-ss', str(metadata['cut']), *source, *options, str(output), timeout=900)
    if not run('ffprobe', '-v', 'error', '-show_entries', 'packet=pts', '-read_intervals',
               '%+#1', '-of', 'csv=p=0', str(output)).strip():
        raise ValueError('No media remains after the cut.')
