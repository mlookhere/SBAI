# SBAI — Skyblade AI Trainer

Version: 0.1.2 (development snapshot; foundation, not an autonomous player yet).

Goal: learn Skyblade through visible Android gameplay, persistent evidence, controlled experiments and periodic local model training. No paid API or permanent desktop connection required. Use authorized gameplay only; no real-money spending or account changes by default.

## Hardware roles

- Desktop (RTX 4090, 24 GB VRAM, Ryzen 7950X, 64 GB RAM): sole initial development, gameplay, inference, recording and training machine for approximately one month. Benchmark the 9B candidate first. Pause gameplay and unload inference before dedicated training when memory requires it. Use bounded, resumable training jobs and a low-impact background mode.
- Laptop (RTX 3050, 32 GB RAM): deferred independent gameplay deployment. No laptop setup, student training or dual-machine synchronization required during initial development. Later benchmark quantization/distillation and CPU/hybrid fallback against actual laptop VRAM and replay accuracy. Keep data and model formats portable from day one.
- Model candidates: [Sico-GUI family](https://huggingface.co/microsoft/Sico-GUI-2B), [9B teacher](https://huggingface.co/microsoft/Sico-GUI-9B). Benchmark before selecting or converting quantized models. Preserve the native vision projector and action format.

## Roadmap

1. Read-only serial-scoped ADB capture and local evidence recording; test minimized MuMu and independent host mouse/keyboard.
2. Local GUI model baseline: propose actions in shadow mode; no automatic inputs by default.
3. Durable game knowledge and objective/state tracking, with source provenance and separate game versions.
4. Validated action execution in permitted environments, outcome verification and reversible experiments; stop on uncertainty or sensitive actions.
5. Curate verified demonstrations and outcomes, benchmark and train desktop adapters when evidence supports improvement; defer student distillation until migration, evaluate against frozen baseline and roll back regressions.
6. Portable checkpoint/data bundles and measured laptop resource budgets. No model weights, screenshots, account data or datasets in Git.

## Reference

Omniflow is a read-only architectural reference: serial-scoped commands, capture timeout, PNG validation, canonical serial aliases and MuMu discovery. SBAI owns its implementation and does not depend on Omniflow's legacy workflow engine.

Initial design assumptions: Windows native gameplay, WSL2 optional training, one emulator, zero spending, local storage. Actual device throughput, model compatibility and game rules must be verified before unattended operation.

## Development workflow

Issue #2 tracks the roadmap. Each implementation issue gets one numbered work/<n>-slug branch and one PR into dev. Require completed green Windows/Linux checks on the current head; no missing checks or unverified hardware acceptance. Main remains the release branch. The foundation continues legacy PR #1 on issue #3 / PR #4. See [desktop acceptance](docs/smoke-test.md).
