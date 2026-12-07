"""Experimental CCAM -> H264 -> RTSP. Manual, expiring browser session only."""
import asyncio
import json
import struct
import subprocess
import time
from pathlib import Path

MAX_PACKET = 8 * 1024 * 1024


def log(event, **data):
    print(json.dumps(dict(event=event, **data)), flush=True)


class CCAM:
    def __init__(self):
        self.buffer = bytearray()
        self.fragments = bytearray()
        self.fragment_index = 0

    def feed(self, data):
        self.buffer.extend(data)
        while len(self.buffer) >= 36:
            size = struct.unpack_from('>I', self.buffer)[0]
            if size < 36 or size > MAX_PACKET or self.buffer[4:8] != b'CCAM':
                raise ValueError('invalid_ccam_header')
            if len(self.buffer) < size:
                return
            packet = bytes(self.buffer[:size])
            del self.buffer[:size]
            if packet[8] != 4:
                continue
            kind, key = packet[9], packet[11] == 1
            payload = packet[36:]
            if kind == 4:
                yield kind, key, payload
            elif kind == 2:
                total, index = packet[14:16]
                if not total:
                    self.fragments.clear()
                    self.fragment_index = 0
                    yield kind, key, payload
                else:
                    if self.fragments and index != self.fragment_index + 1:
                        raise ValueError('nonconsecutive_video_fragments')
                    self.fragments.extend(payload)
                    self.fragment_index = index
                    if len(self.fragments) > MAX_PACKET:
                        raise ValueError('video_fragment_limit')
                    if index == total:
                        yield kind, key, bytes(self.fragments)
                        self.fragments.clear()
                        self.fragment_index = 0


def annexb(data):
    positions = [p for p in (data.find(b'\x00\x00\x00\x01'), data.find(b'\x00\x00\x01')) if p >= 0]
    if not positions:
        raise ValueError('annexb_start_code_missing')
    return data[min(positions):]


async def heartbeat(ws):
    seq = 0
    while True:
        await asyncio.sleep(10)
        seq += 1
        await ws.send(json.dumps({'type': 7, 'cmdId': seq}))


async def session(cfg, on_video=None):
    from websockets.asyncio.client import connect
    req = dict(cfg['request'])
    token = req['token'].strip()
    if not token or 'REDACTED' in token or 'PASTE_' in token or '`' in token:
        raise ValueError('set_real_token_in_session_json')
    req['token'] = token
    req['deviceId'] = 'WEBCLIENT_H5_' + str(time.time_ns())
    parser = CCAM()
    proc = None
    ping = None
    config = None
    started = False
    frames = 0
    try:
        async with connect(cfg['websocket_url'], origin='https://www.ucloudcam.com',
                           ping_interval=None, open_timeout=15, max_size=MAX_PACKET) as ws:
            log('websocket_connected')
            await ws.send(json.dumps(req))
            ping = asyncio.create_task(heartbeat(ws))
            last_video = time.monotonic()
            while True:
                if time.monotonic() - last_video > 45:
                    raise TimeoutError('no_video_for_45_seconds')
                msg = await asyncio.wait_for(ws.recv(), timeout=30)
                if isinstance(msg, str):
                    reply = json.loads(msg)
                    if reply.get('type') == 100:
                        result = reply.get('result')
                        log('authentication_result', result=result)
                        if result != 0:
                            raise PermissionError('cloud_session_rejected')
                        await ws.send(json.dumps({'type': 11}))
                        log('stream_requested')
                    continue
                for kind, key, payload in parser.feed(msg):
                    if kind == 4:
                        if payload[:4] != b' 462':
                            raise ValueError('only_h264_supported_in_this_test')
                        config = annexb(payload[8:])
                        log('h264_configuration_received')
                        continue
                    last_video = time.monotonic()
                    if not started:
                        if not config or not key:
                            continue
                        fps = float(cfg.get('fps', 15))
                        if not 1 <= fps <= 60:
                            raise ValueError('fps_out_of_range')
                        proc = subprocess.Popen([
                            'ffmpeg', '-hide_banner', '-loglevel', 'warning',
                            '-fflags', '+genpts', '-r', str(fps), '-f', 'h264', '-i', 'pipe:0',
                            '-an', '-c:v', 'copy', '-f', 'rtsp', '-rtsp_transport', 'tcp', cfg['output_url']
                        ], stdin=subprocess.PIPE)
                        await asyncio.to_thread(proc.stdin.write, config)
                        started = True
                    video = annexb(payload)
                    await asyncio.to_thread(proc.stdin.write, video)
                    await asyncio.to_thread(proc.stdin.flush)
                    frames += 1
                    if frames == 1 and on_video:
                        on_video()
                    if frames == 1 or frames % 150 == 0:
                        log('video_forwarded', frames=frames)
    finally:
        if ping:
            ping.cancel()
            await asyncio.gather(ping, return_exceptions=True)
        if proc:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                await asyncio.to_thread(proc.wait)
        log('session_ended', frames=frames)


class RetryState:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {'attempts': 0, 'next_at': 0}
        if not isinstance(self.data.get('attempts'), int) or self.data['attempts'] < 0:
            raise ValueError('invalid_retry_state')

    def save(self):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.data))
        temporary.replace(self.path)

    def begin(self):
        self.data['attempts'] += 1
        self.data['next_at'] = time.time() + 300
        self.save()

    def video_received(self):
        self.data = {'attempts': 0, 'next_at': 0}
        self.save()

    def failed(self):
        # A connection that had delivered video starts a new failure streak.
        self.data['attempts'] = max(1, self.data['attempts'])
        self.data['next_at'] = time.time() + 300
        self.save()


async def main():
    state = RetryState('/state/retry.json')
    while True:
        if state.data['attempts'] >= 5:
            log('retry_limit_reached', attempts=state.data['attempts'], action='manual_reset_required')
            # Stay idle: exiting would trigger Docker's restart policy.
            await asyncio.Event().wait()
        delay = max(0, state.data.get('next_at', 0) - time.time())
        if delay:
            await asyncio.sleep(delay)
        state.begin()
        try:
            cfg = json.loads(Path('/config/session.json').read_text())
            log('connection_attempt', attempt=state.data['attempts'], maximum=5)
            await session(cfg, on_video=state.video_received)
        except Exception as exc:
            # Never dump exception text: it may contain a signed URL or token.
            log('connection_failed', error_type=type(exc).__name__)
        state.failed()
        if state.data['attempts'] < 5:
            log('retry', attempt=state.data['attempts'], delay_seconds=300)


if __name__ == '__main__':
    asyncio.run(main())
