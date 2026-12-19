"""FB1 detection and accurate transcoding. All offsets are in seconds."""
import json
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
    return (.94 * np.sin(np.pi*t/.01)**2 *
            np.sin(2*np.pi*(800*t + 300000*t*t))).astype('float32')


def decode(samples):
    # Ignore symbol edges. Combine three hard decisions and use energy for ties.
    blocks = samples[3200:41600].reshape(3, 20, 640)[:, :, 80:-80]
    power = abs(np.fft.rfft(blocks))[:, :, [30, 48, 66, 84]]
    votes = power.argmax(axis=2)
    counts = np.eye(4)[votes].sum(axis=0)
    if (counts.max(axis=1) < 2).sum() > 2:
        return None
    symbols = (counts + power.sum(axis=0)/(power.sum(axis=(0, 2))[:, None]+1e-9)).argmax(axis=1)
    data = symbols.reshape(5, 4) @ [64, 16, 4, 1]
    crc = 0
    for byte in data.tolist():
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (7 if crc & 128 else 0)) & 255
    if crc or not data[:4].any():
        return None
    return EPOCH + timedelta(seconds=int.from_bytes(bytes(data.tolist()[:4]), 'big'))


def detect_audio(samples):
    if len(samples) < 3 * RATE:
        return None
    # Normalized correlation tolerates gain changes between clicks.
    corr = abs(cv2.matchTemplate(samples.reshape(1, -1), click()[None], cv2.TM_CCORR_NORMED)[0])
    near = cv2.dilate(corr[None], np.ones((1, 97), np.uint8))[0]
    size = len(samples) - 3*RATE + 1
    score = corr[:size] + near[44800:44800+size] + near[47840:47840+size]
    peaks = np.flatnonzero((score > .65) & (corr[:size] > .16) &
                          (score == cv2.dilate(score[None], np.ones((1, 801), np.uint8))[0]))
    for pos in peaks:
        stamp = decode(samples[pos:])
        if stamp:
            return float(pos / RATE), stamp, 'audio'
    return None


def read_bits(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (95, 90, 105), (130, 255, 255)) | cv2.inRange(
        hsv, (16, 90, 110), (41, 255, 255))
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
        # The active slate has a bright outline around every bit.
        if sum(frame[max(0,b-int(.72*w)):b,a].min(axis=1).max(initial=0)>145 for a,b in row) >= 5:
            return sum(int(hsv[b,a,0]<60) << (7-i) for i,(a,b) in enumerate(row))
    return None


def read_stamp(frame):
    qr = cv2.QRCodeDetector()
    ok, codes, _, _ = qr.detectAndDecodeMulti(frame)
    if ok:
        for d in codes:
            for t in codes:
                try:
                    return datetime.strptime(d+' '+t, '%Y-%m-%d %H:%M:%S')
                except ValueError:
                    pass
    return None


def detect_video(path):
    video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    observations = []
    stamp = None
    try:
        for _ in range(240*SCAN):
            ok, frame = video.read()
            sec = video.get(cv2.CAP_PROP_POS_MSEC)/1000
            if not ok or sec > SCAN:
                break
            if frame.shape[1] > 960:
                frame = cv2.resize(frame, (960, round(960*frame.shape[0]/frame.shape[1])))
            bits = read_bits(frame)
            if bits is None:
                continue
            if observations and sec-observations[-1][0] > .35:
                observations.clear()
                stamp = None
            observations.append((sec, bits/256))
            if not stamp and len(observations)%4 == 1:
                stamp = read_stamp(frame)
            if stamp and len(observations)>=8 and sec-observations[0][0] >= 2.65:
                start = observations[0][0]
                offsets = [s-v-round(s-v-start) for s,v in observations]
                median = float(np.median(offsets))
                if np.median(abs(np.array(offsets)-median)) < .055:
                    return max(0, median), stamp, 'video'
    finally:
        video.release()
    return None


def run(*args, timeout=120):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout).stdout


def process(path: Path, edge: str, embed: bool):
    formats = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,mp3,aac,wav,flac,avi,mpeg,mpegts,aiff'
    source = ['-v', 'error', '-protocol_whitelist', 'file', '-format_whitelist', formats, '-i', str(path)]
    probe = json.loads(run('ffprobe', *source, '-show_streams', '-show_format', '-of', 'json'))
    streams = {s['codec_type']: s for s in reversed(probe['streams'])
               if not s.get('disposition', {}).get('attached_pic')}
    video = 'video' in streams
    match = None
    if 'audio' in streams:
        raw = run('ffmpeg', '-nostdin', *source, '-map', '0:a:0', '-t', str(SCAN),
                  '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-')
        match = detect_audio(np.frombuffer(raw, '<f4'))
    if not match and video:
        match = detect_video(path)
    if not match:
        raise ValueError('No complete FrameBell found in the first 60 seconds.')
    start, stamp, method = match
    origin = float(probe['format'].get('start_time', 0))
    start += float(streams[method].get('start_time', origin))-origin
    start = max(0, start)
    cut = start + (3 if edge == 'end' else 0)
    if cut >= float(probe['format'].get('duration', 'inf')):
        raise ValueError('No media remains after the cut.')
    metadata = dict(version=1, date=stamp.date().isoformat(), time=stamp.time().isoformat(),
                    method=method, start=round(start, 6), duration=3, cut=round(cut, 6), edge=edge)
    output = path.with_suffix('.mp4' if video else '.flac')
    options = ['-map_metadata', '-1', '-map_chapters', '-1']
    if video:
        options += ['-map', '0:V:0', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'veryfast',
                    '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-movflags', '+faststart']
    else:
        options += ['-map', '0:a:0', '-c:a', 'flac']
    if embed:
        options += ['-metadata', 'comment='+json.dumps(metadata)]
    run('ffmpeg', '-nostdin', *source, '-ss', str(cut), *options, str(output), timeout=900)
    if not run('ffprobe', '-v', 'error', '-show_entries', 'packet=pts', '-read_intervals',
               '%+#1', '-of', 'csv=p=0', str(output)).strip():
        raise ValueError('No media remains after the cut.')
    return output, metadata
