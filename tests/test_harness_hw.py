#!/usr/bin/env python3
"""Unit tests for hardware detection, GGUF parsing, tuning, and launch flag logic."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BIN_DIR = Path(__file__).resolve().parent.parent / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as hcli  # noqa: E402
import harness_hw as hw  # noqa: E402


def _gguf_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _write_synthetic_gguf(
    path: Path,
    arch: str = "qwen3",
    n_layers: int = 64,
    n_heads: int = 32,
    n_kv_heads=8,
    n_embd: int = 5120,
    key_length: int = 128,
    value_length: int = 128,
    context_length: int = 131072,
    expert_count: int = 0,
    expert_used_count: int = 0,
    include_big_vocab: bool = True,
) -> None:
    kvs: list[bytes] = []

    def add_str(key: str, val: str) -> None:
        kvs.append(_gguf_str(key) + struct.pack("<I", 8) + _gguf_str(val))

    def add_u32(key: str, val: int) -> None:
        kvs.append(_gguf_str(key) + struct.pack("<II", 4, val))

    def add_u32_array(key: str, vals: list[int]) -> None:
        kvs.append(
            _gguf_str(key)
            + struct.pack("<IIQ", 9, 4, len(vals))
            + b"".join(struct.pack("<I", v) for v in vals)
        )

    def add_str_array(key: str, vals: list[str]) -> None:
        kvs.append(
            _gguf_str(key)
            + struct.pack("<IIQ", 9, 8, len(vals))
            + b"".join(_gguf_str(v) for v in vals)
        )

    add_str("general.architecture", arch)
    if include_big_vocab:
        add_str_array("tokenizer.ggml.tokens", [f"tok_{i}" for i in range(1000)])
    add_u32(f"{arch}.block_count", n_layers)
    add_u32(f"{arch}.attention.head_count", n_heads)
    if isinstance(n_kv_heads, list):
        add_u32_array(f"{arch}.attention.head_count_kv", n_kv_heads)
    else:
        add_u32(f"{arch}.attention.head_count_kv", n_kv_heads)
    add_u32(f"{arch}.embedding_length", n_embd)
    add_u32(f"{arch}.attention.key_length", key_length)
    add_u32(f"{arch}.attention.value_length", value_length)
    add_u32(f"{arch}.context_length", context_length)
    if expert_count:
        add_u32(f"{arch}.expert_count", expert_count)
    if expert_used_count:
        add_u32(f"{arch}.expert_used_count", expert_used_count)

    header = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kvs))
    path.write_bytes(header + b"".join(kvs))


def _make_hw_profile(
    gpu_has_compute: bool = True,
    gpu_is_integrated: bool = False,
    gpu_name: str = "NVIDIA GeForce RTX 3060",
    gpu_backend: str = "cuda",
    vram_total_gib: float = 12.0,
    vram_free_gib: float = 11.5,
    ram_total_gib: float = 32.0,
    ram_avail_gib: float = 26.0,
    cpu_bw_gbs: float = 42.0,
    gpu_bw_gbs: float = 350.0,
) -> dict:
    return {
        "version": hw.PROFILE_VERSION,
        "cpu_name": "AMD Ryzen 7 5800X",
        "cpu_cores": 16,
        "ram_total_gib": ram_total_gib,
        "ram_avail_gib": ram_avail_gib,
        "gpu_name": gpu_name,
        "gpu_vendor": "nvidia" if gpu_has_compute else "none",
        "gpu_backend": gpu_backend if gpu_has_compute else "cpu",
        "vram_total_gib": vram_total_gib,
        "vram_free_gib": vram_free_gib,
        "gpu_is_integrated": gpu_is_integrated,
        "gpu_has_compute": gpu_has_compute,
        "cpu_bw_gbs": cpu_bw_gbs,
        "gpu_bw_gbs": gpu_bw_gbs,
        "default_strategy": "GPU" if gpu_has_compute else "CPU",
        "bench_source": "microbench",
        "model_benchmarks": {},
    }


class TestGGUFMetadata(unittest.TestCase):
    def test_scalar_kv_heads_and_skip_vocab(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "model.gguf"
            _write_synthetic_gguf(p, arch="qwen3", n_layers=64, n_kv_heads=8, expert_count=0)
            meta = hw.read_gguf_metadata(p)
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["arch"], "qwen3")
            self.assertEqual(meta["n_layers"], 64)
            self.assertEqual(meta["n_kv_heads"], 8)
            self.assertEqual(meta["head_dim_k"], 128)
            self.assertEqual(meta["head_dim_v"], 128)
            self.assertEqual(meta["n_experts"], 0)

    def test_array_kv_heads_and_moe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "moe.gguf"
            _write_synthetic_gguf(
                p,
                arch="deepseek2",
                n_layers=24,
                n_kv_heads=[4] * 12 + [8] * 12,
                expert_count=32,
                expert_used_count=4,
            )
            meta = hw.read_gguf_metadata(p)
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["n_layers"], 24)
            self.assertIsInstance(meta["n_kv_heads"], list)
            self.assertEqual(len(meta["n_kv_heads"]), 24)
            self.assertEqual(meta["n_experts"], 32)
            self.assertEqual(meta["n_experts_used"], 4)

    def test_non_gguf_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.gguf"
            p.write_bytes(b"NOT_A_GGUF_FILE_AT_ALL_1234567890")
            self.assertIsNone(hw.read_gguf_metadata(p))


class TestMemoryEstimation(unittest.TestCase):
    def test_scales_with_ctx_and_slots(self) -> None:
        model = {"params_b": 9.0, "size_gib": 5.5}
        gguf_meta = {"n_layers": 32, "n_kv_heads": 8, "head_dim_k": 128, "head_dim_v": 128}
        small = hw.estimate_kv_and_runtime_gib(model, 8192, slots=1, gguf_meta=gguf_meta, cache_type="q8_0")
        large = hw.estimate_kv_and_runtime_gib(model, 131072, slots=2, gguf_meta=gguf_meta, cache_type="q8_0")
        self.assertGreater(large["kv_gib"], small["kv_gib"] * 10)
        self.assertGreater(large["compute_gib"], small["compute_gib"])
        self.assertGreater(large["overhead_gib"], small["overhead_gib"])

    def test_fallback_without_gguf_meta(self) -> None:
        model = {"params_b": 14.0, "size_gib": 9.0}
        e32 = hw.estimate_kv_and_runtime_gib(model, 32768, slots=1, gguf_meta=None)
        e64 = hw.estimate_kv_and_runtime_gib(model, 65536, slots=2, gguf_meta=None)
        self.assertAlmostEqual(e64["kv_gib"], e32["kv_gib"] * 2, delta=0.05)


class TestEvaluateModel(unittest.TestCase):
    def test_combined_override_not_shadowed_when_fits_in_vram(self) -> None:
        profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.5)
        model = {"id": "small-4b", "size_gib": 2.5, "params_b": 4.0, "active_b": 4.0, "single_ctx": 32768, "parallel_ctx": 16384}
        ev_auto = hw.evaluate_model(model, profile, compute_override="auto")
        ev_combo = hw.evaluate_model(model, profile, compute_override="combined")
        self.assertEqual(ev_auto["mode"], "GPU")
        self.assertEqual(ev_combo["mode"], "Combined")
        self.assertLess(ev_combo["gpu_fraction"], 1.0)

    def test_cpu_override_always_cpu(self) -> None:
        profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.5)
        model = {"id": "small-4b", "size_gib": 2.5, "params_b": 4.0, "active_b": 4.0}
        ev = hw.evaluate_model(model, profile, compute_override="cpu")
        self.assertEqual(ev["mode"], "CPU")
        self.assertEqual(ev["gpu_fraction"], 0.0)

    def test_too_big_never_overridden_by_stale_benchmark(self) -> None:
        profile = _make_hw_profile(gpu_has_compute=False, vram_total_gib=0.0, vram_free_gib=0.0, ram_total_gib=16.0, ram_avail_gib=12.0)
        profile["model_benchmarks"]["huge-32b"] = {
            "best_mode": "GPU",
            "best_tg_tps": 42.0,
            "best_pp_tps": 500.0,
        }
        model = {"id": "huge-32b", "size_gib": 20.0, "params_b": 32.0, "active_b": 32.0}
        ev = hw.evaluate_model(model, profile, compute_override="auto")
        self.assertFalse(ev["fits"])
        self.assertEqual(ev["mode"], "Too Big")
        self.assertTrue(ev["bench_stale"])

    def test_unbenchmarked_auto_picks_faster_projected_mode(self) -> None:
        # Simulate slow/integrated-like GPU bandwidth where CPU is actually faster.
        profile = _make_hw_profile(
            gpu_has_compute=True,
            gpu_is_integrated=False,
            vram_total_gib=8.0,
            vram_free_gib=7.5,
            cpu_bw_gbs=80.0,
            gpu_bw_gbs=40.0,
        )
        model = {"id": "mid-7b", "size_gib": 4.5, "params_b": 7.0, "active_b": 7.0, "single_ctx": 32768, "parallel_ctx": 16384}
        ev = hw.evaluate_model(model, profile, compute_override="auto")
        self.assertEqual(ev["mode"], "CPU")

    def test_live_vram_constrains_mode(self) -> None:
        profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.5)
        model = {"id": "q9b", "size_gib": 5.6, "params_b": 9.0, "active_b": 9.0, "single_ctx": 65536, "parallel_ctx": 32768}
        ev_free = hw.evaluate_model(model, profile, compute_override="auto", live_vram_free_gib=11.0)
        ev_busy = hw.evaluate_model(model, profile, compute_override="auto", live_vram_free_gib=3.5)
        self.assertEqual(ev_free["mode"], "GPU")
        self.assertEqual(ev_busy["mode"], "Combined")


class TestFingerprintingAndStaleness(unittest.TestCase):
    def test_gpu_or_gguf_change_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.gguf"
            _write_synthetic_gguf(p)
            profile = _make_hw_profile()
            rec = {
                "best_mode": "GPU",
                "best_tg_tps": 50.0,
                "ctx_total": 65536,
                "hw_fingerprint": hw.compute_hw_fingerprint(profile, ["/bin/llama-server"]),
                "gguf_sig": hw.compute_gguf_signature(p),
                "best_launch_config": {"mode": "GPU", "ngl": 999, "fit": False},
            }
            self.assertTrue(hw.is_benchmark_valid(rec, profile, model_path=p, llama_server_cmd=["/bin/llama-server"]))
            self.assertTrue(hw.is_benchmark_tuned(rec, profile, model_path=p, llama_server_cmd=["/bin/llama-server"]))

            # Legacy v1 benchmark lacking v2 tuning metadata must be rejected.
            legacy_rec = {
                "best_mode": "GPU",
                "best_tg_tps": 35.0,
                "engine": "llama-bench",
                "modes": {"GPU": {"ngl": 99, "tg_tps": 35.0}},
            }
            self.assertFalse(hw.is_benchmark_valid(legacy_rec, profile, model_path=p))

            other_gpu = _make_hw_profile(gpu_name="NVIDIA GeForce RTX 4090", vram_total_gib=24.0)
            self.assertFalse(hw.is_benchmark_valid(rec, other_gpu, model_path=p))

            # Touch mtime -> invalidated
            st = p.stat()
            os.utime(p, (st.st_atime, st.st_mtime + 10))
            self.assertFalse(hw.is_benchmark_valid(rec, profile, model_path=p))

    def test_run_hardware_test_drops_stale_benchmarks(self) -> None:
        old_hw = _make_hw_profile(gpu_name="NVIDIA GeForce RTX 3060", vram_total_gib=12.0)
        cpu_hw = _make_hw_profile(gpu_has_compute=False, gpu_name="None", vram_total_gib=0.0)
        old_hw["model_benchmarks"] = {
            "stale-gpu": {
                "best_mode": "GPU",
                "best_tg_tps": 50.0,
                "ctx_total": 65536,
                "hw_fingerprint": hw.compute_hw_fingerprint(old_hw),
                "best_launch_config": {"mode": "GPU", "ngl": 999, "fit": False},
            },
            "legacy-v1": {
                "best_mode": "CPU",
                "best_tg_tps": 8.0,
                "engine": "llama-bench",
            },
            "valid-cpu": {
                "best_mode": "CPU",
                "best_tg_tps": 8.0,
                "ctx_total": 32768,
                "hw_fingerprint": hw.compute_hw_fingerprint(cpu_hw),
                "best_launch_config": {"mode": "CPU", "ngl": 0, "fit": False},
            },
        }
        new_hw_detect = _make_hw_profile(gpu_has_compute=False, gpu_name="None", vram_total_gib=0.0, vram_free_gib=0.0)
        with (
            mock.patch.object(hw, "detect_hardware", return_value=new_hw_detect),
            mock.patch.object(hw, "load_hardware_profile", return_value=old_hw),
            mock.patch.object(hw, "save_hardware_profile") as mock_save,
            mock.patch.object(hw, "_run_cpu_microbench", return_value={"mem_copy_gbs": 12.0, "compute_ms": 20.0, "cpu_bw_gbs": 40.0}),
        ):
            prof = hw.run_hardware_test(run_live_bench=False, verbose=False)
            self.assertNotIn("stale-gpu", prof["model_benchmarks"])
            self.assertNotIn("legacy-v1", prof["model_benchmarks"])
            self.assertIn("valid-cpu", prof["model_benchmarks"])
            mock_save.assert_called_once()


class TestBenchmarkModelAndScoring(unittest.TestCase):
    def test_composite_score_penalizes_slow_prompt(self) -> None:
        fast_pp = hw.compute_composite_score(tg_tps=30.0, pp_tps=1000.0)
        slow_pp = hw.compute_composite_score(tg_tps=30.0, pp_tps=50.0)
        self.assertGreater(fast_pp, slow_pp)

    def test_multi_config_tuning_merge_and_no_bw_poisoning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "big27b.gguf"
            _write_synthetic_gguf(p, arch="qwen3", n_layers=64, n_kv_heads=8)
            profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.0, cpu_bw_gbs=42.0, gpu_bw_gbs=350.0)
            model = {"id": "big-27b", "label": "Big 27B", "size_gib": 15.4, "params_b": 27.0, "active_b": 27.0, "single_ctx": 32768, "parallel_ctx": 16384}

            calls: list[tuple[Optional[int], bool]] = []

            def fake_bench(_cmd, _env, _path, _threads, ngl, **kwargs):
                fit = bool(kwargs.get("fit"))
                calls.append((ngl, fit))
                if fit:
                    return {"tg_tps": 8.0, "tg_stddev": None, "pp_tps": 180.0, "pp_stddev": None, "actual_gpu_layers": 32, "total_layers": 64, "actual_ctx": 32768, "fit_adjusted": True}
                if ngl == 0:
                    return {"tg_tps": 3.0, "tg_stddev": None, "pp_tps": 40.0, "pp_stddev": None, "actual_gpu_layers": 0, "total_layers": 64, "actual_ctx": 32768, "fit_adjusted": False}
                # Higher explicit ngl wins
                return {"tg_tps": 12.0 if ngl > 35 else 9.5, "tg_stddev": None, "pp_tps": 320.0, "pp_stddev": None, "actual_gpu_layers": ngl, "total_layers": 64, "actual_ctx": 32768, "fit_adjusted": False}

            with (
                mock.patch.object(hw, "_bench_via_llama_server", side_effect=fake_bench),
                mock.patch.object(hw, "_probe_llama_server_supports_fit", return_value=True),
                mock.patch.object(hw, "detect_running_llama_server", return_value=None),
                mock.patch.object(hw, "probe_live_memory", return_value={"ram_total_gib": 32.0, "ram_avail_gib": 26.0, "vram_total_gib": 12.0, "vram_free_gib": 11.0}),
                mock.patch.object(hw, "save_hardware_profile"),
            ):
                rec = hw.benchmark_model(
                    model,
                    p,
                    profile,
                    llama_server_rt=(["llama-server"], {}, "cuda"),
                    preset="quick",
                    mode_scope="compare",
                    verbose=False,
                )
                assert rec is not None
                # Must test auto-fit, multiple explicit layer counts (derived from 64 layers), and CPU.
                explicit_splits = [ngl for ngl, fit in calls if not fit and ngl not in (None, 0, 999)]
                self.assertGreaterEqual(len(explicit_splits), 2)
                self.assertTrue(any(fit for _, fit in calls))
                self.assertTrue(any(ngl == 0 for ngl, _ in calls))
                self.assertEqual(rec["best_mode"], "Combined")
                self.assertFalse(rec["best_launch_config"]["fit"])
                self.assertEqual(rec["best_launch_config"]["ngl"], max(explicit_splits))
                # Must NOT overwrite global bandwidth estimates
                self.assertEqual(profile["cpu_bw_gbs"], 42.0)
                self.assertEqual(profile["gpu_bw_gbs"], 350.0)

                # Subsequent single-mode CPU run must MERGE instead of clobbering the comparison
                rec2 = hw.benchmark_model(
                    model,
                    p,
                    profile,
                    llama_server_rt=(["llama-server"], {}, "cuda"),
                    preset="quick",
                    mode_scope="cpu",
                    verbose=False,
                )
                assert rec2 is not None
                self.assertIn("Combined", rec2["modes"])
                self.assertIn("CPU", rec2["modes"])
                self.assertEqual(rec2["best_mode"], "Combined")


class TestLogParsingAndCLIFlags(unittest.TestCase):
    def test_parse_offload_log(self) -> None:
        sample = (
            "llama_params_fit: projected to use 10500 MiB\n"
            "load_tensors: offloaded 42/64 layers to GPU\n"
            "llama_context: n_ctx = 65536\n"
        )
        parsed = hw.parse_llama_server_log_offload(sample)
        self.assertEqual(parsed["offloaded_layers"], 42)
        self.assertEqual(parsed["total_layers"], 64)
        self.assertEqual(parsed["n_ctx"], 65536)
        self.assertTrue(parsed["fit_adjusted"])

    def test_build_compute_flags_exact_and_vram_guard(self) -> None:
        lcfg = {"mode": "Combined", "ngl": 29, "fit": False, "vram_free_gib": 11.2}
        flags, _note = hcli.build_compute_flags("Combined", "auto", None, lcfg, True, live_vram_free_gib=11.0)
        self.assertEqual(flags, ["--n-gpu-layers", "29", "--fit", "off"])

        flags_drop, note_drop = hcli.build_compute_flags("Combined", "auto", None, lcfg, True, live_vram_free_gib=8.0)
        self.assertEqual(flags_drop, ["--fit", "on", "--fit-target", "512"])
        self.assertIsNotNone(note_drop)

    def test_build_compute_flags_explicit_combined_split(self) -> None:
        ev = {"n_layers": 40, "gpu_fraction": 0.5}
        flags, _ = hcli.build_compute_flags("Combined", "combined", ev, None, True, live_vram_free_gib=11.0)
        self.assertEqual(flags, ["--n-gpu-layers", "20", "--fit", "off"])

    def test_build_compute_flags_never_combines_ngl_with_fit_on(self) -> None:
        cases = [
            ("GPU", "auto", None, None, 11.0),
            ("Combined", "auto", None, None, 11.0),
            ("Combined", "auto", None, {"mode": "Combined", "ngl": 20, "fit": True, "fit_target": 1024}, 11.0),
            ("Combined", "auto", None, {"mode": "Combined", "ngl": 29, "fit": False, "vram_free_gib": 11.2}, 8.0),
            ("Combined", "combined", {"n_layers": 48, "gpu_fraction": 0.6}, None, 11.0),
        ]
        for mode, override, ev, lcfg, vram_free in cases:
            flags, _ = hcli.build_compute_flags(mode, override, ev, lcfg, True, live_vram_free_gib=vram_free)
            has_ngl = "--n-gpu-layers" in flags
            has_fit_on = any(
                flags[i] == "--fit" and i + 1 < len(flags) and flags[i + 1] == "on"
                for i in range(len(flags))
            )
            self.assertFalse(has_ngl and has_fit_on, f"Combined --n-gpu-layers with --fit on for {flags}")

    def test_legacy_llama_bench_gpu_does_not_force_gpu_when_kv_overflows_vram(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf"
            _write_synthetic_gguf(p, arch="qwen2", n_layers=48, n_heads=40, n_kv_heads=8, n_embd=5120, key_length=128, value_length=128)
            profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.29, ram_total_gib=31.24, ram_avail_gib=26.3)
            profile["model_benchmarks"]["deepseek-r1-qwen-14b"] = {
                "model_id": "deepseek-r1-qwen-14b",
                "engine": "llama-bench",
                "best_mode": "GPU",
                "best_tg_tps": 35.08,
                "best_pp_tps": 961.75,
                "modes": {"GPU": {"ngl": 99, "tg_tps": 35.08, "pp_tps": 961.75}},
            }
            model = {
                "id": "deepseek-r1-qwen-14b",
                "size_gib": 8.37,
                "params_b": 14.8,
                "active_b": 14.8,
                "single_ctx": 65536,
                "parallel_ctx": 32768,
            }
            # read_gguf_metadata returns synthetic file's tiny size_gib, so patch it to realistic 8.37 GiB
            real_meta = hw.read_gguf_metadata(p)
            assert real_meta is not None
            real_meta["size_gib"] = 8.37
            with mock.patch.object(hw, "read_gguf_metadata", return_value=real_meta):
                ev = hw.evaluate_model(model, profile, compute_override="auto", slots=2, model_path=p)
            self.assertEqual(ev["mode"], "Combined")
            self.assertTrue(ev["bench_stale"])

    def test_gpu_override_respects_kv_cache_overhead(self) -> None:
        profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.29, ram_total_gib=31.24, ram_avail_gib=26.3)
        model = {
            "id": "deepseek-r1-qwen-14b",
            "size_gib": 8.99,
            "params_b": 14.8,
            "active_b": 14.8,
            "single_ctx": 65536,
            "parallel_ctx": 32768,
        }
        ev = hw.evaluate_model(model, profile, compute_override="gpu", slots=2)
        self.assertEqual(ev["mode"], "Combined")

    def test_ctx_increase_invalidates_exact_gpu_launch_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m14b.gguf"
            _write_synthetic_gguf(p, arch="qwen2", n_layers=48, n_heads=40, n_kv_heads=8, n_embd=5120, key_length=128, value_length=128)
            profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.29, ram_total_gib=31.24, ram_avail_gib=26.3)
            profile["model_benchmarks"]["m14b"] = {
                "model_id": "m14b",
                "engine": "llama-server",
                "ctx_total": 16384,
                "slots": 1,
                "hw_fingerprint": hw.compute_hw_fingerprint(profile),
                "gguf_sig": hw.compute_gguf_signature(p),
                "best_mode": "GPU",
                "best_tg_tps": 35.0,
                "best_pp_tps": 900.0,
                "best_launch_config": {"mode": "GPU", "ngl": 999, "fit": False, "fit_target": None, "ctx_total": 16384, "slots": 1},
                "modes": {"GPU": {"ngl": 999, "fit": False, "tg_tps": 35.0, "pp_tps": 900.0}},
            }
            model = {
                "id": "m14b",
                "size_gib": 8.37,
                "params_b": 14.8,
                "active_b": 14.8,
                "single_ctx": 65536,
                "parallel_ctx": 32768,
            }
            real_meta = hw.read_gguf_metadata(p)
            assert real_meta is not None
            real_meta["size_gib"] = 8.37
            with mock.patch.object(hw, "read_gguf_metadata", return_value=real_meta):
                ev = hw.evaluate_model(model, profile, compute_override="auto", slots=2, model_path=p)
            self.assertNotEqual(ev["mode"], "GPU")
            self.assertIsNone(ev["launch_config"])

    def test_oom_fallback_cmd_strips_ngl_and_enables_fit(self) -> None:
        sample_log = (
            "W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 999, abort\n"
            "E ggml_backend_cuda_buffer_type_alloc_buffer: allocating 6528.00 MiB on device 0: cudaMalloc failed: out of memory\n"
            "E llama_init_from_model: failed to initialize the context: failed to allocate buffer for kv cache\n"
        )
        self.assertTrue(hcli._is_oom_server_log(sample_log))
        self.assertFalse(hcli._is_oom_server_log("I srv model loaded successfully"))

        cmd = ["llama-server", "--model", "m.gguf", "--n-gpu-layers", "999", "--fit", "on", "--fit-target", "1024", "--jinja"]
        fallback = hcli._build_oom_fallback_cmd(cmd)
        self.assertEqual(fallback, ["llama-server", "--model", "m.gguf", "--jinja", "--fit", "on", "--fit-target", "1024"])

        already_fit = ["llama-server", "--model", "m.gguf", "--fit", "on", "--fit-target", "1024"]
        self.assertIsNone(hcli._build_oom_fallback_cmd(already_fit))

    def test_benchmark_aborts_when_server_already_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.gguf"
            _write_synthetic_gguf(p)
            profile = _make_hw_profile()
            model = {"id": "m", "label": "M", "size_gib": 5.0, "params_b": 8.0, "active_b": 8.0}
            with (
                mock.patch.object(hw, "detect_running_llama_server", return_value=["qwen4-35b"]),
                mock.patch.object(hw, "_bench_via_llama_server") as mock_bench,
                mock.patch.object(hw, "save_hardware_profile") as mock_save,
            ):
                res = hw.benchmark_model(
                    model,
                    p,
                    profile,
                    llama_server_rt=(["llama-server"], {}, "cuda"),
                    verbose=False,
                )
            self.assertIsNone(res)
            mock_bench.assert_not_called()
            mock_save.assert_not_called()

    def test_incomplete_compare_does_not_clobber_valid_gpu_benchmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "big27b.gguf"
            _write_synthetic_gguf(p, arch="qwen3", n_layers=64, n_kv_heads=8)
            profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.0)
            model = {"id": "big-27b", "label": "Big 27B", "size_gib": 15.4, "params_b": 27.0, "active_b": 27.0, "single_ctx": 32768, "parallel_ctx": 16384}

            # First compute exact ctx_total/slots benchmark_model will pick
            base_ev = hw.evaluate_model(model, dict(profile, model_benchmarks={}), model_path=p, live_vram_free_gib=11.0, live_ram_avail_gib=26.0)
            eff_slots = int(base_ev["rec_slots"])
            eff_ctx_total = (int(base_ev["rec_single_ctx"]) if eff_slots == 1 else int(base_ev["rec_parallel_ctx"])) * eff_slots

            existing = {
                "model_id": "big-27b",
                "label": "Big 27B",
                "ctx_total": eff_ctx_total,
                "slots": eff_slots,
                "hw_fingerprint": hw.compute_hw_fingerprint(profile, ["llama-server"]),
                "gguf_sig": hw.compute_gguf_signature(p),
                "best_mode": "Combined",
                "best_tg_tps": 12.0,
                "best_pp_tps": 300.0,
                "best_launch_config": {"mode": "Combined", "ngl": 32, "fit": False, "ctx_total": eff_ctx_total, "slots": eff_slots},
            }
            profile["model_benchmarks"]["big-27b"] = existing

            def only_cpu_succeeds(_cmd, _env, _path, _threads, ngl, **kwargs):
                if ngl == 0:
                    return {"tg_tps": 3.0, "tg_stddev": None, "pp_tps": 40.0, "pp_stddev": None, "actual_gpu_layers": 0, "total_layers": 64, "actual_ctx": eff_ctx_total, "fit_adjusted": False}
                return None

            with (
                mock.patch.object(hw, "_bench_via_llama_server", side_effect=only_cpu_succeeds),
                mock.patch.object(hw, "_probe_llama_server_supports_fit", return_value=True),
                mock.patch.object(hw, "detect_running_llama_server", return_value=None),
                mock.patch.object(hw, "probe_live_memory", return_value={"ram_total_gib": 32.0, "ram_avail_gib": 26.0, "vram_total_gib": 12.0, "vram_free_gib": 11.0}),
                mock.patch.object(hw, "save_hardware_profile") as mock_save,
            ):
                res = hw.benchmark_model(
                    model,
                    p,
                    profile,
                    llama_server_rt=(["llama-server"], {}, "cuda"),
                    preset="quick",
                    mode_scope="compare",
                    verbose=False,
                )
            self.assertIsNone(res)
            mock_save.assert_not_called()
            self.assertEqual(profile["model_benchmarks"]["big-27b"]["best_mode"], "Combined")

    def test_oom_ctx_halving_fallback(self) -> None:
        cmd1 = ["llama-server", "--model", "m.gguf", "--ctx-size", "65536", "--n-gpu-layers", "999", "--fit", "on", "--fit-target", "1024"]
        step1 = hcli._build_oom_reduced_offload_or_ctx_cmd(cmd1, eff_slots=2, supports_fit=True)
        self.assertIsNotNone(step1)
        assert step1 is not None
        cmd2, ctx_per_slot1, _ = step1
        self.assertIsNone(ctx_per_slot1)
        self.assertNotIn("--n-gpu-layers", cmd2)
        self.assertIn("--fit", cmd2)

        step2 = hcli._build_oom_reduced_offload_or_ctx_cmd(cmd2, eff_slots=2, supports_fit=True)
        self.assertIsNotNone(step2)
        assert step2 is not None
        cmd3, ctx_per_slot2, _ = step2
        self.assertEqual(ctx_per_slot2, 16384)
        idx = cmd3.index("--ctx-size")
        self.assertEqual(cmd3[idx + 1], "32768")

        min_cmd = ["llama-server", "--model", "m.gguf", "--ctx-size", "8192", "--fit", "on", "--fit-target", "1024"]
        self.assertIsNone(hcli._build_oom_reduced_offload_or_ctx_cmd(min_cmd, eff_slots=2, supports_fit=True))

    def test_verify_started_server_does_not_claim_verified_without_layer_log(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "srv.log"
            log_path.write_text("I srv model loaded\n", encoding="utf-8")
            buf = io.StringIO()
            with (
                mock.patch.object(hcli, "SERVER_LOG", log_path),
                mock.patch.object(hcli, "get_running_server_props", return_value={"total_slots": 2, "default_generation_settings": {"n_ctx": 32768}}),
                redirect_stdout(buf),
            ):
                hcli._verify_started_server("GPU", None, eff_slots=2, ctx_per_slot=32768)
            out = buf.getvalue()
            self.assertNotIn("Verified server offload", out)
            self.assertIn("not reported in server log", out)

    def test_live_vram_drop_downgrades_tuned_gpu_benchmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m14b.gguf"
            _write_synthetic_gguf(p, arch="qwen2", n_layers=48, n_heads=40, n_kv_heads=8, n_embd=5120, key_length=128, value_length=128)
            profile = _make_hw_profile(vram_total_gib=12.0, vram_free_gib=11.5, ram_total_gib=31.24, ram_avail_gib=26.3)
            profile["model_benchmarks"]["m14b"] = {
                "model_id": "m14b",
                "engine": "llama-server",
                "ctx_total": 65536,
                "slots": 2,
                "hw_fingerprint": hw.compute_hw_fingerprint(profile),
                "gguf_sig": hw.compute_gguf_signature(p),
                "best_mode": "GPU",
                "best_tg_tps": 35.0,
                "best_pp_tps": 900.0,
                "best_launch_config": {
                    "mode": "GPU",
                    "ngl": 999,
                    "fit": False,
                    "fit_target": None,
                    "ctx_total": 65536,
                    "slots": 2,
                    "vram_free_gib": 11.5,
                },
                "modes": {"GPU": {"ngl": 999, "fit": False, "tg_tps": 35.0, "pp_tps": 900.0}},
            }
            model = {
                "id": "m14b",
                "size_gib": 8.37,
                "params_b": 14.8,
                "active_b": 14.8,
                "single_ctx": 65536,
                "parallel_ctx": 32768,
            }
            real_meta = hw.read_gguf_metadata(p)
            assert real_meta is not None
            real_meta["size_gib"] = 8.37
            with mock.patch.object(hw, "read_gguf_metadata", return_value=real_meta):
                ev = hw.evaluate_model(model, profile, compute_override="auto", slots=2, model_path=p, live_vram_free_gib=7.0)
            self.assertEqual(ev["mode"], "Combined")
            self.assertIsNotNone(ev["launch_config"])
            self.assertTrue(ev["launch_config"]["fit"])
            self.assertIsNone(ev["launch_config"]["ngl"])

    def test_qwen4_option1_custom_launcher_bypass(self) -> None:
        model = {"id": "qwen4-35b", "single_launcher": "~/.local/bin/qwen-server", "parallel_launcher": "~/.local/bin/qwen-parallel"}
        gguf = Path("/tmp/qwen4.gguf")
        # Auto + no tuned config -> keep custom script
        self.assertTrue(hcli.should_use_custom_launcher(model, "auto", None, True, gguf))
        # Explicit override -> bypass custom script
        self.assertFalse(hcli.should_use_custom_launcher(model, "cpu", None, True, gguf))
        self.assertFalse(hcli.should_use_custom_launcher(model, "combined", None, True, gguf))
        # Tuned benchmark config -> bypass custom script
        self.assertFalse(hcli.should_use_custom_launcher(model, "auto", {"mode": "Combined", "ngl": 20, "fit": False}, True, gguf))
        # Missing GGUF -> fall back to custom script
        self.assertTrue(hcli.should_use_custom_launcher(model, "cpu", None, True, None))


if __name__ == "__main__":
    unittest.main()
