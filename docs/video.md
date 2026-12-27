# Rolling video prototype

Use video as the preferred future observation source and keep lossless ADB PNG for fallback and precise UI text. The first prototype records from an already-running local raw H.264 stream into an FFmpeg HLS ring with stream-copy (no second video encoding). It has no host input, model inference, event detection, automatic device bootstrap or frame API yet.

## Windows smoke test

Install FFmpeg from https://ffmpeg.org/download.html and obtain the official scrcpy release from https://github.com/Genymobile/scrcpy/releases. The following standalone server syntax is documented for scrcpy 4.0: https://github.com/Genymobile/scrcpy/blob/master/doc/develop.md#standalone-server. Use a server file and version string that match exactly. Start Skyblade in MuMu and verify the selected local ADB serial. Use the same ADB executable throughout.

In PowerShell terminal A (adjust server path and serial, verify port 27183 is unused; do not replace another ADB forward):

    $serial = "127.0.0.1:7555"
    adb -s $serial push "C:\path\to\scrcpy-server" /data/local/tmp/sbai-scrcpy.jar
    adb -s $serial forward --no-rebind tcp:27183 localabstract:scrcpy
    adb -s $serial shell "CLASSPATH=/data/local/tmp/sbai-scrcpy.jar app_process / com.genymobile.scrcpy.Server 4.0 tunnel_forward=true audio=false control=false cleanup=false raw_stream=true max_size=1280 max_fps=15 video_bit_rate=2000000"

Leave terminal A open. In terminal B from SBAI:

    py -3 video_buffer.py record --port 27183 --duration 300

The command prints the generated playlist path. From terminal C while recording:

    py -3 video_buffer.py preserve "data/video/session-<id>/replay.m3u8" --seconds 20

Replace the placeholder with the printed path. Use a player that supports HLS to open the saved clip's replay.m3u8. To extract a frame from a saved clip:

    ffmpeg -ss 2 -i "data/clips/clip-<id>/replay.m3u8" -frames:v 1 frame.png

On exit, stop terminal B then terminal A if still running, remove only the forward created here, and remove the temporary server:

    adb -s $serial forward --remove tcp:27183
    adb -s $serial shell rm /data/local/tmp/sbai-scrcpy.jar

Do not record login, payment or personal screens. Keep private recordings local.

## Limits and measurements

Defaults: 15 FPS target, 2 Mbps encoder target, 5-second segments, last 12 completed segments (~60 seconds of nominal media), plus FFmpeg deletion grace and an in-flight segment. Keyframes and variable frame rates affect actual segment length. Raw H.264 strips scrcpy device timestamps; this prototype uses nominal frame-rate timing, not precise wall-clock/action timing. Do not calculate exact DPS or action latency from these timestamps. The 300-second command is a bounded trial, not unattended continuous operation. Disk size is not a hard byte cap; verify actual segment retention and bitrate. At 2 Mbps, 60 seconds of encoded payload is approximately 15 MB (plus overhead).

Preserve copies finalized segments, verifies non-empty data, records hashes, and atomically publishes a clip manifest. If the ring evicts a segment during copying, the operation fails without publishing a partial clip. This is not a media-decode integrity guarantee. The prototype does not yet automatically save pre/post-action clips or select important frames.

Measure MuMu CPU/GPU load, screen fidelity, latency, minimized behavior, dropped frames and segment retention on the desktop. Next: timestamp-preserving scrcpy packet transport, frame sampling, live latest-frame API, event-triggered clip retention, strict byte/time budget and automatic recovery. No laptop optimization until desktop benchmarks are available.

## Timestamp-preserving packet prototype

The raw H.264 ring above remains a fallback. For device presentation timestamps, the new packet reader targets the documented scrcpy 4.0 framed protocol: https://github.com/Genymobile/scrcpy/blob/v4.0/doc/develop.md . Use a matching official server, the same manual forward and server path as above, but replace raw_stream=true with send_device_meta=false (leave frame, stream and dummy-byte metadata enabled):

    adb -s $serial shell "CLASSPATH=/data/local/tmp/sbai-scrcpy.jar app_process / com.genymobile.scrcpy.Server 4.0 tunnel_forward=true audio=false control=false cleanup=false send_device_meta=false max_size=1280 max_fps=15 video_bit_rate=2000000"

Then in terminal B:

    py -3 packet_observer.py --port 27183 --duration 60 --seconds 60 --max-mib 24

This stores only the most recent keyframe-led encoded packets in RAM, capped at 24 MiB of retained payload and 4096 packets by default. On successful completion it publishes video.h264 and a JSON manifest containing the original presentation timestamps, byte offsets and SHA-256. A clip starts at a keyframe, includes the active codec config and never crosses a rotation or config change. The buffer can be shorter than requested if a limit or rotation is encountered. No media decoding guarantee yet. Raw playback will not automatically honor the manifest's variable timing; a future muxer will use those timestamps.

The timestamps are device presentation timestamps, not a host action clock. Exact action attribution requires clock correlation. This is a bounded observation trial with a manually started server, no GPU inference or input, no continuous event trigger, and a timeout on a stalled connection. The old FFmpeg ring and this observer must not connect to the same single-client server simultaneously. Cleanup the manually created forward/server as above. Synthetic wire-format unit tests exercise the parser and ring; actual server compatibility needs a MuMu smoke test.

## Preferred single-command startup

Download the matching official scrcpy 4.0 server from https://github.com/Genymobile/scrcpy/releases/tag/v4.0 (extract the Windows release to locate its server file). With Skyblade already open and the emulator connected to ADB:

    py -3 stream_session.py --serial 127.0.0.1:7555 --server "C:\path\to\scrcpy-server" --duration 60

Use --adb for a bundled ADB executable. SBAI selects the explicit online serial, pushes a uniquely named server, allocates its own local ADB forward, disables audio and control, and reads the same connection that passes the dummy-byte readiness handshake. At completion it attempts to close the socket, stop its host server process, remove only its owned forward and remove its own remote jar. Logs and replay evidence remain under data/clips. Cleanup failures are reported as warnings. The server must match 4.0; do not substitute a newer server without protocol validation. No automatic reconnect after a stream loss yet. A genuine emulator test remains required.

## CPU visual sampling

Install the optional decoder dependencies into a virtual environment (Python 3.12):

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-video.txt

Then use the same startup command with --frames:

    .\.venv\Scripts\python.exe stream_session.py --serial 127.0.0.1:7555 --server "C:\path\to\scrcpy-server" --duration 60 --frames

PyAV decodes H.264 on one CPU decoder thread. All necessary reference packets are decoded, but RGB conversion occurs at most twice per second of device PTS. A small RGB thumbnail comparison triggers evidence on meaningful changes or a five-second device-time heartbeat; this is a heuristic, not semantic understanding. Each saved PNG has original decoded PTS and host decode monotonic time, plus hash and dimensions. Host decode time is not device capture time. Session/config changes invalidate previous frames. The observer saves at most 120 selected frames by default; use --max-frames to change the cap. The rolling replay remains independent. No GPU inference, OCR, or automatic action selection yet. Actual throughput, stalls and latency need MuMu hardware testing. The CI tests use a real synthetic H.264 encoder/decoder roundtrip plus unit tests.

## Event-triggered replay retention

Add --event-clips to the frame-enabled command to preserve a keyframe-aligned clip around a detected visual change:

    .\.venv\Scripts\python.exe stream_session.py --serial 127.0.0.1:7555 --server "C:\path\to\scrcpy-server" --duration 60 --frames --event-clips

Defaults: 10 seconds of requested pre-event history, 2 seconds of post-event footage, 10-second trigger cooldown, and at most 8 retained event clips per invocation. The trigger refers to a saved PNG by filename and hash in the same run's frames directory. The manifest records actual pre/post duration and incomplete history flags. The ring must contain the trigger timestamp; evicted triggers and session/config changes discard pending events rather than mislabeling footage. A pending event at normal stop is counted as dropped. These are visual heuristics, not semantic classifications or verified gameplay outcomes. Retained clips are written synchronously; actual capture latency and disk use still need measurement. The final rolling replay export is separate. No automated input or inference.

## Optional bounded transport recovery

Add --retries 2 to stream_session.py to retry interrupted video transport after the owned session has been cleaned up. Default is zero retries. Each attempt has its own token, ring, decoder, event clips, frames, server log, inference files and attempt summary. An interrupted attempt preserves its available keyframe-led replay; absence of a replay is explicit. Previous observations are invalidated and the worker must stop before another attempt can start. No protocol/schema errors, filesystem failures or startup failures are retried. The same selected serial must still be online; SBAI does not restart MuMu or reset ADB.

The retry budget is at most three retries with 1/2/4 second backoff and a shared nominal wall-clock observation budget. Startup, socket reads, evidence writes and cleanup may extend actual elapsed time. A successful final attempt is reported separately from the number of interruptions; this does not assert uninterrupted video or full duration of usable evidence. Frame/clip/request limits apply per attempt. Reconnection cannot cross a capture session in a retained clip. Physical recovery testing remains required.
