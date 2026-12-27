# Desktop local inference benchmark

Sico-GUI-9B is a candidate, not a validated Skyblade model. The publisher documents vLLM 0.24.0 and Transformers 5.12.1 with a multimodal OpenAI-compatible endpoint: https://huggingface.co/microsoft/Sico-GUI-9B . The original action schema is documented at https://github.com/microsoft/Sico/blob/main/evolution/model-evolver/sico-gui/prompts/system.j2 . SBAI uses an original reduced, read-only task prompt and validates one tagged JSON proposal; this is not the exact training prompt and must be compared against the publisher baseline later.

## Desktop setup

Use WSL2 Ubuntu on the same Windows desktop if vLLM is not available natively. Install current NVIDIA WSL-compatible Windows drivers and confirm nvidia-smi inside WSL. Follow https://docs.vllm.ai/en/latest/getting_started/installation/gpu.html for CUDA-compatible installation in a separate Python environment. The publisher-tested server version is:

    python3 -m venv ~/sbai-model
    source ~/sbai-model/bin/activate
    pip install "vllm==0.24.0"
    vllm serve microsoft/Sico-GUI-9B --host 127.0.0.1 --port 8000 --max-model-len 4096 --gpu-memory-utilization 0.85 --limit-mm-per-prompt '{"image":1,"video":0}'

Initial BF16 weights alone are approximately 18 GB; a 24 GB 4090 with MuMu running may not have sufficient memory for the server. The 0.85 utilization target is not a hard GPU limit. If startup fails from insufficient memory, stop MuMu for the offline benchmark or test a smaller official model first. Do not silently swap checkpoints. Verify WSL localhost forwarding before benchmarking; do not bind to the LAN or send private screenshots to an external API.

From Windows PowerShell, with completed local frames (see video.md):

    py -3 shadow.py "data/clips/frames-<id>" --task "Identify the current cultivation screen and propose a safe next step" --count 5

Or use an existing screenshot session. The client sends only a validated PNG and up to four relevant sourced notes to numeric loopback. The benchmark is sequential and bounded by count, token limit and per-request socket timeout (not an absolute wall-clock deadline). It saves model ID, image hash, prompt version hash, reference IDs, latency, token usage when supplied, proposed action or parse error. Nothing is executed. Correctness is intentionally null until reviewed; syntactically valid proposals are not proof of game understanding. Use a disposable non-sensitive game environment; inspect evidence before sending it. The model server must be locally trusted, not configured to forward requests elsewhere.

Record nvidia-smi before and during the test and stop the server with Ctrl+C to release GPU memory. No neural training or model migration is required now. Next: labelled held-out benchmarks, resource profiling, persistent reviewed trajectories, and inference scheduling without blocking video capture. Do not enable actual input without applicable publisher permission and explicit action safety checks.

## Frozen evaluation

Use an independently labelled JSONL file under data/ (not Git). Each row has a unique case_id, a group (e.g. navigation, tutorial, economy), the exact image_sha256, the exact task string used for shadow inference, and expected, an array of acceptable alternatives. Example structure (replace the placeholder digest with the actual frame hash):

    {"case_id":"mail-01","group":"navigation","image_sha256":"<actual sha256>","task":"Open mail","expected":[{"action_type":"click","box":[100,200,200,300]}]}

The box is [left, top, right, bottom] on the normalized 0–1000 coordinate scale; labels must be authored from the actual image. Drag uses start_box and end_box; answer uses accepted_answers (case-insensitive exact text with normalized whitespace); scroll/status/wait/back use their exact action fields. Freeze labels before inference. Use separately captured sessions for held-out tests and training; never train on the evaluation screenshots or near-duplicates. No ground-truth Skyblade cases have been authored yet.

    py -3 evaluate.py data/labels/heldout.jsonl data/shadow/benchmark-<id>.jsonl --out data/evaluations/baseline.json

The evaluator reports correct, incorrect, malformed and missing outcomes, coverage, per-group counts, median and nearest-rank p95 latency, and the frozen benchmark digest. Missing cases count against accuracy. Duplicate or foreign proposals, mixed model/prompt versions, malformed labels and executed actions are rejected. Each input file is a single benchmark run; collect matching tasks using shadow.py. This is offline proposal accuracy, not live success or reward. It does not certify labels, prevent near-duplicate leakage automatically, or convert results into training examples. No promotion gate is implied by running the command.

## Persistent experience storage

The local SQLite database is stored under data/experience.sqlite3; image references are relative to the data root. Import completed proposals with their matching capture folder:

    py -3 experience.py import "data/clips/frames-<id>" "data/shadow/benchmark-<id>.jsonl" --partition train

Use --partition heldout for independent evaluation images. The database rejects an exact image hash already assigned to the other partition. This does not detect near-duplicates; separate capture sessions and manual partition hygiene are still required. Imports validate evidence, are transactional, and are idempotent by canonical proposal hash. Reviews are explicit independent human judgments, never generated automatically from model confidence:

    py -3 experience.py review <proposal-id> --verdict correct --reviewer human --rationale "Verified on the original frame"

A review cannot mark a malformed proposal correct, and existing reviews cannot be silently overwritten. A reported before/after transition can be recorded from two independently validated images:

    py -3 experience.py transition "data/session-<id>/000000.json" "data/session-<id>/000001.json" --partition train --observer human --description "Observed a screen change during manual play"

This is a report, not proof of causality or model execution. The tool does not execute inputs or automatically label outcomes. View counts with:

    py -3 experience.py summary

Keep data private and copy the database with the evidence tree after closing writers. Verified action/outcome attribution is not implemented. No training is initiated by these commands.

## Curated dataset export

After independently reviewing train-partition proposals, run:

    py -3 dataset.py

This creates an immutable-by-convention snapshot under exports/dataset-<id> with examples.jsonl, manifest.json and hash-addressed PNG images. Only independently approved, syntactically valid, unexecuted shadow demonstrations are eligible. Incorrect, uncertain and unreviewed records are excluded. Duplicate targets for the same exact image/task are collapsed; conflicting approved targets or a contradictory review of an identical target exclude the entire case. Images are revalidated before export. Empty exports fail; a failed export does not publish a partial dataset.

The format is deliberately model-neutral: task, target action, image, model/prompt provenance, reference IDs and review metadata. It is not a vLLM or Sico training-ready conversation; the original inference context is not fully preserved, and a model-specific adapter must reconstruct an appropriate prompt. No causal rewards or executed actions are asserted. Near-duplicate and session-level leakage checks, privacy review, real labelled data and the training runner remain outstanding. Review data before use and keep exports local.

## Live shadow inference (optional)

With the trusted local model server already running, add a task to the video capture command:

    .\.venv\Scripts\python.exe stream_session.py --serial 127.0.0.1:7555 --server "C:\path\to\scrcpy-server" --duration 60 --frames --event-clips --shadow-task "Identify the visible cultivation options"

The worker uses one active request, one replaceable pending observation, five seconds minimum between request starts, ten seconds maximum queue age and 30 requests per invocation by default. It uses the existing localhost-only benchmark. Model I/O occurs off the capture thread. Completed proposals are written to shadow-<id>.jsonl and failed requests to shadow-<id>.errors.jsonl under the run output directory. A session/config change invalidates pending work; a response based on an older observation or exceeding the age limit is flagged stale, not discarded as historical evidence. No actions are executed and no proposal is automatically reviewed. The existing evidence frame cap still bounds the observations available to inference.

Shutdown drops pending work and waits up to five seconds for the active request. The returned worker_stopped flag is false if the request has not completed; the daemon worker may be interrupted at process exit. Socket timeouts are not hard end-to-end deadlines. Server-side cancellation, GPU load monitoring, real stream latency benchmarking and automatic reconnect remain outstanding. This is read-only; live semantic performance has not been measured.

## Optional GPU-aware admission

Add --shadow-gpu-index 0 to the live shadow command to check the explicitly selected NVIDIA GPU before each request. Verify the index using nvidia-smi. Defaults: at least 1024 MiB free device memory and at most 85 percent sampled device-wide GPU utilization. Override with --shadow-min-free-mib and --shadow-max-gpu-utilization. The existing request cooldown also limits probe frequency. Measurements run on the inference worker, never on the capture thread. If the GPU is busy, missing, or measurements fail, the current candidate is skipped, logged as resource_skip, and does not consume the model request budget. The next observation can be considered later. An allowed request records the measurement. Generation changes or expiration during the probe prevent submission.

This is an opt-in conservative admission heuristic, not a hard VRAM limit, utilization cap, or automatic model unload. A preallocated inference engine may leave little free VRAM even when idle; calibrate thresholds using actual desktop measurements. Sampling cannot guarantee future GPU availability. Active requests are not preempted. CPU/RAM monitoring, server cancellation and reconnect remain separate work.
