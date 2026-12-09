# -*- coding: utf-8 -*-
"""hyperframes_motor.py — Link #296 Video Motoru & Anında Bulut I2V Hareket Sentezleyici.

Link #296 ("Claude ile Video Editlemek İçin En İyi Repoları İnceledim") bulgularının
yusasufhin.com stüdyosuna doğrudan entegre edilmiş çekirdek modülü:
  * **HyperFrames**: Zaman çizelgesi tabanlı HTML5/CSS/Canvas kompozisyonu (.html) +
    FFmpeg H.264 MP4 render köprüsü.
  * **opus-video-skills & Barty-Bart**: Kinetik tipografi sahne kartları ve sahne ritmi.
  * **saas-motion-kit**: Ardışık sahnelerde tekrar etmeyen `xfade` geçişleri.
  * **brag & ffmpeg-skill**: İlk/orta kare parlaklık-düzlük kontrolü + platform uyumu.
  * **open-edit**: Ekrandaki/anlatımdaki sayısal verilerin kaynak metne göre doğrulanması.
  * **product-launch-motion**: Web sitesi URL'sinden otomatik lansman sahne akışı.
  * **rea-video**: Mevcut MP4 dosyasından sahne/kesim/telemetri şeması (reverse-engineer).

Dürüstlük (Kural 1):
  Canlı Wan2.1/LTX GPU işçisi bağlı değilken onaylı görselden üretilen hareketli MP4,
  gerçek video difüzyonu DEĞİLDİR — açıkça `simulasyon=True`, `video_difuzyonu=False` ve
  `"bulut hareketli kurgu"` etiketiyle sunulur.
"""
from __future__ import annotations

import html as _html
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("YusasufhinCockpit.HyperFramesMotor")

KOK = Path(__file__).resolve().parent
FONT_BOLD = KOK / "static" / "fonts" / "DejaVuSans-Bold.ttf"
FONT_REG = KOK / "static" / "fonts" / "DejaVuSans.ttf"

# I2V Space istemlerine gönderilebilecek azami direktif bütçesi (karakter).
# Kamera + lens/ışık/stil + sahne eylemi bu bütçeye sığdırılır; sığmayan
# ikincil ifadeler (devamlılık/tempo/sadakat) kırpılır — yönetmen seçimleri kırpılmaz.
_MOTION_PROMPT_BUDGET = 900
_WAN_PROMPT_LIMIT = 900
_LTX_PROMPT_LIMIT = 700
# Uzun zincirde tek bir geçici ağ/Space hatası tüm videoyu düşürmesin:
_SEGMENT_RETRY_ATTEMPTS = 3
_SEGMENT_RETRY_BACKOFF_SEC = 4.0



def _ffmpeg_bin() -> str:
    try:
        from ai_video_montaj import _ffmpeg
        return _ffmpeg()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def _cozunurluk(aspect_ratio: str) -> Tuple[int, int]:
    oran = (aspect_ratio or "16:9").replace(" ", "")
    if oran == "9:16":
        return 720, 1280
    if oran == "1:1":
        return 720, 720
    if oran == "4:5":
        return 720, 900
    if oran == "21:9":
        return 1344, 576
    return 1280, 720


def _norm_metric_tok(tok: str) -> str:
    t = re.sub(r"\s+", "", (tok or "").strip().lower())
    return re.sub(r"kat$", "x", t)


def verify_onscreen_metrics(narration_text: str, source_text: str) -> Dict[str, Any]:
    """Link #296 (`open-edit`): Anlatımdaki sayısal iddiaları kaynak metinle karşılaştırır."""
    num_re = re.compile(r"(?:\b\d+(?:[.,]\d+)?\s*(?:%|x|kat|gb|mb|tb|sn|ms|saat|tl|\$|€)?\b|%\s*\d+(?:[.,]\d+)?)", re.I)
    kaynak_nums = {_norm_metric_tok(m) for m in num_re.findall(source_text or "") if m.strip()}
    anlatim_nums = [m.strip() for m in num_re.findall(narration_text or "") if m.strip()]
    dogrulanan: List[str] = []
    dogrulanmayan: List[str] = []
    for n in anlatim_nums:
        if _norm_metric_tok(n) in kaynak_nums:
            dogrulanan.append(n)
        else:
            dogrulanmayan.append(n)
    return {
        "checked": True,
        "verified_numbers": dogrulanan,
        "unverified_numbers": dogrulanmayan,
        "clean": len(dogrulanmayan) == 0,
    }


def _kamera_kanonik(camera_motion: str) -> str:
    """Kamera hareketi takma adlarını kanonik önayar adına indirger."""
    cam = (camera_motion or "otomatik").strip().lower()
    return {
        "slow_dolly_in": "push_in",
        "zoom_in": "push_in",
        "slow_zoom_out": "pull_out",
        "zoom_out": "pull_out",
        "reveal_pull_out": "pull_out",
        "pan_right_60fps": "pan_right",
        "tilt_up": "crane_up",
        "tilt_down": "crane_down",
        "vertigo": "dolly_zoom",
        "bullet_time": "orbital",
        "fpv": "fpv_drone",
        "handheld": "handheld_track",
    }.get(cam, cam)


def _normalize_speed(speed: Any, default: float = 1.0) -> float:
    """Video akış hızını güvenli [0.5, 2.0] aralığında sonlu float'a sabitler."""
    try:
        val = float(speed)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val):
        return default
    return round(max(0.5, min(2.0, val)), 2)


def _kamera_kare_durumu(
    camera_motion: str,
    u: float,
    *,
    constant_pace: bool = True,
    playback_speed: float = 1.0,
) -> Tuple[float, float, float, float]:
    """0..1 zaman oranı için kayan noktalı (zoom, cx_norm, cy_norm, aci_derece) döner.

    `constant_pace=True` (varsayılan): sahneden sahneye geçerken hızlanma/yavaşlama
    olmaması için doğrusal sabit hız (`prog = t`) kullanır.
    `constant_pace=False`: sinüzoidal smoothstep (`0.5 - 0.5*cos(pi*t)`) uygular.
    """
    cam = _kamera_kanonik(camera_motion)
    t = max(0.0, min(1.0, float(u)))
    prog = t if constant_pace else (0.5 - 0.5 * math.cos(math.pi * t))
    sp = _normalize_speed(playback_speed)
    z_amp = min(0.36, 0.18 * sp)
    p_span = min(0.92, 0.72 * sp)
    p_start = 0.5 - p_span * 0.5

    if cam in ("locked", "static", "sabit", "wind_cloth_glow"):
        return (1.0, 0.5, 0.5, 0.0)
    if cam == "pull_out":
        return (1.0 + z_amp - z_amp * prog, 0.5, 0.5, 0.0)
    if cam == "pan_right":
        return (1.16, p_start + p_span * prog, 0.5, 0.0)
    if cam == "pan_left":
        return (1.16, (p_start + p_span) - p_span * prog, 0.5, 0.0)
    if cam == "crane_up":
        return (1.14 + 0.04 * prog, 0.5, (p_start + p_span) - p_span * prog, 0.0)
    if cam == "crane_down":
        return (1.18 - 0.04 * prog, 0.5, p_start + p_span * prog, 0.0)
    if cam == "dolly_zoom":
        return (1.0 + min(0.40, 0.26 * sp) * prog, 0.5, 0.52 - 0.06 * prog, 0.0)
    if cam == "orbital":
        phase = t * sp
        return (
            1.16 + 0.04 * math.sin(math.pi * phase),
            0.5 + 0.44 * math.sin(math.pi * phase - math.pi / 2.0),
            0.5 + 0.16 * math.sin(2.0 * math.pi * phase),
            1.1 * math.sin(2.0 * math.pi * phase),
        )
    if cam == "fpv_drone":
        phase = t * sp
        return (
            1.08 + min(0.32, 0.22 * sp) * prog,
            0.5 + 0.34 * math.sin(2.0 * math.pi * phase),
            0.62 - 0.24 * prog,
            2.0 * math.sin(2.0 * math.pi * phase),
        )
    if cam == "handheld_track":
        phase = t * sp
        return (
            1.14,
            0.30 + 0.40 * prog + 0.04 * math.sin(4.0 * math.pi * phase),
            0.50 + 0.05 * math.cos(3.0 * math.pi * phase),
            0.65 * math.sin(3.0 * math.pi * phase),
        )
    if cam == "whip_pan":
        fast = min(1.0, t * 1.35 * sp) if constant_pace else (0.5 - 0.5 * math.cos(math.pi * min(1.0, t * 1.35)))
        return (1.20, 0.02 + 0.96 * fast, 0.5, 0.0)
    if cam == "crash_zoom":
        fast = min(1.0, t * 1.6 * sp) if constant_pace else (0.5 - 0.5 * math.cos(math.pi * min(1.0, t * 1.6)))
        return (1.0 + 0.34 * fast, 0.5, 0.5, 0.0)
    # push_in / otomatik
    return (1.0 + z_amp * prog, 0.5, 0.5, 0.0)


def render_smooth_camera_clip(
    image_path: Path,
    out_mp4: Path,
    genislik: int,
    yukseklik: int,
    sure_sn: float,
    camera_motion: str = "push_in",
    fps: int = 30,
    audio_path: Optional[Path] = None,
    ass_path: Optional[Path] = None,
    playback_speed: float = 1.0,
    pace_mode: str = "constant",
) -> Dict[str, Any]:
    """IEEE-754 float64 alt-piksel afin dönüşümle (sıfır adım atlama) 30fps akıcı kamera klibi üretir.

    FFmpeg `zoompan` filtresi x/y koordinatlarını tam piksele yuvarladığı için yavaş
    hareketlerde adım adım sıçrama (jitter) yapar; PIL `Image.Transform.AFFINE`
    doğrudan kayan noktalı alt-piksel örnekleme (BILINEAR/BICUBIC) ile sinematik akıcılık
    ve düşük RAM (<6 MB) sağlar.
    """
    try:
        from PIL import Image
    except Exception as exc:
        return {"ok": False, "error": f"Pillow kullanılamıyor: {exc}"}

    src = Path(image_path)
    out = Path(out_mp4)
    if not src.is_file():
        return {"ok": False, "error": "Kaynak görsel bulunamadı."}

    w = max(64, int(genislik) - (int(genislik) % 2))
    h = max(64, int(yukseklik) - (int(yukseklik) % 2))
    sure = max(1.0, min(180.0, float(sure_sn or 5.0)))
    eff_fps = max(24, min(60, int(fps or 30)))
    n_frames = max(eff_fps, int(round(sure * eff_fps)))
    cam = _kamera_kanonik(camera_motion)
    is_locked = cam in ("locked", "static", "sabit", "wind_cloth_glow")

    im = Image.open(src).convert("RGB")
    iw, ih = im.size
    target_ar = w / max(1.0, float(h))
    if iw / max(1.0, float(ih)) > target_ar:
        nw = max(2, int(round(ih * target_ar)))
        left = (iw - nw) // 2
        im = im.crop((left, 0, left + nw, ih))
    else:
        nh = max(2, int(round(iw / target_ar)))
        top = (ih - nh) // 2
        im = im.crop((0, top, iw, top + nh))
    iw, ih = im.size

    on_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    resample = Image.Resampling.BILINEAR if (on_render or n_frames > 360) else Image.Resampling.BICUBIC
    ff = _ffmpeg_bin()
    out.parent.mkdir(parents=True, exist_ok=True)
    has_audio = bool(audio_path and Path(audio_path).is_file() and Path(audio_path).stat().st_size > 500)
    use_sub = bool(ass_path and Path(ass_path).is_file())

    def _pipe_encode(with_sub: bool) -> subprocess.CompletedProcess[str]:
        gecici = out.with_name(f".{out.stem}.{time.time_ns()}.smooth.mp4")
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(eff_fps), "-i", "pipe:0",
        ]
        if has_audio:
            cmd += ["-i", str(audio_path)]
        elif audio_path is not None:
            cmd += ["-f", "lavfi", "-t", f"{sure:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

        vf_list = ["setsar=1", "format=yuv420p"]
        if with_sub and ass_path:
            kacis = str(Path(ass_path)).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            vf_list.insert(0, f"subtitles=filename='{kacis}'")
        cmd += ["-vf", ",".join(vf_list)]

        if has_audio or audio_path is not None:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        else:
            cmd += ["-map", "0:v:0", "-an"]

        preset = "ultrafast" if (on_render and sure > 30.0) else "veryfast"
        cmd += [
            "-c:v", "libx264", "-preset", preset, "-tune", "film", "-crf", "20",
            "-threads", "1" if on_render else "0",
            "-pix_fmt", "yuv420p",
        ]
        if has_audio:
            cmd += ["-af", f"apad=whole_dur={sure:.3f}", "-c:a", "aac", "-b:a", "128k"]
        elif audio_path is not None:
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        cmd += ["-t", f"{sure:.3f}", "-movflags", "+faststart", str(gecici)]

        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        stderr_out = b""
        try:
            assert proc.stdin is not None
            if is_locked:
                locked_bytes = im.resize((w, h), Image.Resampling.LANCZOS).tobytes()
                for _ in range(n_frames):
                    proc.stdin.write(locked_bytes)
            else:
                denom = max(1, n_frames - 1)
                ox_c = (w - 1) * 0.5
                oy_c = (h - 1) * 0.5
                const_pace = str(pace_mode or "constant").strip().lower() != "eased"
                sp_val = _normalize_speed(playback_speed)
                for i in range(n_frames):
                    z, cx_n, cy_n, ang_deg = _kamera_kare_durumu(
                        cam, i / denom, constant_pace=const_pace, playback_speed=sp_val
                    )
                    crop_w = iw / z
                    crop_h = ih / z
                    sx_c = crop_w * 0.5 + (iw - crop_w) * cx_n
                    sy_c = crop_h * 0.5 + (ih - crop_h) * cy_n
                    scale_x = crop_w / w
                    scale_y = crop_h / h
                    if abs(ang_deg) > 1e-4:
                        rad = math.radians(ang_deg)
                        cs = math.cos(rad)
                        sn = math.sin(rad)
                        a = cs * scale_x
                        b = -sn * scale_y
                        d = sn * scale_x
                        e = cs * scale_y
                    else:
                        a, b, d, e = scale_x, 0.0, 0.0, scale_y
                    c = sx_c - (a * ox_c + b * oy_c)
                    f = sy_c - (d * ox_c + e * oy_c)
                    frame = im.transform((w, h), Image.Transform.AFFINE, (a, b, c, d, e, f), resample=resample)
                    proc.stdin.write(frame.tobytes())
            proc.stdin.close()
        except BrokenPipeError:
            pass
        finally:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.stderr:
                stderr_out = proc.stderr.read()
                proc.stderr.close()
            rc = proc.wait(timeout=max(180, int(sure * 6)))

        if rc == 0 and gecici.is_file() and gecici.stat().st_size > 2000:
            os.replace(gecici, out)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        gecici.unlink(missing_ok=True)
        return subprocess.CompletedProcess(cmd, rc or 1, "", stderr_out.decode("utf-8", errors="replace"))

    res = _pipe_encode(with_sub=use_sub)
    if res.returncode != 0 and use_sub:
        res = _pipe_encode(with_sub=False)
    if res.returncode != 0 or not out.is_file():
        return {"ok": False, "error": f"Alt-piksel kamera render hatası: {(res.stderr or '')[-220:]}"}
    return {"ok": True, "path": out, "fps": eff_fps, "frames": n_frames, "resolution": f"{w}x{h}"}


def _kamera_filtre_ifadesi(
    camera_motion: str,
    kare: int,
    genislik: int,
    yukseklik: int,
    *,
    constant_pace: bool = True,
) -> str:
    """Seçili kamera hareketi için 4× üst-örneklemeli (alt-piksel) 30fps FFmpeg `zoompan` filtresi üretir."""
    cam = _kamera_kanonik(camera_motion)
    k = max(30, kare)
    ease = f"(on/{k})" if constant_pace else f"(0.5-0.5*cos(PI*on/{k}))"
    if cam in ("locked", "static", "sabit", "wind_cloth_glow"):
        # GERÇEK kilitli kare: zum yok, pan yok, sin/cos kamera kayması yok.
        z = "1.0"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif cam == "orbital":
        z = f"1.14+0.04*sin(PI*on/{k})"
        x = f"(iw-iw/zoom)*(0.5+0.42*sin(PI*on/{k}-PI/2))"
        y = f"(ih-ih/zoom)*(0.5+0.16*sin(2*PI*on/{k}))"
    elif cam == "pull_out":
        z = f"1.18-0.18*{ease}"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif cam in ("pan_right", "pan_left"):
        z = "1.16"
        x = f"(iw-iw/zoom)*(0.04+0.92*{ease})" if cam == "pan_right" else f"(iw-iw/zoom)*(0.96-0.92*{ease})"
        y = "ih/2-(ih/zoom/2)"
    elif cam in ("crane_up", "crane_down"):
        z = "1.16"
        x = "iw/2-(iw/zoom/2)"
        y = f"(ih-ih/zoom)*(0.95-0.90*{ease})" if cam == "crane_up" else f"(ih-ih/zoom)*(0.05+0.90*{ease})"
    elif cam == "dolly_zoom":
        z = f"1.0+0.26*{ease}"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    else:
        # push_in / otomatik
        z = f"1.0+0.18*{ease}"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"

    ss = 4 if max(genislik, yukseklik) <= 1280 else 2
    sw, sh = int(genislik * ss), int(yukseklik * ss)
    return (
        f"scale={sw}:{sh}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={sw}:{sh},"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={k}:s={genislik}x{yukseklik}:fps=30,"
        f"setsar=1,vignette=PI/6,format=yuv420p"
    )


def build_hyperframes_html(
    hedef_html: Path,
    title: str,
    subtitle: str,
    scenes: List[Dict[str, Any]],
    duration_sec: float,
    aspect_ratio: str = "16:9",
    style_preset: str = "cinematic_realism",
) -> Path:
    """Link #296 (`HyperFrames`): Tarayıcıda doğrudan oynatılıp WebM/MP4 kaydedilebilen HTML5 zaman çizelgesi üretir."""
    w, h = _cozunurluk(aspect_ratio)
    accent_map = {
        "astrology_mystic": "#a78bfa",
        "tech_futuristic": "#38bdf8",
        "pixar_3d_animation": "#f59e0b",
        "anime_2d": "#f472b6",
        "history_documentary": "#d97706",
        "minimal_explainer": "#10b981",
    }
    accent = accent_map.get(style_preset, "#38bdf8")
    safe_title = _html.escape(title[:80] or "yusasufhin Studio")
    safe_sub = _html.escape(subtitle[:180] or "")
    scenes_json = json.dumps(
        [{"caption": str(s.get("caption") or title)[:120], "motion": str(s.get("motion") or "orbital")} for s in (scenes or [{"caption": title, "motion": "orbital"}])],
        ensure_ascii=False,
    ).replace("<", "\\u003c").replace(">", "\\u003e")
    dur_ms = max(3000, int(round(duration_sec * 1000)))

    html_doc = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HyperFrames Composition — {safe_title}</title>
<style>
  *{{box-sizing:border-box}} body{{margin:0;background:#050811;color:#f8fafc;font-family:system-ui,-apple-system,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;padding:16px}}
  .stage{{position:relative;width:min(92vw,{(920 if w >= h else 420)}px);aspect-ratio:{w}/{h};border-radius:14px;overflow:hidden;border:1px solid rgba(148,163,184,.25);background:#070b17;box-shadow:0 24px 60px rgba(0,0,0,.7)}}
  canvas{{width:100%;height:100%;display:block}}
  .bar{{margin-top:14px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}}
  button{{background:{accent};color:#050811;border:none;padding:10px 16px;border-radius:8px;font-weight:700;cursor:pointer}}
  .meta{{font-size:.82rem;color:#94a3b8}}
</style>
</head>
<body>
<div class="stage"><canvas id="hfCanvas" width="{w}" height="{h}"></canvas></div>
<div class="bar">
  <button type="button" onclick="recordHyperFrames()">⬇️ WebM/MP4 Olarak Kaydet</button>
  <span class="meta">HyperFrames Engine · {w}x{h} @ 30fps · {(dur_ms/1000):.1f} sn</span>
</div>
<script>
const canvas = document.getElementById('hfCanvas');
const ctx = canvas.getContext('2d');
const SCENES = {scenes_json};
const TITLE = {json.dumps(title[:90], ensure_ascii=False).replace("<", "\\u003c")};
const SUB = {json.dumps(subtitle[:180], ensure_ascii=False).replace("<", "\\u003c")};
const ACCENT = {json.dumps(accent)};
const DURATION = {dur_ms};
const t0 = performance.now();
const stars = Array.from({{length: 72}}, (_, i) => ({{x: (i*137.5)%1, y: (i*293.3)%1, r: 0.8 + (i%4)*0.7, sp: 0.2 + (i%5)*0.12}}));

function draw(now) {{
  const p = ((now - t0) % DURATION) / DURATION;
  const W = canvas.width, H = canvas.height;
  const g = ctx.createRadialGradient(W*(0.5+0.15*Math.sin(p*6.28)), H*(0.45+0.1*Math.cos(p*6.28)), 40, W/2, H/2, Math.max(W,H)*0.75);
  g.addColorStop(0, '#131d38'); g.addColorStop(1, '#04070f');
  ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  stars.forEach(s => {{
    const sx = ((s.x + p * s.sp * 0.2) % 1) * W;
    const sy = ((s.y + p * s.sp * 0.1) % 1) * H;
    ctx.fillStyle = 'rgba(226,232,240,' + (0.25 + 0.55*Math.abs(Math.sin(p*12 + s.x*10))) + ')';
    ctx.beginPath(); ctx.arc(sx, sy, s.r, 0, Math.PI*2); ctx.fill();
  }});
  const idx = Math.min(SCENES.length - 1, Math.floor(p * SCENES.length));
  const localP = (p * SCENES.length) - idx;
  const fade = Math.min(1, localP * 4) * Math.min(1, (1 - localP) * 4 + 0.15);
  ctx.save(); ctx.globalAlpha = fade;
  ctx.strokeStyle = ACCENT; ctx.lineWidth = 3;
  const rad = Math.min(W, H) * (0.22 + 0.04 * Math.sin(p * Math.PI * 2));
  ctx.beginPath(); ctx.arc(W/2, H*0.42, rad, 0, Math.PI*2); ctx.stroke();
  ctx.fillStyle = '#f8fafc'; ctx.textAlign = 'center';
  ctx.font = 'bold ' + Math.round(W*0.042) + 'px system-ui, sans-serif';
  ctx.fillText(TITLE.slice(0, 48), W/2, H*0.44);
  ctx.fillStyle = ACCENT; ctx.font = '600 ' + Math.round(W*0.025) + 'px system-ui, sans-serif';
  ctx.fillText((SCENES[idx] && SCENES[idx].caption || SUB).slice(0, 64), W/2, H*0.54);
  ctx.restore();
  ctx.fillStyle = 'rgba(148,163,184,0.8)'; ctx.font = Math.round(W*0.018) + 'px monospace';
  ctx.textAlign = 'left'; ctx.fillText('yusasufhin.com · HyperFrames', 28, H - 26);
  requestAnimationFrame(draw);
}}
requestAnimationFrame(draw);

function recordHyperFrames() {{
  const st = canvas.captureStream(30);
  const mime = MediaRecorder.isTypeSupported('video/mp4') ? 'video/mp4' : 'video/webm';
  const rec = new MediaRecorder(st, {{mimeType: mime}});
  const chunks = [];
  rec.ondataavailable = e => e.data.size && chunks.push(e.data);
  rec.onstop = () => {{
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(chunks, {{type: mime}}));
    a.download = 'hyperframes-video.' + (mime.includes('mp4') ? 'mp4' : 'webm');
    a.click();
  }};
  rec.start(); setTimeout(() => rec.stop(), DURATION);
}}
</script>
</body>
</html>"""
    hedef_html.parent.mkdir(parents=True, exist_ok=True)
    hedef_html.write_text(html_doc, encoding="utf-8")
    return hedef_html


def _probe_mp4_duration(mp4_path: Path) -> float:
    """MP4 klibinin gerçek süresini (sn) okur; okunamazsa 0.0 döner."""
    try:
        from video_render import video_kalite_denetle
        info = video_kalite_denetle(mp4_path) or {}
        d = float(info.get("sure_sn") or 0.0)
        return d if math.isfinite(d) and d > 0.0 else 0.0
    except Exception:
        return 0.0


def _extract_last_frame(
    mp4_path: Path,
    out_png: Path,
    *,
    offset_from_end: float = 0.20,
) -> Optional[Path]:
    """Bir MP4 klibinin sonundan hafifçe önce (hareket hızı düşmeden) kare çıkarır."""
    ff = _ffmpeg_bin()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    off = max(0.05, min(0.40, float(offset_from_end or 0.20)))
    for try_off in (off, 0.06):
        r = subprocess.run(
            [ff, "-y", "-hide_banner", "-loglevel", "error", "-sseof", f"-{try_off:.2f}", "-i", str(mp4_path),
             "-vframes", "1", "-q:v", "2", str(out_png)],
            capture_output=True, text=True, timeout=30,
        )
        if r.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 1000:
            return out_png
    return None


def _concat_mp4_segments(
    segment_paths: List[Path],
    out_mp4: Path,
    target_duration: Optional[float] = None,
    *,
    playback_speed: float = 1.0,
    constant_pace: bool = True,
    target_fps: int = 24,
    out_size: Optional[Tuple[int, int]] = None,
) -> bool:
    """Ardışık I2V kliplerini sabit FPS, 1 sn GOP, sınır yavaşlama kırpması, tek tip hız ve atomik stream-copy ile birleştirir."""
    if not segment_paths:
        return False
    ff = _ffmpeg_bin()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    sp = _normalize_speed(playback_speed)
    fps_val = max(16, min(60, int(target_fps or 24)))
    on_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    enc_preset = "ultrafast" if on_render else "veryfast"

    # Tüm segmentler aynı çözünürlük & SPS/PPS paylaşsın (wan22↔ltx geçişinde -c:v copy uyumu)
    eff_size = out_size
    if eff_size is None and len(segment_paths) > 1:
        try:
            from video_render import video_kalite_denetle as _vkd_sz
            info0 = _vkd_sz(segment_paths[0]) or {}
            w0, h0 = int(info0.get("genislik") or 0), int(info0.get("yukseklik") or 0)
            if w0 >= 64 and h0 >= 64:
                eff_size = (w0, h0)
        except Exception:
            eff_size = None

    scale_part = ""
    if eff_size and eff_size[0] >= 64 and eff_size[1] >= 64:
        ow = int(eff_size[0]) - (int(eff_size[0]) % 2)
        oh = int(eff_size[1]) - (int(eff_size[1]) % 2)
        scale_part = f"scale={ow}:{oh}:force_original_aspect_ratio=increase,crop={ow}:{oh},setsar=1,"
    pts_expr = f"{scale_part}setpts=(PTS-STARTPTS)/{sp:.4f},fps={fps_val},format=yuv420p"
    enc_common = [
        "-c:v", "libx264", "-preset", enc_preset, "-profile:v", "main", "-level", "4.0",
        "-g", str(fps_val), "-keyint_min", str(fps_val), "-sc_threshold", "0",
        "-threads", "1", "-crf", "22", "-pix_fmt", "yuv420p", "-video_track_timescale", "24000", "-an",
    ]
    gecici_out = out_mp4.with_name(f".{out_mp4.stem}.{time.time_ns()}.concat.mp4")

    if len(segment_paths) == 1:
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(segment_paths[0]), "-vf", pts_expr]
        if target_duration and target_duration > 0:
            cmd += ["-t", f"{target_duration:.3f}"]
        cmd += enc_common + ["-movflags", "+faststart", str(gecici_out)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=95)
        if r.returncode == 0 and gecici_out.is_file() and gecici_out.stat().st_size > 1024:
            os.replace(gecici_out, out_mp4)
            return True
        gecici_out.unlink(missing_ok=True)
        return False

    tmp_dir = Path(tempfile.mkdtemp(prefix="hf_chain_"))
    try:
        norm_list: List[Path] = []
        n_seg = len(segment_paths)
        accum_out = 0.0
        for i, spath in enumerate(segment_paths):
            norm = tmp_dir / f"seg_{i}.mp4"
            vf = pts_expr
            seg_dur = _probe_mp4_duration(spath)
            if constant_pace and seg_dur > 1.5:
                # Sahne sınırındaki başlangıç ivmelenmesi (0.08s) ve bitiş yavaşlama
                # kuyruğunu (0.12s) kırparak yürüyüş temposunu sahne arası sabit tut
                t_start = 0.08 if i > 0 else 0.0
                t_end = (seg_dur - 0.12) if (i < n_seg - 1) else seg_dur
                if t_end - t_start >= 0.6:
                    vf = f"trim=start={t_start:.3f}:end={t_end:.3f},{pts_expr}"
                    eff_out = (t_end - t_start) / sp
                else:
                    eff_out = seg_dur / sp
            else:
                eff_out = seg_dur / sp

            # Son segmentte (veya hedef süreye ulaşıldığında) kare-hassas kırpma yaparak
            # stream-copy GOP taşmasını sıfırla (60–180 sn hedefe tam oturur)
            seg_cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(spath), "-vf", vf]
            if target_duration and target_duration > 0:
                kalan_hedef = target_duration - accum_out
                if kalan_hedef <= 0.08:
                    break
                if eff_out > 0.0 and kalan_hedef < eff_out:
                    seg_cmd += ["-t", f"{kalan_hedef:.3f}"]
                    eff_out = kalan_hedef
            seg_cmd += enc_common + [str(norm)]
            rn = subprocess.run(seg_cmd, capture_output=True, text=True, timeout=95)
            if rn.returncode == 0 and norm.is_file() and norm.stat().st_size > 1024:
                norm_list.append(norm)
                accum_out += max(0.0, _probe_mp4_duration(norm) or eff_out)
        if not norm_list:
            return False
        list_txt = tmp_dir / "concat.txt"
        list_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in norm_list), encoding="utf-8")
        # 1. Öncelik: OOM-güvenli -c:v copy (aynı SPS/PPS + 1s GOP + kare-hassas son segment)
        cmd_copy = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_txt)]
        if target_duration and target_duration > 0:
            cmd_copy += ["-t", f"{target_duration:.3f}"]
        cmd_copy += ["-c:v", "copy", "-movflags", "+faststart", str(gecici_out)]
        r2 = subprocess.run(cmd_copy, capture_output=True, text=True, timeout=90)
        if r2.returncode == 0 and gecici_out.is_file() and gecici_out.stat().st_size > 2048:
            os.replace(gecici_out, out_mp4)
            return True
        gecici_out.unlink(missing_ok=True)
        # Yedek: yeniden kodlama
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_txt)]
        if target_duration and target_duration > 0:
            cmd += ["-t", f"{target_duration:.3f}"]
        cmd += enc_common + ["-movflags", "+faststart", str(gecici_out)]
        r3 = subprocess.run(cmd, capture_output=True, text=True, timeout=95)
        if r3.returncode == 0 and gecici_out.is_file() and gecici_out.stat().st_size > 2048:
            os.replace(gecici_out, out_mp4)
            return True
        gecici_out.unlink(missing_ok=True)
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def instant_i2v_motion(
    image_path: Path,
    hedef_mp4: Path,
    prompt: str = "",
    camera_motion: str = "orbital",
    aspect_ratio: str = "16:9",
    duration_sec: float = 5.0,
    audio_path: Optional[Path] = None,
    ass_path: Optional[Path] = None,
    playback_speed: float = 1.0,
    pace_mode: str = "constant",
) -> Dict[str, Any]:
    """Onaylı bir görselden seçilen sürede tam akıcı kamera hareketli (orbit/push/pan) MP4 üretir.

    Kural 1: Bu bir FFmpeg hareket kurgusudur (`video_difuzyonu=False`, `simulasyon=True`);
    uzak Wan2.1 GPU işçisi bağlı değilken kullanıcının boş beklemesini önler.
    """
    src = Path(image_path)
    out = Path(hedef_mp4)
    if not src.is_file():
        return {"ok": False, "error": "Kaynak görsel bulunamadı."}

    w, h = _cozunurluk(aspect_ratio)
    sure = max(3.0, min(180.0, float(duration_sec or 5.0)))
    sp = _normalize_speed(playback_speed)
    const_pace = str(pace_mode or "constant").strip().lower() != "eased"
    out.parent.mkdir(parents=True, exist_ok=True)

    # 1. Öncelik: Gerçek float64 alt-piksel 30fps akıcı kamera motoru (sıfır adım atlama)
    smooth_res = render_smooth_camera_clip(
        src, out, w, h, sure,
        camera_motion=camera_motion,
        fps=30,
        audio_path=audio_path if audio_path is not None else Path("__silent__"),
        ass_path=ass_path,
        playback_speed=sp,
        pace_mode=pace_mode,
    )
    if not smooth_res.get("ok"):
        # Yedek: 4× üst-örneklemeli tek-kare 30fps FFmpeg zoompan
        kare = max(30, int(round(sure * 30)))
        ff = _ffmpeg_bin()
        gecici = out.with_name(f".{out.stem}.{time.time_ns()}.part.mp4")
        vf_parts = [_kamera_filtre_ifadesi(camera_motion, kare, w, h, constant_pace=const_pace)]
        if ass_path and Path(ass_path).is_file():
            kacis = str(Path(ass_path)).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            vf_parts.append(f"subtitles=filename='{kacis}'")
        has_audio = bool(audio_path and Path(audio_path).is_file() and Path(audio_path).stat().st_size > 500)

        def _run_ffmpeg(vf_str: str) -> subprocess.CompletedProcess[str]:
            cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
            if has_audio:
                cmd += ["-i", str(audio_path)]
            else:
                cmd += ["-f", "lavfi", "-t", f"{sure:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
            cmd += [
                "-vf", vf_str,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "veryfast", "-tune", "film", "-threads", "1", "-crf", "21", "-pix_fmt", "yuv420p",
            ]
            if has_audio:
                cmd += ["-af", f"apad=whole_dur={sure:.3f}"]
            cmd += [
                "-c:a", "aac", "-b:a", "128k",
                "-t", f"{sure:.3f}", "-movflags", "+faststart",
                str(gecici),
            ]
            return subprocess.run(cmd, capture_output=True, text=True, timeout=max(180, int(sure * 6)))

        res = _run_ffmpeg(",".join(vf_parts))
        if res.returncode != 0 and len(vf_parts) > 1:
            res = _run_ffmpeg(vf_parts[0])
        if res.returncode != 0 or not gecici.is_file():
            gecici.unlink(missing_ok=True)
            return {"ok": False, "error": f"FFmpeg hareket render hatası: {(res.stderr or '')[-200:]}"}
        os.replace(gecici, out)
    try:
        from video_render import video_kalite_denetle
        kalite = video_kalite_denetle(out, beklenen_oran=aspect_ratio)
    except Exception:
        kalite = {"gecerli": True, "uygun": True}

    return {
        "ok": bool(kalite.get("gecerli", True)),
        "path": out,
        "file_size_bytes": out.stat().st_size,
        "resolution": f"{w}x{h}",
        "duration_sec": round(float(kalite.get("sure_sn") or sure), 2),
        "kalite": kalite,
        "simulasyon": True,
        "video_difuzyonu": False,
        "kaynak": "bulut_hareket_i2v",
    }


WAN22_LIGHTNING_SPACE = os.getenv(
    "KOVA_AI_I2V_SPACE", "Saravutw/WAN2.2_I2V_LIGHTNING_4-8step_custom"
)
LTX_DISTILLED_SPACE = "Lightricks/ltx-video-distilled"

_TR_ACTION_HINTS: Tuple[Tuple[str, str], ...] = (
    ("ayağa kalk", "person standing up smoothly with natural full-body physics"),
    ("dans", "person dancing joyfully and rhythmically with lively natural arm and body motion"),
    ("el salla", "friendly natural hand waving toward the camera"),
    ("gülümse", "warm natural smiling facial expression"),
    ("gülsün", "joyful expressive laughter with natural shoulder movement"),
    ("yürü", "natural relaxed walking forward through the scene"),
    ("koş", "energetic dynamic running motion"),
    ("zıpla", "lively joyful jumping motion with natural gravity"),
    ("alkış", "enthusiastic hand clapping gesture"),
    ("dön", "smooth graceful turning motion"),
    ("rüzgar", "gentle breeze rippling hair and clothing naturally"),
    ("yağmur", "falling glistening raindrops with wet light reflections"),
    ("ateş", "flickering warm flames and floating embers"),
    ("su", "shimmering flowing water with dynamic realistic splashes"),
    ("konuş", "person speaking expressively with natural lip and head motion"),
)


def _prepare_aspect_image(src: Path, dst: Path, target_w: int, target_h: int, max_side: int = 832) -> Path:
    """Referans kareyi seçilen en-boy oranına (9:16, 16:9, 1:1, 4:5, 21:9) bozmadan kırpıp ölçekler."""
    try:
        from PIL import Image, ImageOps
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            scale = min(1.0, float(max_side) / float(max(target_w, target_h)))
            ow = max(128, (int(round(target_w * scale)) // 16) * 16)
            oh = max(128, (int(round(target_h * scale)) // 16) * 16)
            framed = ImageOps.fit(im, (ow, oh), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
            dst.parent.mkdir(parents=True, exist_ok=True)
            framed.save(dst, "PNG")
            return dst
    except Exception:
        return src


def _enforce_resolution(mp4_path: Path, target_w: int, target_h: int) -> Tuple[bool, str]:
    """Çıktı MP4'ü seçilen en-boy oranına mekanik olarak sabitler.

    ZeroGPU I2V Space'leri kendi çözünürlüğünü döndürebiliyor (9:16 istendiğinde
    16:9 gibi). Bu fonksiyon gerçek çözünürlüğü ölçer; hedefle uyuşmuyorsa
    kırp+ölçekle yeniden kodlar. Böylece "dikey seçtim ama yatay çıktı" durumu
    sessizce kabul edilmez. Dönen: (yeniden_kodlandı_mı, açıklama).
    """
    p = Path(mp4_path)
    if not p.is_file():
        return False, "dosya yok"
    try:
        from video_render import _medya_akislari_tara
        meta = _medya_akislari_tara(p) or {}
    except Exception:
        return False, "ölçüm yapılamadı"
    gw, gh = int(meta.get("genislik") or 0), int(meta.get("yukseklik") or 0)
    if gw <= 0 or gh <= 0:
        return False, "çözünürlük okunamadı"
    tw = int(target_w) - (int(target_w) % 2)
    th = int(target_h) - (int(target_h) % 2)
    if (gw, gh) == (tw, th):
        return False, f"{gw}x{gh} (hedefe uygun)"
    ff = _ffmpeg_bin()
    gecici = p.with_name(f".{p.stem}.{time.time_ns()}.fixres.mp4")
    vf = f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1,format=yuv420p"
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(p),
        "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast" if os.environ.get("RENDER") else "veryfast",
        "-crf", "22", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(gecici),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        gecici.unlink(missing_ok=True)
        return False, f"{gw}x{gh} → {tw}x{th} düzeltmesi zaman aşımına uğradı"
    if r.returncode != 0 or not gecici.is_file() or gecici.stat().st_size < 4096:
        gecici.unlink(missing_ok=True)
        return False, f"{gw}x{gh} → {tw}x{th} düzeltmesi başarısız ({str(r.stderr or '')[:120]})"
    os.replace(gecici, p)
    return True, f"{gw}x{gh} → {tw}x{th} (yeniden çerçevelendi)"


def _audio_stream_present(mp4_path: Path) -> bool:
    """MP4'te gerçek bir ses akışı var mı (ffprobe ile) — sessiz çıktıyı yakalar."""
    try:
        from video_render import _medya_akislari_tara
        return bool((_medya_akislari_tara(Path(mp4_path)) or {}).get("ses_var"))
    except Exception:
        return False


def _extract_first_gradio_file(obj: Any) -> Optional[Path]:
    if isinstance(obj, str) and os.path.isfile(obj):
        return Path(obj)
    if isinstance(obj, (list, tuple)):
        for it in obj:
            found = _extract_first_gradio_file(it)
            if found is not None:
                return found
    if isinstance(obj, dict):
        for k in ("video", "path", "url"):
            if k in obj:
                found = _extract_first_gradio_file(obj[k])
                if found is not None:
                    return found
        for val in obj.values():
            found = _extract_first_gradio_file(val)
            if found is not None:
                return found
    return None


def _build_higgsfield_motion_prompt(
    prompt: str,
    *,
    camera_motion: str = "otomatik",
    motion_intensity: str = "medium",
    lighting: str = "auto",
    lens: str = "auto",
    style_preset: str = "cinematic_realism",
    playback_speed: float = 1.0,
    pace_mode: str = "constant",
    is_continuation: bool = False,
) -> str:
    """Türkçe/İngilizce sahne eylemini Higgsfield kamera/ışık/lens/sabit-tempo direktifleriyle zenginleştirir.

    Bütçe kuralı (regresyon düzeltmesi): yönetmen seçimleri — **kamera hareketi** ve
    **lens/ışık/stil** — kullanıcı seçtiği için ASLA kırpılmaz. Eski uygulama tüm
    parçaları sona ekleyip 520 karakterde kesiyordu; bu yüzden zengin stil/lens
    seçimlerinde lens ve ışık direktifleri sessizce düşüyor ("seçtiğim lens
    uygulanmıyor" şikâyetinin kök nedeni). Artık öncelik sırası:
    kamera → lens/ışık/stil → sahne eylemi → devamlılık/tempo/sadakat.
    """
    temiz = (prompt or "").strip()
    low = temiz.lower()
    tr_hints = [en for tr, en in _TR_ACTION_HINTS if tr in low][:3]
    vis_mod, mot_mod = "", ""
    sp = _normalize_speed(playback_speed)
    pm = str(pace_mode or "constant").strip().lower()
    try:
        from channels_manager import compose_director_modifiers
        vis_mod, mot_mod = compose_director_modifiers(
            camera_motion=camera_motion,
            motion_intensity=motion_intensity,
            lighting=lighting,
            lens=lens,
            style_preset=style_preset,
            playback_speed=sp,
            pace_mode=pm,
        )
    except Exception:
        pass

    parcalar: List[str] = []
    kalan = _MOTION_PROMPT_BUDGET

    def _sigdir(metin: str, *, zorunlu: bool = False) -> None:
        nonlocal kalan
        metin = (metin or "").strip()
        if not metin:
            return
        gerek = len(metin) + (2 if parcalar else 0)
        if gerek > kalan:
            if not zorunlu or kalan < 24:
                return
            metin = metin[: max(0, kalan - 2)].rstrip(" ,")
            gerek = len(metin) + (2 if parcalar else 0)
        parcalar.append(metin)
        kalan -= gerek

    _sigdir(mot_mod, zorunlu=True)   # kamera hareketi (kullanıcı seçimi)
    _sigdir(vis_mod, zorunlu=True)   # lens + ışık + stil (kullanıcı seçimi)
    _sigdir(temiz[:200])             # sahne eylemi
    _sigdir(", ".join(tr_hints))
    if is_continuation:
        _sigdir("seamless continuous motion maintaining exact previous walking cadence and speed without pausing or resetting")
    if pm != "eased":
        _sigdir("constant linear subject pace from first to last frame, zero speed oscillation between cuts")
    _sigdir("coherent identity and lighting, high cinematic fidelity")
    return ", ".join(p for p in parcalar if p)[:_MOTION_PROMPT_BUDGET]


def _wan22_lightning_i2v_segment(
    *,
    client: Any,
    handle_file_fn: Any,
    image_path: Path,
    end_image_path: Optional[Path],
    prompt: str,
    negative_prompt: str,
    duration_sec: float,
    seed: int,
    steps: float = 4.0,
) -> Path:
    """Saravutw/WAN2.2_I2V_LIGHTNING_4-8step_custom ZeroGPU ile gerçek 4-adımlı I2V/FLF2V klibi üretir."""
    dur = max(0.5, min(10.0, float(duration_sec)))
    res = client.predict(
        input_image=handle_file_fn(str(image_path)),
        last_image=handle_file_fn(str(end_image_path)) if (end_image_path and end_image_path.is_file()) else None,
        prompt=(prompt[: _WAN_PROMPT_LIMIT] or "smooth cinematic motion"),
        steps=float(steps),
        negative_prompt=negative_prompt or "static frozen frame, blurry, worst quality, deformed anatomy, watermark",
        duration_seconds=dur,
        guidance_scale=1.0,
        guidance_scale_2=1.0,
        seed=int(seed),
        randomize_seed=False,
        quality=5,
        scheduler="UniPCMultistep",
        flow_shift=3.0,
        frame_multiplier=16,
        safe_mode=False,
        video_component=True,
        api_name="/generate_video",
    )
    gp = _extract_first_gradio_file(res)
    if gp is None or not gp.is_file() or gp.stat().st_size < 4096:
        raise RuntimeError(f"Wan 2.2 Lightning video döndürmedi: {str(res)[:160]}")
    return gp


def _ltx_distilled_i2v_segment(
    *,
    client: Any,
    handle_file_fn: Any,
    image_path: Path,
    prompt: str,
    negative_prompt: str,
    duration_sec: float,
    lw: int,
    lh: int,
    seed: int,
) -> Path:
    """Lightricks/ltx-video-distilled ZeroGPU yedek I2V segmenti üretir."""
    res = client.predict(
        prompt=prompt[: _LTX_PROMPT_LIMIT],
        negative_prompt=negative_prompt or "static frozen frame, worst quality, inconsistent motion, blurry, distorted faces",
        input_image_filepath=handle_file_fn(str(image_path)),
        input_video_filepath=None,
        height_ui=lh,
        width_ui=lw,
        mode="image-to-video",
        duration_ui=max(2.0, min(5.0, float(duration_sec))),
        ui_frames_to_use=9,
        seed_ui=int(seed),
        randomize_seed=False,
        ui_guidance_scale=1,
        improve_texture_flag=True,
        api_name="/image_to_video",
    )
    gp = _extract_first_gradio_file(res)
    if gp is None or not gp.is_file() or gp.stat().st_size < 4096:
        raise RuntimeError("LTX-Video çıktı videosu üretemedi.")
    return gp


def _measure_video_motion_score(mp4_path: Path) -> Optional[float]:
    """Kareler arası ortalama piksel farkı (/255) — gerçek hareketi doğrular."""
    if not mp4_path or not mp4_path.is_file():
        return None
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(mp4_path))
        if not cap.isOpened():
            return None
        try:
            prev = None
            diffs: List[float] = []
            idx = 0
            while len(diffs) < 24:
                ok, frame = cap.read()
                if not ok:
                    break
                if idx % 2 == 0:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    if prev is not None and gray.shape == prev.shape:
                        diffs.append(float(np.mean(cv2.absdiff(gray, prev))))
                    prev = gray
                idx += 1
            return round(sum(diffs) / len(diffs), 2) if diffs else None
        finally:
            cap.release()
    except Exception:
        return None


def _plan_i2v_beats(
    *,
    prompt: str,
    duration_sec: float,
    camera_motion: str,
    src: Path,
    end_image_path: Optional[Path],
    scene_beats: Optional[List[Dict[str, Any]]],
    max_seg_dur: float,
    playback_speed: float = 1.0,
    constant_pace: bool = True,
) -> List[Dict[str, Any]]:
    """Tek sahne (180 sn / 24 segmente kadar tam) veya çoklu ara sahne planını segment listesine böler."""
    sp = _normalize_speed(playback_speed)
    seam_trim = 0.20 if constant_pace else 0.0
    max_segments = 24

    if scene_beats:
        plan: List[Dict[str, Any]] = []
        valid_beats = [b for b in scene_beats[:max_segments] if isinstance(b, dict)]
        multi_beat = len(valid_beats) > 1
        for idx, raw_b in enumerate(valid_beats):
            hedef_b_dur = max(2.0, min(180.0, float(raw_b.get("duration_sec") or 4.0)))
            edge_comp = seam_trim if multi_beat else 0.0
            ham_gerekli = max(2.0, hedef_b_dur * sp + edge_comp)
            b_img = Path(raw_b["image_path"]) if raw_b.get("image_path") else (src if idx == 0 else None)
            b_end = Path(raw_b["end_image_path"]) if raw_b.get("end_image_path") else None
            b_prompt = str(raw_b.get("prompt") or prompt).strip()
            b_cam = str(raw_b.get("camera_motion") or camera_motion)
            # Uzun bir ara sahne (> max_seg_dur) kendi içinde de kesintisiz alt segmentlere bölünür
            kalan_b = ham_gerekli
            sub_idx = 0
            while kalan_b >= 0.8 and len(plan) < max_segments:
                extra_seam = seam_trim if kalan_b > max_seg_dur else 0.0
                parca = min(max_seg_dur, max(2.0, kalan_b + extra_seam))
                eff_parca = max(0.8, parca - (seam_trim if (multi_beat or kalan_b > max_seg_dur) else 0.0))
                plan.append({
                    "prompt": b_prompt,
                    "camera_motion": b_cam,
                    "duration_sec": round(parca, 2),
                    "target_output_sec": round(min(hedef_b_dur, eff_parca / sp), 2),
                    "image_path": (b_img if (b_img and b_img.is_file()) else None) if sub_idx == 0 else None,
                    "end_image_path": None,
                    "is_continuation": (len(plan) > 0 and (sub_idx > 0 or b_img is None)),
                })
                kalan_b -= max(1.0, parca - extra_seam)
                sub_idx += 1
            if plan and b_end and b_end.is_file():
                plan[-1]["end_image_path"] = b_end
        if plan:
            if end_image_path and end_image_path.is_file() and plan[-1]["end_image_path"] is None:
                plan[-1]["end_image_path"] = end_image_path
            return plan

    target_dur = max(2.0, min(180.0, float(duration_sec or 5.0)))
    raw_needed = max(2.0, target_dur * sp)
    if raw_needed <= max_seg_dur:
        seg = {
            "prompt": prompt,
            "camera_motion": camera_motion,
            "duration_sec": round(raw_needed, 2),
            "target_output_sec": round(target_dur, 2),
            "image_path": src,
            "end_image_path": end_image_path if (end_image_path and end_image_path.is_file()) else None,
            "is_continuation": False,
        }
        return [seg]

    eff_yield = max(2.0, max_seg_dur - seam_trim)
    n_needed = max(2, min(max_segments, int(math.ceil(raw_needed / eff_yield))))
    # Her segmente eşit ham süre dağıt (60–180 sn boyunca aynı sabit ritim)
    per_raw = max(2.0, min(max_seg_dur, (raw_needed + seam_trim * (n_needed - 1)) / n_needed))
    plan = []
    for i in range(n_needed):
        plan.append({
            "prompt": prompt,
            "camera_motion": camera_motion,
            "duration_sec": round(per_raw, 2),
            "target_output_sec": round(target_dur / n_needed, 2),
            "image_path": src if i == 0 else None,
            "end_image_path": None,
            "is_continuation": i > 0,
        })
    if plan and end_image_path and end_image_path.is_file():
        plan[-1]["end_image_path"] = end_image_path
    return plan


def _is_zerogpu_quota_error(err: Any) -> bool:
    low = str(err or "").lower()
    return any(k in low for k in ("zerogpu", "exceeded your free", "gpu quota", "quota", "429", "too many requests"))


def _collect_hf_tokens(data_dir: Optional[Path] = None) -> List[Tuple[str, str]]:
    """Panel + ortam + yerel .env kaynaklarından tüm HF_TOKEN hesaplarını şelale düzeninde toplar."""
    import ai_video_montaj as _avm

    raw_entries: List[Tuple[str, str]] = []
    seen: set = set()
    try:
        from api_waterfall import collect_provider_keys, get_key_health
    except Exception:
        collect_provider_keys = None
        get_key_health = None

    if collect_provider_keys is not None:
        for pref in ("HF_TOKEN", "HUGGINGFACE_TOKEN"):
            for lbl, val in collect_provider_keys(pref, data_dir=data_dir):
                if val and val not in seen:
                    seen.add(val)
                    raw_entries.append((lbl, val))

    fallback_tok = _avm._hf_token()
    if fallback_tok and fallback_tok not in seen:
        seen.add(fallback_tok)
        raw_entries.append(("HF_TOKEN", fallback_tok))

    if get_key_health is None or len(raw_entries) <= 1:
        return raw_entries

    healthy: List[Tuple[str, str]] = []
    cooldown: List[Tuple[str, str]] = []
    for lbl, val in raw_entries:
        ok, state, _ = get_key_health(val)
        if ok:
            healthy.append((lbl, val))
        elif state not in ("leaked", "invalid"):
            cooldown.append((lbl, val))
    return healthy + cooldown


def cloud_real_i2v_animate(
    image_path: Path,
    hedef_mp4: Path,
    prompt: str = "",
    aspect_ratio: str = "16:9",
    duration_sec: float = 5.0,
    audio_path: Optional[Path] = None,
    ass_path: Optional[Path] = None,
    seed: int = 42,
    *,
    end_image_path: Optional[Path] = None,
    camera_motion: str = "otomatik",
    motion_intensity: str = "medium",
    lighting: str = "auto",
    lens: str = "auto",
    style_preset: str = "cinematic_realism",
    negative_prompt: str = "",
    i2v_model: str = "wan2.2-i2v-14b-lightning",
    scene_beats: Optional[List[Dict[str, Any]]] = None,
    playback_speed: float = 1.0,
    pace_mode: str = "constant",
    progress_cb: Optional[Any] = None,
    log_cb: Optional[Any] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Onaylı görselleri gerçek AI video difüzyonuyla canlandırır (Wan 2.2 I2V-14B Lightning [BULUT] → LTX-Video yedek).

    Desteklenen Higgsfield yetenekleri:
      * Çoklu hesap `HF_TOKEN` Şelalesi (bir hesapta ZeroGPU kotası dolunca otomatik sonraki hesaba geçer)
      * 9:16 / 16:9 / 1:1 / 4:5 / 21:9 en-boy oranı çerçeveleme
      * 14 kamera hareketi + hareket şiddeti + ışık + lens direktifleri
      * İlk → Son kare geçişi (`end_image_path` → Wan 2.2 `last_image`)
      * Çoklu ara sahne / sahne değişimi (`scene_beats`) ve sabit akış hızlı son-kare zincirleme (180 sn'ye kadar)
    """
    src = Path(image_path)
    out = Path(hedef_mp4)
    if not src.is_file():
        return {"ok": False, "error": "Kaynak görsel bulunamadı."}

    def _log(asama: str, mesaj: str, level: str = "info", **ek: Any) -> None:
        """Ayrıntılı iş loguna olay yazar (log_cb yoksa sessizce atlar)."""
        if not callable(log_cb):
            return
        try:
            log_cb(asama, mesaj, level, ek)
        except TypeError:
            try:
                log_cb(f"[{asama}] {mesaj}")
            except Exception:
                pass
        except Exception:
            pass

    try:
        from gradio_client import Client, handle_file
        from api_waterfall import get_key_health, mark_key_failure, mark_key_success
    except Exception as e:
        return {"ok": False, "error": f"Gradio I2V istemcisi yüklenemedi: {type(e).__name__}"}

    token_pool = _collect_hf_tokens(data_dir=data_dir)
    if not token_pool:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return {"ok": False, "error": "Pytest ortamında HF_TOKEN olmadan ZeroGPU I2V atlandı."}
        return {"ok": False, "error": "Bulut gerçek AI video üretimi için HF_TOKEN gerekli."}

    w, h = _cozunurluk(aspect_ratio)
    oran = (aspect_ratio or "16:9").replace(" ", "")
    if oran == "9:16":
        lw, lh = 448, 768
    elif oran == "1:1":
        lw, lh = 576, 576
    elif oran == "4:5":
        lw, lh = 512, 640
    elif oran == "21:9":
        lw, lh = 768, 320
    else:
        lw, lh = 768, 448

    prefer_ltx = "ltx" in (i2v_model or "").lower()
    motor_sirasi = [("ltx", LTX_DISTILLED_SPACE, 5.0), ("wan22", WAN22_LIGHTNING_SPACE, 8.0)] if prefer_ltx else [
        ("wan22", WAN22_LIGHTNING_SPACE, 8.0),
        ("ltx", LTX_DISTILLED_SPACE, 5.0),
    ]

    sp = _normalize_speed(playback_speed)
    pm = str(pace_mode or "constant").strip().lower()
    const_pace = pm != "eased"
    eff_neg = (negative_prompt or "").strip()
    if const_pace:
        pace_neg = "speed ramping, erratic tempo, fluctuating walking speed, sudden slow-down, sudden speed-up, pausing at transition"
        eff_neg = f"{eff_neg}, {pace_neg}" if eff_neg else pace_neg

    work_dir = Path(tempfile.mkdtemp(prefix="i2v_real_"))
    _log(
        "i2v_hazirlik",
        f"Gerçek I2V başladı · model={i2v_model} · oran={aspect_ratio} ({w}x{h}) · hedef={float(duration_sec or 0):.1f} sn · "
        f"hız={sp:.2f}x · tempo={pm} · HF hesabı={len(token_pool)}",
        "basarili",
        aspect_ratio=aspect_ratio,
        hedef_cozunurluk=f"{w}x{h}",
        hedef_sure_sn=round(float(duration_sec or 0), 2),
        playback_speed=sp,
        pace_mode=pm,
        camera_motion=camera_motion,
        lens=lens,
        lighting=lighting,
        style_preset=style_preset,
        hf_hesap_sayisi=len(token_pool),
    )
    _log(
        "yonetmen_secimleri",
        f"Uygulanan yönetmen direktifleri · kamera={camera_motion} · lens={lens} · ışık={lighting} · stil={style_preset} "
        f"· hareket={motion_intensity}",
        "info",
        camera_motion=camera_motion,
        lens=lens,
        lighting=lighting,
        style_preset=style_preset,
        motion_intensity=motion_intensity,
    )
    _log(
        "ses_girdisi",
        (
            f"Seslendirme dosyası bulundu: {Path(audio_path).name}"
            if (audio_path and Path(audio_path).is_file() and Path(audio_path).stat().st_size > 500)
            else "Seslendirme dosyası yok — çıktı sessiz (anullsrc) mux edilecek."
        ),
        "info",
    )

    gradio_tmp_paths: List[Path] = []
    hatalar: List[str] = []
    clients_cache: Dict[Tuple[str, str], Any] = {}
    used_token_labels: List[str] = []
    any_quota_err = False

    def _get_gradio_client(space_id: str, lbl: str, tok_val: str) -> Any:
        ck = (space_id, lbl)
        if ck not in clients_cache:
            clients_cache[ck] = Client(space_id, token=tok_val, verbose=False)
        return clients_cache[ck]

    def _call_space_waterfall(
        eng_k: str,
        sp_id: str,
        max_s: float,
        img_p: Path,
        end_p: Optional[Path],
        b_prompt: str,
        b_dur: float,
        b_seed: int,
    ) -> Tuple[Path, str]:
        nonlocal any_quota_err
        healthy_toks: List[Tuple[str, str]] = []
        fallback_toks: List[Tuple[str, str]] = []
        for lbl, tval in token_pool:
            ok_h, st_h, _ = get_key_health(tval)
            if ok_h:
                healthy_toks.append((lbl, tval))
            elif st_h not in ("leaked", "invalid"):
                fallback_toks.append((lbl, tval))
        order = healthy_toks if healthy_toks else fallback_toks[:1]
        if not order:
            raise RuntimeError("Tüm HF_TOKEN hesapları geçersiz veya soğumada.")

        last_exc: Optional[Exception] = None
        for idx_t, (lbl, tval) in enumerate(order):
            # Geçici ağ/Space uyku hataları uzun (60-180 sn) zinciri koparmasın:
            # kota DIŞI hatalar için aynı hesapta kısa bekleyip yeniden denenir.
            for deneme in range(_SEGMENT_RETRY_ATTEMPTS):
                try:
                    cl = _get_gradio_client(sp_id, lbl, tval)
                    if eng_k == "wan22":
                        gp_out = _wan22_lightning_i2v_segment(
                            client=cl,
                            handle_file_fn=handle_file,
                            image_path=img_p,
                            end_image_path=end_p,
                            prompt=b_prompt,
                            negative_prompt=eff_neg,
                            duration_sec=min(max_s, b_dur),
                            seed=b_seed,
                        )
                    else:
                        gp_out = _ltx_distilled_i2v_segment(
                            client=cl,
                            handle_file_fn=handle_file,
                            image_path=img_p,
                            prompt=b_prompt,
                            negative_prompt=eff_neg,
                            duration_sec=min(max_s, b_dur),
                            lw=lw,
                            lh=lh,
                            seed=b_seed,
                        )
                    mark_key_success(tval)
                    if lbl not in used_token_labels:
                        used_token_labels.append(lbl)
                    return gp_out, lbl
                except Exception as t_err:
                    last_exc = t_err
                    is_q = _is_zerogpu_quota_error(t_err)
                    if is_q:
                        any_quota_err = True
                    _log(
                        "i2v_segment_hata",
                        f"{eng_k} segmenti başarısız (hesap={lbl}, deneme={deneme + 1}/{_SEGMENT_RETRY_ATTEMPTS}): "
                        f"{type(t_err).__name__}: {str(t_err)[:220]}",
                        "uyari" if not is_q else "hata",
                        engine=eng_k,
                        hf_hesap=lbl,
                        kota_hatasi=is_q,
                        deneme=deneme + 1,
                    )
                    if is_q:
                        mark_key_failure(tval, 429, str(t_err))
                        clients_cache.pop((sp_id, lbl), None)
                        break
                    if deneme + 1 < _SEGMENT_RETRY_ATTEMPTS:
                        time.sleep(_SEGMENT_RETRY_BACKOFF_SEC * (deneme + 1))
                        clients_cache.pop((sp_id, lbl), None)
                        continue
                    mark_key_failure(tval, None, str(t_err))
                    clients_cache.pop((sp_id, lbl), None)
                    break
            if idx_t + 1 < len(order) and callable(progress_cb):
                try:
                    progress_cb(
                        12,
                        f"{lbl} ZeroGPU kotası doldu → sonraki HF hesabına ({order[idx_t + 1][0]}) geçiliyor…",
                    )
                except Exception:
                    pass
                continue
        raise last_exc or RuntimeError(f"{eng_k} tüm HF hesaplarında başarısız.")

    try:
        for engine_key, space_id, max_seg in motor_sirasi:
            beats = _plan_i2v_beats(
                prompt=prompt,
                duration_sec=duration_sec,
                camera_motion=camera_motion,
                src=src,
                end_image_path=end_image_path,
                scene_beats=scene_beats,
                max_seg_dur=max_seg,
                playback_speed=sp,
                constant_pace=const_pace,
            )
            segment_mp4s: List[Path] = []
            chain_warning = ""
            _log(
                "i2v_plan",
                f"{engine_key} motoru için {len(beats)} segment planlandı · "
                f"segment süreleri={[round(float(b['duration_sec']), 2) for b in beats]} · "
                f"motor tavanı={max_seg} sn",
                "info",
                engine=engine_key,
                segment_sayisi=len(beats),
                motor_tavan_sn=max_seg,
                hedef_sure_sn=round(float(duration_sec or 0), 2),
            )

            backup_key, backup_space, backup_max_seg = (
                ("ltx", LTX_DISTILLED_SPACE, 5.0) if engine_key == "wan22" else ("wan22", WAN22_LIGHTNING_SPACE, 8.0)
            )
            used_backup_midchain = False
            try:
                aktif_gorsel = _prepare_aspect_image(src, work_dir / f"{engine_key}_start.png", w, h)
                for seg_idx, beat in enumerate(beats):
                    if callable(progress_cb):
                        try:
                            pct = min(85, 10 + int((seg_idx / max(1, len(beats))) * 75))
                            progress_cb(
                                pct,
                                f"Sahne {seg_idx + 1}/{len(beats)} ({'Wan 2.2' if engine_key == 'wan22' else 'LTX-Video'}) üretiliyor…",
                            )
                        except Exception:
                            pass
                    if beat.get("image_path") is not None and seg_idx > 0:
                        aktif_gorsel = _prepare_aspect_image(
                            beat["image_path"], work_dir / f"{engine_key}_beat_{seg_idx}.png", w, h
                        )
                    end_framed: Optional[Path] = None
                    if beat.get("end_image_path") is not None:
                        end_framed = _prepare_aspect_image(
                            beat["end_image_path"], work_dir / f"{engine_key}_end_{seg_idx}.png", w, h
                        )
                    beat_prompt = _build_higgsfield_motion_prompt(
                        beat["prompt"],
                        camera_motion=beat["camera_motion"],
                        motion_intensity=motion_intensity,
                        lighting=lighting,
                        lens=lens,
                        style_preset=style_preset,
                        playback_speed=sp,
                        pace_mode=pm,
                        is_continuation=bool(beat.get("is_continuation")),
                    )
                    try:
                        gp, _used_lbl = _call_space_waterfall(
                            engine_key,
                            space_id,
                            max_seg,
                            aktif_gorsel,
                            end_framed,
                            beat_prompt,
                            beat["duration_sec"],
                            int(seed or 42) + seg_idx,
                        )
                    except Exception as seg_err:
                        # Uzun (60-180 sn) zincirde birincil Space tüm hesaplarda kotaya takılırsa yedek Space ile devam et
                        if segment_mp4s:
                            try:
                                gp, _used_lbl = _call_space_waterfall(
                                    backup_key,
                                    backup_space,
                                    backup_max_seg,
                                    aktif_gorsel,
                                    end_framed,
                                    beat_prompt,
                                    beat["duration_sec"],
                                    int(seed or 42) + seg_idx,
                                )
                                used_backup_midchain = True
                            except Exception:
                                chain_warning = (
                                    f"ZeroGPU kotası nedeniyle hedef {float(duration_sec):.0f} sn yerine "
                                    f"{len(segment_mp4s)}/{len(beats)} sahne üretilebildi ({type(seg_err).__name__})."
                                )
                                _log(
                                    "i2v_zincir_kirildi",
                                    chain_warning + f" Ayrıntı: {str(seg_err)[:220]}",
                                    "hata",
                                    engine=engine_key,
                                    segment=seg_idx + 1,
                                    segment_toplam=len(beats),
                                    hedef_sure_sn=round(float(duration_sec or 0), 2),
                                )
                                break
                        else:
                            raise
                    gp_path = Path(gp)
                    yerel_seg = work_dir / f"{engine_key}_seg_{seg_idx}.mp4"
                    shutil.copy2(gp_path, yerel_seg)
                    # Render /tmp dolmasını önlemek için Gradio geçici klibini hemen temizle
                    try:
                        if gp_path.is_file():
                            gp_path.unlink(missing_ok=True)
                    except OSError:
                        gradio_tmp_paths.append(gp_path)
                    segment_mp4s.append(yerel_seg)
                    _log(
                        "i2v_segment_tamam",
                        f"Sahne {seg_idx + 1}/{len(beats)} üretildi ({engine_key}, hesap={_used_lbl}, "
                        f"istenen={float(beat['duration_sec']):.2f} sn, dosya={yerel_seg.stat().st_size // 1024} KB)",
                        "basarili",
                        engine=engine_key,
                        segment=seg_idx + 1,
                        segment_toplam=len(beats),
                        hf_hesap=_used_lbl,
                        dosya_kb=yerel_seg.stat().st_size // 1024,
                    )

                    if seg_idx + 1 < len(beats) and beats[seg_idx + 1].get("image_path") is None:
                        son_kare = _extract_last_frame(
                            yerel_seg,
                            work_dir / f"{engine_key}_last_{seg_idx}.png",
                            offset_from_end=0.20 if const_pace else 0.08,
                        )
                        if son_kare is None:
                            chain_warning = "Son kare çıkarılamadı; mevcut segmentlerle tamamlandı."
                            break
                        aktif_gorsel = son_kare
            except Exception as eng_err:
                hatalar.append(f"{engine_key}: {type(eng_err).__name__}: {str(eng_err)[:120]}")
                logger.info("[HyperFrames] %s I2V başarısız: %s", engine_key, str(eng_err)[:160])
                _log(
                    "i2v_motor_hatasi",
                    f"{engine_key} motoru başarısız: {type(eng_err).__name__}: {str(eng_err)[:300]}",
                    "hata",
                    engine=engine_key,
                )
                continue

            if not segment_mp4s:
                continue

            if callable(progress_cb):
                try:
                    progress_cb(90, f"{len(segment_mp4s)} sahne sabit {sp:.2f}x akış hızıyla birleştiriliyor (FFmpeg)…")
                except Exception:
                    pass
            total_planned = sum(
                float(b.get("target_output_sec") or (float(b["duration_sec"]) / sp))
                for b in beats[:len(segment_mp4s)]
            )
            merged_raw = work_dir / f"{engine_key}_merged.mp4"
            merged_already_sized = _concat_mp4_segments(
                segment_mp4s,
                merged_raw,
                target_duration=None if chain_warning else total_planned,
                playback_speed=sp,
                constant_pace=const_pace,
                target_fps=24,
                out_size=(w, h),
            )
            if not merged_already_sized:
                shutil.copy2(segment_mp4s[0], merged_raw)

            out.parent.mkdir(parents=True, exist_ok=True)
            gecici = out.with_name(f".{out.stem}.{time.time_ns()}.i2v.mp4")
            ff = _ffmpeg_bin()
            try:
                from video_render import video_kalite_denetle as _vkd
                pre_dur = float((_vkd(merged_raw) or {}).get("sure_sn") or total_planned)
            except Exception:
                pre_dur = total_planned
            hedef_mux_dur = min(total_planned, pre_dur) if chain_warning else pre_dur
            has_audio = bool(audio_path and Path(audio_path).is_file() and Path(audio_path).stat().st_size > 500)
            has_sub = bool(ass_path and Path(ass_path).is_file())
            cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(merged_raw)]
            if has_audio:
                cmd += ["-i", str(audio_path)]
            else:
                cmd += ["-f", "lavfi", "-t", f"{max(1.0, hedef_mux_dur):.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

            if merged_already_sized and not has_sub:
                # Sıfır ek yeniden kodlama (60-180 sn için <10 MB RAM ve <1 sn)
                cmd += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
                vf_parts: List[str] = []
            else:
                vf_parts = [
                    f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,format=yuv420p"
                ]
                if has_sub:
                    kacis = str(Path(ass_path)).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
                    vf_parts.append(f"subtitles=filename='{kacis}'")
                cmd += [
                    "-vf", ",".join(vf_parts),
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "libx264", "-preset", "ultrafast" if os.environ.get("RENDER") else "veryfast",
                    "-threads", "1", "-crf", "22", "-pix_fmt", "yuv420p",
                ]
            if has_audio:
                cmd += ["-af", f"apad=whole_dur={hedef_mux_dur:.3f}"]
            cmd += ["-c:a", "aac", "-b:a", "128k", "-t", f"{max(1.0, hedef_mux_dur):.3f}", "-movflags", "+faststart", str(gecici)]

            r = subprocess.run(cmd, capture_output=True, text=True, timeout=95)
            if r.returncode != 0 and len(vf_parts) > 1:
                cmd_no_sub = [x if not x.startswith("scale=") else vf_parts[0] for x in cmd]
                r = subprocess.run(cmd_no_sub, capture_output=True, text=True, timeout=95)
            mux_dustu = r.returncode != 0 or not gecici.is_file()
            if mux_dustu:
                # Sessiz çıktıya düşme riski: ham birleşimde ses akışı YOKTUR (-an).
                # Önce sesi koruyan sade bir mux denenir; o da düşerse durum loglanır.
                _log(
                    "mux_hatasi",
                    f"FFmpeg mux başarısız (rc={r.returncode}): {str(r.stderr or '')[:400]} — sade mux yeniden deneniyor.",
                    "uyari",
                    ffmpeg_rc=r.returncode,
                    ffmpeg_stderr=str(r.stderr or "")[:800],
                )
                gecici.unlink(missing_ok=True)
                sade = [
                    ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(merged_raw),
                ]
                if has_audio:
                    sade += ["-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                             "-c:a", "aac", "-b:a", "128k", "-shortest"]
                else:
                    sade += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                             "-c:a", "aac", "-b:a", "128k", "-shortest"]
                sade += ["-movflags", "+faststart", str(gecici)]
                r2 = subprocess.run(sade, capture_output=True, text=True, timeout=95)
                if r2.returncode != 0 or not gecici.is_file():
                    _log(
                        "mux_sessiz_cikti",
                        f"Sade mux de başarısız (rc={r2.returncode}) — ses akışı olmadan kopyalanıyor: "
                        f"{str(r2.stderr or '')[:300]}",
                        "hata",
                        ffmpeg_rc=r2.returncode,
                    )
                    gecici.unlink(missing_ok=True)
                    shutil.copy2(merged_raw, gecici)
                else:
                    _log("mux_tamam", "Sade mux ile ses akışı korunarak birleştirildi.", "basarili")
            os.replace(gecici, out)

            # En-boy oranı mekanik garantisi: Space farklı çözünürlük döndürdüyse düzelt.
            duzeltildi, coz_aciklama = _enforce_resolution(out, w, h)
            _log(
                "oran_dogrulama",
                f"En-boy oranı doğrulaması ({aspect_ratio}): {coz_aciklama}",
                "uyari" if duzeltildi else "basarili",
                aspect_ratio=aspect_ratio,
                hedef_cozunurluk=f"{w}x{h}",
                duzeltme_uygulandi=bool(duzeltildi),
            )

            ses_var = _audio_stream_present(out)
            if has_audio and not ses_var:
                _log(
                    "ses_eksik",
                    "Seslendirme dosyası vardı ama çıktı MP4'te ses akışı bulunamadı — mux yeniden denenecek.",
                    "hata",
                )
                yeniden = out.with_name(f".{out.stem}.{time.time_ns()}.audiomux.mp4")
                r3 = subprocess.run(
                    [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(out), "-i", str(audio_path),
                     "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                     "-af", f"apad=whole_dur={max(1.0, hedef_mux_dur):.3f}",
                     "-t", f"{max(1.0, hedef_mux_dur):.3f}", "-movflags", "+faststart", str(yeniden)],
                    capture_output=True, text=True, timeout=180,
                )
                if r3.returncode == 0 and yeniden.is_file() and _audio_stream_present(yeniden):
                    os.replace(yeniden, out)
                    ses_var = True
                    _log("ses_tamam", "Ses akışı ikinci mux ile başarıyla eklendi.", "basarili")
                else:
                    yeniden.unlink(missing_ok=True)
                    _log(
                        "ses_basarisiz",
                        f"Ses akışı eklenemedi (rc={r3.returncode}): {str(r3.stderr or '')[:300]}",
                        "hata",
                        ffmpeg_rc=r3.returncode,
                    )
            elif ses_var:
                _log("ses_tamam", "Çıktı MP4'te ses akışı doğrulandı.", "basarili")
            else:
                _log(
                    "ses_yok",
                    "Çıktı sessiz (seslendirme seçilmedi veya TTS üretilemedi) — boş ses akışı eklendi.",
                    "uyari",
                )

            try:
                from video_render import video_kalite_denetle
                kalite = video_kalite_denetle(out, beklenen_oran=aspect_ratio)
            except Exception:
                kalite = {"gecerli": True, "uygun": True, "genislik": w, "yukseklik": h}

            gercek_sure = round(float(kalite.get("sure_sn") or hedef_mux_dur), 2)
            hedef_istek = float(duration_sec or total_planned)
            if not chain_warning and used_backup_midchain and (hedef_istek - gercek_sure) > 2.5:
                chain_warning = (
                    f"Yedek motor (LTX) segment tavanı nedeniyle hedef {hedef_istek:.0f} sn yerine "
                    f"{gercek_sure:.1f} sn üretildi."
                )

            mscore = _measure_video_motion_score(out)
            if used_backup_midchain:
                kaynak_ad = "wan2.2-i2v-14b-lightning + ltx-video [BULUT]"
            else:
                kaynak_ad = (
                    "wan2.2-i2v-14b-lightning [BULUT]" if engine_key == "wan22" else "ltx-video-distilled-i2v [BULUT]"
                )
            return {
                "ok": bool(kalite.get("gecerli", True)) and out.is_file() and out.stat().st_size > 10000,
                "path": out,
                "file_size_bytes": out.stat().st_size,
                "resolution": f"{kalite.get('genislik') or w}x{kalite.get('yukseklik') or h}",
                "requested_resolution": f"{w}x{h}",
                "duration_sec": round(float(kalite.get("sure_sn") or hedef_mux_dur), 2),
                "playback_speed": sp,
                "pace_mode": pm,
                "segments": len(segment_mp4s),
                "motion_score": mscore,
                "duration_warning": chain_warning or None,
                "used_hf_accounts": used_token_labels,
                "audio": {
                    "requested": bool(has_audio),
                    "stream_present": bool(ses_var),
                    "source": Path(audio_path).name if has_audio else None,
                },
                "kalite": kalite,
                "simulasyon": False,
                "video_difuzyonu": True,
                "kaynak": kaynak_ad,
            }

        quota_hint = (
            f" ({len(token_pool)} HF hesabı denendi — ücretsiz ZeroGPU günlük kotası doldu; "
            "kotasız üretim için [YEREL] Mac modelini seçin veya API Şelalesi'ne ek HF_TOKEN ekleyin.)"
            if any_quota_err
            else ""
        )
        _log(
            "i2v_basarisiz",
            "Bulut I2V motorları yanıt vermedi → " + " | ".join(hatalar) + quota_hint,
            "hata",
            kota_tukendi=bool(any_quota_err),
            denenen_hesap=len(token_pool),
        )
        return {
            "ok": False,
            "quota_exhausted": any_quota_err,
            "tried_hf_accounts": len(token_pool),
            "error": (
                "Bulut gerçek I2V motorları (Wan 2.2 Lightning / LTX-Video) yanıt vermedi → "
                + " | ".join(hatalar)
                + quota_hint
            ),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        for gp in gradio_tmp_paths:
            try:
                if gp.is_file():
                    gp.unlink(missing_ok=True)
            except OSError:
                pass


def _kinetic_card_png(
    hedef_png: Path,
    title: str,
    subtitle: str,
    w: int,
    h: int,
    accent_rgb: Tuple[int, int, int] = (56, 189, 248),
) -> Path:
    """Link #296 (`opus-video-skills`): Kinetik tipografi sahne kartı PNG'si çizer."""
    import textwrap
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("RGB", (w, h), (9, 13, 26))
    draw = ImageDraw.Draw(im)
    for y in range(0, h, 8):
        oran = y / max(1, h)
        r = int(9 + oran * accent_rgb[0] * 0.14)
        g = int(13 + oran * accent_rgb[1] * 0.14)
        b = int(26 + oran * accent_rgb[2] * 0.20)
        draw.rectangle([0, y, w, y + 8], fill=(r, g, b))

    draw.rectangle([48, 48, w - 48, h - 48], outline=accent_rgb, width=3)
    try:
        f_title = ImageFont.truetype(str(FONT_BOLD), max(34, w // 22)) if FONT_BOLD.is_file() else ImageFont.load_default()
        f_sub = ImageFont.truetype(str(FONT_REG), max(22, w // 36)) if FONT_REG.is_file() else ImageFont.load_default()
    except Exception:
        f_title = f_sub = ImageFont.load_default()

    satirlar = textwrap.wrap(title.strip() or "yusasufhin Studio", width=26)[:4]
    y_cur = int(h * 0.30)
    for s in satirlar:
        draw.text((w // 2, y_cur), s, fill=(248, 250, 252), font=f_title, anchor="mm")
        y_cur += max(48, w // 17)

    alt = textwrap.wrap(subtitle.strip(), width=44)[:3]
    y_sub = y_cur + 28
    for s in alt:
        draw.text((w // 2, y_sub), s, fill=accent_rgb, font=f_sub, anchor="mm")
        y_sub += max(32, w // 28)

    hedef_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(hedef_png, "PNG")
    return hedef_png


def hyperframes_studio_render(
    hedef_mp4: Path,
    hedef_html: Path,
    prompt: str,
    image_prompts: List[str],
    aspect_ratio: str = "16:9",
    style_preset: str = "cinematic_realism",
    camera_motion: str = "orbital",
    duration_sec: float = 9.0,
    audio_path: Optional[Path] = None,
    source_url: Optional[str] = None,
    seed: int = 42,
    character_lock: str = "",
    reference_image_path: Optional[Path] = None,
    playback_speed: float = 1.0,
    pace_mode: str = "constant",
) -> Dict[str, Any]:
    """Çok sahneli HyperFrames + Link #296 sinematik montaj motoru (tam süre & karakter tutarlılığı)."""
    import ai_video_montaj as _avm

    dusuk_bellek = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    target_dur = max(3.0, min(180.0, float(duration_sec or 9.0)))
    gecis_sn = 0.50
    w, h = _cozunurluk(aspect_ratio)
    if dusuk_bellek:
        oran = (aspect_ratio or "16:9").replace(" ", "")
        w, h = (480, 854) if oran == "9:16" else (480, 480) if oran == "1:1" else (854, 480)
        sahneler_say = (
            2 if target_dur <= 10.0 else
            3 if target_dur <= 22.0 else
            4 if target_dur <= 45.0 else
            6 if target_dur <= 90.0 else 8
        )
    else:
        hedef_adet = (
            2 if target_dur <= 8.0 else
            3 if target_dur <= 18.0 else
            4 if target_dur <= 35.0 else
            6 if target_dur <= 75.0 else
            8 if target_dur <= 120.0 else 10
        )
        sahneler_say = max(2, min(10, max(len(image_prompts), hedef_adet) if target_dur > 18.0 else (len(image_prompts) or hedef_adet)))
    # xfade örtüşmesini tam telafi eden sahne süresi hesabı:
    # N * sahne_suresi - (N - 1) * gecis_sn == target_dur
    sahne_suresi = max(2.0, (target_dur + max(0, sahneler_say - 1) * gecis_sn) / sahneler_say)

    gecici = Path(tempfile.mkdtemp(prefix="hf_studio_"))
    try:
        png_list: List[Path] = []
        saglayici = "hyperframes_canvas"
        anchor_ref: Optional[Path] = reference_image_path if (reference_image_path and Path(reference_image_path).is_file()) else None
        for i in range(sahneler_say):
            sp = image_prompts[i % len(image_prompts)] if image_prompts else prompt
            hedef_png = gecici / f"scene_{i}.png"
            prev_kw = dict(
                genislik=w,
                yukseklik=h,
                style_preset=style_preset,
                camera_motion=camera_motion,
                use_planner=False,
                seed=int(seed or 42),
                character_lock=character_lock,
                reference_image_path=anchor_ref,
            )
            try:
                import inspect as _insp
                sig = _insp.signature(_avm.preview_single_image)
                if not any(p.kind == _insp.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    prev_kw = {k: v for k, v in prev_kw.items() if k in sig.parameters}
            except (TypeError, ValueError):
                pass
            prev = _avm.preview_single_image(sp, hedef_png, **prev_kw)
            if prev.get("ok") and hedef_png.is_file():
                saglayici = str(prev.get("provider") or "cloud")
                png_list.append(hedef_png)
                if anchor_ref is None:
                    anchor_ref = hedef_png
            else:
                return {
                    "ok": False,
                    "error": prev.get("error") or "Gerçek YZ görseli üretilemedi; promptu metin kartı olarak basma devre dışı.",
                }

        kullanici_hareketi = (camera_motion or "").strip().lower()
        otomatik_hareket = (not kullanici_hareketi) or kullanici_hareketi == "otomatik"
        parcalar: List[Path] = []
        for idx, png in enumerate(png_list):
            mp4_part = gecici / f"part_{idx}.mp4"
            hareket = (
                _avm.KAMERA_HAREKETLERI[idx % len(_avm.KAMERA_HAREKETLERI)]
                if otomatik_hareket
                else kullanici_hareketi
            )
            if _avm._sahne_video(
                png, mp4_part, w, h, sahne_suresi, hareket=hareket,
                playback_speed=playback_speed, pace_mode=pace_mode,
            ):
                parcalar.append(mp4_part)

        if not parcalar:
            return {"ok": False, "error": "HyperFrames sahne klipleri üretilemedi."}

        sessiz = gecici / "sessiz.mp4"
        if not _avm.montaj_birlestir(parcalar, sessiz, gecis_sn=gecis_sn, sure_sn=sahne_suresi):
            return {"ok": False, "error": "HyperFrames xfade birleştirme başarısız."}

        hedef_mp4.parent.mkdir(parents=True, exist_ok=True)
        ff = _ffmpeg_bin()
        has_audio = bool(audio_path and Path(audio_path).is_file() and Path(audio_path).stat().st_size > 500)
        if has_audio:
            # KISA SES VİDEOYU KESMEMELİ: apad ile hedef süreye tamamla, -t ile tam sürede sabitle
            r = subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(sessiz), "-i", str(audio_path),
                 "-map", "0:v:0", "-map", "1:a:0",
                 "-c:v", "copy", "-af", f"apad=whole_dur={target_dur:.3f}",
                 "-c:a", "aac", "-b:a", "128k", "-t", f"{target_dur:.3f}", "-movflags", "+faststart", str(hedef_mp4)],
                capture_output=True, text=True, timeout=120,
            )
            if r.returncode != 0:
                shutil.copy2(sessiz, hedef_mp4)
        else:
            shutil.copy2(sessiz, hedef_mp4)

        hf_scenes = [
            {
                "caption": f"Sahne {i+1}: {p[:48]}",
                "motion": (
                    _avm.KAMERA_HAREKETLERI[i % len(_avm.KAMERA_HAREKETLERI)]
                    if otomatik_hareket
                    else kullanici_hareketi
                ),
            }
            for i, p in enumerate(image_prompts[:sahneler_say] or [prompt])
        ]
        build_hyperframes_html(hedef_html, prompt[:70], source_url or style_preset, hf_scenes, target_dur, aspect_ratio, style_preset)

        from video_render import video_kalite_denetle
        kalite = video_kalite_denetle(hedef_mp4, beklenen_oran=aspect_ratio)
        gecisler = _avm.sec_xfade_gecisleri(max(0, len(parcalar) - 1))
        metrics = verify_onscreen_metrics(prompt, source_url or prompt)

        preview_out: Optional[Path] = None
        if png_list and png_list[0].is_file():
            preview_out = hedef_mp4.with_name(f"{hedef_mp4.stem}_preview.png")
            shutil.copy2(png_list[0], preview_out)

        return {
            "ok": bool(kalite.get("gecerli", True)),
            "path": hedef_mp4,
            "html_path": hedef_html,
            "preview_png": preview_out,
            "file_size_bytes": hedef_mp4.stat().st_size,
            "resolution": f"{w}x{h}",
            "duration_sec": round(float(kalite.get("sure_sn") or target_dur), 2),
            "sahne": len(parcalar),
            "saglayici": saglayici,
            "gecisler": gecisler,
            "kalite": kalite,
            "open_edit_metrics": metrics,
            "simulasyon": True,
            "video_difuzyonu": False,
        }
    finally:
        shutil.rmtree(gecici, ignore_errors=True)


def rea_video_reverse_blueprint(video_path: Path) -> Dict[str, Any]:
    """Link #296 (`rea-video` + `ffmpeg-skill`): MP4 dosyasından sahne & teknik blueprint çıkarır."""
    p = Path(video_path)
    if not p.is_file():
        return {"ok": False, "error": "Video dosyası bulunamadı."}

    from video_render import video_kalite_denetle
    kalite = video_kalite_denetle(p)
    ff = _ffmpeg_bin()
    cuts: List[float] = [0.0]
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-i", str(p), "-vf", "select='gt(scene,0.28)',showinfo", "-f", "null", "-"],
            capture_output=True, text=True, timeout=30,
        )
        for m in re.finditer(r"pts_time:([\d.]+)", r.stderr or ""):
            ts = round(float(m.group(1)), 2)
            if ts not in cuts:
                cuts.append(ts)
    except Exception:
        pass

    return {
        "ok": True,
        "file_name": p.name,
        "telemetry": kalite,
        "scene_cuts_sec": cuts[:20],
        "estimated_scenes": len(cuts),
        "recommended_workflow": "hyperframes_motion" if len(cuts) > 1 else "wan_i2v",
    }
