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
from contextlib import nullcontext
import importlib.util
import inspect
import json
import os
import shutil
import sys
import types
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
            "Run: harness plugins setup-runtime gen3d --profile triposg "
            "(alternatively switch GEN3D_BACKEND=byo or set GEN3D_LOCAL_WORKER_URL)."
        ),
    },
    "sf3d": {
        "packages": ["torch", "PIL", "trimesh", "sf3d", "uv_unwrapper._C", "texture_baker._C"],
        "install_hint": (
            "Open Settings → Plugins → 3D Model Generator → Configure… → Install / Repair Local Runtime "
            "(profile: stable-fast), or run: harness plugins setup-runtime gen3d --profile stable-fast "
            "(requires python3-dev + CUDA toolkit / nvcc, plus gated HF license + HF_TOKEN)."
        ),
    },
    "spar3d": {
        "packages": ["torch", "PIL", "trimesh", "spar3d", "uv_unwrapper._C", "texture_baker._C"],
        "install_hint": (
            "Open Settings → Plugins → 3D Model Generator → Configure… → Install / Repair Local Runtime "
            "(profile: stable-fast), or run: harness plugins setup-runtime gen3d --profile stable-fast "
            "(requires python3-dev + CUDA toolkit / nvcc, plus gated HF license + HF_TOKEN)."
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
    def _has_spec(pkg_name: str) -> bool:
        try:
            return importlib.util.find_spec(pkg_name) is not None
        except Exception:
            return False

    missing = [pkg for pkg in req["packages"] if not _has_spec(pkg)]
    return missing, req["install_hint"]


def export_mesh(mesh, output_path, fmt):
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    target_fmt = fmt.lower() if fmt else out.suffix.lstrip(".").lower() or "glb"
    mesh.export(str(out), file_type=target_fmt)
    if not out.is_file() or out.stat().st_size == 0:
        raise RuntimeError(f"Exported mesh file is missing or empty: {out}")
    return str(out)


def _ensure_cuda_env():
    """Ensure CUDA_HOME and nvcc are on PATH so slangtorch JIT compilation succeeds."""
    nvcc_name = "nvcc.exe" if os.name == "nt" else "nvcc"
    found = shutil.which("nvcc")
    if found:
        os.environ.setdefault("CUDA_HOME", str(Path(found).resolve().parent.parent))
        return
    candidates = []
    for key in ("CUDA_HOME", "CUDA_PATH"):
        val = (os.environ.get(key) or "").strip()
        if val:
            candidates.append(Path(val))
    if os.name == "nt":
        win_root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA GPU Computing Toolkit" / "CUDA"
        if win_root.is_dir():
            candidates.extend(sorted(win_root.glob("v12*"), reverse=True))
            candidates.extend(sorted(win_root.glob("v*"), reverse=True))
    else:
        candidates.extend([Path("/usr/local/cuda-12.4"), Path("/usr/local/cuda")])
        usr_local = Path("/usr/local")
        if usr_local.is_dir():
            candidates.extend(sorted(usr_local.glob("cuda-12*"), reverse=True))
            candidates.extend(sorted(usr_local.glob("cuda-*"), reverse=True))
    for cand in candidates:
        nvcc_bin = cand / "bin" / nvcc_name
        if nvcc_bin.is_file():
            os.environ["CUDA_HOME"] = str(cand.resolve())
            os.environ["PATH"] = str(nvcc_bin.parent) + os.pathsep + os.environ.get("PATH", "")
            return


def _prepare_stability_foreground(image, utils_mod, device="cuda", crop_ratio=0.85):
    """Remove opaque background and frame foreground (0.85 for SF3D, 1.3 for SPAR3D)."""
    img = image.convert("RGBA")
    extrema = img.getextrema()
    is_opaque = len(extrema) >= 4 and extrema[3][0] == 255
    if is_opaque:
        emit({"type": "progress", "progress": 0.32, "message": "Removing background..."})
        removed = None
        rm_fn = getattr(utils_mod, "remove_background", None)
        if callable(rm_fn):
            try:
                params = list(inspect.signature(rm_fn).parameters.values())
                if len(params) >= 2 and params[1].name == "rembg_session":
                    import rembg
                    removed = rm_fn(img, rembg_session=rembg.new_session())
                elif len(params) >= 2 and "remover" in params[1].name:
                    from transparent_background import Remover
                    removed = rm_fn(img, Remover(device=device))
                else:
                    removed = rm_fn(img)
            except Exception:
                removed = None
        if removed is None:
            try:
                from rembg import remove as rembg_remove
                removed = rembg_remove(img)
            except Exception as exc:
                emit({"type": "progress", "progress": 0.34,
                      "message": f"WARNING: Background removal failed ({exc}); using the image as is."})
                removed = img
        img = removed.convert("RGBA")

    for fn_name in ("foreground_crop", "resize_foreground"):
        crop_fn = getattr(utils_mod, fn_name, None)
        if callable(crop_fn):
            try:
                img = crop_fn(img, crop_ratio)
                break
            except Exception:
                pass
    return img


def _on_white_square(image, padding=0.1):
    """Cut out the subject and centre it on white, the framing TripoSG was trained on."""
    from PIL import Image

    rgba = image.convert("RGBA")
    if rgba.getextrema()[3][0] == 255:
        from rembg import remove as rembg_remove
        rgba = rembg_remove(rgba).convert("RGBA")
    box = rgba.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if box:
        rgba = rgba.crop(box)
    side = int(max(rgba.size) * (1 + 2 * padding))
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    canvas.alpha_composite(rgba, ((side - rgba.width) // 2, (side - rgba.height) // 2))
    return canvas.convert("RGB")


def _free_samplers_before_decoding(pipe):
    """TRELLIS decoding alone can fill 12 GiB, so drop the finished sampling models first."""
    import torch

    decode = pipe.decode_slat

    def decode_with_room(*args, **kwargs):
        for name, model in pipe.models.items():
            if "flow" in name:
                model.cpu()
        torch.cuda.empty_cache()
        return decode(*args, **kwargs)

    pipe.decode_slat = decode_with_room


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

    image_model = args.backend in ("hunyuan3d", "triposr", "sf3d", "spar3d", "triposg") or (
        args.backend == "trellis" and ("image" in args.model_id or bool(args.concept_model_dir))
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
        model.renderer.set_chunk_size(8192)  # unchunked meshing needs more than 12 GiB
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
        # Custom checkpoints may use their own folder name.
        found = sorted(p.name for p in model_dir.glob("hunyuan3d-dit*") if p.is_dir())
        if found and subfolder not in found:
            subfolder = found[0]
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
            _free_samplers_before_decoding(pipe)
            emit({"type": "progress", "progress": 0.65, "message": "Generating 3D asset from text..."})
            outputs = pipe.run(args.input, seed=args.seed if args.seed is not None else 1, formats=run_formats)
        else:
            from trellis.pipelines import TrellisImageTo3DPipeline

            pipe = TrellisImageTo3DPipeline.from_pretrained(str(model_dir))
            pipe.to(device)
            _free_samplers_before_decoding(pipe)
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

    if backend == "sf3d":
        import torch

        _ensure_cuda_env()
        # pynanoinstantmeshes is only used for quad remeshing, but sf3d/models/mesh.py imports it unconditionally.
        if importlib.util.find_spec("pynanoinstantmeshes") is None:
            sys.modules.setdefault("pynanoinstantmeshes", types.ModuleType("pynanoinstantmeshes"))

        import sf3d.utils as sf3d_utils
        from sf3d.system import SF3D

        for req_file in ("config.yaml", "model.safetensors"):
            if not (model_dir / req_file).is_file():
                fail(
                    f"Missing {model_dir / req_file} for {args.model_id}. "
                    "Download or repair 'sf3d' in Harness Model Manager (requires gated HF license + HF_TOKEN).",
                    exit_code=3,
                )
        emit({"type": "progress", "progress": 0.3, "message": "Loading Stable Fast 3D (SF3D) weights..."})
        model = SF3D.from_pretrained(
            str(model_dir.resolve()),
            config_name="config.yaml",
            weight_name="model.safetensors",
        )
        model.to(device)
        model.eval()

        prep_img = _prepare_stability_foreground(image, sf3d_utils, device=device, crop_ratio=0.85)
        bake_res = int(args.texture_size) if args.texture_size else 1024
        remesh_opt = "triangle" if args.target_triangles else "none"
        vert_cnt = max(100, int(args.target_triangles) // 2) if args.target_triangles else -1
        run_kwargs = {"bake_resolution": bake_res, "remesh": remesh_opt}
        sig_params = inspect.signature(model.run_image).parameters
        if vert_cnt > 0:
            if "vertex_count" in sig_params:
                run_kwargs["vertex_count"] = vert_cnt
            elif "target_vertex_count" in sig_params:
                run_kwargs["target_vertex_count"] = vert_cnt

        emit({"type": "progress", "progress": 0.65, "message": f"Reconstructing UV-unwrapped PBR mesh (SF3D, {bake_res}px)..."})
        autocast_ctx = (
            torch.autocast(device_type="cuda", dtype=torch.bfloat16)
            if device == "cuda" and hasattr(torch, "autocast")
            else nullcontext()
        )
        with torch.no_grad(), autocast_ctx:
            # Always pass a 1-element list [prep_img] to match upstream run.py 4D batching.
            res = model.run_image([prep_img], **run_kwargs)
        mesh = res[0] if isinstance(res, tuple) else res
        if isinstance(mesh, list):
            mesh = mesh[0]
        _normalize_upright_yup(mesh)
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {"device": device, "backend": backend, "textured": True, "texture_size": bake_res}

    if backend == "spar3d":
        import torch
        import spar3d.utils as spar3d_utils
        from spar3d.system import SPAR3D

        _ensure_cuda_env()
        for req_file in ("config.yaml", "model.safetensors"):
            if not (model_dir / req_file).is_file():
                fail(
                    f"Missing {model_dir / req_file} for {args.model_id}. "
                    "Download or repair 'spar3d' in Harness Model Manager (requires gated HF license + HF_TOKEN).",
                    exit_code=3,
                )
        vram_gib = 0.0
        if device == "cuda":
            try:
                vram_gib = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
            except Exception:
                vram_gib = 0.0
        env_low = (os.environ.get("SPAR3D_LOW_VRAM") or "").strip().lower()
        if env_low in ("1", "true", "yes"):
            low_vram = True
        elif env_low in ("0", "false", "no"):
            low_vram = False
        else:
            # SPAR3D uses ~10.5 GiB by default and ~7 GiB in low_vram_mode; auto-enable on <=13 GiB GPUs (e.g. 12 GiB RTX 3060).
            low_vram = bool(device == "cuda" and 0 < vram_gib <= 13.0)
        os.environ.setdefault("SPAR3D_LOW_VRAM", "1" if low_vram else "0")

        mode_note = "low-VRAM mode (~7 GiB)" if low_vram else "full mode"
        emit({"type": "progress", "progress": 0.3, "message": f"Loading SPAR3D weights ({mode_note})..."})
        load_kwargs = {
            "config_name": "config.yaml",
            "weight_name": "model.safetensors",
        }
        if "low_vram_mode" in inspect.signature(SPAR3D.from_pretrained).parameters:
            load_kwargs["low_vram_mode"] = low_vram
        model = SPAR3D.from_pretrained(str(model_dir.resolve()), **load_kwargs)
        model.to(device)
        model.eval()

        prep_img = _prepare_stability_foreground(image, spar3d_utils, device=device, crop_ratio=1.3)
        bake_res = int(args.texture_size) if args.texture_size else 1024
        remesh_opt = "triangle" if args.target_triangles else "none"
        vert_cnt = max(100, int(args.target_triangles) // 2) if args.target_triangles else -1
        run_kwargs = {"bake_resolution": bake_res, "remesh": remesh_opt}
        sig_params = inspect.signature(model.run_image).parameters
        if vert_cnt > 0:
            if "vertex_count" in sig_params:
                run_kwargs["vertex_count"] = vert_cnt
            elif "target_vertex_count" in sig_params:
                run_kwargs["target_vertex_count"] = vert_cnt

        emit({"type": "progress", "progress": 0.65, "message": f"Reconstructing point-aware PBR mesh (SPAR3D, {bake_res}px)..."})
        autocast_ctx = (
            torch.autocast(device_type="cuda", dtype=torch.bfloat16)
            if device == "cuda" and hasattr(torch, "autocast")
            else nullcontext()
        )
        with torch.no_grad(), autocast_ctx:
            # Always pass a 1-element list [prep_img] to match upstream run.py 4D batching.
            res = model.run_image([prep_img], **run_kwargs)
        mesh = res[0] if isinstance(res, tuple) else res
        if isinstance(mesh, list):
            mesh = mesh[0]
        _normalize_upright_yup(mesh)
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {
            "device": device,
            "backend": backend,
            "textured": True,
            "texture_size": bake_res,
            "low_vram_mode": low_vram,
        }

    if backend == "triposg":
        import numpy as np
        import torch
        import trimesh
        from triposg.pipelines.pipeline_triposg import TripoSGPipeline

        emit({"type": "progress", "progress": 0.3, "message": "Loading TripoSG pipeline..."})
        pipe = TripoSGPipeline.from_pretrained(str(model_dir))
        pipe.to(device, torch.float16 if device == "cuda" else torch.float32)
        emit({"type": "progress", "progress": 0.65, "message": "Generating 3D shape..."})
        generator = torch.Generator(device=device).manual_seed(args.seed if args.seed is not None else 42)
        vertices, faces = pipe(image=_on_white_square(image), generator=generator).samples[0]
        mesh = trimesh.Trimesh(vertices.astype(np.float32), np.ascontiguousarray(faces))
        if args.target_triangles and len(mesh.faces) > args.target_triangles:
            import pymeshlab
            meshes = pymeshlab.MeshSet()
            meshes.add_mesh(pymeshlab.Mesh(vertex_matrix=mesh.vertices, face_matrix=mesh.faces))
            meshes.meshing_decimation_quadric_edge_collapse(targetfacenum=args.target_triangles)
            low = meshes.current_mesh()
            mesh = trimesh.Trimesh(low.vertex_matrix(), low.face_matrix())
        _normalize_upright_yup(mesh)
        out_path = export_mesh(mesh, args.output, args.format)
        return out_path, {"device": device, "backend": backend, "textured": False}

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
    if not missing and args.concept_model_dir and args.backend != "sdxl-turbo":
        # The concept image runs first and needs its own packages.
        missing, install_hint = check_packages("sdxl-turbo")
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
