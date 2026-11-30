#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mac_video_worker.py — Apple Silicon (M1/M2/M3/M4) Yerel AI Video İşçisi
========================================================================
`https://yusasufhin.com` üzerindeki `[YEREL]` video işlerini (`ltx-2.5-mlx` ve
`wan2.2-ti2v-5b`) **sıfır HuggingFace ZeroGPU kotasıyla** doğrudan kullanıcının
kendi Mac bilgisayarında işler ve biten H.264 MP4'ü sunucuya yükler.

Özellikler:
  * Arka plan kalp atışı (20 sn aralıkla) — uzun 60–180 sn render sırasında çevrimiçi kalır.
  * `BRIDGE_SECRET` (`Persona/.env`) veya `FABRIKA_WORKER_KEY` ile güvenli kimlik doğrulama.
  * `ltx-2.5-mlx`: Pure Apple Silicon MLX (`ltx-2-mlx generate --distilled`, I2V + doğal T2V + ses).
  * `wan2.2-ti2v-5b`: Diskte önbellekli `Wan-AI/Wan2.2-TI2V-5B-Diffusers` (Apple MPS).
  * Higgsfield sabit akış hızı (`playback_speed` + `pace_mode="constant"` + `-sseof -0.20` zincirleme).
  * Piknik Prensibi: Her işin geçici çalışma klasörü `finally` bloğunda eksiksiz temizlenir.
"""
from __future__ import annotations

import argparse
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

FABRIKA_DIR = Path("/Users/yusufsahin/Desktop/PYTHON PROJECTS/Fabrika")
LTX2_BIN_DEFAULT = FABRIKA_DIR / "YZ_Models" / "LTX2_MLX" / "runtime" / ".venv" / "bin" / "ltx-2-mlx"
KOVA_WAN_SCRIPT = Path("/Users/yusufsahin/Desktop/Fabrika_Products/Video_Otomasyon/Kova_Colab_Lab/kova_ai_video_yerel.py")
PERSONA_ENV_PATH = FABRIKA_DIR / "Persona" / ".env"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [MacVideoWorker] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("Fabrika.MacVideoWorker")


def _read_secret_from_env_files(keys: Tuple[str, ...]) -> Optional[str]:
    for k in keys:
        v = os.environ.get(k, "").strip()
        if v:
            return v
    for env_path in (ROOT_DIR / ".env", PERSONA_ENV_PATH):
        if not env_path.is_file():
            continue
        try:
            for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                clean = line.strip()
                if not clean or clean.startswith("#") or "=" not in clean:
                    continue
                ek, _, ev = clean.partition("=")
                if ek.strip() in keys:
                    val = ev.split(" #", 1)[0].strip().strip('"').strip("'")
                    if val:
                        return val
        except OSError:
            continue
    return None


def _detect_mac_hardware() -> Tuple[str, float]:
    chip = platform.processor() or "Apple Silicon"
    ram_gb = 16.0
    try:
        out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=3).strip()
        if out:
            chip = out
    except Exception:
        pass
    try:
        mem_bytes = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip())
        ram_gb = round(mem_bytes / (1024 ** 3), 1)
    except Exception:
        pass
    return f"{chip} ({ram_gb:.0f} GB Unified · MLX/MPS)", ram_gb


def _find_ltx2_bin() -> Optional[Path]:
    env_b = os.environ.get("FABRIKA_LTX2_MLX_BIN", "").strip()
    if env_b and os.path.isfile(env_b) and os.access(env_b, os.X_OK):
        return Path(env_b)
    if LTX2_BIN_DEFAULT.is_file() and os.access(str(LTX2_BIN_DEFAULT), os.X_OK):
        return LTX2_BIN_DEFAULT
    found = shutil.which("ltx-2-mlx")
    return Path(found) if found else None


def _wan_local_dims(aspect_ratio: str) -> Tuple[int, int]:
    """Wan 2.2 TI2V-5B MPS için 32'nin katı dengeli (en, boy) boyutları."""
    oran = (aspect_ratio or "16:9").replace(" ", "")
    if oran == "9:16":
        return 320, 512
    if oran == "1:1":
        return 384, 384
    if oran == "4:5":
        return 352, 448
    if oran == "21:9":
        return 576, 256
    return 512, 320


def _ltx_local_dims(aspect_ratio: str) -> Tuple[int, int]:
    """LTX-2.5 MLX için 64'ün katı Apple Silicon boyutları."""
    oran = (aspect_ratio or "16:9").replace(" ", "")
    if oran == "9:16":
        return 448, 704
    if oran == "1:1":
        return 576, 576
    if oran == "4:5":
        return 512, 640
    if oran == "21:9":
        return 768, 320
    return 704, 448


def _ltx_frames(duration_sec: float, fps: int = 24) -> int:
    clamped = max(1.5, min(8.0, float(duration_sec)))
    k = max(3, int(round((clamped * fps - 1.0) / 8.0)))
    return max(25, min(193, 8 * k + 1))


class MacLocalVideoWorker:
    """yusasufhin.com kuyruğundan [YEREL] video görevlerini çekip Apple Silicon'da render eder."""

    def __init__(
        self,
        server_url: str,
        *,
        worker_key: Optional[str] = None,
        bridge_secret: Optional[str] = None,
        worker_id: str = "mac_local_apple_silicon",
        poll_interval: float = 3.0,
    ) -> None:
        self.server_url = server_url.rstrip("/")
        self.worker_id = worker_id
        self.poll_interval = max(1.0, float(poll_interval))
        self.headers: Dict[str, str] = {"User-Agent": "Fabrika-MacVideoWorker/1.0"}
        if worker_key:
            self.headers["X-Worker-Key"] = worker_key.strip()
        if bridge_secret:
            self.headers["X-Fabrika-Bridge-Secret"] = bridge_secret.strip()
        self.gpu_name, self.vram_gb = _detect_mac_hardware()
        self.status = "idle"
        self.tasks_completed = 0
        self._stop_ev = threading.Event()
        self._session = requests.Session()
        self._session.headers.update(self.headers)

    def send_heartbeat(self) -> bool:
        try:
            # Arka plan thread'i ayrı HTTP çağrısı kullanır (requests.Session thread-safe değildir)
            r = requests.post(
                f"{self.server_url}/api/worker/heartbeat",
                headers=self.headers,
                json={
                    "worker_id": self.worker_id,
                    "worker_type": "mac_local",
                    "gpu_name": self.gpu_name,
                    "vram_gb": self.vram_gb,
                    "status": self.status,
                    "tasks_completed": self.tasks_completed,
                },
                timeout=10,
            )
            return r.status_code == 200
        except Exception as exc:
            logger.debug("Heartbeat hatası: %s", exc)
            return False

    def _heartbeat_loop(self) -> None:
        while not self._stop_ev.is_set():
            self.send_heartbeat()
            self._stop_ev.wait(20.0)

    def report_progress(self, job_id: str, pct: int, stage: str, *, failed: bool = False, error: str = "") -> None:
        try:
            self._session.post(
                f"{self.server_url}/api/worker/progress",
                json={
                    "job_id": job_id,
                    "progress_pct": max(0, min(100, int(pct))),
                    "stage": str(stage)[:200],
                    "failed": bool(failed),
                    "error": str(error)[:300] if error else None,
                },
                timeout=12,
            )
        except Exception as exc:
            logger.debug("Progress bildirimi atlandı (%s): %s", job_id, exc)

    def _download_asset(self, rel_url: Optional[str], dest: Path) -> Optional[Path]:
        if not rel_url:
            return None
        clean_rel = str(rel_url).strip()
        if not clean_rel.startswith("/api/worker/"):
            logger.warning("Güvenlik gereği yalnızca /api/worker/* varlıkları indirilir: %s", clean_rel[:80])
            return None
        full = f"{self.server_url}{clean_rel}"
        try:
            r = self._session.get(full, timeout=45)
            if r.status_code == 200 and len(r.content) > 64:
                dest.write_bytes(r.content)
                return dest
        except Exception as exc:
            logger.warning("Varlık indirilemedi (%s): %s", clean_rel, exc)
        return None

    def _upload_result(self, job_id: str, mp4_path: Path, engine_label: str) -> bool:
        with mp4_path.open("rb") as fh:
            r = self._session.post(
                f"{self.server_url}/api/worker/upload",
                data={
                    "job_id": job_id,
                    "media_type": "video",
                    "engine_label": engine_label[:140],
                },
                files={"file": (f"{job_id}.mp4", fh, "video/mp4")},
                timeout=300,
            )
        if r.status_code != 200:
            raise RuntimeError(f"MP4 yükleme reddedildi (HTTP {r.status_code}): {r.text[:200]}")
        return True

    def _upload_failure(self, job_id: str, error_message: str) -> None:
        try:
            self._session.post(
                f"{self.server_url}/api/worker/upload",
                data={"job_id": job_id, "failed": "true", "error_message": str(error_message)[:300]},
                timeout=20,
            )
        except Exception:
            self.report_progress(job_id, 0, f"basarisiz: {error_message[:160]}", failed=True, error=error_message)

    def _run_ltx_segment(
        self,
        *,
        image_path: Optional[Path],
        out_mp4: Path,
        prompt: str,
        aspect_ratio: str,
        duration_sec: float,
        seed: int,
    ) -> Path:
        ltx_bin = _find_ltx2_bin()
        if not ltx_bin:
            raise RuntimeError(f"ltx-2-mlx kurulu değil ({LTX2_BIN_DEFAULT}).")
        w, h = _ltx_local_dims(aspect_ratio)
        frames = _ltx_frames(duration_sec, fps=24)
        cmd: List[str] = [
            str(ltx_bin),
            "generate",
            "--distilled",
            "--model", os.environ.get("FABRIKA_LTX2_MLX_PACK", "dgrauet/ltx-2.5-mlx-q4"),
            "--prompt", prompt[:480] or "smooth cinematic continuous motion",
            "--frames", str(frames),
            "--frame-rate", "24",
            "--width", str(w),
            "--height", str(h),
            "--seed", str(int(seed)),
            "--output", str(out_mp4),
            "--low-ram",
        ]
        if image_path and image_path.is_file():
            cmd += ["--image", str(image_path)]

        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        std_hub = Path.home() / ".cache" / "huggingface" / "hub"
        if std_hub.is_dir():
            env.setdefault("HF_HUB_CACHE", str(std_hub))
        r = subprocess.run(cmd, cwd=str(ltx_bin.parent), env=env, capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not out_mp4.is_file() or out_mp4.stat().st_size < 4096:
            tail = ((r.stderr or "") + "\n" + (r.stdout or "")).strip().splitlines()[-3:]
            raise RuntimeError(f"LTX-2.5 MLX segment hatası (rc={r.returncode}): {' | '.join(tail)[:220]}")
        return out_mp4

    def _run_wan5b_segment(
        self,
        *,
        image_path: Path,
        out_mp4: Path,
        prompt: str,
        aspect_ratio: str,
        duration_sec: float,
        seed: int,
    ) -> Path:
        if not KOVA_WAN_SCRIPT.is_file():
            raise RuntimeError(f"Yerel Wan 2.2 TI2V-5B betiği bulunamadı: {KOVA_WAN_SCRIPT}")
        w, h = _wan_local_dims(aspect_ratio)
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["KOVA_YEREL_I2V_WIDTH"] = str(w)
        env["KOVA_YEREL_I2V_HEIGHT"] = str(h)
        env["HF_HUB_CACHE"] = str(Path.home() / ".cache" / "huggingface" / "hub")
        steps = int(os.environ.get("FABRIKA_MAC_WAN_STEPS", "10"))
        cmd = [
            sys.executable, "-u", str(KOVA_WAN_SCRIPT),
            "--image", str(image_path),
            "--out", str(out_mp4),
            "--seconds", str(round(max(1.5, min(5.0, float(duration_sec))), 2)),
            "--steps", str(max(6, min(24, steps))),
            "--prompt", prompt[:450] or "smooth cinematic motion",
            "--seed", str(int(seed)),
        ]
        r = subprocess.run(cmd, cwd=str(KOVA_WAN_SCRIPT.parent), env=env, capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not out_mp4.is_file() or out_mp4.stat().st_size < 4096:
            tail = ((r.stderr or "") + "\n" + (r.stdout or "")).strip().splitlines()[-3:]
            raise RuntimeError(f"Wan 2.2 TI2V-5B MPS hatası (rc={r.returncode}): {' | '.join(tail)[:220]}")
        return out_mp4

    def process_job(self, job: Dict[str, Any]) -> bool:
        import ai_video_montaj as avm
        import hyperframes_motor as hf

        jid = str(job.get("job_id") or job.get("id") or "")
        i2v_model = str(job.get("i2v_model") or job.get("video_model") or "wan2.2-ti2v-5b").strip().lower()
        aspect_ratio = str(job.get("aspect_ratio") or "16:9")
        duration_sec = max(2.0, min(180.0, float(job.get("sure_sn") or job.get("duration") or 5.0)))
        prompt = str(job.get("motion_prompt") or job.get("prompt") or "smooth cinematic scene").strip()
        image_prompt = str(job.get("image_prompt") or job.get("prompt") or prompt).strip()
        camera_motion = str(job.get("camera_motion") or "otomatik")
        motion_intensity = str(job.get("motion_intensity") or "medium")
        lighting = str(job.get("lighting") or "auto")
        lens = str(job.get("lens") or "auto")
        style_preset = str(job.get("style_preset") or "cinematic_realism")
        playback_speed = hf._normalize_speed(job.get("playback_speed") or 1.0)
        pace_mode = str(job.get("pace_mode") or "constant").strip().lower()
        const_pace = pace_mode != "eased"
        try:
            seed = int(job.get("seed") or 42)
        except (TypeError, ValueError):
            seed = 42
        w, h = hf._cozunurluk(aspect_ratio)

        self.status = f"rendering:{jid}"
        work_dir = Path(tempfile.mkdtemp(prefix=f"mac_vid_{jid[-6:]}_"))
        try:
            self.report_progress(jid, 6, f"🍎 Mac M1 Pro ({i2v_model}) görevi aldı — varlıklar indiriliyor…")
            src_img = self._download_asset(job.get("input_image_url"), work_dir / "input.png")
            end_img = self._download_asset(job.get("end_image_url"), work_dir / "end.png")
            audio_p = self._download_asset(job.get("audio_url"), work_dir / "audio.wav")
            sub_p = self._download_asset(job.get("subtitle_url"), work_dir / "sub.ass")

            use_ltx = "ltx" in i2v_model
            if src_img is None:
                self.report_progress(jid, 10, "🍎 Başlangıç anahtar karesi hazırlanıyor…")
                gen_png = work_dir / "keyframe.png"
                prev = avm.preview_single_image(
                    image_prompt[:900],
                    gen_png,
                    genislik=w,
                    yukseklik=h,
                    style_preset=style_preset,
                    camera_motion=camera_motion,
                    seed=seed,
                )
                if prev.get("ok") and gen_png.is_file():
                    src_img = gen_png
                elif not use_ltx:
                    raise RuntimeError(
                        "Başlangıç görseli üretilemedi (Wan 2.2 TI2V-5B I2V için görsel gerekli; "
                        "önce görsel yükleyin veya LTX-2.5 MLX [YEREL] seçin)."
                    )

            raw_beats = job.get("scene_beats") if isinstance(job.get("scene_beats"), list) else None
            resolved_beats: Optional[List[Dict[str, Any]]] = None
            if raw_beats:
                resolved_beats = []
                for idx, b in enumerate(raw_beats[:24]):
                    if not isinstance(b, dict):
                        continue
                    b_img = self._download_asset(b.get("beat_image_url"), work_dir / f"beat_{idx}.png")
                    if b_img is None and idx == 0:
                        b_img = src_img
                    elif b_img is None and idx > 0 and b.get("change_scene"):
                        bp_png = work_dir / f"beat_gen_{idx}.png"
                        bp_res = avm.preview_single_image(
                            str(b.get("prompt") or image_prompt)[:900],
                            bp_png,
                            genislik=w,
                            yukseklik=h,
                            style_preset=style_preset,
                            camera_motion=str(b.get("camera_motion") or camera_motion),
                            seed=seed + idx,
                        )
                        if bp_res.get("ok") and bp_png.is_file():
                            b_img = bp_png
                    resolved_beats.append({
                        "prompt": str(b.get("prompt") or prompt).strip(),
                        "camera_motion": str(b.get("camera_motion") or camera_motion),
                        "duration_sec": float(b.get("duration_sec") or 4.0),
                        "image_path": b_img,
                        "end_image_path": None,
                    })

            max_seg = 6.0 if use_ltx else 4.0
            dummy_src = src_img if src_img is not None else (work_dir / "t2v_placeholder.png")
            beats = hf._plan_i2v_beats(
                prompt=prompt,
                duration_sec=duration_sec,
                camera_motion=camera_motion,
                src=dummy_src,
                end_image_path=end_img,
                scene_beats=resolved_beats,
                max_seg_dur=max_seg,
                playback_speed=playback_speed,
                constant_pace=const_pace,
            )

            aktif_gorsel: Optional[Path] = (
                hf._prepare_aspect_image(src_img, work_dir / "framed_start.png", w, h)
                if (src_img is not None and src_img.is_file())
                else None
            )
            segment_mp4s: List[Path] = []
            engine_short = "LTX-2.5 MLX" if use_ltx else "Wan 2.2 TI2V-5B MPS"

            for seg_idx, beat in enumerate(beats):
                pct = min(86, 14 + int((seg_idx / max(1, len(beats))) * 72))
                self.report_progress(
                    jid,
                    pct,
                    f"🍎 Mac M1 Pro · Sahne {seg_idx + 1}/{len(beats)} ({engine_short}) yerelde üretiliyor…",
                )
                if beat.get("image_path") is not None and Path(beat["image_path"]).is_file() and seg_idx > 0:
                    aktif_gorsel = hf._prepare_aspect_image(
                        Path(beat["image_path"]), work_dir / f"framed_beat_{seg_idx}.png", w, h
                    )
                beat_prompt = hf._build_higgsfield_motion_prompt(
                    beat["prompt"],
                    camera_motion=beat["camera_motion"],
                    motion_intensity=motion_intensity,
                    lighting=lighting,
                    lens=lens,
                    style_preset=style_preset,
                    playback_speed=playback_speed,
                    pace_mode=pace_mode,
                    is_continuation=bool(beat.get("is_continuation")),
                )
                seg_out = work_dir / f"seg_{seg_idx}.mp4"
                if use_ltx:
                    self._run_ltx_segment(
                        image_path=aktif_gorsel,
                        out_mp4=seg_out,
                        prompt=beat_prompt,
                        aspect_ratio=aspect_ratio,
                        duration_sec=beat["duration_sec"],
                        seed=seed + seg_idx,
                    )
                else:
                    if aktif_gorsel is None or not aktif_gorsel.is_file():
                        raise RuntimeError("Wan 2.2 TI2V-5B için kaynak kare eksik.")
                    self._run_wan5b_segment(
                        image_path=aktif_gorsel,
                        out_mp4=seg_out,
                        prompt=beat_prompt,
                        aspect_ratio=aspect_ratio,
                        duration_sec=beat["duration_sec"],
                        seed=seed + seg_idx,
                    )
                segment_mp4s.append(seg_out)
                if seg_idx + 1 < len(beats) and (beats[seg_idx + 1].get("image_path") is None):
                    son_kare = hf._extract_last_frame(
                        seg_out,
                        work_dir / f"last_{seg_idx}.png",
                        offset_from_end=0.20 if const_pace else 0.08,
                    )
                    if son_kare is None:
                        break
                    aktif_gorsel = son_kare

            if not segment_mp4s:
                raise RuntimeError("Hiçbir yerel video segmenti üretilemedi.")
            self.report_progress(jid, 90, f"🍎 {len(segment_mp4s)} sahne sabit {playback_speed:.2f}x hızla birleştiriliyor…")
            total_planned = sum(
                float(b.get("target_output_sec") or (float(b["duration_sec"]) / playback_speed))
                for b in beats[:len(segment_mp4s)]
            )
            merged_raw = work_dir / "merged.mp4"
            ok_merge = hf._concat_mp4_segments(
                segment_mp4s,
                merged_raw,
                target_duration=total_planned,
                playback_speed=playback_speed,
                constant_pace=const_pace,
                target_fps=24,
                out_size=(w, h),
            )
            if not ok_merge:
                shutil.copy2(segment_mp4s[0], merged_raw)

            final_mp4 = work_dir / f"{jid}.mp4"
            ff = hf._ffmpeg_bin()
            has_audio = bool(audio_p and audio_p.is_file() and audio_p.stat().st_size > 500)
            if has_audio:
                cmd_mux = [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(merged_raw), "-i", str(audio_p),
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                    "-af", f"apad=whole_dur={total_planned:.3f}",
                    "-c:a", "aac", "-b:a", "128k", "-t", f"{total_planned:.3f}",
                    "-movflags", "+faststart", str(final_mp4),
                ]
                r_mux = subprocess.run(cmd_mux, capture_output=True, text=True, timeout=180)
                if r_mux.returncode != 0 or not final_mp4.is_file():
                    shutil.copy2(merged_raw, final_mp4)
            else:
                shutil.copy2(merged_raw, final_mp4)

            self.report_progress(jid, 96, "🍎 Final MP4 yusasufhin.com sunucusuna yükleniyor…")
            engine_label = f"🍎 {engine_short} [Mac Yerel · {self.gpu_name}]"
            self._upload_result(jid, final_mp4, engine_label)
            self.tasks_completed += 1
            logger.info("✅ Görev tamamlandı ve yüklendi: %s (%s)", jid, engine_label)
            return True
        except Exception as exc:
            logger.error("❌ Görev başarısız (%s): %s", jid, exc)
            self._upload_failure(jid, f"Mac Yerel Video İşçisi hatası: {exc}")
            return False
        finally:
            self.status = "idle"
            shutil.rmtree(work_dir, ignore_errors=True)

    def run_forever(self, *, once: bool = False) -> None:
        hb_thread = threading.Thread(target=self._heartbeat_loop, name="mac-worker-hb", daemon=True)
        hb_thread.start()
        logger.info("🍎 Mac Yerel Video İşçisi başlatıldı → %s (%s)", self.server_url, self.gpu_name)
        try:
            while not self._stop_ev.is_set():
                try:
                    r = self._session.get(
                        f"{self.server_url}/api/worker/claim",
                        params={"worker_id": self.worker_id, "target": "mac_local"},
                        timeout=15,
                    )
                    if r.status_code == 200:
                        data = r.json()
                        job = data.get("job")
                        if isinstance(job, dict) and (job.get("job_id") or job.get("id")):
                            logger.info("🎬 Yeni [YEREL] görev alındı: %s (%s)", job.get("job_id"), job.get("i2v_model"))
                            self.process_job(job)
                            if once:
                                break
                            continue
                    elif r.status_code in (401, 403):
                        logger.error("Kimlik doğrulama reddedildi (HTTP %s). BRIDGE_SECRET/FABRIKA_WORKER_KEY kontrol edin.", r.status_code)
                        if once:
                            break
                        time.sleep(15.0)
                        continue
                except Exception as exc:
                    logger.warning("Kuyruk sorgu hatası: %s", exc)
                if once:
                    break
                time.sleep(self.poll_interval)
        finally:
            self._stop_ev.set()


def main() -> int:
    ap = argparse.ArgumentParser(description="Fabrika Mac Apple Silicon Yerel Video İşçisi")
    ap.add_argument("--server", default=os.environ.get("FABRIKA_SERVER_URL", "https://yusasufhin.com"))
    ap.add_argument("--token", default=None, help="FABRIKA_WORKER_KEY (opsiyonel)")
    ap.add_argument("--bridge-secret", default=None, help="BRIDGE_SECRET (Persona/.env'den otomatik okunur)")
    ap.add_argument("--worker-id", default="mac_local_apple_silicon")
    ap.add_argument("--poll", type=float, default=3.0)
    ap.add_argument("--once", action="store_true", help="Tek kontrol/görev yap ve çık")
    ap.add_argument("--dry-check", action="store_true", help="Donanım ve yerel motorları kontrol et ve çık")
    args = ap.parse_args()

    gpu_name, ram_gb = _detect_mac_hardware()
    ltx_bin = _find_ltx2_bin()
    wan_ok = KOVA_WAN_SCRIPT.is_file()
    worker_key = args.token or _read_secret_from_env_files(("FABRIKA_WORKER_KEY",))
    bridge_secret = args.bridge_secret or _read_secret_from_env_files(("BRIDGE_SECRET", "ALANADISIFRE"))

    if args.dry_check:
        print(f"Donanım : {gpu_name} ({ram_gb} GB)")
        print(f"LTX-2.5 : {'HAZIR (' + str(ltx_bin) + ')' if ltx_bin else 'YOK'}")
        print(f"Wan 5B  : {'HAZIR (' + str(KOVA_WAN_SCRIPT) + ')' if wan_ok else 'YOK'}")
        print(f"Auth    : {'BRIDGE_SECRET OK' if bridge_secret else ('WORKER_KEY OK' if worker_key else 'EKSİK')}")
        return 0

    if not worker_key and not bridge_secret:
        logger.error("BRIDGE_SECRET veya FABRIKA_WORKER_KEY bulunamadı.")
        return 1

    worker = MacLocalVideoWorker(
        args.server,
        worker_key=worker_key,
        bridge_secret=bridge_secret,
        worker_id=args.worker_id,
        poll_interval=args.poll,
    )
    worker.run_forever(once=args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
