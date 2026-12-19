# FrameBell

Use one screen and speaker as a common starting mark for cameras and recorders. Start all recorders before pressing **Clap** and keep recording for the take. Keep the screen awake, visible and in focus. Each recording needs the whole three-second sequence within its first minute. Start with moderate speaker volume.

## Local setup

Use Python 3.13 and FFmpeg with ffprobe and libx264 on PATH. In PowerShell from the repository root run

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Open [the slate](http://127.0.0.1:8000/), [the trimmer](http://127.0.0.1:8000/#trim) or [interactive API docs](http://127.0.0.1:8000/api/docs). The slate works on its own as static files. Free trimming and local accounts work without Stripe. Run `python -m unittest -v` in the activated environment with Node.js on PATH. The tests execute the actual JS encoder, generate recordings and exercise the Python decoder and API. They mock Stripe.

## FB1 signal

* The browser resumes Web Audio on user interaction and schedules one 144,000-sample mono buffer at 48 kHz for half a second later. The 10 ms swept clicks begin at samples 0, 134400 and 143520. The final click ends at exactly 3 seconds. The clicks peak at full scale with 0.5 ms edge fades. The tone amplitude is 0.24.
* Both QR strings freeze at the predicted local onset, to whole seconds. The date uses YYYY-MM-dd and time uses HH:mm:ss. Calendar components are packed as an unsigned big-endian 32-bit second count from 1970-01-01 with no time zone adjustment on decode. This represents local wall time, which can repeat during daylight saving changes.
* Append CRC-8 with polynomial 0x07, initial and final XOR zero, MSB first. Send the five bytes three times starting 200 ms into the buffer. Each two-bit symbol lasts 40 ms and selects 1000, 1600, 2200 or 2800 Hz. The receiver matches the click pattern, compares tone energy, combines repeated symbols and verifies the checksum.
* Optionally enter up to ten characters in the audio label. Lowercase becomes uppercase. The allowed alphabet is `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ -/`. Spaces are significant. A successfully decoded label appears as `label` in metadata.json and in embedded Pro metadata. Silent video, blank labels and unreadable labels omit this field.
* The optional channel starts each repetition alongside the timestamp. Pack marker 0xA (four bits) and ten six-bit character indices (one-based, zero padding), then append the same CRC-8. Each three-bit group selects 1200, 1400, 1800, 2000, 2400, 2600, 3000 or 3200 Hz for 32 ms at amplitude 0.20. The 24 symbols leave 32 ms before the next repetition.
* While playing, eight outlined circles show floor(256 × fractional elapsed seconds), highest bit first, yellow 1 and blue 0. Idle dots show a fixed preview. Screens skip values according to refresh rate. Silent video detection looks for two readable codes and the animated row, then estimates onset from the dot phases. Keep the row roughly level and the screen large and unobstructed.
* Detection favors audio. Acoustic travel time, echoes, Bluetooth output latency, camera frame cadence and rolling shutter can shift recorded markers. The sample positions in the generated buffer are deterministic. Cross-device synchronization accuracy needs testing with the intended equipment. This trims leading material only and does not correct drift during the take.

## HTTP API

Send multipart POST requests to `/api/trim`. Repeat the field `clips` for each file. The optional `edge` value is `start` to keep the signal or `end` (default) to remove it. Set `embed=true` to write the signal and cut details to the output comment tag. Anonymous access allows one file per request. Multiple files and embedding require a Pro bearer token. The batch limit is ten files and 1 GiB total. A failure in any clip rejects the batch with its index.

```powershell
curl.exe --fail-with-body -F "clips=@take.wav" -F "edge=end" http://127.0.0.1:8000/api/trim -o result.zip
```

The ZIP contains numbered output files and a metadata.json array in upload order with input/output names, signal version, local date and time, detection method, signal start, duration, trim edge and requested cut offset in seconds. The service decodes and re-encodes the first video and audio streams to H.264/AAC MP4 or audio-only FLAC. It discards other tracks and chapters. Video cuts are constrained to available frames. Keep original files for mastering. Temporary files are cleaned up after the response.

Register with POST `/api/auth/register` or sign in with POST `/api/auth/login`, sending JSON with email and password (12–256 characters). Both return a 30-day token. Send `Authorization: Bearer <token>` for account operations. GET `/api/me` returns email and Pro status. POST `/api/billing` returns a hosted Stripe URL. POST `/api/logout` revokes the current token. The browser stores the token in session storage. Copy it from the account dialog for API use.

## Deployment

1. Build the API with `docker build -t framebell .` and deploy the container on a single persistent Linux host with HTTPS routing to port 8000. Mount a writable persistent volume at /data for SQLite (UID 10001). Provide temporary disk space for uploads, transcoding and ZIP output. The local default database is framebell.sqlite.
2. Set `SITE_URL=https://stenpetrov.github.io/FrameBell/` on the server for CORS and billing redirects. Set `API` in docs/trim.js to the HTTPS origin of the server without a trailing slash. Publish the main branch's /docs directory in GitHub Pages settings. This site bundles qrcode-generator 1.4.4 under its MIT license.
3. Create a recurring Stripe price and configure the customer portal. Supply `STRIPE_SECRET_KEY` and `STRIPE_PRICE_ID` through the server secret manager. Use test mode first. Check registration, Checkout, return to site, a batch with embedding and cancellation. The API queries Stripe for an active subscription to that price on each privileged request. Redirects alone confer no privileges. See [Stripe subscriptions](https://docs.stripe.com/billing/subscriptions/overview).
4. Before exposing uploads publicly, configure request size limits at ingress (the application checks sizes after multipart parsing), rate limits on authentication and uploads, processing timeouts and CPU, memory and disk quotas. Isolate untrusted media decoding from secrets and outbound network access in a dedicated worker before production. Keep codec libraries updated. This prototype processes synchronously in the API process. It has no email verification, password recovery or job queue. Back up the account volume and define privacy and retention terms before accepting customer media.
