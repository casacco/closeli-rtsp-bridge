# Closeli RTSP Bridge

Experimental bridge for forwarding a Closeli / YCC365 Plus web-camera
session to RTSP through FFmpeg and MediaMTX.

Developed from observations of an authorized browser session.
Unofficial and not affiliated with Closeli or camera manufacturers.

## Limitations

- Requires a manually supplied browser session.
- Tokens and media WebSocket URLs can expire or change.
- No automatic account login or CAPTCHA handling.
- H.264 video only; no audio.
- Video is forwarded without re-encoding.
- Timing uses the configured FPS rather than original camera timestamps.
- Compatibility with other camera models is not guaranteed.

## Setup

1. Copy `session.example.json` to `session.json`.
2. Fill in the current media WebSocket URL and the fields from your own
   browser's type-2 request. Use the media connection, not the control relay.
3. Set `fps` to match the source as closely as possible.
4. Run:

   docker compose up -d --build
   docker compose logs -f camera

5. Open this URL on the Docker host:

   rtsp://127.0.0.1:8560/camera

For LAN clients, change the Compose port binding to the Docker host's
LAN IP. The supplied RTSP server has no authentication; do not expose
it directly to the internet.

## Retry limit and session renewal

The bridge retries at five-minute intervals, up to five attempts.
After updating session.json, reset the retry state and restart:

    docker compose stop camera
    docker compose run --rm --no-deps --entrypoint python camera -c "from pathlib import Path; Path('/state/retry.json').unlink(missing_ok=True)"
    docker compose up -d camera

## Private configuration

Never commit session.json, credentials, session tokens, logs or packet
captures. Do not include them in issues or screenshots.

## Components

- Python bridge.py: WebSocket/CCAM handling.
- websockets: WebSocket client.
- FFmpeg: video forwarding.
- MediaMTX: RTSP server.

Dependencies retain their respective licenses.
