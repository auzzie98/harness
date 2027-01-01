# SF3D / SPAR3D setup status (2027-01-01)

**Completed by Codex. Both models generated textured GLBs successfully on the RTX 3060.** Claude supplied read-only review after the owner's correction.

## Ready to use

- SF3D and SPAR3D weights plus `config.yaml` are downloaded through Harness and checksum-verified. The refreshed installed registry recognizes both models.
- Python headers, build tools, and CUDA Toolkit 12.6 were installed by the owner. GPU driver remains 595.112.13.
- `harness plugins setup-runtime gen3d --profile stable-fast` completed successfully. `runtime-info.json` reports `ok: true`, `nvcc_found: true`, `cuda_available: true`, all required packages present, and both model imports plus compiled extension imports passing.
- Native `uv_unwrapper._C` and CUDA `texture_baker._C` built successfully in the managed runtime.
- Runtime Python: `~/.config/opencode/harness-plugins/gen3d/.runtime/venv/bin/python` (saved as `GEN3D_LOCAL_PYTHON`). PyTorch 2.6.0+cu124, Transformers 4.57.6, Diffusers 0.39.0.
- DINOv2-large, SF3D's OpenCLIP encoder, SPAR3D's CLIP encoder, and both background-removal model caches were populated. The SPAR3D CLIP download passed its upstream checksum check.
- `GEN3D_DEFAULT_MODEL=sf3d`; `GEN3D_GPU_HANDOFF=true`. SPAR3D automatically uses low-VRAM mode on this 12 GiB GPU.

## Real generation verification

The installed local worker processed the bundled `stable-fast-3d/demo_files/examples/axe.png`, seed 1, with a 512px baked texture. Hugging Face and Transformers offline modes were enabled during generation.

- SF3D: `~/AI/outputs/gen3d/sf3d-setup.glb`, generation succeeded on CUDA; 5,888 triangles, embedded PBR base-color texture.
- SPAR3D: `~/AI/outputs/gen3d/spar3d-setup.glb`, generation succeeded on CUDA in low-VRAM mode; textured GLB.
- Both GLBs were reopened with trimesh to check mesh and embedded material integrity.

These were direct real-task observations, not a test suite. No tests were added or run. Live Harness GPU handoff and Blender GUI launch were not exercised by the direct worker runs.

## Fixes made during completion

- Corrected installer guidance for the CUDA 12.6 package available on Ubuntu 24.04.
- Build legacy CLIP/AlphaCLIP packages without build isolation, using compatible setuptools (`>=69.5.1,<81`), to avoid the observed missing `pkg_resources` build failure.
- Require the extra model and native extension modules, their import probes, and CUDA availability before declaring the requested CUDA runtime ready.
- Repaired the existing environment's incompatible Transformers 5 / Hugging Face Hub / Diffusers combination and removed its obsolete incompatible `kernels` build hook.
- Refreshed the installed plugin through Harness's updater, preserving the managed runtime. This also refreshed stale registry metadata that listed only weights and failed to recognize the newly verified weights-plus-config downloads.

## Usage

Restart Harness so new sessions use the refreshed plugin and settings. Use the 3D Model Generator with a reference image and select `sf3d` or `spar3d`; SF3D is the default. Ask it to generate a GLB from the image. Keep GPU handoff enabled.

These two models are image-to-3D. Text-to-3D through SDXL Turbo additionally needs its separate download completed; that pre-existing partial download was outside this task.

All source changes remain uncommitted. Existing unrelated work was preserved.
