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
