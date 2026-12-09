# -*- coding: utf-8 -*-
"""openmontage_pipeline.py — OpenMontage birleşik prodüksiyon zaman çizelgesi + açık kaynak GPU motor kataloğu.

yusasufhin.com Video/Müzik Stüdyosu için:
1. Araştırma → Senaryo → Sahne/Zaman Çizelgesi → Render (`hyperframes_motor` / `gpu_worker` / `openshorts_motor`)
   akışını tek bir doğrulanabilir JSON zaman çizelgesinde birleştirir.
2. Havuzdan seçilen açık kaynak GPU motorlarının (`FramePack`, `Wan 2.2`, `LivePortrait`, `MuseTalk`, `ACE-Step-1.5`)
   dürüst donanım/VRAM gereksinimlerini ve çalışma modlarını kataloglar (sahte kurulum iddiası yapmaz).
"""

from __future__ import annotations

from typing import Any, Dict, List

GPU_ACIK_KAYNAK_MOTORLAR: List[Dict[str, Any]] = [
    {
        "id": "framepack_6gb",
        "name": "FramePack (6 GB VRAM · 30 fps 60s)",
        "category": "video_i2v",
        "repo": "https://github.com/lllyasviel/FramePack",
        "license": "Apache-2.0",
        "min_vram_gb": 6,
        "execution": "gpu_worker",
        "note": "Ücretsiz Colab T4 / Kaggle GPU (15-16 GB VRAM) üzerinde rahat çalışır.",
    },
    {
        "id": "wan22_i2v",
        "name": "Wan 2.2 (Sinematik T2V/I2V)",
        "category": "video_t2v_i2v",
        "repo": "https://github.com/Wan-AI/Wan2.2",
        "license": "Apache-2.0",
        "min_vram_gb": 12,
        "execution": "gpu_worker",
        "note": "Ticari kullanıma açık sinematik video üretimi; Kaggle/Colab GPU işçisi gerektirir.",
    },
    {
        "id": "liveportrait_talk",
        "name": "LivePortrait (Fotoğraf Konuşturma)",
        "category": "talking_head",
        "repo": "https://github.com/KwaiVGI/LivePortrait",
        "license": "MIT",
        "min_vram_gb": 6,
        "execution": "gpu_worker",
        "note": "character_store.py karakter görsellerini yüz ifadesiyle canlandırır.",
    },
    {
        "id": "musetalk_lipsync",
        "name": "MuseTalk (Gerçek Zamanlı Dudak Senkronu)",
        "category": "lipsync",
        "repo": "https://github.com/TMElyralab/MuseTalk",
        "license": "MIT",
        "min_vram_gb": 6,
        "execution": "gpu_worker",
        "note": "Seslendirme/TTS çıktısını karakter yüzüne hassas dudak senkronuyla eşler.",
    },
    {
        "id": "openshorts_916",
        "name": "Openshorts (Yerel FFmpeg 9:16 Viral Kesici)",
        "category": "shorts_cutter",
        "repo": "local://openshorts_motor.py",
        "license": "Yerel",
        "min_vram_gb": 0,
        "execution": "local_cpu",
        "note": "Sunucuda sıfır GPU ile uzun videoları filigransız 1080x1920 kliplere böler.",
    },
    {
        "id": "gpu-acestep-1.5",
        "name": "ACE-Step 1.5 (Ücretsiz Açık Kaynak Müzik)",
        "category": "music",
        "repo": "https://huggingface.co/ACE-Step/acestep-v15-xl-turbo-diffusers",
        "license": "Apache-2.0",
        "min_vram_gb": 8,
        "execution": "gpu_worker",
        "note": "music_studio.py içinde aktif — Suno olmadan vokal+enstrümantal üretim.",
    },
]


def openmontage_plan_olustur(
    konu: str,
    *,
    sure_sn: int = 30,
    en_boy: str = "9:16",
    hedef_motor: str = "hyperframes_motion",
    karakter_adi: str = "",
) -> Dict[str, Any]:
    """Tek bir konudan OpenMontage uyumlu çok-sahnelli kurgu zaman çizelgesi üretir."""
    temiz_konu = str(konu or "").strip()[:240]
    if not temiz_konu:
        raise ValueError("Prodüksiyon konusu boş olamaz.")

    toplam = max(12, min(int(sure_sn), 180))
    oran = en_boy if en_boy in ("9:16", "16:9", "1:1") else "9:16"
    s1 = max(3, round(toplam * 0.16))
    s2 = max(4, round(toplam * 0.34))
    s3 = max(4, round(toplam * 0.34))
    s4 = max(3, toplam - (s1 + s2 + s3))

    sahneler = [
        {
            "scene": 1,
            "role": "hook",
            "duration_sec": s1,
            "visual_cue": f"{temiz_konu} — yüksek kontrastlı açılış kancası ve kinetik başlık",
            "camera": "fast_push_in",
            "narration_hint": f"İlk {s1} saniyede izleyiciyi durduran doğrudan soru/çarpıcı gerçek.",
        },
        {
            "scene": 2,
            "role": "problem_context",
            "duration_sec": s2,
            "visual_cue": f"{temiz_konu} — temel sorun ve sayısal/görsel kanıt kartı",
            "camera": "steady_pan",
            "narration_hint": "Kısa cümlelerle somut bağlam ve tek ana fikir.",
        },
        {
            "scene": 3,
            "role": "solution_demo",
            "duration_sec": s3,
            "visual_cue": f"{temiz_konu} — çalışan çözüm/karşılaştırma görseli",
            "camera": "split_compare",
            "narration_hint": "Adım adım uygulanabilir sonuç ve fark.",
        },
        {
            "scene": 4,
            "role": "cta_outro",
            "duration_sec": s4,
            "visual_cue": "Temiz kapanış kartı + marka imzası",
            "camera": "slow_pull_out",
            "narration_hint": "Tek net eylem çağrısı.",
        },
    ]

    return {
        "pipeline": "openmontage_v1",
        "topic": temiz_konu,
        "total_duration_sec": s1 + s2 + s3 + s4,
        "aspect_ratio": oran,
        "target_engine": str(hedef_motor or "hyperframes_motion").strip()[:48],
        "character": str(karakter_adi or "").strip()[:60],
        "audio_track": {"music_engine": "gpu-acestep-1.5", "tts": "gemini_audio_or_local"},
        "scenes": sahneler,
    }
