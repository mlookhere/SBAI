# SBAI — Skyblade AI Trainer

Version: 0.1.0 (foundation, not an autonomous player yet).

Goal: learn Skyblade through visible Android gameplay, persistent evidence, controlled experiments and periodic local model training. No paid API or permanent desktop connection required. Use authorized gameplay only; no real-money spending or account changes by default.

## Hardware roles

- Laptop (RTX 3050, 32 GB RAM): primary deployment target. Begin with read-only recording and a small 0.8B/2B GUI model; validate actual VRAM (4/6 GB unknown) with MuMu running. CPU/hybrid fallback is required.
- Desktop (RTX 4090, 24 GB VRAM, 64 GB RAM): optional 9B teacher, batch annotation, evaluation and LoRA training during explicit bounded jobs. Never required for normal laptop operation.
- Model candidates: [Sico-GUI family](https://huggingface.co/microsoft/Sico-GUI-2B), [9B teacher](https://huggingface.co/microsoft/Sico-GUI-9B). Benchmark before selecting or converting quantized models. Preserve the native vision projector and action format.

## Roadmap

1. Read-only serial-scoped ADB capture and local evidence recording; test minimized MuMu and independent host mouse/keyboard.
2. Local GUI model baseline: propose actions in shadow mode; no automatic inputs by default.
3. Durable game knowledge and objective/state tracking, with source provenance and separate game versions.
4. Validated action execution in permitted environments, outcome verification and reversible experiments; stop on uncertainty or sensitive actions.
5. Curate verified demonstrations and outcomes, train small student adapters on desktop, evaluate against frozen baseline and roll back regressions.
6. Portable checkpoint/data bundles and measured laptop resource budgets. No model weights, screenshots, account data or datasets in Git.

## Reference

Omniflow is a read-only architectural reference: serial-scoped commands, capture timeout, PNG validation, canonical serial aliases and MuMu discovery. SBAI owns its implementation and does not depend on Omniflow's legacy workflow engine.

Initial design assumptions: Windows native gameplay, WSL2 optional training, one emulator, zero spending, local storage. Actual device throughput, model compatibility and game rules must be verified before unattended operation.
