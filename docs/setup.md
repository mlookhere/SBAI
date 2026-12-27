# Windows capture setup (v0.1.0)

1. Install Git, Python 3.12 or newer, and Android SDK Platform Tools (https://developer.android.com/tools/releases/platform-tools). If MuMu's bundled ADB works, use it instead; do not run competing ADB servers.
2. Open PowerShell. Clone SBAI, checkout the capture branch while under review:
   ```powershell
   git clone https://github.com/mlookhere/SBAI.git
   cd SBAI
   git switch work/3-foundation
   py -3 --version
   adb version
   adb devices -l
   ```
3. Start MuMu and open Skyblade. Check its actual ADB port in MuMu. For the documented example:
   ```powershell
   adb connect 127.0.0.1:7555
   adb devices -l
   ```
4. Run tests and record a screenshot:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-video.txt
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   py -3 capture.py --serial 127.0.0.1:7555
   ```
   If ADB is not on PATH, pass its absolute executable path using --adb.
5. Record a short set while manually navigating the game:
   ```powershell
   py -3 capture.py --serial 127.0.0.1:7555 --count 12 --interval 5
   ```
   Verify images and JSON metadata in data/session-*/. Stop with Ctrl+C. The recorder has no model, sends no input, uses no dedicated GPU, and does not need foreground Windows focus. Whether MuMu continues rendering while minimized needs local testing. Avoid recording payment, login, chat, or personal screens.
6. Check GPU memory on the desktop (defer the laptop until migration):
   ```powershell
   nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv
   ```
   Compare idle and while MuMu runs. Record actual GPU memory, capture times, and any game frame stalls. Do not upload account screenshots to GitHub.

## Model integration and later training

Use the RTX 4090 desktop for all initial gameplay, inference, data collection and training. Benchmark the Microsoft Sico-GUI 9B candidate first. Test multimodal runtime, projector, action schema and screen-reading accuracy on real captured frames before promotion. Start with one installation and one evidence store; no distributed services or laptop setup. After roughly a month, evaluate smaller student or quantized models on the laptop, with CPU/hybrid fallback if required. The eventual laptop must not depend on a running desktop.

Transfer verified student weights and model manifest, portable knowledge database and policy snapshot separately from raw training data. Keep per-device configuration out of shared artifacts. Pause writers before copying SQLite or use its backup API. Validate checksums, schema version and fixed replay tests on the laptop before switching checkpoints.

Training jobs will be explicit, resumable, and budgeted. First measure 100 representative steps; estimate remaining time as number of steps / measured steps per second, including separate evaluation overhead. Benchmark desktop LoRA before committing to expensive runs; defer student distillation until sufficient verified data exists. Unload inference before training as needed. Track throughput, peak VRAM, held-out accuracy, and gameplay outcomes. Never automatically launch training while normal desktop applications are in use.

### First local model benchmark

See [model.md](model.md) for a desktop-only local server setup and the read-only benchmark. Model weights and all evidence remain local.

For the integrated desktop acceptance checklist, see [smoke-test.md](smoke-test.md).
