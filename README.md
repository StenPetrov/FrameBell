# FrameBell

Use one screen and speaker as a common starting mark for cameras and recorders. Start all recorders before pressing **Clap** and keep recording for the take. Keep the screen awake, visible and in focus. Standard trimming scans the first minute for a complete sequence. Pro splitting scans the entire recording. Start with moderate speaker volume.

## Local setup

Use Python 3.13 and FFmpeg with ffprobe and libx264 on PATH. In PowerShell from the repository root run

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Open [the slate](http://127.0.0.1:8000/), [the trimmer](http://127.0.0.1:8000/#trim) or [interactive API docs](http://127.0.0.1:8000/api/docs). The slate works on its own as static files. Free trimming and local accounts work without Stripe. Run `python -m unittest -v` in the activated environment with Node.js on PATH. The tests execute the actual JS encoder, generate recordings and exercise the Python decoder and API. They mock Stripe.

## Take labels

When the slate loads, any saved label matching `^[A-Z]{5}-\d+$` gets the current local date and hour prefix. The numeric suffix keeps its leading zeros. This also applies to manually entered labels matching the pattern. Other labels and deliberately blank values stay unchanged.

The slate remembers edits, automatic increments and an intentionally cleared field in this browser's local storage. Each origin has its own saved label, so GitHub Pages and local Docker keep separate values. On first use, the slate derives the label from local time. With A representing zero and wrapping at 26, it encodes the year minus 2025, one-based month, literal B, one-based day and 24-hour clock hour, then appends `-1`. For example, 2026-12-19 at 15:07 produces `BMBTP-1`.

## FB1 signal

* **Settings** saves the delay (0.5, 2, 5, 10 or 15 seconds), duration (2, 3 or 5 seconds), end flash, Clap behavior and pre-loaded view in the current browser. Immediate starts the delay on tap. Pre-load arms the slate on tap. Long-press pre-load arms it after a one-second hold and accepts a normal tap to start the delay. Tap anywhere on the armed slate to start. Minimal hides the controls from pre-load through the countdown, playback and optional end flash. Escape cancels.
* Starting the delay plays a confirmation sound. Delays over two seconds add two short 330 Hz beeps and one longer 660 Hz beep. Web Audio plays the countdown and signal from one precomputed 48 kHz mono buffer. The 10 ms swept clicks start at onset, 200 ms before the end and 10 ms before the end. The optional end flash starts at the cut, with 50 ms of white followed by 50 ms of black.
* The two clock QR codes and local ISO timestamp keep advancing during playback. The audio carries the predicted local onset to whole seconds. The date uses YYYY-MM-dd and time uses HH:mm:ss. Calendar components are packed as an unsigned big-endian 32-bit second count from 1970-01-01 with no time zone adjustment on decode. This represents local wall time, which can repeat during daylight saving changes.
* Append CRC-8 with polynomial 0x07, initial and final XOR zero, MSB first. For 2s and 5s only, XOR the timestamp checksum byte with the duration in seconds. Repeat the five bytes once per second of selected duration, with contiguous 800 ms packets beginning 200 ms after onset. Each two-bit symbol lasts 40 ms and selects 1000, 1600, 2200 or 2800 Hz. The receiver matches the click pattern, compares tone energy, combines repeated symbols and verifies the checksum.
* Optionally enter up to ten characters in the audio label. Lowercase becomes uppercase. The allowed alphabet is `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ -/`. Spaces are significant. Each JSON file and embedded Pro comment includes `label`, with `"?"` when no label was recovered. During playback, an optional third QR code carries L: followed by the three-digit onset millisecond, a colon and the label. For 2s and 5s the prefix becomes `2:` or `5:` and this code appears even with an empty label. After playback the slate flashes and increments a numeric suffix, preserving leading zeros. If the result exceeds ten characters it leaves the label unchanged and prompts for an edit.
* The optional channel starts each repetition alongside the timestamp. Pack marker 0xA (four bits) and ten six-bit character indices (one-based, zero padding), then append the same CRC-8. Each three-bit group selects 1200, 1400, 1800, 2000, 2400, 2600, 3000 or 3200 Hz for 32 ms at amplitude 0.20. The 24 symbols leave 32 ms before the next repetition.
* While playing, eight outlined circles show floor(256 × fractional elapsed seconds), highest bit first, yellow 1 and blue 0. Idle dots show a fixed preview. Screens skip values according to refresh rate. Silent video detection looks for two readable codes and the animated row, then estimates onset from the dot phases. Keep the row roughly level and the screen large and unobstructed.
* Audio and video are detected separately. Signals within 1.45 seconds on the media timeline are paired. For a pair, sources lists both channels. Audio determines the cut and takes precedence for conflicting fields. For example, if times differ the manifest contains time, audio_time and video_time. The same convention applies to date, start and label. A label recovered from just one source is kept. Acoustic travel time, echoes, Bluetooth output latency, camera frame cadence and rolling shutter can shift recorded markers. The sample positions in the generated buffer are deterministic. Cross-device synchronization accuracy needs testing with the intended equipment. This trims leading material only and does not correct drift during the take.

## HTTP API

Send multipart POST requests to `/api/trim`. Repeat the field `clips` for each file. The optional `edge` value is `start` to keep the signal or `end` (default) to remove it. Set `embed=true` to write the signal and cut details to the output comment tag. Anonymous access allows one file per request. Multiple files, embedding and splitting require a Pro bearer token. Use `split=true` to export one numbered take per signal. A split take starts at the earliest detected onset for `start` or after both audio and video signals finish for `end`. Each take stops before the next visible “Get ready” countdown when detected, otherwise before the next signal begins. The last take runs to the end of the recording. Split downloads use the framebell-split filename prefix. Empty intervals are skipped. Each take’s JSON file includes a take number and a stop offset when another signal follows. The batch limit is ten files and 1 GiB total. A failure in any clip rejects the batch with its index.

```powershell
curl.exe --fail-with-body -F "clips=@take.wav" -F "edge=end" http://127.0.0.1:8000/api/trim -o result.zip
```

By default, the ZIP includes one media file and one matching JSON object per result. For example, `Scene.mov` labeled `CAM1` produces `Scene-CAM1.mp4` and `Scene-CAM1.json`. A missing label adds no filename suffix. Spaces and slashes in labels become underscores. Split takes include a take number before the label. Duplicate names are numbered. Each JSON object contains input and output names, the label, signal version, available timing and detection details, trim edge and cut offset in seconds.

Enable **Settings → Downloads → Media only** or send `media_only=true` to skip the ZIP and JSON files. A single result returns MP4 or FLAC directly. Multiple results use a multipart/form-data response with one `clips` part per result, displayed as individual download links. Pro embedding still works in either mode.

The service decodes and re-encodes the first video and audio streams to H.264/AAC MP4 or audio-only FLAC. It discards other tracks and chapters. Video cuts are constrained to available frames. Keep original files for mastering. Temporary files are cleaned up after the response.

Register with POST `/api/auth/register` or sign in with POST `/api/auth/login`, sending JSON with email and password (12–256 characters). Both return a 30-day token. Send `Authorization: Bearer <token>` for account operations. GET `/api/me` returns email and Pro status. POST `/api/billing` returns a hosted Stripe URL. POST `/api/logout` revokes the current token. The browser stores the token in session storage. Copy it from the account dialog for API use.

## Local Docker Pro testing

The optional build argument `LOCAL_PRO_EMAIL_SHA256` is the hexadecimal SHA-256 digest of the lowercased email in UTF-8, without a newline. To build a local test image and start a new container from PowerShell, choose an email when prompted.

```powershell
$email = (Read-Host 'Local test email').Trim().ToLowerInvariant()
$hash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($email)))
docker build --build-arg "LOCAL_PRO_EMAIL_SHA256=$hash" -t framebell:local .
docker run -d --name framebell-local -p 127.0.0.1:8080:8000 -e SITE_URL=http://127.0.0.1:8080 -e ENABLE_LOCAL_PRO=1 -v framebell-local-data:/data framebell:local
```

Register or sign in with the matching email. All Pro features are available without Stripe while the runtime flag is enabled and the site URL uses a loopback hostname. Restart an existing configured container with `docker start framebell-local`. Keep this image local. Registration does not verify email ownership, so anyone with access could claim the test address first. Omit both settings for production.

## Deployment

1. Build the API with `docker build -t framebell .` and deploy the container on a single persistent Linux host with HTTPS routing to port 8000. Mount a writable persistent volume at /data for SQLite (UID 10001). Provide temporary disk space for uploads, transcoding and ZIP output. The local default database is framebell.sqlite.
2. Set `SITE_URL=https://stenpetrov.github.io/FrameBell/` on the server for CORS and billing redirects. Set `API` in docs/trim.js to the HTTPS origin of the server without a trailing slash. Publish the main branch's /docs directory in GitHub Pages settings. This site bundles qrcode-generator 1.4.4 under its MIT license.
3. Create a recurring Stripe price and configure the customer portal. Supply `STRIPE_SECRET_KEY` and `STRIPE_PRICE_ID` through the server secret manager. Use test mode first. Check registration, Checkout, return to site, a batch with embedding and cancellation. The API queries Stripe for an active subscription to that price on each privileged request. Redirects alone confer no privileges. See [Stripe subscriptions](https://docs.stripe.com/billing/subscriptions/overview).
4. Before exposing uploads publicly, configure request size limits at ingress (the application checks sizes after multipart parsing), rate limits on authentication and uploads, processing timeouts and CPU, memory and disk quotas. Isolate untrusted media decoding from secrets and outbound network access in a dedicated worker before production. Keep codec libraries updated. This prototype processes synchronously in the API process. It has no email verification, password recovery or job queue. Back up the account volume and define privacy and retention terms before accepting customer media.
