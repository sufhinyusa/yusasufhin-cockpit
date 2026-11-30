# -*- coding: utf-8 -*-
"""Higgsfield Video Stüdyosu + Gerçek Wan 2.2 Lightning I2V + Ara Sahne Değişimi testleri."""

from __future__ import annotations

import base64
import io
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _png_b64(w: int = 320, h: int = 180, color=(30, 90, 160)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _make_sample_mp4(path: Path, w: int = 320, h: int = 180, dur: float = 1.0, color: str = "blue") -> Path:
    ff = shutil.which("ffmpeg") or "ffmpeg"
    r = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=16:duration={dur}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        capture_output=True, text=True, timeout=30,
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
    headers = {"Authorization": f"Bearer {token}"}
    return client, headers, main_mod


def test_01_higgsfield_catalog_ratios_styles_cameras_and_cloud_badges():
    """Katalog tüm yeni Higgsfield oranlarını, tarzlarını, kameralarını ve [BULUT]/[YEREL] modellerini içerir."""
    from channels_manager import compose_director_modifiers, get_full_catalog
    from hyperframes_motor import _cozunurluk

    cat = get_full_catalog()
    i2v_ids = {m["id"]: m for m in cat["i2v_models"]}
    assert "wan2.2-i2v-14b-lightning" in i2v_ids
    assert "[BULUT]" in i2v_ids["wan2.2-i2v-14b-lightning"]["ad"]
    assert "ltx-2.5-mlx" in i2v_ids
    assert "[YEREL" in i2v_ids["ltx-2.5-mlx"]["ad"]

    ratios = {r["id"] for r in cat["aspect_ratios"]}
    assert {"16:9", "9:16", "1:1", "4:5", "21:9"} <= ratios
    assert _cozunurluk("9:16") == (720, 1280)
    assert _cozunurluk("4:5") == (720, 900)
    assert _cozunurluk("21:9") == (1344, 576)

    styles = {s["id"] for s in cat["styles"]}
    assert {"cinematic_realism", "pixar_3d_animation", "anime_2d", "cyberpunk_neon", "film_noir", "analog_35mm"} <= styles

    cams = {c["id"] for c in cat["camera_motions"]}
    assert {"push_in", "pull_out", "orbital", "crane_up", "crane_down", "dolly_zoom", "crash_zoom", "whip_pan", "fpv_drone", "bullet_time"} <= cams

    vis, mot = compose_director_modifiers(
        camera_motion="dolly_zoom",
        motion_intensity="high",
        lighting="neon_night",
        lens="85mm_portrait",
        style_preset="cyberpunk_neon",
    )
    assert "neon" in vis.lower() and "85mm" in vis.lower()
    assert "dolly zoom" in mot.lower() and "energetic" in mot.lower()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_02_wan22_lightning_primary_flf2v_and_scene_beats(tmp_path, monkeypatch):
    """cloud_real_i2v_animate Wan 2.2 Lightning'i birincil çalıştırır, last_image ve çoklu ara sahneleri işler."""
    import hyperframes_motor as hf

    monkeypatch.setenv("HF_TOKEN", "hf_test_dummy")
    start_img = tmp_path / "start.png"
    beat2_img = tmp_path / "beat2.png"
    end_img = tmp_path / "end.png"
    Image.new("RGB", (640, 360), (20, 40, 90)).save(start_img)
    Image.new("RGB", (640, 360), (140, 40, 80)).save(beat2_img)
    Image.new("RGB", (640, 360), (30, 140, 90)).save(end_img)

    calls = []

    class _FakeClient:
        def __init__(self, space_id, token=None, verbose=False):
            self.space_id = space_id

        def predict(self, **kwargs):
            calls.append((self.space_id, kwargs))
            seg_file = tmp_path / f"fake_gradio_seg_{len(calls)}.mp4"
            _make_sample_mp4(seg_file, w=480, h=832, dur=1.0)
            return ({"video": str(seg_file)}, str(seg_file), kwargs.get("seed", 42))

    fake_gc = types.SimpleNamespace(Client=_FakeClient, handle_file=lambda p: p)
    monkeypatch.setitem(sys.modules, "gradio_client", fake_gc)

    out_mp4 = tmp_path / "vertical_beats.mp4"
    res = hf.cloud_real_i2v_animate(
        start_img,
        out_mp4,
        prompt="ayağa kalkıp dans etsin",
        aspect_ratio="9:16",
        duration_sec=8.0,
        end_image_path=end_img,
        camera_motion="orbital",
        motion_intensity="high",
        lighting="neon_night",
        lens="35mm_cinema",
        style_preset="cyberpunk_neon",
        i2v_model="wan2.2-i2v-14b-lightning",
        scene_beats=[
            {"prompt": "sahne 1 ayağa kalksın", "camera_motion": "push_in", "duration_sec": 3.0, "image_path": start_img},
            {"prompt": "sahne 2 neon sokakta dans etsin", "camera_motion": "fpv_drone", "duration_sec": 3.0, "image_path": beat2_img},
        ],
    )
    assert res["ok"] is True, res
    assert res["video_difuzyonu"] is True and res["simulasyon"] is False
    assert "wan2.2-i2v-14b-lightning" in res["kaynak"]
    assert res["resolution"] == "720x1280"
    assert res["segments"] == 2
    assert len(calls) == 2
    assert calls[0][0] == hf.WAN22_LIGHTNING_SPACE
    assert calls[0][1]["api_name"] == "/generate_video"
    assert calls[0][1]["last_image"] is None
    assert calls[1][1]["last_image"] is not None  # Son sahneye end_image_path aktarılmalı!
    assert "fpv" in calls[1][1]["prompt"].lower()
    assert "danc" in calls[1][1]["prompt"].lower()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_03_studio_video_generate_real_i2v_honesty_and_scene_switch(authed_client, tmp_path, monkeypatch):
    """image_then_i2v + real_i2v sahte zoom'a düşmez; ara sahne değişiminde yeni anahtar kare üretip I2V'ye verir."""
    import ai_video_montaj as avm
    import hyperframes_motor as hf

    client, headers, _ = authed_client
    prev_calls = []

    def _fake_preview(prompt, hedef_yol, genislik=1280, yukseklik=720, **kw):
        prev_calls.append((prompt, genislik, yukseklik))
        Image.new("RGB", (genislik, yukseklik), (40, 80, 120)).save(hedef_yol, "PNG")
        return {"ok": True, "provider": "mock_flux"}

    monkeypatch.setattr(avm, "preview_single_image", _fake_preview)

    # 1) Kural 1: real_i2v başarısız olursa SAHTE 2D ZOOM'a düşmemeli!
    monkeypatch.setattr(hf, "cloud_real_i2v_animate", lambda *a, **kw: {"ok": False, "error": "ZeroGPU kota dolu"})
    r_fail = client.post("/api/studio/video/generate", json={
        "workflow": "image_then_i2v",
        "execution_mode": "real_i2v",
        "aspect_ratio": "9:16",
        "duration": 5,
        "style_preset": "cyberpunk_neon",
        "camera_motion": "dolly_zoom",
        "motion_intensity": "high",
        "lighting": "neon_night",
        "lens": "35mm_cinema",
        "i2v_model": "wan2.2-i2v-14b-lightning",
        "voice": "none",
        "prompt": "Yağmurlu neon sokakta yürüyen şövalye",
    }, headers=headers)
    assert r_fail.status_code == 200
    t_fail = r_fail.json()["task"]
    assert t_fail["gpu_kuyruk"] is True
    assert t_fail["output_url"] is None, "real_i2v başarısızken sahte zoom MP4 üretilmemeliydi!"
    assert "ZeroGPU kota dolu" in t_fail["message"]

    # 2) Gerçek I2V başarılıysa + ara sahne (change_scene=True) ile yeni sahne anahtar karesi üretilip I2V'ye iletilir!
    captured_beats = {}

    def _fake_real_i2v(src_img, hedef_mp4, **kw):
        captured_beats["beats"] = kw.get("scene_beats")
        captured_beats["motion_intensity"] = kw.get("motion_intensity")
        captured_beats["lighting"] = kw.get("lighting")
        captured_beats["lens"] = kw.get("lens")
        _make_sample_mp4(Path(hedef_mp4), w=720, h=1280, dur=1.0)
        return {
            "ok": True,
            "path": Path(hedef_mp4),
            "file_size_bytes": Path(hedef_mp4).stat().st_size,
            "resolution": "720x1280",
            "duration_sec": 8.0,
            "segments": 2,
            "motion_score": 4.25,
            "simulasyon": False,
            "video_difuzyonu": True,
            "kaynak": "wan2.2-i2v-14b-lightning [BULUT]",
        }

    monkeypatch.setattr(hf, "cloud_real_i2v_animate", _fake_real_i2v)
    prev_calls.clear()
    r_ok = client.post("/api/studio/video/generate", json={
        "workflow": "image_then_i2v",
        "execution_mode": "real_i2v",
        "aspect_ratio": "9:16",
        "duration": 8,
        "style_preset": "anime_2d",
        "camera_motion": "orbital",
        "motion_intensity": "extreme",
        "lighting": "golden_hour",
        "lens": "85mm_portrait",
        "i2v_model": "wan2.2-i2v-14b-lightning",
        "voice": "none",
        "prompt": "Sahne 1: antik tapınak",
        "scene_beats": [
            {"prompt": "Sahne 1: antik tapınakta duran karakter", "duration_sec": 4, "camera_motion": "push_in", "change_scene": False},
            {"prompt": "Sahne 2: uçan şehirde koşan karakter", "duration_sec": 4, "camera_motion": "fpv_drone", "change_scene": True},
        ],
    }, headers=headers)
    assert r_ok.status_code == 200
    t_ok = r_ok.json()["task"]
    assert t_ok["video_difuzyonu"] is True and t_ok["simulasyon"] is False
    assert t_ok["motion_score"] == 4.25
    assert len(prev_calls) == 2  # Sahne 1 + change_scene=True olan Sahne 2 için yeni anahtar kare çizildi!
    assert len(captured_beats["beats"]) == 2
    assert captured_beats["beats"][1]["image_path"] is not None
    assert captured_beats["motion_intensity"] == "extreme"
    assert captured_beats["lighting"] == "golden_hour"
    assert captured_beats["lens"] == "85mm_portrait"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_04_stitch_clips_real_i2v_and_morph_transition(authed_client, monkeypatch):
    """AI Film Canvas 'real_i2v' birleştirmesi her sahneyi gerçek I2V ile canlandırır ve morph geçişinde son kareyi geçirir."""
    import hyperframes_motor as hf

    client, headers, main_mod = authed_client
    p1 = main_mod.MEDIA_DIR / "shot1.png"
    p2 = main_mod.MEDIA_DIR / "shot2.png"
    Image.new("RGB", (640, 360), (20, 100, 180)).save(p1)
    Image.new("RGB", (640, 360), (180, 60, 40)).save(p2)

    i2v_invocations = []

    def _fake_i2v(src_img, hedef_mp4, **kw):
        i2v_invocations.append((Path(src_img).name, kw.get("end_image_path"), kw.get("camera_motion")))
        _make_sample_mp4(Path(hedef_mp4), w=640, h=360, dur=1.0)
        return {"ok": True, "path": Path(hedef_mp4), "video_difuzyonu": True, "simulasyon": False}

    monkeypatch.setattr(hf, "cloud_real_i2v_animate", _fake_i2v)

    res = client.post("/api/studio/stitch-clips", json={
        "aspect_ratio": "16:9",
        "render_mode": "real_i2v",
        "style_preset": "cinematic_realism",
        "motion_intensity": "high",
        "voice": "none",
        "shots": [
            {"preview_image_url": "/api/media/file?path=shot1.png", "duration_sec": 3.0, "camera_motion": "push_in", "transition": "morph"},
            {"preview_image_url": "/api/media/file?path=shot2.png", "duration_sec": 3.0, "camera_motion": "fpv_drone", "transition": "cut"},
        ],
    }, headers=headers)
    assert res.status_code == 200, res.text
    job = res.json()["job"]
    assert job["video_difuzyonu"] is True and job["simulasyon"] is False
    assert len(i2v_invocations) == 2
    assert i2v_invocations[0][1] == p2  # morph geçişi için 2. sahne bitiş karesi olarak verildi!
    assert i2v_invocations[1][2] == "fpv_drone"


def test_05_frontend_higgsfield_controls_and_js_syntax():
    """lab.html ve lab.js tüm Higgsfield kontrollerini ve [BULUT]/[YEREL] model etiketlerini eksiksiz taşır."""
    lab_html = (ROOT / "static" / "lab.html").read_text(encoding="utf-8")
    lab_js = (ROOT / "static" / "lab.js").read_text(encoding="utf-8")

    for needle in (
        "vstudioRatioPills",
        "4:5",
        "21:9",
        "vstudioCameraStrip",
        "videoMotionIntensitySelect",
        "videoLightingSelect",
        "videoLensSelect",
        "studioEndImageInput",
        "addSceneBeatBtn",
        "vstudioSceneBeatsList",
        "Wan 2.2 14B [BULUT]",
        "LTX-2.5 MLX [YEREL]",
        "Gerçek AI Video Üret",
    ):
        assert needle in lab_html, f"lab.html eksik öğe: {needle}"

    for js_needle in (
        "selectStudioAspect",
        "selectStudioCamera",
        "addStudioSceneBeat",
        "scene_beats",
        "motion_intensity",
        "stitchFilmCanvas('real_i2v')",
    ):
        assert js_needle in lab_js or js_needle.replace("'", "\\'") in lab_js, f"lab.js eksik öğe: {js_needle}"

    if shutil.which("node"):
        chk = subprocess.run(["node", "--check", str(ROOT / "static" / "lab.js")], capture_output=True, text=True, timeout=15)
        assert chk.returncode == 0, f"lab.js sözdizimi hatası: {chk.stderr}"


def test_06_sixty_second_planning_constant_pace_and_playback_speed(tmp_path):
    """60 sn hedefi 15 sn'ye kırpılmaz; sabit tempo doğrusal hız üretir; akış hızı kataloğu ve UI hazırdır."""
    from channels_manager import get_full_catalog
    import hyperframes_motor as hfm

    cat = get_full_catalog()
    speed_vals = [p["value"] for p in cat["playback_speeds"]]
    assert speed_vals == [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
    assert {pm["id"] for pm in cat["pace_modes"]} == {"constant", "eased"}

    src = tmp_path / "start.png"
    Image.new("RGB", (320, 180), (30, 90, 160)).save(src)
    # 60 sn Wan 2.2 planlaması (8 sn/segment, 0.20 sn sınır kırpmalı) → 8 segment, ~60 sn çıktı
    beats_60 = hfm._plan_i2v_beats(
        prompt="karakter sokakta yürüyor",
        duration_sec=60.0,
        camera_motion="pan_right",
        src=src,
        end_image_path=None,
        scene_beats=None,
        max_seg_dur=8.0,
        playback_speed=1.0,
        constant_pace=True,
    )
    assert len(beats_60) == 8
    total_out = sum(b["target_output_sec"] for b in beats_60)
    assert abs(total_out - 60.0) < 0.25
    assert beats_60[0]["is_continuation"] is False
    assert all(b["is_continuation"] is True for b in beats_60[1:])

    # 60 sn 0.5x ağır çekim → yarı ham süre (~30 sn → 4 segment), 60 sn çıktı
    beats_slow = hfm._plan_i2v_beats(
        prompt="karakter yürüyor",
        duration_sec=60.0,
        camera_motion="push_in",
        src=src,
        end_image_path=None,
        scene_beats=None,
        max_seg_dur=8.0,
        playback_speed=0.5,
        constant_pace=True,
    )
    assert len(beats_slow) == 4
    assert abs(sum(b["target_output_sec"] for b in beats_slow) - 60.0) < 0.25

    # Sabit tempo (constant_pace=True) doğrusal hız verir — sahne başında/sonunda yavaşlama yok
    xs = [hfm._kamera_kare_durumu("pan_right", u, constant_pace=True, playback_speed=1.0)[1] for u in (0.0, 0.25, 0.5, 0.75, 1.0)]
    diffs = [round(xs[i + 1] - xs[i], 6) for i in range(4)]
    assert max(diffs) - min(diffs) < 1e-5, f"Sabit tempo doğrusal değil: {diffs}"

    # Prompt direktifi yürüyüş sabitliğini ve devamlılığı açıkça içerir
    p_cont = hfm._build_higgsfield_motion_prompt(
        "karakter sokakta yürüyor",
        camera_motion="pan_right",
        playback_speed=1.25,
        pace_mode="constant",
        is_continuation=True,
    )
    assert "constant linear subject pace" in p_cont
    assert "previous walking cadence" in p_cont

    lab_html = (ROOT / "static" / "lab.html").read_text(encoding="utf-8")
    lab_js = (ROOT / "static" / "lab.js").read_text(encoding="utf-8")
    assert "videoPlaybackSpeedSelect" in lab_html and "videoPaceModeSelect" in lab_html
    assert "playback_speed" in lab_js and "pace_mode" in lab_js


def test_07_ffmpeg_concat_speed_and_api_playback_speed_roundtrip(tmp_path, monkeypatch):
    """_concat_mp4_segments akış hızını (0.5x / 1.0x / 2.0x) gerçek FFmpeg ile uygular ve API 60 sn + hızı korur."""
    import hyperframes_motor as hfm
    import main as app_main
    from fastapi.testclient import TestClient

    ff = hfm._ffmpeg_bin()
    seg1 = tmp_path / "s1.mp4"
    seg2 = tmp_path / "s2.mp4"
    for sp in (seg1, seg2):
        r = subprocess.run(
            [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "testsrc2=size=160x96:rate=24:duration=2.0",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(sp)],
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0

    out_1x = tmp_path / "m_1x.mp4"
    out_half = tmp_path / "m_05x.mp4"
    out_2x = tmp_path / "m_2x.mp4"
    assert hfm._concat_mp4_segments([seg1, seg2], out_1x, playback_speed=1.0, constant_pace=True)
    assert hfm._concat_mp4_segments([seg1, seg2], out_half, playback_speed=0.5, constant_pace=True)
    assert hfm._concat_mp4_segments([seg1, seg2], out_2x, playback_speed=2.0, constant_pace=True)

    d_1x = hfm._probe_mp4_duration(out_1x)
    d_half = hfm._probe_mp4_duration(out_half)
    d_2x = hfm._probe_mp4_duration(out_2x)
    assert d_2x < d_1x < d_half, f"Akış hızları süreye doğru yansımadı: 2x={d_2x}, 1x={d_1x}, 0.5x={d_half}"
    assert abs((d_half / d_1x) - 2.0) < 0.20
    assert abs((d_2x / d_1x) - 0.5) < 0.20

    # API 60 sn + playback_speed=1.25 + pace_mode=constant roundtrip
    monkeypatch.setenv("GATEWAY_PIN", "784321")
    monkeypatch.setattr(app_main, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(app_main, "DATA_DIR", tmp_path / "data")
    (tmp_path / "media").mkdir(exist_ok=True)
    (tmp_path / "data").mkdir(exist_ok=True)

    client = TestClient(app_main.app)
    auth = client.post("/api/auth/verify_pin", json={"pin": "784321"})
    tok = auth.json()["token"]
    resp = client.post(
        "/api/studio/video/generate",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "prompt": "Karakter yağmurlu sokakta sabit hızla yürüyor",
            "workflow": "image_then_i2v",
            "execution_mode": "gpu_worker",
            "aspect_ratio": "9:16",
            "duration": 60,
            "playback_speed": 1.25,
            "pace_mode": "constant",
            "voice": "none",
        },
    )
    assert resp.status_code == 200
    task = resp.json()["task"]
    assert task["sure_sn"] == 60.0
    assert task["playback_speed"] == 1.25
    assert task["pace_mode"] == "constant"


def test_08_async_video_job_returns_immediately_and_updates_progress(tmp_path, monkeypatch):
    """60 sn gerçek AI video isteği Render 100s HTTP zaman aşımına takılmadan arka planda çalışır."""
    import time
    import main as app_main

    monkeypatch.setenv("GATEWAY_PIN", "784321")
    monkeypatch.setattr(app_main, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(app_main, "DATA_DIR", tmp_path / "data")
    (tmp_path / "media").mkdir(exist_ok=True)
    (tmp_path / "data").mkdir(exist_ok=True)

    prog_seen = []

    def _fake_render_sync(**kwargs):
        cb = kwargs.get("progress_cb")
        if callable(cb):
            cb(35, "Sahne 3/8 (Wan 2.2) üretiliyor…")
            prog_seen.append(35)
        mp4 = tmp_path / "media" / f"{kwargs['job_id']}.mp4"
        _make_sample_mp4(mp4, dur=1.2)
        return {
            "ok": True,
            "status": "tamamlandi",
            "progress_pct": 100,
            "output_url": f"/api/media/file?path={mp4.name}",
            "download_url": f"/api/media/file?path={mp4.name}&download=1",
            "simulasyon": False,
            "video_difuzyonu": True,
            "kaynak": "wan2.2-i2v-14b-lightning [BULUT]",
            "duration_sec": 60.0,
            "segments": 8,
            "playback_speed": kwargs.get("playback_speed", 1.0),
            "pace_mode": kwargs.get("pace_mode", "constant"),
        }

    monkeypatch.setattr(app_main, "_run_instant_cloud_render_sync", _fake_render_sync)

    client = TestClient(app_main.app)
    tok = client.post("/api/auth/verify_pin", json={"pin": "784321"}).json()["token"]
    resp = client.post(
        "/api/studio/video/generate",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "prompt": "Karakter 60 sn boyunca sabit hızla yürüyor",
            "workflow": "wan_i2v",
            "execution_mode": "real_i2v",
            "async_job": True,
            "aspect_ratio": "16:9",
            "duration": 60,
            "playback_speed": 1.0,
            "pace_mode": "constant",
            "image_base64": _png_b64(),
            "voice": "none",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["async_job"] is True
    jid = body["task"]["job_id"]

    # Arka plan işinin tamamlanmasını bekle (en fazla 5 sn)
    final_job = None
    for _ in range(50):
        st = client.get(f"/api/lab/job/{jid}", headers={"Authorization": f"Bearer {tok}"})
        assert st.status_code == 200
        j = st.json()["job"]
        if j.get("status") == "tamamlandi" and j.get("output_url"):
            final_job = j
            break
        time.sleep(0.05)

    assert final_job is not None, "Arka plan video işi tamamlanmadı"
    assert final_job["duration_sec"] == 60.0
    assert final_job["segments"] == 8
    assert prog_seen == [35]

    lab_js = (ROOT / "static" / "lab.js").read_text(encoding="utf-8")
    assert "_safeJson" in lab_js and "async_job" in lab_js


def test_09_real_60s_90s_and_180s_production_and_mixed_engine_failover(tmp_path, monkeypatch):
    """60 sn, 90 sn gerçek MP4 uçtan uca üretim + 180 sn planlama + karışık çözünürlük (-c:v copy) doğrulaması."""
    import hyperframes_motor as hfm
    import ai_video_montaj as avm

    src = tmp_path / "hero.png"
    Image.new("RGB", (640, 360), (20, 80, 140)).save(src)

    # 1. 180 sn (3 dk) planlama testi → 24 eşit ritimli segment
    beats_180 = hfm._plan_i2v_beats(
        prompt="karakter 3 dakika boyunca yürüyerek şehri geziyor",
        duration_sec=180.0,
        camera_motion="pan_right",
        src=src,
        end_image_path=None,
        scene_beats=None,
        max_seg_dur=8.0,
        playback_speed=1.0,
        constant_pace=True,
    )
    assert len(beats_180) == 24
    assert abs(sum(b["target_output_sec"] for b in beats_180) - 180.0) < 0.5

    # 2. 60 sn ve 90 sn gerçek FFmpeg H.264 MP4 uçtan uca üretim (GOP taşması sıfır, -c:v copy)
    ff = hfm._ffmpeg_bin()
    base_seg_8s = tmp_path / "base_8s.mp4"
    r_gen = subprocess.run(
        [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "testsrc2=size=320x180:rate=16:duration=8.0",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(base_seg_8s)],
        capture_output=True, text=True, timeout=45,
    )
    assert r_gen.returncode == 0

    class _FakeClient:
        def __init__(self, space_id, token=None, verbose=False):
            self.space_id = space_id
            self.calls = 0

        def predict(self, **kwargs):
            self.calls += 1
            out_c = tmp_path / f"gradio_{self.calls}_{id(self)}.mp4"
            shutil.copy2(base_seg_8s, out_c)
            return str(out_c)

    fake_gradio = types.SimpleNamespace(Client=_FakeClient, handle_file=lambda p: p)
    monkeypatch.setitem(sys.modules, "gradio_client", fake_gradio)
    monkeypatch.setenv("HF_TOKEN", "hf_test_dummy_token")
    monkeypatch.setattr(avm, "_hf_token", lambda: "hf_test_dummy_token")

    prog_events = []
    out_60 = tmp_path / "prod_60s.mp4"
    res_60 = hfm.cloud_real_i2v_animate(
        src, out_60, prompt="karakter sabit hızla yürüyor", aspect_ratio="16:9",
        duration_sec=60.0, playback_speed=1.0, pace_mode="constant",
        progress_cb=lambda pct, msg: prog_events.append((pct, msg)),
    )
    assert res_60["ok"] is True
    assert res_60["segments"] == 8
    assert 59.0 <= res_60["duration_sec"] <= 61.0, f"60 sn hedeften saptı: {res_60['duration_sec']}"
    assert len(prog_events) >= 8

    out_90 = tmp_path / "prod_90s.mp4"
    res_90 = hfm.cloud_real_i2v_animate(
        src, out_90, prompt="karakter 90 sn boyunca sabit hızla yürüyor", aspect_ratio="16:9",
        duration_sec=90.0, playback_speed=1.0, pace_mode="constant",
    )
    assert res_90["ok"] is True
    assert res_90["segments"] == 12
    assert 88.5 <= res_90["duration_sec"] <= 91.5, f"90 sn hedeften saptı: {res_90['duration_sec']}"

    # 3. Farklı çözünürlükte 2 klip (wan22↔ltx karışımı) stream-copy ile hatasız birleşir
    seg_a = tmp_path / "mix_a.mp4"
    seg_b = tmp_path / "mix_b.mp4"
    _make_sample_mp4(seg_a, w=320, h=180, dur=2.0)
    _make_sample_mp4(seg_b, w=256, h=144, dur=2.0)
    out_mix = tmp_path / "mix_out.mp4"
    assert hfm._concat_mp4_segments([seg_a, seg_b], out_mix, target_duration=3.5, out_size=(640, 360))
    mix_d = hfm._probe_mp4_duration(out_mix)
    assert 3.2 <= mix_d <= 3.7, f"Karışık motor hedef süre kaydı: {mix_d}"

    # 4. lab.html 90/120/180 sn seçenekleri ve lab.js sıkıştırma + retry mevcut
    lab_html = (ROOT / "static" / "lab.html").read_text(encoding="utf-8")
    lab_js = (ROOT / "static" / "lab.js").read_text(encoding="utf-8")
    assert 'value="90"' in lab_html and 'value="120"' in lab_html and 'value="180"' in lab_html
    assert "_compressImageFileToDataUrl" in lab_js and "_authFetchWithRetry" in lab_js


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_10_honest_model_routing_mac_local_and_gpu_never_hit_zerogpu(authed_client, tmp_path, monkeypatch):
    """[YEREL] ve [GPU] modelleri ASLA gizlice HuggingFace ZeroGPU'ya düşmez; Mac yerel işçi köprü sırrıyla claim+upload yapar."""
    import hyperframes_motor as hf

    client, headers, main_mod = authed_client
    monkeypatch.setenv("BRIDGE_SECRET", "test_bridge_secret_xyz987")

    zerogpu_calls = {"n": 0}

    def _forbidden_zerogpu(*a, **kw):
        zerogpu_calls["n"] += 1
        raise AssertionError("ZeroGPU çağrılmamalıydı!")

    monkeypatch.setattr(hf, "cloud_real_i2v_animate", _forbidden_zerogpu)

    # 1. [YEREL] ltx-2.5-mlx → mac_local kuyruğu (ZeroGPU = 0 çağrı!)
    r_ltx = client.post("/api/studio/video/generate", json={
        "workflow": "image_then_i2v",
        "execution_mode": "real_i2v",
        "aspect_ratio": "9:16",
        "duration": 60,
        "i2v_model": "ltx-2.5-mlx",
        "voice": "none",
        "prompt": "Büyülü antik kütüphanede parlayan minik 3D robot",
    }, headers=headers)
    assert r_ltx.status_code == 200, r_ltx.text
    t_ltx = r_ltx.json()["task"]
    assert t_ltx["render_target"] == "mac_local"
    assert t_ltx["execution_backend"] == "mac_local"
    assert t_ltx["gpu_kuyruk"] is True
    assert zerogpu_calls["n"] == 0

    # 2. [YEREL] wan2.2-ti2v-5b → mac_local kuyruğu (ZeroGPU = 0 çağrı!)
    r_wan5 = client.post("/api/studio/video/generate", json={
        "workflow": "image_then_i2v",
        "execution_mode": "real_i2v",
        "aspect_ratio": "9:16",
        "duration": 60,
        "i2v_model": "wan2.2-ti2v-5b",
        "voice": "none",
        "prompt": "Antik kütüphanede meraklı baykuş",
    }, headers=headers)
    assert r_wan5.status_code == 200
    t_wan5 = r_wan5.json()["task"]
    assert t_wan5["render_target"] == "mac_local"
    assert t_wan5["gpu_kuyruk"] is True
    assert zerogpu_calls["n"] == 0

    # 3. [GPU] wan2.1-i2v-14b → kaggle_32gb kuyruğu (ZeroGPU = 0 çağrı!)
    r_gpu = client.post("/api/studio/video/generate", json={
        "workflow": "image_then_i2v",
        "execution_mode": "real_i2v",
        "aspect_ratio": "9:16",
        "duration": 60,
        "i2v_model": "wan2.1-i2v-14b",
        "voice": "none",
        "prompt": "Sinematik şövalye yürüyüşü",
    }, headers=headers)
    assert r_gpu.status_code == 200
    t_gpu = r_gpu.json()["task"]
    assert t_gpu["render_target"] == "kaggle_32gb"
    assert t_gpu["execution_backend"] == "gpu_worker"
    assert t_gpu["gpu_kuyruk"] is True
    assert zerogpu_calls["n"] == 0

    # 4. Kaggle CUDA işçisi (hedefsiz) mac_local işini ÇALMAMALI, yalnızca wan2.1-i2v-14b işini almalı!
    w_headers = {"X-Worker-Key": main_mod.get_worker_key()}
    c_kag = client.get("/api/worker/claim?worker_id=kaggle_t4_1", headers=w_headers).json()
    assert c_kag["job"] is not None
    assert c_kag["job"]["job_id"] == t_gpu["job_id"]

    # 5. Mac Yerel İşçisi X-Fabrika-Bridge-Secret ile heartbeat + target=mac_local claim + progress + upload yapabilmeli!
    mac_headers = {"X-Fabrika-Bridge-Secret": "test_bridge_secret_xyz987"}
    hb = client.post("/api/worker/heartbeat", json={
        "worker_id": "mac_m1_pro",
        "worker_type": "mac_local",
        "gpu_name": "Apple M1 Pro (32 GB)",
        "vram_gb": 32.0,
        "status": "idle",
    }, headers=mac_headers)
    assert hb.status_code == 200

    st = client.get("/api/gpu/cluster/status", headers=headers).json()["status"]
    assert st["mac_local_connected"] is True
    assert st["mac_workers_count"] == 1

    c_mac = client.get("/api/worker/claim?worker_id=mac_m1_pro&target=mac_local", headers=mac_headers).json()
    assert c_mac["job"] is not None
    assert c_mac["job"]["job_id"] == t_ltx["job_id"]
    assert "Mac Yerel" in c_mac["job"]["status"]

    pr = client.post("/api/worker/progress", json={
        "job_id": t_ltx["job_id"],
        "progress_pct": 55,
        "stage": "🍎 Mac M1 Pro · Sahne 4/8 üretiliyor…",
    }, headers=mac_headers)
    assert pr.status_code == 200

    sample_mp4 = tmp_path / "mac_done.mp4"
    _make_sample_mp4(sample_mp4, w=448, h=768, dur=2.0)
    with sample_mp4.open("rb") as fh:
        up = client.post(
            "/api/worker/upload",
            data={"job_id": t_ltx["job_id"], "media_type": "video", "engine_label": "🍎 LTX-2.5 MLX [Mac Yerel]"},
            files={"file": (f"{t_ltx['job_id']}.mp4", fh, "video/mp4")},
            headers=mac_headers,
        )
    assert up.status_code == 200, up.text
    j_done = client.get(f"/api/lab/job/{t_ltx['job_id']}", headers=headers).json()["job"]
    assert j_done["output_url"] is not None
    assert j_done["video_difuzyonu"] is True and j_done["simulasyon"] is False
    assert "Mac Yerel" in j_done["status"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg kurulu değil")
def test_11_hf_token_waterfall_midchain_rotation_and_panel_config(authed_client, tmp_path, monkeypatch):
    """Çoklu HF_TOKEN şelalesi panelden kaydedilir, 1. hesap ZeroGPU kotası dolunca otomatik 2. hesaba geçer."""
    import api_waterfall as aw
    import hyperframes_motor as hfm

    client, headers, main_mod = authed_client
    aw.reset_all_health()
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGINGFACE_TOKEN", raising=False)
    monkeypatch.setattr(main_mod, "get_secret_from_env", lambda _k: None)

    # 1. Panel üzerinden 2 adet HF_TOKEN kaydet (0600) ve şelale özetinde ham anahtar sızmadığını doğrula
    r_cfg = client.post(
        "/api/music/config",
        json={"HF_TOKEN": "hf_depleted_secret_1\nhf_healthy_secret_2", "append": False},
        headers=headers,
    )
    assert r_cfg.status_code == 200, r_cfg.text
    wf = r_cfg.json()["waterfall"]["providers"]["HF_TOKEN"]
    assert wf["total_keys"] == 2 and wf["healthy_keys"] == 2
    assert "hf_depleted_secret_1" not in r_cfg.text and "hf_healthy_secret_2" not in r_cfg.text

    src = tmp_path / "wf_start.png"
    Image.new("RGB", (640, 360), (40, 120, 180)).save(src)

    tried_tokens = []

    class _RotatingFakeClient:
        def __init__(self, space_id, token=None, verbose=False):
            self.space_id = space_id
            self.token = token

        def predict(self, **kwargs):
            tried_tokens.append((self.space_id, self.token))
            if self.token == "hf_depleted_secret_1":
                raise RuntimeError(
                    "AppError: You have exceeded your free ZeroGPU quota (80s requested vs. 23s left). Try again in 8:24:20."
                )
            seg = tmp_path / f"rot_{len(tried_tokens)}.mp4"
            _make_sample_mp4(seg, w=320, h=180, dur=float(kwargs.get("duration_seconds") or 4.0))
            return ({"video": str(seg)}, str(seg), 42)

    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(Client=_RotatingFakeClient, handle_file=lambda p: p))

    out_mp4 = tmp_path / "waterfall_ok.mp4"
    res = hfm.cloud_real_i2v_animate(
        src, out_mp4, prompt="karakter sabit hızla yürüyor",
        aspect_ratio="16:9", duration_sec=14.0, data_dir=main_mod.DATA_DIR,
    )
    assert res["ok"] is True, res
    assert res["segments"] == 2
    assert res["used_hf_accounts"] == ["panel#2"]
    # 1. token sadece 1 kez denenip soğumaya alınmalı, 2. segment doğrudan 2. tokene gitmeli!
    depleted_hits = [t for _, t in tried_tokens if t == "hf_depleted_secret_1"]
    healthy_hits = [t for _, t in tried_tokens if t == "hf_healthy_secret_2"]
    assert len(depleted_hits) == 1
    assert len(healthy_hits) == 2

    # 2. Tüm hesaplar ZeroGPU kotasına takılırsa quota_exhausted=True ve dürüst mesaj dönmeli
    aw.reset_all_health()

    class _AllDepletedClient:
        def __init__(self, space_id, token=None, verbose=False):
            self.token = token

        def predict(self, **kwargs):
            raise RuntimeError("AppError: You have exceeded your free ZeroGPU quota (80s requested vs. 3s left).")

    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(Client=_AllDepletedClient, handle_file=lambda p: p))
    res_fail = hfm.cloud_real_i2v_animate(
        src, tmp_path / "fail.mp4", prompt="test", aspect_ratio="16:9", duration_sec=5.0, data_dir=main_mod.DATA_DIR
    )
    assert res_fail["ok"] is False
    assert res_fail["quota_exhausted"] is True
    assert res_fail["tried_hf_accounts"] == 2
    assert "YEREL" in res_fail["error"] or "HF_TOKEN" in res_fail["error"]
    aw.reset_all_health()


def test_12_mac_worker_dry_check_and_ui_waterfall_controls():
    """mac_video_worker --dry-check temiz çalışır; lab.html/lab.js/admin_portal.js sözdizimi ve yeni kontroller eksiksiz."""
    lab_html = (ROOT / "static" / "lab.html").read_text(encoding="utf-8")
    lab_js = (ROOT / "static" / "lab.js").read_text(encoding="utf-8")
    admin_js = (ROOT / "static" / "admin_portal.js").read_text(encoding="utf-8")

    assert "videoModelRouteHint" in lab_html
    assert "musicKeyHfToken" in lab_html
    assert "switchModelAndRetry" in lab_js and "openHfWaterfallPanel" in lab_js and "updateVideoModelRouteHint" in lab_js
    assert "HF_TOKEN: 'musicKeyHfToken'" in admin_js

    if shutil.which("node"):
        for js_file in ("lab.js", "admin_portal.js"):
            chk = subprocess.run(["node", "--check", str(ROOT / "static" / js_file)], capture_output=True, text=True, timeout=15)
            assert chk.returncode == 0, f"{js_file} sözdizimi hatası: {chk.stderr}"

    chk_w = subprocess.run(
        [sys.executable, str(ROOT / "mac_video_worker.py"), "--dry-check"],
        capture_output=True, text=True, timeout=15,
    )
    assert chk_w.returncode == 0, chk_w.stderr
    assert "Donanım" in chk_w.stdout




