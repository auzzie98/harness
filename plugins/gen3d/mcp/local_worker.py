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
    "sdxl-turbo": {
        "packages": ["torch", "PIL", "diffusers", "transformers", "accelerate", "safetensors"],
        "install_hint": "Install or repair the 3D Model Generator local runtime for SDXL Turbo.",
    },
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
            "(note: full TRELLIS CUDA texture baking requires nvcc; without nvcc, Gaussian vertex colors are attempted). "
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


def _normalize_upright_yup(mesh):
    low, high = mesh.bounds
    mesh.apply_translation([-(low[0] + high[0]) / 2, -low[1], -(low[2] + high[2]) / 2])


def _gaussian_vertex_colors(gs, verts):
    import numpy as np
    from scipy.spatial import cKDTree

    xyz = gs.get_xyz.detach().cpu().numpy()
    dc = gs.get_features.detach().cpu().numpy()
    if dc.ndim == 3:
        dc = dc[:, 0, :] if dc.shape[-1] == 3 else dc[:, :, 0]
    if not len(xyz) or dc.shape != (len(xyz), 3) or not np.isfinite(dc).all():
        raise ValueError("Invalid Gaussian color coefficients")
    C0 = 0.28209479177387814
    rgb = np.clip(dc * C0 + 0.5, 0.0, 1.0)
    k = min(4, len(xyz))
    dists, indices = cKDTree(xyz).query(verts, k=k)
    # A single neighbor yields 1D arrays.
    weights = 1.0 / np.maximum(dists.reshape(-1, k), 1e-6)
    weights /= weights.sum(axis=1, keepdims=True)
    colors = (rgb[indices.reshape(-1, k)] * weights[..., None]).sum(axis=1)
    rgba = np.full((len(verts), 4), 255, dtype=np.uint8)
    rgba[:, :3] = np.rint(colors * 255)
    return rgba


def _generate_concept_image(prompt, concept_model_dir, out_png, device, seed=None, negative_prompt=""):
    import gc
    import torch
    from diffusers import AutoPipelineForText2Image

    checkpoint = Path(concept_model_dir) / "sd_xl_turbo_1.0_fp16.safetensors"
    if not checkpoint.is_file():
        fail(f"Missing {checkpoint}. Download sdxl-turbo from the 3D Generation model pool.", exit_code=3)
    emit({"type": "progress", "progress": 0.2, "message": "Generating SDXL Turbo concept image..."})
    pipeline_class = AutoPipelineForText2Image
    if not hasattr(pipeline_class, "from_single_file"):
        from diffusers import StableDiffusionXLPipeline
        pipeline_class = StableDiffusionXLPipeline

    pipe = pipeline_class.from_single_file(
        str(checkpoint), torch_dtype=torch.float16 if device == "cuda" else torch.float32,
        use_safetensors=True,
    )
    try:
        pipe.to(device)
        if hasattr(pipe, "enable_attention_slicing"):
            pipe.enable_attention_slicing()
        generator = torch.Generator(device=device).manual_seed(seed) if seed is not None else None
        image = pipe(
            prompt=f"{prompt}, single centered object, 3/4 view, studio product photography, "
                   "plain solid light grey background, soft even lighting, sharp details",
            negative_prompt=negative_prompt, generator=generator,
            num_inference_steps=4, guidance_scale=0.0, height=512, width=512,
        ).images[0]
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        image.save(out_png, format="PNG")
        return str(out_png)
    finally:
        del pipe
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()


def run_backend(args):
    import torch
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    emit({"type": "progress", "progress": 0.15, "message": f"Using device: {device}"})

    if args.seed is not None:
        torch.manual_seed(args.seed)
        if device == "cuda":
            torch.cuda.manual_seed_all(args.seed)

    if args.task == "text-to-image":
        out_png = _generate_concept_image(
            args.input, args.concept_model_dir or args.model_dir, args.concept_output or args.output,
            device, args.seed, args.negative_prompt,
        )
        return out_png, {"device": device, "backend": "sdxl-turbo"}

    model_dir = Path(args.model_dir) if args.model_dir else None
    if not model_dir or not model_dir.is_dir():
        fail(
            f"Model directory not found for {args.model_id}: {args.model_dir or '(unset)'}. "
            "Download the model in Harness or verify HARNESS_MODELS_DIR.",
            exit_code=3,
        )

    image_model = args.backend in ("hunyuan3d", "triposr") or (
        args.backend == "trellis" and "image" in args.model_id
    )
    concept_path = None
    if args.task == "text-to-3d" and image_model:
        if not args.concept_model_dir:
            fail("Image model requires --concept-model-dir or an image-to-3d input.", exit_code=3)
        concept_path = _generate_concept_image(
            args.input, args.concept_model_dir, args.concept_output or Path(args.output).with_suffix(".concept.png"),
            device, args.seed, args.negative_prompt,
        )

    if args.task == "image-to-3d" or concept_path:
        img_path = Path(concept_path or args.input)
        if not img_path.is_file():
            fail(f"Input image not found: {img_path}", exit_code=3)
        image = Image.open(img_path).convert("RGBA")
    else:
        image = None

    out_path, meta = _generate_mesh(args, model_dir, device, image)
    if concept_path:
        meta.update(concept_image_path=concept_path, two_stage=True)
    return out_path, meta


def _generate_mesh(args, model_dir, device, image):
    backend = args.backend
    if backend == "triposr":
        import torch
        from tsr.system import TSR

        emit({"type": "progress", "progress": 0.35, "message": "Loading TripoSR weights..."})
        model = TSR.from_pretrained(str(model_dir), config_name="config.yaml", weight_name="model.ckpt")
        model.to(device)
        emit({"type": "progress", "progress": 0.65, "message": "Reconstructing 3D mesh..."})
        with torch.no_grad():
            scene_codes = model([image.convert("RGB")], device=device)
        meshes = model.extract_mesh(scene_codes, has_vertex_color=True)
        mesh = meshes[0]
        _normalize_upright_yup(mesh)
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
        _normalize_upright_yup(mesh)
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
        run_formats = ["gaussian", "mesh"]
        emit({"type": "progress", "progress": 0.35, "message": "Loading TRELLIS pipeline..."})
        if image is None:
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
            return out_path, {
                "device": device, "backend": backend, "textured": True, "color_mode": "nvdiffrast_baked_pbr",
            }

        import numpy as np
        import trimesh

        m = outputs["mesh"][0]
        verts = np.asarray(m.vertices.detach().cpu().numpy(), dtype=np.float32).reshape(-1, 3)
        faces = np.asarray(m.faces.detach().cpu().numpy(), dtype=np.int64).reshape(-1, 3)
        try:
            rgba = _gaussian_vertex_colors(outputs["gaussian"][0], verts)
        except Exception as exc:
            rgba = None
            emit({"type": "progress", "progress": 0.9, "message": f"Exporting geometry without colors: {exc}"})

        # Transfer colors in model space before rotating Z-up to glTF Y-up.
        verts = verts[:, [0, 2, 1]]
        verts[:, 2] *= -1
        mesh = trimesh.Trimesh(vertices=verts, faces=faces, vertex_colors=rgba, process=False)
        _normalize_upright_yup(mesh)
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {
            "device": device,
            "backend": backend,
            "textured": rgba is not None,
            "color_mode": "gaussian_vertex_colors" if rgba is not None else "geometry_only",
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
    parser.add_argument("--concept-model-dir", default="")
    parser.add_argument("--concept-output", default="")
    parser.add_argument("--task", choices=["image-to-3d", "text-to-3d", "text-to-image"], required=True)
    parser.add_argument("--input", required=True, help="Image path (image-to-3d) or text prompt")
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

    if args.task == "text-to-image":
        args.backend = "sdxl-turbo"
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
