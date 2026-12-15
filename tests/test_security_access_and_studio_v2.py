# -*- coding: utf-8 -*-
"""test_security_access_and_studio_v2.py — yusasufhin.com Güvenlik & IP İzleme + Stüdyo v2 pinleri."""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

_KOK = Path(__file__).resolve().parents[1]
if str(_KOK) not in sys.path:
    sys.path.insert(0, str(_KOK))

import pytest
from fastapi.testclient import TestClient

import main as cockpit_main
from openmontage_pipeline import GPU_ACIK_KAYNAK_MOTORLAR, openmontage_plan_olustur
from openshorts_motor import dikey_shorts_kes, viral_kesitleri_planla
from security_access_log import SecurityAccessLog, siniflandir_istek


def test_01_saldiri_siniflandirma_ve_sqlite_deposu(tmp_path: Path) -> None:
    """Saldırı imzaları doğru sınıflandırılır, gizli sorgular maskelenir, loopback engellenemez."""
    assert siniflandir_istek("GET", "/.env", "", "curl/8", 404)[:2] == ("env_secret_probe", "critical")
    assert siniflandir_istek("GET", "/../../etc/passwd", "", "Mozilla", 404)[:2] == ("path_traversal", "critical")
    assert siniflandir_istek("GET", "/search", "q=1' UNION SELECT 1,2", "Mozilla", 200)[:2] == ("sqli_probe", "high")
    assert siniflandir_istek("GET", "/page", "x=<script>alert(1)</script>", "Mozilla", 200)[:2] == ("xss_probe", "high")
    assert siniflandir_istek("GET", "/", "", "sqlmap/1.8", 200)[:2] == ("scanner_probe", "high")
    assert siniflandir_istek("GET", "/wp-login.php", "", "Mozilla", 404)[:2] == ("scanner_probe", "medium")
    assert siniflandir_istek("POST", "/api/auth/login", "", "Mozilla", 429)[:2] == ("auth_bruteforce", "high")
    assert siniflandir_istek("GET", "/", "", "Mozilla/5.0", 200)[:2] == ("normal", "info")

    log = SecurityAccessLog(tmp_path / "sec.db")
    log.kaydet(ip="198.51.100.7", method="GET", path="/.env", query="token=gizli123", status_code=404, user_agent="bot")
    log.kaydet(ip="198.51.100.8", method="GET", path="/", query="", status_code=200, user_agent="Mozilla/5.0")

    ozet = log.ozet_getir(saat=24)
    assert ozet["total_requests"] == 2
    assert ozet["unique_ips"] == 2
    assert ozet["total_attacks"] == 1
    assert ozet["critical_high_attacks"] == 1

    olaylar = log.olaylari_listele(only_attacks=True)
    assert len(olaylar) == 1
    assert olaylar[0]["ip"] == "198.51.100.7"
    assert "gizli123" not in olaylar[0]["query"]
    assert "MASKELENDI" in olaylar[0]["query"]

    with pytest.raises(ValueError):
        log.ip_engelle("127.0.0.1")
    with pytest.raises(ValueError):
        log.ip_engelle("203.0.113.5", caller_ip="203.0.113.5")

    log.ip_engelle("198.51.100.7", reason=".env taraması", hours=24)
    assert log.ip_engelli_mi("198.51.100.7")[0] is True
    assert log.ip_engeli_kaldir("198.51.100.7") is True
    assert log.ip_engelli_mi("198.51.100.7")[0] is False


def test_02_canli_api_guvenlik_paneli_ve_ip_engelleme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FastAPI middleware saldırıyı kaydeder; yalnız admin IP logunu görür ve IP engeller."""
    monkeypatch.setattr(cockpit_main, "DATA_DIR", tmp_path)
    orig_trusted = cockpit_main._is_trusted_proxy_ip
    monkeypatch.setattr(cockpit_main, "_is_trusted_proxy_ip", lambda ip: ip == "testclient" or orig_trusted(ip))
    cockpit_main._SECURITY_LOG_CACHE["dir"] = ""
    cockpit_main._SECURITY_LOG_CACHE["inst"] = None

    token = cockpit_main.create_session(user="Kurucu", prefix="tok", username="owner", role="admin", is_owner=True)
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(cockpit_main.app)

    # Yetkisiz yönetici güvenlik erişimi 401 dönmeli
    assert client.get("/api/admin/security/summary").status_code == 401

    # Dış saldırgan IP (Cloudflare proxy arkasından) /.env taraması yapsın
    saldiri_hdr = {"host": "yusasufhin.com", "cf-connecting-ip": "203.0.113.42", "cf-ipcountry": "DE"}
    client.get("/.env", headers=saldiri_hdr)
    client.get("/wp-login.php", headers=saldiri_hdr)

    # Yönetici özet ve olay listesinde bu IP'yi ve saldırıları görebilmeli
    r_sum = client.get("/api/admin/security/summary?hours=24", headers=headers)
    assert r_sum.status_code == 200
    d_sum = r_sum.json()
    assert d_sum["total_attacks"] >= 2
    assert any(row["ip"] == "203.0.113.42" and row["attacks"] >= 2 for row in d_sum["top_ips"])

    r_ev = client.get("/api/admin/security/events?only_attacks=true&ip=203.0.113.42", headers=headers)
    assert r_ev.status_code == 200
    assert any(e["attack_type"] == "env_secret_probe" for e in r_ev.json()["events"])

    # Yönetici IP'yi engellediğinde sonraki istek anında 403 yemeli
    r_blk = client.post("/api/admin/security/block", json={"ip": "203.0.113.42", "reason": "Tarama", "hours": 12}, headers=headers)
    assert r_blk.status_code == 200
    assert client.get("/", headers=saldiri_hdr).status_code == 403

    # Engel kaldırılınca erişim açılmalı
    r_unblk = client.post("/api/admin/security/unblock", json={"ip": "203.0.113.42"}, headers=headers)
    assert r_unblk.status_code == 200 and r_unblk.json()["removed"] is True
    assert client.get("/robots.txt", headers=saldiri_hdr).status_code == 200


def test_03_openshorts_openmontage_ve_studio_v2_uclari(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Openshorts planlama/yol koruması ve OpenMontage/GPU katalog uçları çalışır."""
    plan_os = viral_kesitleri_planla(300.0, klip_sayisi=3, klip_suresi_sn=45)
    assert len(plan_os) == 3
    assert all(p["duration_sec"] == 45.0 for p in plan_os)
    assert dikey_shorts_kes(Path("/etc/passwd"), tmp_path / "out", tmp_path)["ok"] is False

    om_plan = openmontage_plan_olustur("Yapay Zeka Güvenliği", sure_sn=32, en_boy="9:16")
    assert om_plan["pipeline"] == "openmontage_v1"
    assert len(om_plan["scenes"]) == 4
    assert sum(s["duration_sec"] for s in om_plan["scenes"]) == 32
    assert {m["id"] for m in GPU_ACIK_KAYNAK_MOTORLAR} >= {
        "framepack_6gb", "wan22_i2v", "liveportrait_talk", "musetalk_lipsync", "openshorts_916", "gpu-acestep-1.5"
    }

    token = cockpit_main.create_session(user="Kurucu", prefix="tok", username="owner", role="admin", is_owner=True)
    client = TestClient(cockpit_main.app)
    r_eng = client.get("/api/studio/opensource-engines", headers={"Authorization": f"Bearer {token}"})
    assert r_eng.status_code == 200 and len(r_eng.json()["engines"]) >= 6

    r_plan = client.post(
        "/api/studio/openmontage/plan",
        json={"topic": "Haftalık Teknoloji Özeti", "duration_sec": 30, "aspect_ratio": "9:16"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_plan.status_code == 200 and len(r_plan.json()["plan"]["scenes"]) == 4


def test_04_r2_snapshot_yedekleme_ve_geri_yukleme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SQLite Online Backup API ile R2'ye tutarlı anlık görüntü yüklenir ve yeni konteynerde geri yüklenir."""
    import cloud_storage

    r2_depo: dict[str, bytes] = {}

    monkeypatch.setattr(cloud_storage, "is_configured", lambda: True)

    def sahte_put(local_path: Path, key: str | None = None, content_type: str = "application/octet-stream") -> bool:
        r2_depo[str(key)] = Path(local_path).read_bytes()
        return True

    def sahte_ensure(local_path: Path, key: str | None = None) -> bool:
        if Path(local_path).is_file():
            return True
        veri = r2_depo.get(str(key))
        if not veri:
            return False
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        Path(local_path).write_bytes(veri)
        return True

    monkeypatch.setattr(cloud_storage, "put_file", sahte_put)
    monkeypatch.setattr(cloud_storage, "ensure_local", sahte_ensure)

    # 1. Konteyner: olay kaydet + IP engelle + senkron R2 yedeği al (gzip sıkıştırmalı)
    db1 = tmp_path / "c1" / "security_access.db"
    sec1 = SecurityAccessLog(db1)
    sec1.kaydet(ip="198.51.100.77", method="GET", path="/.env", status_code=404, user_agent="sqlmap")
    sec1.ip_engelle("198.51.100.77", reason="R2 kalıcılık testi", hours=48)
    assert sec1.r2_yedekle(force=True, async_mode=False) is True
    assert "state/security_access.db.gz" in r2_depo
    ham = gzip.decompress(r2_depo["state/security_access.db.gz"])
    assert ham.startswith(b"SQLite format 3\x00")
    assert len(r2_depo["state/security_access.db.gz"]) < len(ham)
    # Piknik prensibi: geçici .r2snap / .r2snap.gz dosyası bırakılmamalı
    assert list((tmp_path / "c1").glob("*.r2snap*")) == []

    # 2. Yeni (temiz) konteyner: disk boş, R2'den otomatik geri yüklenmeli
    db2 = tmp_path / "c2" / "security_access.db"
    sec2 = SecurityAccessLog(db2)
    engelli, neden = sec2.ip_engelli_mi("198.51.100.77")
    assert engelli is True and "R2 kalıcılık" in neden
    ozet = sec2.ozet_getir(saat=24)
    assert ozet["total_attacks"] >= 1
    assert ozet["storage"]["r2_configured"] is True
    assert ozet["storage"]["restored_from_r2"] is True
    assert ozet["storage"]["persistent"] is True


def test_05_r2_bozuk_indirme_guvenli_kurtarma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R2'den bozuk/SQLite-olmayan dosya gelirse çökmez, temiz veritabanı başlatır."""
    import cloud_storage

    monkeypatch.setattr(cloud_storage, "is_configured", lambda: True)

    def sahte_bozuk_ensure(local_path: Path, key: str | None = None) -> bool:
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        Path(local_path).write_bytes(b"NOT_A_VALID_SQLITE_FILE_1234567890" * 10)
        return True

    monkeypatch.setattr(cloud_storage, "ensure_local", sahte_bozuk_ensure)
    monkeypatch.setattr(cloud_storage, "put_file", lambda *a, **kw: True)

    db_path = tmp_path / "corrupt_recovery" / "security_access.db"
    sec = SecurityAccessLog(db_path)
    assert sec.r2_durumu()["restored_from_r2"] is False
    ozet = sec.ozet_getir(saat=24)
    assert ozet["total_requests"] == 0


def test_06_r2_bot_firtinasi_force_yukleme_yapmaz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Arka arkaya gelen critical/high bot taramaları R2'ye yükleme fırtınası başlatmamalı."""
    import cloud_storage

    sayac = {"put": 0}
    monkeypatch.setattr(cloud_storage, "is_configured", lambda: True)
    monkeypatch.setattr(cloud_storage, "ensure_local", lambda *a, **kw: False)

    def sahte_put(local_path: Path, key: str | None = None, content_type: str = "") -> bool:
        sayac["put"] += 1
        return True

    monkeypatch.setattr(cloud_storage, "put_file", sahte_put)

    sec = SecurityAccessLog(tmp_path / "storm.db")
    # İlk senkron yedek alındığını varsay (mevcut konteyner çalışıyor)
    sec._r2_last_sync_ts = 10**12
    sec._r2_last_attempt_ts = 10**12

    for i in range(25):
        sec.kaydet(
            ip=f"198.51.100.{i + 1}",
            method="GET",
            path="/.env" if i % 2 == 0 else "/../../etc/passwd",
            status_code=404,
            user_agent="sqlmap/1.8",
        )
    assert sayac["put"] == 0


def test_07_r2_eski_sikistirilmamis_yedekten_geriye_donuk_kurtarma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R2'de yalnızca eski sıkıştırılmamış `state/security_access.db` varsa sorunsuz geri yüklenir."""
    import sqlite3
    import cloud_storage

    kaynak_db = tmp_path / "legacy_src.db"
    sec_src = SecurityAccessLog(kaynak_db, r2_sync=False)
    sec_src.ip_engelle("198.51.100.99", reason="Eski yedek testi", hours=24)
    # Eski R2 anlık görüntüsü SQLite backup ile tek dosyaydı; WAL'i tek dosyaya aktar
    snap_legacy = tmp_path / "legacy_snap.db"
    with sqlite3.connect(str(kaynak_db)) as s_conn, sqlite3.connect(str(snap_legacy)) as d_conn:
        s_conn.backup(d_conn)
    eski_ham = snap_legacy.read_bytes()

    monkeypatch.setattr(cloud_storage, "is_configured", lambda: True)
    monkeypatch.setattr(cloud_storage, "put_file", lambda *a, **kw: True)

    def sahte_ensure(local_path: Path, key: str | None = None) -> bool:
        if key == "state/security_access.db":
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)
            Path(local_path).write_bytes(eski_ham)
            return True
        return False

    monkeypatch.setattr(cloud_storage, "ensure_local", sahte_ensure)

    hedef_db = tmp_path / "legacy_dst" / "security_access.db"
    sec_dst = SecurityAccessLog(hedef_db)
    assert sec_dst.r2_durumu()["restored_from_r2"] is True
    assert sec_dst.ip_engelli_mi("198.51.100.99")[0] is True


def test_08_media_r2_presigned_redirect_ve_gzip_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R2 etkinken /api/media/file 302 imzalı URL'ye devreder; statik varlıklar gzip+CDN cache alır."""
    import cloud_storage

    monkeypatch.setenv("R2_ENDPOINT_URL", "https://abc123.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_BUCKET", "yusasufhin-media")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "test_ak")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "test_sk")

    signed = cloud_storage.presigned_url(
        "media/demo video.mp4",
        method="GET",
        expires_sec=600,
        response_content_disposition='attachment; filename="demo video.mp4"',
        response_content_type="video/mp4",
    )
    assert signed is not None
    assert signed.startswith("https://abc123.r2.cloudflarestorage.com/yusasufhin-media/media/demo%20video.mp4?")
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in signed
    assert "X-Amz-Expires=600" in signed
    assert "X-Amz-Signature=" in signed
    assert "response-content-disposition=" in signed

    monkeypatch.setattr(cockpit_main, "DATA_DIR", tmp_path)
    cockpit_main._SECURITY_LOG_CACHE["dir"] = ""
    cockpit_main._SECURITY_LOG_CACHE["inst"] = None
    monkeypatch.setattr(cloud_storage, "object_exists", lambda key: key == "media/test_offload.png")
    monkeypatch.setattr(cloud_storage, "put_file", lambda *a, **kw: True)
    monkeypatch.setattr(cloud_storage, "ensure_local", lambda *a, **kw: False)

    token = cockpit_main.create_session(user="Kurucu", prefix="tok", username="owner", role="admin", is_owner=True)
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(cockpit_main.app)

    # 1. R2 medya devri: 302 Redirect + 0 bayt Render egress
    r_media = client.get("/api/media/file?path=test_offload.png&download=1", headers=headers, follow_redirects=False)
    assert r_media.status_code == 302
    assert r_media.headers.get("x-media-offload") == "cloudflare-r2"
    loc = r_media.headers.get("location", "")
    assert "r2.cloudflarestorage.com/yusasufhin-media/media/test_offload.png" in loc
    assert "X-Amz-Signature=" in loc

    # 2. Statik JS: sürümlü (?v=34) 7 gün cache + gzip sıkıştırma
    r_js = client.get("/lab.js?v=34", headers={"Accept-Encoding": "gzip"})
    assert r_js.status_code == 200
    assert "max-age=604800" in (r_js.headers.get("cache-control") or "")
    assert r_js.headers.get("content-encoding") == "gzip"
    assert "https:" in (r_js.headers.get("content-security-policy") or "")

    # 3. Service Worker asla uzun önbelleğe alınmamalı
    r_sw = client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "no-cache" in (r_sw.headers.get("cache-control") or "")
