# -*- coding: utf-8 -*-
"""Ayrıntılı üretim logu + en-boy oranı zorlaması + yönetmen direktifi regresyon testleri."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_sample_mp4(path: Path, w: int = 1280, h: int = 720, dur: float = 1.0) -> Path:
    ff = shutil.which("ffmpeg") or "ffmpeg"
    r = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=16:duration={dur}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, r.stderr
    return path


@pytest.fixture()
def authed_client(tmp_path, monkeypatch):
    monkeypatch.setenv("FABRIKA_GATEWAY_PASSWORD", "test_guclu_parola_9988")
    monkeypatch.setenv("GATEWAY_PIN", "784321")
    import main as main_mod
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(main_mod, "MEDIA_DIR", tmp_path / "media")
    main_mod.DATA_DIR.mkdir(parents=True, exist_ok=True)
    main_mod.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    main_mod.ACTIVE_GPU_WORKERS.clear()
    main_mod.ACTIVE_SESSIONS.clear()
    main_mod.FAILED_ATTEMPTS.clear()
    client = TestClient(main_mod.app)
    r = client.post("/api/auth/verify_pin", json={"pin": "784321"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return client, {"Authorization": f"Bearer {token}"}, main_mod


def test_01_lens_and_camera_directives_are_never_truncated():
    """Zengin stil + lens seçiminde yönetmen direktifleri prompt bütçesinden düşmemeli."""
    import hyperframes_motor as hfm

    p = hfm._build_higgsfield_motion_prompt(
        "ayağa kalıp dans etsin",
        camera_motion="fpv_drone",
        motion_intensity="high",
        lighting="neon_night",
        lens="24mm_wide",
        style_preset="cyberpunk_neon",
        playback_speed=1.0,
        pace_mode="constant",
    )
    assert len(p) <= hfm._MOTION_PROMPT_BUDGET
    assert "24mm" in p, "Lens direktifi kırpıldı (regresyon): " + p
    assert "neon night" in p.lower(), "Işık direktifi kırpıldı: " + p
    assert "fpv" in p.lower(), "Kamera hareketi kırpıldı: " + p
    assert "dans" in p, "Sahne eylemi kırpıldı: " + p


def test_02_job_log_module_roundtrip(tmp_path):
    """studio_job_log: yaz → oku → tail → clear döngüsü kalıcı ve sıralı çalışmalı."""
    import studio_job_log as jl

    jl.configure(tmp_path)
    jid = "JOB-TEST-0001"
    jl.log_event(jid, "baslangic", "iş başladı", "basarili", engine="wan22")
    jl.log_event(jid, "ilerleme", "sahne 1/2", "info", progress_pct=42)
    jl.log_event(jid, "hata", "mux düştü", "hata", ffmpeg_rc=1)

    olaylar = jl.read_events(jid, limit=10)
    assert [o["asama"] for o in olaylar] == ["baslangic", "ilerleme", "hata"]
    assert olaylar[0]["engine"] == "wan22"
    assert olaylar[2]["duzey"] == "hata" and olaylar[2]["ffmpeg_rc"] == 1
    assert jl.tail(jid, limit=1)[0]["asama"] == "hata"

    yol = jl.path_for(jid)
    assert yol is not None and yol.is_file()
    assert len(yol.read_text(encoding="utf-8").strip().splitlines()) == 3

    jl.clear(jid)
    assert not yol.exists()


def test_03_job_logs_endpoint_returns_detailed_events(authed_client):
    """`/api/studio/job/<id>/logs` ayrıntılı olayları döner; bilinmeyen iş boş liste verir."""
    client, headers, main_mod = authed_client
    jid = "JOB-LOGTEST-0001"
    main_mod._job_log(jid, "render_hazirlik", "9:16 → 720x1280", "info", aspect_ratio="9:16")
    main_mod._job_log(jid, "ses_tamam", "ses akışı doğrulandı", "basarili")

    r = client.get(f"/api/studio/job/{jid}/logs", headers=headers)
    assert r.status_code == 200, r.text
    veri = r.json()
    assert veri["success"] is True and veri["count"] == 2
    assert veri["logs"][0]["asama"] == "render_hazirlik"
    assert veri["logs"][0]["aspect_ratio"] == "9:16"
    assert veri["logs"][1]["duzey"] == "basarili"

    bos = client.get("/api/studio/job/JOB-YOK-0001/logs", headers=headers)
    assert bos.status_code == 200 and bos.json()["count"] == 0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_04_auto_worker_devri_only_when_worker_live(authed_client):
    """Kota yetmediğinde: canlı işçi YOKSA sahte kuyruk açılmaz, VARSA tam süreli iş devredilir."""
    import time as _time

    _, _, main_mod = authed_client
    eski = {
        "job_id": "JOB-DEVIR-0001",
        "prompt": "dikey sinematik sahne",
        "sure_sn": 45.0,
        "aspect_ratio": "9:16",
        "voice": "Aoede",
        "method": "image_then_i2v",
        "i2v_model": "wan2.2-i2v-14b-lightning",
        "render_target": "kaggle_32gb",
        "gpu_kuyruk": False,
    }

    main_mod.ACTIVE_GPU_WORKERS.clear()
    assert main_mod._auto_worker_devri(eski, "kota tükendi") is None, "Canlı işçi yokken kuyruk açılmamalı!"

    main_mod.ACTIVE_GPU_WORKERS["mac_1"] = {
        "worker_type": "mac_local", "last_seen": _time.time(), "gpu_name": "Apple M1 Pro", "vram_gb": 16,
    }
    yeni = main_mod._auto_worker_devri(eski, "14.2/45 sn üretildi")
    assert yeni is not None
    assert yeni["render_target"] == "mac_local"
    assert yeni["i2v_model"] == "wan2.2-ti2v-5b"
    assert yeni["gpu_kuyruk"] is True and yeni["gpu_durum"] == "bekliyor"
    assert yeni["sure_sn"] == 45.0 and yeni["aspect_ratio"] == "9:16"
    assert yeni["parent_job_id"] == "JOB-DEVIR-0001"
    assert "devredildi" in yeni["message"].lower()

    kayitlar = [j for j in main_mod._load_jobs_unlocked().get("jobs", []) if j.get("job_id") == yeni["job_id"]]
    assert len(kayitlar) == 1, "Devir işi kuyruk kaydına yazılmalı."

    olaylar = main_mod._job_log_tail("JOB-DEVIR-0001", limit=10)
    assert any(o["asama"] == "isciye_devredildi" for o in olaylar)
    main_mod.ACTIVE_GPU_WORKERS.clear()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_06_audio_stream_survives_mux(tmp_path, monkeypatch):
    """Seslendirme verildiğinde çıktı MP4'te GERÇEK ses akışı bulunmalı (sessiz çıktı regresyonu)."""
    import types

    import hyperframes_motor as hfm
    from PIL import Image
    from video_render import _medya_akislari_tara

    ff = shutil.which("ffmpeg") or "ffmpeg"
    monkeypatch.setenv("HF_TOKEN", "hf_test_dummy")
    src = tmp_path / "kare.png"
    Image.new("RGB", (640, 360), (40, 90, 140)).save(src)
    ses = tmp_path / "ses.wav"
    r = subprocess.run(
        [ff, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(ses)],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, r.stderr

    class _FakeClient:
        def __init__(self, space_id, token=None, verbose=False):
            self.space_id = space_id

        def predict(self, **kwargs):
            seg = tmp_path / "seg.mp4"
            subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "testsrc2=size=480x832:rate=16:duration=1.5",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(seg)],
                capture_output=True, text=True, timeout=60, check=True,
            )
            return ({"video": str(seg)}, str(seg), 42)

    monkeypatch.setitem(
        sys.modules, "gradio_client",
        types.SimpleNamespace(Client=_FakeClient, handle_file=lambda p: p),
    )

    out = tmp_path / "sesli.mp4"
    res = hfm.cloud_real_i2v_animate(
        src, out, prompt="dikey sahnede yürüyen karakter",
        aspect_ratio="9:16", duration_sec=4.0, audio_path=ses,
    )
    assert res["ok"] is True, res
    assert res["audio"]["requested"] is True
    assert res["audio"]["stream_present"] is True, "Ses akışı mux sonrası kayboldu!"
    meta = _medya_akislari_tara(out)
    assert meta["ses_var"] is True, meta
    assert (meta["genislik"], meta["yukseklik"]) == (720, 1280), meta


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_05_enforce_resolution_fixes_wrong_aspect(tmp_path):
    """Space yatay döndürse bile `_enforce_resolution` çıktıyı istenen 9:16'ya sabitler."""
    import hyperframes_motor as hfm
    from video_render import _medya_akislari_tara

    yatay = _make_sample_mp4(tmp_path / "yatay.mp4", w=640, h=360, dur=1.0)
    duzeltildi, aciklama = hfm._enforce_resolution(yatay, 720, 1280)
    assert duzeltildi is True, aciklama
    meta = _medya_akislari_tara(yatay)
    assert (meta["genislik"], meta["yukseklik"]) == (720, 1280), meta

    # Zaten doğru olanda yeniden kodlama yapılmamalı
    tekrar, aciklama2 = hfm._enforce_resolution(yatay, 720, 1280)
    assert tekrar is False and "uygun" in aciklama2
