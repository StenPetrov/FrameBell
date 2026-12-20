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


def decode_packet(power, bits_per_symbol, checksum_mask=0):
    # Combine repeated hard decisions and use energy for ties.
    votes = power.argmax(axis=2)
    counts = np.eye(1 << bits_per_symbol)[votes].sum(axis=0)
    if (counts.max(axis=1) < 2).sum() > 2:
        return None
    symbols = (counts + power.sum(axis=0)/(power.sum(axis=(0, 2))[:, None]+1e-9)).argmax(axis=1)
    bits = (symbols[:, None] >> np.arange(bits_per_symbol-1, -1, -1)) & 1
    data = np.packbits(bits).tobytes()
    data = data[:-1] + bytes([data[-1] ^ checksum_mask])
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (7 if crc & 128 else 0)) & 255
    return None if crc else data[:-1]


REPEATS = {2:2, 3:3, 5:5}


def decode(samples, duration=3):
    count = REPEATS[duration]
    mask = duration if duration != 3 else 0
    blocks = samples[3200:3200+12800*count].reshape(count, 20, 640)[:, :, 80:-80]
    power = abs(np.fft.rfft(blocks))[:, :, [30, 48, 66, 84]]
    data = decode_packet(power, 2, mask)
    if data is None:
        # Speaker response and room reflections can make a fading tone
        # louder than the next one. Partially equalize the four channels
        # and retry the same repetition and CRC checks. Limit noise gain
        # when a frequency is absent or rare in this timestamp.
        levels = np.percentile(power, 95, axis=(0, 1))
        relative = levels / (levels.max() + 1e-9)
        data = decode_packet(power / np.maximum(relative, .1)**.6, 2, mask)
    if not data or not any(data):
        return None
    return EPOCH + timedelta(seconds=int.from_bytes(data, 'big'))


def decode_label(samples, duration=3):
    count = REPEATS[duration]
    alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ -/'
    # Each 800 ms repetition has 24 symbols of 32 ms and 32 ms of silence.
    repeats = samples[3200:3200+12800*count].reshape(count, 12800)
    blocks = repeats[:, :12288].reshape(count, 24, 512)[:, :, 56:-56]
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
    if len(samples) < min(REPEATS) * RATE:
        return None
    # Normalized correlation tolerates gain changes between clicks.
    corr = abs(cv2.matchTemplate(samples.reshape(1, -1), click()[None], cv2.TM_CCORR_NORMED)[0])
    near = cv2.dilate(corr[None], np.ones((1, 97), np.uint8))[0]
    candidates = []
    for duration in REPEATS:
        size = len(samples) - duration*RATE + 1
        if size <= 0:
            continue
        a, b = duration*RATE-3200, duration*RATE-160
        score = corr[:size] + near[a:a+size] + near[b:b+size]
        peaks = np.flatnonzero((score > .65) & (corr[:size] > .16) &
                              (score == cv2.dilate(score[None], np.ones((1, 801), np.uint8))[0]))
        candidates.extend((int(pos),duration) for pos in peaks)
    available = 0
    for pos,duration in sorted(candidates):
        if pos < available:
            continue
        stamp = decode(samples[pos:],duration)
        if stamp:
            available = pos+(duration-.1)*RATE
            yield pos, stamp, duration


def detect_audio(samples):
    return next(((pos/RATE, stamp, 'audio') for pos, stamp, _ in audio_peaks(samples)), None)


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
        for pos, stamp, duration in audio_peaks(samples):
            start = base + offset + pos/RATE
            if not results or start-results[-1]['start'] >= results[-1]['duration']-.1:
                results.append(dict(cue(start, stamp, 'audio', decode_label(samples[pos:],duration)), duration=duration))
        if not split or len(samples) < (SCAN-1)*RATE:
            return results
        base += SCAN-max(REPEATS)-1


def read_bits(frame, countdown=None, sec=0, rows=None):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    # Camera exposure and screen refresh can desaturate individual dots.
    # Still require the complete row, white rings and animated bit pattern.
    mask = cv2.inRange(hsv, (95, 48, 105), (130, 255, 255)) | cv2.inRange(
        hsv, (16, 48, 110), (41, 255, 255))
    circles, candidates = [], []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w >= 9 and .72 < w/h < 1.35 and cv2.contourArea(c) > .56*w*h:
            circles.append((x+w//2, y+h//2, w))
        if rows is not None and w>=5 and .5<w/h<1.6 and cv2.contourArea(c)>.45*w*h:
            candidates.append((x+w//2,y+h//2,w))
    # Small, stretched or missing dots may still locate the end flash.
    candidates.sort()
    for x,y,w in candidates[:100]:
        xs = [a for a,b,d in candidates if a>=x and abs(b-y)<w and abs(w-d)<.4*w][:8]
        if len(xs)>=5 and 5*w <= xs[-1]-x <= 11*w:
            rows.append((x,y,xs[-1]-x,w))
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


def bright_row(frame, x, y, w, h):
    """Recover blue vs clipped yellow when exposure washes out the dot centers."""
    # Anchor to the upper panel, since a camera overlay can distort the lower one.
    q = np.arange(8)-3.5
    xs = np.int32(x+w*(.61+q*.26))
    ys = np.int32(y+h*(2.73-q*.014))
    r, d = max(1,round(w*.055)), round(h*.18)
    if xs.min()<r or ys.min()<d or xs.max()+r>=frame.shape[1] or ys.max()+d>=frame.shape[0]:
        return None
    # Find the brightest horizontal band and average across compression artifacts.
    j,i = np.mgrid[-d:d+1,-r:r+1]
    rows = frame[ys[:,None,None]+j,xs[:,None,None]+i].mean(axis=2)
    height = max(3,round(h*.11))
    start = np.convolve(rows.mean(axis=(0,2)), np.ones(height), 'valid').argmax()
    colors = rows[:,start:start+height].mean(axis=1)
    contrast = colors[:,2]-colors[:,0]
    if colors.mean() > 190 and colors[:,1].min() > 135 and contrast.min() < -35:
        return int(np.packbits(contrast > -23)[0])
    return None


def compact_slate(frame):
    """Use stacked portrait QR panels as anchors when dot outlines blur together."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    mask = cv2.threshold(gray, 168, 255, cv2.THRESH_BINARY)[1]
    panels = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if 28 <= w <= 110 and .6 < w/h < 1.2 and cv2.contourArea(contour) > .68*w*h:
            panels.append((x,y,w,h,contour))
            if len(panels) > 40:
                return None, ()
    for x,y,w,h,bottom in panels:
        for a,b,u,v,top in panels:
            if not (abs(a-x)<.2*w and 1.05*h<y-b<1.45*h and .75<u/w<1.2 and .8<v/h<1.2):
                continue
            # Project the column's tilt to the bit row. Sample the interiors,
            # using red vs blue contrast to tolerate camera white balance.
            q = np.arange(8)-3.5
            xs = np.int32(x+w/2 + (x+w/2-a-u/2)*1.15 + q*.255*w)
            ys = np.int32(y+1.4*h - q*.255*w*(x-a)/(y-b))
            if xs.min()<1 or ys.min()<1 or xs.max()+1>=gray.shape[1] or ys.max()+1>=gray.shape[0]:
                continue
            colors = np.array([frame[j-1:j+2,i-1:i+2].mean((0,1)) for i,j in zip(xs,ys)])
            contrast = colors[:,2]-colors[:,0]
            if np.count_nonzero((abs(contrast)>25) & (colors.max(axis=1)>130)) >= 7:
                return int(np.packbits(contrast>0)[0]), (top,bottom)
            value = bright_row(frame,a,b,u,v)
            if value is not None:
                return value, (top,bottom)
    return None, ()


# Version 1 has 21 modules plus four quiet modules on each side. Align
# the three finder patterns before sampling at eight pixels per module.
_FINDER = np.zeros((7,7), np.uint8)
_FINDER[1:6,1:6] = 255
_FINDER[2:5,2:5] = 0
_MARKS = [cv2.GaussianBlur(cv2.resize(_FINDER, (n,n), interpolation=cv2.INTER_NEAREST),
                           (15,15), 3) for n in (53,56,59)]


def compact_code(gray, contour):
    box = cv2.approxPolyDP(contour, .04*cv2.arcLength(contour, True), True)
    if len(box) != 4:
        return ''
    points = box.reshape(4,2).astype('float32')
    dx,dy = (points-points.mean(axis=0)).T
    points = points[np.argsort(np.arctan2(dy,dx))]
    target = np.float32([[0,0],[231,0],[231,231],[0,231]])
    tile = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(points,target), (232,232))
    # Older and desktop slates have four quiet modules. Mobile slates
    # use two, so restore the missing border before fitting the finders.
    return decode_tile(tile) or decode_tile(cv2.copyMakeBorder(
        cv2.resize(tile,(200,200)),16,16,16,16,cv2.BORDER_CONSTANT,value=255))


def decode_tile(tile):
    centers = []
    for x,y in [(60,60),(172,60),(60,172)]:
        region = tile[y-41:y+41,x-41:x+41]
        best = .45
        center = None
        for mark in _MARKS:
            _,score,_,(a,b) = cv2.minMaxLoc(cv2.matchTemplate(region,mark,cv2.TM_CCOEFF_NORMED))
            if score > best:
                best = score
                radius = (len(mark)-1)/2
                center = (x-41+a+radius, y-41+b+radius)
        if center is None:
            return ''
        centers.append(center)
    ideal = np.float32([[59.5,59.5],[171.5,59.5],[59.5,171.5]])
    tile = cv2.warpAffine(tile, cv2.getAffineTransform(np.float32(centers),ideal), (232,232))
    grid = tile.reshape(29,8,29,8)[:,2:6,:,2:6].mean((1,3)).astype('float32')
    grid -= cv2.GaussianBlur(grid,(5,5),1)*.65
    detector = cv2.QRCodeDetector()
    corners = np.float32([[[32,32],[199,32],[199,199],[32,199]]])
    for threshold in (67,60,74,52,84,94,104,114):
        binary = np.uint8(grid>threshold)*255
        for x,y in [(4,4),(18,4),(4,18)]:
            binary[y:y+7,x:x+7] = _FINDER
        binary[:4] = binary[-4:] = binary[:,:4] = binary[:,-4:] = 255
        try:
            text = detector.decode(cv2.resize(binary,(232,232),interpolation=cv2.INTER_NEAREST), corners)[0]
            if text:
                return text
        except (cv2.error, UnicodeDecodeError):
            continue
    return ''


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
            for size in (29,25):
                grid = cv2.resize(crop, (size,size), interpolation=cv2.INTER_AREA)
                grid = cv2.threshold(grid, 128, 255, cv2.THRESH_BINARY)[1]
                if size == 25:
                    grid = np.pad(grid, 2, constant_values=255)
                tile = cv2.resize(grid, (232,232), interpolation=cv2.INTER_NEAREST)
                text, _, _ = detector.detectAndDecode(tile)
                if text:
                    break
        if text:
            found.add(text)
    return found


def read_codes(frame, panels=(), *, compact_only=False, partial=None):
    codes = set() if compact_only else slate_codes(frame)
    if panels:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        codes.update(compact_code(gray, panel) for panel in panels)
    stamp = label = millis = None
    if codes:
        date = next((v for v in codes if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', v)), None)
        clock = next((v for v in codes if re.fullmatch(r'[0-9]{2}:[0-9]{2}:[0-9]{2}', v)), None)
        if partial is not None:
            for key,value,fmt in [('date',date,'%Y-%m-%d'), ('time',clock,'%H:%M:%S')]:
                if value:
                    try:
                        datetime.strptime(value,fmt)
                        partial[key] = value
                    except ValueError:
                        pass
        if date and clock:
            try:
                stamp = datetime.fromisoformat(date+'T'+clock)
            except ValueError:
                pass
        for text in codes:
            match = re.fullmatch(r'([L25]):([0-9]{3}):([0-9A-Z /-]{0,10})', text)
            if match:
                millis, label = int(match[2]), match[3] or None
                if partial is not None:
                    partial['duration'] = 3 if match[1]=='L' else int(match[1])
    return stamp, label, millis


def read_stamp(frame):
    return read_codes(frame)[0]


def flash_regions(frame, rows, panels):
    """Locate two patterned white panels and a strip across the dots."""
    if panels:
        boxes = [cv2.boundingRect(c) for c in panels]
        x,y,w,h = boxes[-1]
        rows = [(x-w//4, y+round(1.4*h), round(1.5*w), max(4,h//6))]
    elif rows:
        gray = cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        mask = cv2.threshold(gray,168,255,cv2.THRESH_BINARY)[1]
        boxes = []
        for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
            x,y,w,h = cv2.boundingRect(c)
            if min(w,h)>=20 and .55<w/h<1.6 and cv2.contourArea(c)>.65*w*h:
                boxes.append((x,y,w,h))
    else:
        return
    for left,cy,span,d in rows[:4]:
        if cy<d or cy+d//3>=frame.shape[0] or left<0 or left+span>frame.shape[1]:
            continue
        codes = []
        for x,y,w,h in sorted(boxes,key=lambda box:-box[2])[:16]:
            if y+h>cy or cy-y>4*span or abs(x+w/2-left-span/2)>span or not .12*span<w<1.6*span:
                continue
            region = (slice(y+h//6,y+h-h//6),slice(x+w//6,x+w-w//6))
            if frame[region].std()<25:
                continue
            codes.append(region)
            if len(codes)==2:
                return codes + [(slice(cy-d//3,cy+d//3),slice(left,left+span))]


class EndFlash:
    """Follow a candidate slate and check its last position on every frame."""
    def __init__(self, fps):
        self.period = 1/max(1,fps)
        self.last = self.next_read = float('-inf')
        self.regions = self.white = None
        self.readings = []

    def observe(self, frame, sec, rows, panels):
        if sec-self.last < .08:
            return
        regions = flash_regions(frame,rows,panels)
        if regions:
            if sec-self.last > .35:
                self.readings.clear()
                self.since = sec
            self.regions, self.last = regions, sec

    def transition(self, frame, sec):
        if not self.regions or sec-self.last>.35 or self.last-self.since<.16:
            self.white = None
            return
        # Only the phone screen flashes. A whole-frame average would miss it.
        levels = [frame[r][::2,::2] for r in self.regions]
        if all(np.mean(area>175)>.85 for area in levels):
            if self.white is None:
                self.white = sec
        elif self.white is not None:
            end, self.white = self.white, None
            if (abs(sec-end-.05)<=self.period+.012 and end>=min(REPEATS)-self.period
                    and all(np.mean(area<80)>.85 for area in levels)):
                return end

    def record(self, frame, panels, sec, compact_only=False):
        partial = {}
        result = read_codes(frame, panels, compact_only=compact_only, partial=partial)
        if result[1]:
            partial['label'] = result[1]
        if partial:
            self.readings = [(t,p) for t,p in self.readings if sec-t<=max(REPEATS)]
            self.readings.append((sec,partial))
        self.next_read = sec+.3
        return result

    def duration(self, first, default=3):
        return next((p['duration'] for t,p in reversed(self.readings)
                     if t>=first and 'duration' in p),default)

    def marker(self, end, offset, observations):
        first = observations[0][0] if observations else self.since
        inferred = next((d for d in REPEATS if abs(end-first-d)<.25),3)
        duration = self.duration(end-max(REPEATS),inferred)
        start = max(0.,end-duration)
        item = dict(start=round(start+offset,6), method='video', video_flash=True,duration=duration)
        # Keep independently decoded fields. Never invent a missing date or time.
        for sec,fields in self.readings:
            if sec < start:
                continue
            for key,value in fields.items():
                if key=='time' and key not in item:
                    clock = datetime.strptime(value,'%H:%M:%S')-timedelta(seconds=int(sec-start))
                    value = clock.time().isoformat()
                item.setdefault(key,value)
        return item


def video_cues(path, offset, split):
    video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    observations, stamps, results = [], [], []
    label = millis = None
    skip_until = next_read = 0
    track_until = 0
    fps = video.get(cv2.CAP_PROP_FPS)
    flash = EndFlash(fps)
    pending = None
    countdown = Countdown() if split else None
    try:
        while video.grab():
            sec = video.get(cv2.CAP_PROP_POS_MSEC)/1000
            if not split and sec > SCAN:
                break
            if sec < skip_until:
                continue
            # If the duration QR is unreadable, wait for the moving dots
            # to stop before committing to a shorter duration.
            if pending and sec-observations[-1][0] > .2:
                results.append(pending)
                pending = None
                if not split:
                    break
                flash = EndFlash(fps)
                observations.clear()
                stamps.clear()
                label = millis = None
                next_read = 0
            ok, frame = video.retrieve()
            if not ok:
                continue
            if frame.shape[1] > 960:
                frame = cv2.resize(frame, (960, round(960*frame.shape[0]/frame.shape[1])))
            end = flash.transition(frame, sec)
            if end is not None:
                item = pending or flash.marker(end,offset,observations)
                pending = None
                if countdown and countdown.precedes(end-item['duration']):
                    item['countdown_start'] = round(max(0., countdown.transition+offset), 6)
                results.append(item)
                if not split:
                    break
                flash = EndFlash(fps)
                observations.clear()
                stamps.clear()
                label = millis = None
                next_read = 0
                continue
            rows = []
            bits = read_bits(frame, countdown, sec, rows)
            panels = ()
            if bits is None:
                bits, panels = compact_slate(frame)
                if panels:
                    track_until = sec+.25
            flash.observe(frame, sec, rows, panels)
            if flash.last == sec:
                track_until = sec+.35
            if bits is None or (panels and bits == 0x5A):
                if flash.last == sec and sec >= flash.next_read:
                    flash.record(frame, panels, sec)
                if panels:  # Idle portrait slate. Watch for the first active frame.
                    continue
                if sec >= track_until and (countdown is None or countdown.last_idle != sec):
                    skip_until = sec+.08
                continue
            if observations and sec-observations[-1][0] > .35:
                observations.clear()
                stamps.clear()
                label = millis = None
            observations.append((sec, bits/256))
            if pending and sec > pending['start']-offset+pending['duration']+.12:
                pending = None
            # A reticle or a moving reflection may leave only a few readable
            # frames. Retry just the two small panels between full-frame scans.
            first = observations[0][0]
            retry_clock = not stamps or (stamps[0][0]-first >= 1 and stamps[-1][1] == stamps[0][1])
            if sec >= next_read or (panels and retry_clock):
                if sec < next_read:
                    stamp, text, ms = flash.record(frame, panels, sec, compact_only=True)
                else:
                    stamp, text, ms = flash.record(frame, panels, sec)
                    next_read = sec + (.3 if stamp else .1)
                if stamp:
                    stamps.append((sec, stamp))
                if ms is not None:
                    label, millis = text, ms
            encoded = flash.duration(first,None)
            if encoded:
                pending = None
            elapsed = sec-first
            duration = encoded or (2 if elapsed<2.13 else 3 if elapsed<3.13 else 5)
            if len(observations)<8 or sec-first < duration-.35:
                continue
            # A late first reading needs a second clock value to distinguish
            # a live clock from the frozen clock used by older slates.
            if panels and stamps and stamps[0][0]-first >= 1 and stamps[-1][1] == stamps[0][1] and sec-first < duration-.05:
                continue
            offsets = [s-v-round(s-v-first) for s,v in observations]
            start = float(np.median(offsets))
            if stamps and np.median(abs(np.array(offsets)-start)) < .055:
                if panels and abs(first-start) < .5/max(1,fps):
                    start = first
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
                item['duration'] = duration
                if countdown and countdown.precedes(start):
                    item['countdown_start'] = round(max(0., countdown.transition+offset), 6)
                if not encoded and duration<5:
                    if sec-start >= duration-.16 and sec-start <= duration+.12 and not pending:
                        pending = item
                    continue
                results.append(item)
                if not split:
                    break
                skip_until = start+duration-.01
                flash = EndFlash(fps)
                observations.clear()
                stamps.clear()
                label = millis = None
            elif sec-first > (encoded or max(REPEATS))+.1:
                observations.clear()
                stamps.clear()
                label = millis = None
    finally:
        video.release()
    if pending:
        results.append(pending)
    return results


def detect_video(path):
    matches = video_cues(path, 0, False)
    if matches:
        item = matches[0]
        stamp = None
        if 'date' in item and 'time' in item:
            stamp = datetime.fromisoformat(item['date']+'T'+item['time'])
        return item['start'], stamp, 'video'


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
    cut = max(item['start'], visual)+item.get('duration',3) if edge == 'end' else min(item['start'], visual)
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
        cut = round(item['start'] + (item.get('duration',3) if edge == 'end' else 0), 6)
        stop = None
        if split:
            cut, stop = take_bounds(item, cues[i+1] if i+1 < len(cues) else None, edge)
        if cut >= (stop if stop is not None else duration):
            continue
        metadata = {'version':1, 'duration':3, **item, 'cut':cut, 'edge':edge}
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
