# -*- coding: utf-8 -*-
"""openshorts_motor.py — Openshorts tarzı uzun videodan otomatik 9:16 viral Shorts/Reels kesici.

Filigransız, yerel FFmpeg ile çalışır (`shell=False`):
- Uzun videonun süresini `ffprobe` ile ölçer,
- En verimli zaman aralıklarını planlar,
- Her klibi akıllı dikey 1080x1920 (`9:16`) kadraj + H.264/AAC ile keser.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yusasufhin.openshorts")


def _dizin_icinde_mi(kok: Path, hedef: Path) -> bool:
    try:
        k = os.path.normcase(str(kok.resolve()))
        h = os.path.normcase(str(hedef.resolve()))
        return os.path.commonpath([k, h]) == k
    except ValueError:
        return False


def video_suresi_al(video_yolu: Path) -> float:
    """`ffprobe` ile videonun toplam saniye süresini döner."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not video_yolu.is_file():
        return 0.0
    try:
        res = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "json",
                str(video_yolu),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        if res.returncode != 0:
            return 0.0
        veri = json.loads(res.stdout or "{}")
        return max(0.0, float((veri.get("format") or {}).get("duration") or 0.0))
    except (OSError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError):
        return 0.0


def viral_kesitleri_planla(
    toplam_sure_sn: float,
    *,
    klip_sayisi: int = 3,
    klip_suresi_sn: int = 45,
) -> List[Dict[str, float]]:
    """Uzun videodan eşit dağılımlı ve giriş/çıkış boşluklarından kaçınan viral kesit planı üretir."""
    sure = max(0.0, float(toplam_sure_sn))
    if sure < 5.0:
        return []
    adet = max(1, min(int(klip_sayisi), 10))
    hedef_klip = max(8.0, min(float(klip_suresi_sn), 90.0, sure))

    if sure <= hedef_klip * 1.15 or adet == 1:
        return [{"index": 1, "start_sec": 0.0, "duration_sec": round(min(sure, hedef_klip), 2)}]

    marj = min(sure * 0.05, 10.0)
    kullanilabilir = max(hedef_klip, sure - 2 * marj - hedef_klip)
    adim = kullanilabilir / max(1, adet - 1)
    plan: List[Dict[str, float]] = []
    for i in range(adet):
        bas = round(min(sure - hedef_klip, marj + i * adim), 2)
        plan.append({"index": i + 1, "start_sec": max(0.0, bas), "duration_sec": round(hedef_klip, 2)})
    return plan


def dikey_shorts_kes(
    video_yolu: Path,
    cikti_dizini: Path,
    izinli_kok: Path,
    *,
    klip_sayisi: int = 3,
    klip_suresi_sn: int = 45,
    on_ek: str = "short",
) -> Dict[str, Any]:
    """Doğrulanmış videodan filigransız 1080x1920 (9:16) Shorts klipleri üretir."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "error": "Sunucuda `ffmpeg` bulunamadı.", "clips": []}

    kaynak = Path(video_yolu)
    if kaynak.is_symlink() or not kaynak.is_file() or not _dizin_icinde_mi(izinli_kok, kaynak):
        return {"ok": False, "error": "İzin dışı veya geçersiz kaynak video yolu.", "clips": []}

    hedef_dir = Path(cikti_dizini)
    if not _dizin_icinde_mi(izinli_kok, hedef_dir):
        return {"ok": False, "error": "İzin dışı çıktı dizini.", "clips": []}
    hedef_dir.mkdir(parents=True, exist_ok=True)

    toplam_sure = video_suresi_al(kaynak)
    if toplam_sure < 5.0:
        return {"ok": False, "error": f"Video süresi çok kısa veya okunamadı ({toplam_sure:.1f}s).", "clips": []}

    plan = viral_kesitleri_planla(toplam_sure, klip_sayisi=klip_sayisi, klip_suresi_sn=klip_suresi_sn)
    temiz_onek = "".join(c for c in str(on_ek or "short") if c.isalnum() or c in ("_", "-"))[:24] or "short"
    klipler: List[Dict[str, Any]] = []

    for og in plan:
        cikti = hedef_dir / f"{temiz_onek}_{int(og['index'])}.mp4"
        cmd = [
            ffmpeg, "-y",
            "-ss", str(og["start_sec"]),
            "-i", str(kaynak),
            "-t", str(og["duration_sec"]),
            "-vf", "scale=-2:1920,crop=1080:1920:(iw-1080)/2:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(cikti),
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, shell=False)
            if r.returncode == 0 and cikti.is_file() and cikti.stat().st_size > 10_000:
                klipler.append({
                    "index": int(og["index"]),
                    "start_sec": og["start_sec"],
                    "duration_sec": og["duration_sec"],
                    "path": str(cikti),
                    "filename": cikti.name,
                    "size_bytes": cikti.stat().st_size,
                })
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Openshorts klip %s hatası: %s", og["index"], exc)

    return {
        "ok": bool(klipler),
        "source_duration_sec": round(toplam_sure, 2),
        "requested_clips": len(plan),
        "created_clips": len(klipler),
        "clips": klipler,
    }
