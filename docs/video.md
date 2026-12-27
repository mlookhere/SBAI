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
