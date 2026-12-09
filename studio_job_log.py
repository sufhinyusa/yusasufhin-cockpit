#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
studio_job_log.py — Stüdyo video işleri için ayrıntılı, kalıcı ve canlı log hattı
=================================================================================
`yusasufhin.com` video üretim sürecinde "hangi aşamada ne oldu?" sorusunu
kanıtla yanıtlamak için her iş (`job_id`) başına zaman damgalı olay kaydı tutar.

Özellikler
----------
* **Kalıcı**: `DATA_DIR/job_logs/<job_id>.jsonl` (satır başına bir olay, ekleme-only).
* **Canlı**: süreç içi halka tampon (`_ring`) sayesinde arka plan işçisi yazarken
  HTTP ucu anında okuyabilir; dosya okuması gerekmez.
* **Kırpma**: iş başına en fazla `_MAX_EVENTS_PER_JOB` olay bellekte, dosyada
  `_MAX_FILE_BYTES` sınırı korunur (Piknik Prensibi: sınırsız büyüme yok).
* **Güvenli**: `job_id` beyaz liste ile temizlenir (yol kaçışı imkânsız).

Kural 1 (Dürüstlük): bu modül yalnızca gerçekten olan biteni yazar; hiçbir olay
uydurulmaz, başarısız adım "basarisiz" düzeyiyle kaydedilir.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_MAX_EVENTS_PER_JOB = 400
_MAX_FILE_BYTES = 512 * 1024
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

_lock = threading.RLock()
_data_dir: Optional[Path] = None
_ring: Dict[str, List[Dict[str, Any]]] = {}


def configure(data_dir: Path | str) -> None:
    """Log kökünü (`DATA_DIR`) bir kez bağlar; farklı dizin verilirse günceller."""
    global _data_dir
    with _lock:
        _data_dir = Path(data_dir)


def _temiz_job_id(job_id: Any) -> str:
    jid = str(job_id or "").strip()
    if not _JOB_ID_RE.match(jid):
        return "bilinmeyen-is"
    return jid


def _log_dir() -> Optional[Path]:
    if _data_dir is None:
        return None
    return _data_dir / "job_logs"


def path_for(job_id: str) -> Optional[Path]:
    """İşin JSONL log dosyasının yolu (dizin bağlanmadıysa None)."""
    d = _log_dir()
    if d is None:
        return None
    return d / f"{_temiz_job_id(job_id)}.jsonl"


def log_event(
    job_id: str,
    stage: str,
    message: str,
    level: str = "info",
    **extra: Any,
) -> Dict[str, Any]:
    """Bir olayı halka tampona ve JSONL dosyasına yazar; yazılan olayı döner.

    `level`: info | uyari | hata | basarili (serbest metin, UI renklendirir).
    `extra`: ek alanlar (engine, segment, aspect_ratio, ffmpeg_stderr …).
    """
    jid = _temiz_job_id(job_id)
    olay: Dict[str, Any] = {
        "ts": round(time.time(), 3),
        "saat": time.strftime("%H:%M:%S", time.localtime()),
        "job_id": jid,
        "asama": str(stage or "genel")[:80],
        "mesaj": str(message or "")[:1200],
        "duzey": str(level or "info")[:20],
    }
    for k, v in (extra or {}).items():
        if v is None:
            continue
        if isinstance(v, (str, int, float, bool)):
            olay[str(k)[:40]] = v if not isinstance(v, str) else v[:600]
        else:
            try:
                olay[str(k)[:40]] = json.loads(json.dumps(v, ensure_ascii=False, default=str))
            except (TypeError, ValueError):
                olay[str(k)[:40]] = str(v)[:600]

    with _lock:
        kuyruk = _ring.setdefault(jid, [])
        kuyruk.append(olay)
        if len(kuyruk) > _MAX_EVENTS_PER_JOB:
            del kuyruk[: len(kuyruk) - _MAX_EVENTS_PER_JOB]
        yol = path_for(jid)
        if yol is not None:
            try:
                yol.parent.mkdir(parents=True, exist_ok=True)
                if yol.is_file() and yol.stat().st_size > _MAX_FILE_BYTES:
                    # Dosya tavanı aşıldı: en yeni yarıyı koru (atomik yeniden yazım)
                    satirlar = yol.read_text(encoding="utf-8", errors="ignore").splitlines()
                    tut = satirlar[len(satirlar) // 2 :]
                    gecici = yol.with_name(f".{yol.name}.{os.getpid()}.tmp")
                    gecici.write_text("\n".join(tut) + "\n", encoding="utf-8")
                    os.replace(gecici, yol)
                with yol.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(olay, ensure_ascii=False) + "\n")
            except OSError:
                pass
    return olay


def tail(job_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    """İşin son `limit` olayını döner (bellek varsa bellekten, yoksa dosyadan)."""
    jid = _temiz_job_id(job_id)
    with _lock:
        kuyruk = _ring.get(jid)
        if kuyruk:
            return list(kuyruk[-max(1, int(limit)) :])
    return read_events(jid, limit=limit)


def read_events(job_id: str, limit: int = 200) -> List[Dict[str, Any]]:
    """İşin olaylarını (en fazla `limit`) kronolojik sırayla döner."""
    jid = _temiz_job_id(job_id)
    limit = max(1, min(_MAX_EVENTS_PER_JOB, int(limit)))
    with _lock:
        kuyruk = _ring.get(jid) or []
        if kuyruk:
            return list(kuyruk[-limit:])
    yol = path_for(jid)
    if yol is None or not yol.is_file():
        return []
    try:
        satirlar = yol.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    olaylar: List[Dict[str, Any]] = []
    for satir in satirlar[-limit:]:
        satir = satir.strip()
        if not satir:
            continue
        try:
            veri = json.loads(satir)
        except json.JSONDecodeError:
            continue
        if isinstance(veri, dict):
            olaylar.append(veri)
    return olaylar


def clear(job_id: str) -> None:
    """İşin bellek kaydını ve log dosyasını siler (Piknik Prensibi temizliği)."""
    jid = _temiz_job_id(job_id)
    with _lock:
        _ring.pop(jid, None)
        yol = path_for(jid)
        if yol is not None:
            try:
                yol.unlink(missing_ok=True)
            except OSError:
                pass
