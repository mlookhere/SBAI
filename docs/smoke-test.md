# Desktop hardware acceptance (read-only)

Do not treat CI as hardware validation. Use a disposable non-sensitive gameplay screen, one MuMu instance and the desktop only. Do not enable input automation. Run from the repository root on work/3-foundation until integrated into dev.

## 1. Prerequisites
Follow setup.md and video.md. Python 3.12, matching scrcpy 4.0 server, one ADB installation, local connected emulator. Install requirements-video.txt. Verify the actual serial instead of assuming 7555. Keep all generated files under data/ or exports/.

## 2. Capture and resources
Run the following (adjust paths, serial and duration):

    .\.venv\Scripts\python.exe -m unittest discover -s tests -v
    .\.venv\Scripts\python.exe gpu_probe.py --out data/gpu-idle.jsonl
    .\.venv\Scripts\python.exe capture.py --serial 127.0.0.1:7555 --count 3
    .\.venv\Scripts\python.exe evidence.py data/session-<id>

Then in a second terminal start resource sampling:

    .\.venv\Scripts\python.exe gpu_probe.py --count 90 --interval 2 --out data/gpu-capture.jsonl

In the first terminal record video and manually navigate within the game:

    .\.venv\Scripts\python.exe stream_session.py --serial 127.0.0.1:7555 --server "C:\path\to\scrcpy-server" --duration 60 --frames --event-clips

Inspect the generated PNGs and manifests. Verify each rolling clip with verify_video.py and --decode; for event clips also supply --frames pointing to the matching frames directory. Run evidence.py against the frames directory. Example:\n\n    .\\.venv\\Scripts\\python.exe verify_video.py data/clips/packet-clip-<id> --decode\n    .\\.venv\\Scripts\\python.exe verify_video.py data/clips/events-<id>/event-000000 --frames data/clips/frames-<id> --decode\n\nThese checks verify byte integrity, packet layout, timestamp consistency, decoded dimensions and event frame linkage, not gameplay semantics or exact host action timing. Inspect the decoded footage visually as well. Check retained clips against their triggering screenshots. Repeat while MuMu is minimized and while using the host normally. Confirm that recording does not seize host input, stream exits cleanly, and no owned ADB forwards remain. Document any failures rather than treating them as passes.

## 3. Local inference
Follow model.md and establish a trusted localhost-only model endpoint. Start a new GPU sampling output file, then run the offline shadow benchmark on the previously collected frames. If GPU memory allows, repeat the video command with --shadow-task "Describe the visible cultivation options". Check proposal and error files, timestamps, frame hashes and stale flags. Confirm no game inputs are executed. Independently review a few proposals; latency and syntax alone are not correctness. If the 9B model cannot fit alongside MuMu, report that and test smaller candidates separately.

## 4. Report
Report actual GPU baseline/peak used memory, inference elapsed time, frame counts, event clips, visual correctness, minimized behavior, cleanup, any stream loss and host responsiveness. GPU probe logs sampled device-wide GPU utilization/memory, not CPU/RAM or per-process peaks; record those separately in Task Manager if needed. Do not post screenshots, personal information, GPU UUIDs or raw private logs publicly. Record only sanitized measurements and explicit pass/fail for each check in issue #3. For optional transport recovery, repeat with --retries 2 in a disposable environment and interrupt the owned stream without resetting ADB or killing unrelated processes. Check separate attempt manifests, partial replay preservation, bounded retries, and no overlapping inference workers. Report recovery failures explicitly. Unattended training is not part of this smoke test. Hardware validation remains required before foundation merge.
