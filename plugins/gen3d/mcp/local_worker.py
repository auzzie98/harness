#!/usr/bin/env python3
"""
Local 3D generation CLI worker for the Harness gen3d plugin.

Emits newline-delimited JSON messages on stdout:
  {"type": "progress", "progress": 0.25, "message": "..."}
  {"type": "result", "ok": true, "output_path": "...", "meta": {...}}
  {"type": "error", "ok": false, "error": "...", "missing_packages": [...], "install_hint": "..."}

Heavy ML dependencies (PyTorch, CUDA, model repos) are imported lazily so this
script exits cleanly with actionable guidance when a venv is not yet provisioned.
"""

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

BACKEND_REQUIREMENTS = {
    "triposr": {
        "packages": ["torch", "PIL", "trimesh", "tsr"],
        "install_hint": (
            "Open Settings → Plugins → 3D Model Generator → Configure… → Install / Repair Local Runtime, "
            "or run: harness plugins setup-runtime gen3d --profile triposr "
            "(alternatively switch GEN3D_BACKEND=byo or set GEN3D_LOCAL_WORKER_URL)."
        ),
    },
    "hunyuan3d": {
        "packages": ["torch", "PIL", "trimesh", "pymeshlab", "hy3dgen"],
        "install_hint": (
            "Open Settings → Plugins → 3D Model Generator → Configure… → Install / Repair Local Runtime, "
            "or run: harness plugins setup-runtime gen3d --profile hunyuan3d "
            "(alternatively switch GEN3D_BACKEND=byo or set GEN3D_LOCAL_WORKER_URL)."
        ),
    },
    "trellis": {
        "packages": ["torch", "PIL", "trimesh", "open3d", "utils3d", "trellis"],
        "install_hint": (
            "Open Settings → Plugins → 3D Model Generator → Configure… → Install / Repair Local Runtime, "
            "or run: harness plugins setup-runtime gen3d --profile trellis "
            "(note: full TRELLIS CUDA texture baking requires nvcc; without nvcc, mesh-only GLB export is used). "
            "Alternatively try --profile hunyuan3d, GEN3D_BACKEND=byo, or GEN3D_LOCAL_WORKER_URL."
        ),
    },
    "triposg": {
        "packages": ["torch", "PIL", "trimesh", "diffusers", "triposg"],
        "install_hint": (
            "Install PyTorch (CUDA) + diffusers + trimesh + pillow + TripoSG in GEN3D_LOCAL_PYTHON "
            "(https://github.com/VAST-AI-Research/TripoSG), or switch GEN3D_BACKEND=byo / set GEN3D_LOCAL_WORKER_URL."
        ),
    },
    "sf3d": {
        "packages": ["torch", "PIL", "trimesh", "sf3d"],
        "install_hint": (
            "Install PyTorch (CUDA) + trimesh + pillow + stable-fast-3d in GEN3D_LOCAL_PYTHON "
            "(https://github.com/Stability-AI/stable-fast-3d, gated HF license), "
            "or switch GEN3D_BACKEND=byo / set GEN3D_LOCAL_WORKER_URL."
        ),
    },
    "spar3d": {
        "packages": ["torch", "PIL", "trimesh", "spar3d"],
        "install_hint": (
            "Install PyTorch (CUDA) + trimesh + pillow + stable-point-aware-3d in GEN3D_LOCAL_PYTHON "
            "(https://github.com/Stability-AI/stable-point-aware-3d, gated HF license), "
            "or switch GEN3D_BACKEND=byo / set GEN3D_LOCAL_WORKER_URL."
        ),
    },
}


def emit(payload):
    sys.stdout.write(json.dumps(payload, allow_nan=False) + "\n")
    sys.stdout.flush()


def fail(error, missing_packages=None, install_hint=None, exit_code=2):
    msg = {"type": "error", "ok": False, "error": str(error)}
    if missing_packages:
        msg["missing_packages"] = list(missing_packages)
    if install_hint:
        msg["install_hint"] = str(install_hint)
    emit(msg)
    sys.exit(exit_code)


def check_packages(backend):
    req = BACKEND_REQUIREMENTS.get(
        backend,
        {
            "packages": ["torch", "PIL", "trimesh"],
            "install_hint": (
                "Install PyTorch (CUDA), pillow, and trimesh in GEN3D_LOCAL_PYTHON, "
                "or set GEN3D_LOCAL_WORKER_URL / GEN3D_BACKEND=byo."
            ),
        },
    )
    missing = [pkg for pkg in req["packages"] if importlib.util.find_spec(pkg) is None]
    return missing, req["install_hint"]


def export_mesh(mesh, output_path, fmt):
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    target_fmt = fmt.lower() if fmt else out.suffix.lstrip(".").lower() or "glb"
    mesh.export(str(out), file_type=target_fmt)
    if not out.is_file() or out.stat().st_size == 0:
        raise RuntimeError(f"Exported mesh file is missing or empty: {out}")
    return str(out)


def run_backend(args):
    import torch
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    emit({"type": "progress", "progress": 0.15, "message": f"Using device: {device}"})

    if args.seed is not None:
        torch.manual_seed(args.seed)
        if device == "cuda":
            torch.cuda.manual_seed_all(args.seed)

    model_dir = Path(args.model_dir) if args.model_dir else None
    if not model_dir or not model_dir.is_dir():
        fail(
            f"Model directory not found for {args.model_id}: {args.model_dir or '(unset)'}. "
            "Download the model in Harness or verify HARNESS_MODELS_DIR.",
            exit_code=3,
        )

    if args.task == "image-to-3d":
        img_path = Path(args.input)
        if not img_path.is_file():
            fail(f"Input image not found: {img_path}", exit_code=3)
        image = Image.open(img_path).convert("RGBA")
    else:
        image = None

    backend = args.backend
    if backend == "triposr":
        from tsr.system import TSR

        emit({"type": "progress", "progress": 0.35, "message": "Loading TripoSR weights..."})
        model = TSR.from_pretrained(str(model_dir), config_name="config.yaml", weight_name="model.ckpt")
        model.to(device)
        emit({"type": "progress", "progress": 0.65, "message": "Reconstructing 3D mesh..."})
        with torch.no_grad():
            scene_codes = model([image], device=device)
        meshes = model.extract_mesh(scene_codes, has_vertex_color=True)
        mesh = meshes[0]
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {"device": device, "backend": backend}

    if backend == "hunyuan3d":
        from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline

        emit({"type": "progress", "progress": 0.3, "message": "Loading Hunyuan3D pipeline..."})
        if image is not None and image.mode == "RGBA":
            extrema = image.getextrema()
            if len(extrema) >= 4 and extrema[3][0] == 255:
                try:
                    from rembg import remove as rembg_remove
                    emit({"type": "progress", "progress": 0.32, "message": "Removing background (rembg)..."})
                    image = rembg_remove(image)
                except Exception:
                    pass
        subfolder = (
            "hunyuan3d-dit-v2-mini-turbo"
            if "mini" in args.model_id
            else "hunyuan3d-dit-v2-0-turbo"
        )
        pipe = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(str(model_dir), subfolder=subfolder)
        if hasattr(pipe, "to"):
            pipe.to(device)
        emit({"type": "progress", "progress": 0.65, "message": "Generating 3D shape..."})
        mesh = pipe(image=image, num_inference_steps=5)[0]
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {"device": device, "backend": backend}

    if backend == "trellis":
        if not os.environ.get("ATTN_BACKEND"):
            if importlib.util.find_spec("flash_attn") is not None:
                os.environ["ATTN_BACKEND"] = "flash_attn"
            elif importlib.util.find_spec("xformers") is not None:
                os.environ["ATTN_BACKEND"] = "xformers"
                os.environ.setdefault("SPARSE_ATTN_BACKEND", "xformers")
            else:
                os.environ["ATTN_BACKEND"] = "sdpa"
        has_bake = (
            importlib.util.find_spec("nvdiffrast") is not None
            and importlib.util.find_spec("diff_gaussian_rasterization") is not None
        )
        run_formats = ["gaussian", "mesh"] if has_bake else ["mesh"]
        emit({"type": "progress", "progress": 0.35, "message": "Loading TRELLIS pipeline..."})
        if args.task == "text-to-3d":
            from trellis.pipelines import TrellisTextTo3DPipeline

            ckpts_dir = model_dir / "ckpts"
            if not (ckpts_dir / "slat_dec_mesh_swin8_B_64l8m256c_fp16.safetensors").is_file():
                emit({
                    "type": "progress",
                    "progress": 0.38,
                    "message": (
                        "Note: TRELLIS-text-large uses shared decoder weights from TRELLIS-image-large; "
                        "if loading fails, download 'trellis-image-large' as well."
                    ),
                })
            pipe = TrellisTextTo3DPipeline.from_pretrained(str(model_dir))
            pipe.to(device)
            emit({"type": "progress", "progress": 0.65, "message": "Generating 3D asset from text..."})
            outputs = pipe.run(args.input, seed=args.seed if args.seed is not None else 1, formats=run_formats)
        else:
            from trellis.pipelines import TrellisImageTo3DPipeline

            pipe = TrellisImageTo3DPipeline.from_pretrained(str(model_dir))
            pipe.to(device)
            emit({"type": "progress", "progress": 0.65, "message": "Generating 3D asset from image..."})
            outputs = pipe.run(image, seed=args.seed if args.seed is not None else 1, formats=run_formats)

        if has_bake:
            from trellis.utils import postprocessing_utils

            glb = postprocessing_utils.to_glb(
                outputs["gaussian"][0],
                outputs["mesh"][0],
                simplify=0.95,
                texture_size=args.texture_size or 1024,
            )
            out_path = export_mesh(glb, args.output, args.format)
            return out_path, {"device": device, "backend": backend, "textured": True}

        import trimesh

        m = outputs["mesh"][0]
        verts = m.vertices.detach().cpu().numpy()
        faces = m.faces.detach().cpu().numpy()
        mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {
            "device": device,
            "backend": backend,
            "textured": False,
            "note": "Exported untextured geometry mesh (nvdiffrast not installed; shade/texture in Blender).",
        }

    if backend in ("triposg", "sf3d", "spar3d"):
        fail(
            f"Direct local CLI execution for backend '{backend}' requires its repository runner script "
            "or a dedicated GEN3D_LOCAL_WORKER_URL HTTP worker wrapping it. "
            "Configure GEN3D_LOCAL_WORKER_URL or switch GEN3D_BACKEND=byo.",
            install_hint=BACKEND_REQUIREMENTS[backend]["install_hint"],
            exit_code=4,
        )

    fail(f"Unsupported local backend: {backend}", exit_code=4)


def parse_args():
    parser = argparse.ArgumentParser(description="Harness gen3d local model worker")
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--model-dir", default="")
    parser.add_argument("--task", choices=["image-to-3d", "text-to-3d"], required=True)
    parser.add_argument("--input", required=True, help="Image path (image-to-3d) or text prompt (text-to-3d)")
    parser.add_argument("--output", required=True)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--format", default="glb")
    parser.add_argument("--negative-prompt", default="")
    parser.add_argument("--target-triangles", type=int, default=None)
    parser.add_argument("--texture-size", type=int, default=None)
    return parser.parse_args()


def main():
    args = parse_args()
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    emit({"type": "progress", "progress": 0.05, "message": f"Checking runtime for {args.model_id} ({args.backend})..."})

    missing, install_hint = check_packages(args.backend)
    if missing:
        fail(
            f"Local 3D dependencies are not installed for backend '{args.backend}' in {sys.executable}.",
            missing_packages=missing,
            install_hint=install_hint,
            exit_code=2,
        )

    try:
        out_path, meta = run_backend(args)
        emit({"type": "progress", "progress": 1.0, "message": "Generation complete."})
        emit({"type": "result", "ok": True, "output_path": out_path, "meta": meta})
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"Local generation failed: {exc}", install_hint=install_hint, exit_code=1)


if __name__ == "__main__":
    main()
