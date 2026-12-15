# -*- coding: utf-8 -*-
"""security_access_log.py — yusasufhin.com Kalıcı IP Erişim Günlüğü, Saldırı Tespiti ve IP Engelleyici.

Yönetici paneli için her gelen HTTP isteğini (IP, yol, durum kodu, User-Agent,
saldırı sınıfı, ciddiyet) SQLite WAL tabanında sınırlı halka tamponuyla (50.000 kayıt)
kalıcı tutar; şüpheli/saldırgan IP'leri tek tıkla engelleme ve kaldırma sağlar.
"""

from __future__ import annotations

import gzip
import ipaddress
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode

logger = logging.getLogger("yusasufhin.security_log")

_MAKS_KAYIT = 50_000
R2_SECURITY_DB_KEY = "state/security_access.db"
R2_SECURITY_DB_GZ_KEY = "state/security_access.db.gz"


def _r2_min_sync_interval_sec() -> float:
    raw = os.environ.get("SECURITY_R2_SYNC_INTERVAL_SEC", "1800")
    try:
        return max(60.0, float(raw))
    except (TypeError, ValueError):
        return 1800.0


_R2_MIN_SYNC_INTERVAL_SEC = _r2_min_sync_interval_sec()
_SQLITE_MAGIC = b"SQLite format 3\x00"
_GZIP_MAGIC = b"\x1f\x8b"
_MAX_RESTORE_BYTES = 128 * 1024 * 1024
_GIZLI_PARAM_ADLARI = frozenset({
    "token", "access_token", "code", "key", "api_key", "secret", "password", "pin", "auth", "jwt",
})

_ENV_SECRET_RE = re.compile(
    r"(?:/\.env\b|/\.git\b|/\.aws\b|/\.htpasswd|/\.htaccess|/wp-config|/config\.php|"
    r"/backup\.sql|/dump\.sql|/id_rsa|/secrets\.json|/phpinfo\.php)",
    re.IGNORECASE,
)
_TRAVERSAL_RE = re.compile(
    r"(?:\.\./|\.\.\\|%2e%2e|/etc/passwd|/etc/shadow|/proc/self|/windows/win\.ini)",
    re.IGNORECASE,
)
_SQLI_RE = re.compile(
    r"(?:union\s+(?:all\s+)?select\b|'\s*or\s*'1'\s*=\s*'1|\bor\s+1\s*=\s*1\b|"
    r"sleep\s*\(\s*\d|benchmark\s*\(|information_schema|xp_cmdshell|waitfor\s+delay)",
    re.IGNORECASE,
)
_XSS_RE = re.compile(
    r"(?:<\s*script\b|javascript:|on(?:error|load|mouseover|focus)\s*=|document\.cookie)",
    re.IGNORECASE,
)
_SCANNER_PATH_RE = re.compile(
    r"(?:/wp-login|/wp-admin|/wp-content|/wp-includes|/xmlrpc\.php|/phpmyadmin|/pma\b|"
    r"/cgi-bin/|/actuator\b|/vendor/phpunit|/solr/|/jenkins|/boaform|/HNAP1)",
    re.IGNORECASE,
)
_SCANNER_UA_RE = re.compile(
    r"(?:sqlmap|nikto|nuclei|zgrab|masscan|gobuster|dirbuster|wpscan|ffuf|acunetix|nessus|nmap|hydra)",
    re.IGNORECASE,
)

# Dinamik analizde gürültü yaratmayan salt statik yol önekleri (normal trafikte örnekleme)
_STATIK_YOL_ONEKLERI = ("/static/", "/fonts/", "/favicon.ico", "/robots.txt", "/manifest.json", "/sw.js")
_PING_YOLLARI = frozenset({"/ping", "/healthz"})


def _sorgu_redakte_et(query_str: str) -> str:
    """URL sorgu dizesindeki token/secret/code parametre değerlerini maskeler."""
    ham = str(query_str or "").strip()
    if not ham:
        return ""
    try:
        ciftler = parse_qsl(ham, keep_blank_values=True)
        temiz = [
            (k, "[MASKELENDI]" if k.lower() in _GIZLI_PARAM_ADLARI else v[:120])
            for k, v in ciftler[:20]
        ]
        return urlencode(temiz)[:300]
    except Exception:
        return "[REDACTE]"


def siniflandir_istek(
    method: str,
    path: str,
    query: str,
    user_agent: str,
    status_code: int,
) -> Tuple[str, str, str]:
    """Gelen isteği (attack_type, severity, details) üçlüsüne sınıflandırır."""
    yol = str(path or "")
    sorgu = str(query or "")
    ua = str(user_agent or "")
    birlesik = f"{yol}?{sorgu}" if sorgu else yol

    if _ENV_SECRET_RE.search(yol):
        return "env_secret_probe", "critical", f"Hassas dosya/sır taraması: {yol[:120]}"
    if _TRAVERSAL_RE.search(birlesik):
        return "path_traversal", "critical", f"Dizin aşımı (path traversal) denemesi: {birlesik[:120]}"
    if _SQLI_RE.search(birlesik):
        return "sqli_probe", "high", f"SQL enjeksiyon imzası: {birlesik[:120]}"
    if _XSS_RE.search(birlesik):
        return "xss_probe", "high", f"XSS enjeksiyon imzası: {birlesik[:120]}"
    if _SCANNER_UA_RE.search(ua):
        return "scanner_probe", "high", f"Saldırı/tarama aracı User-Agent: {ua[:100]}"
    if _SCANNER_PATH_RE.search(yol):
        return "scanner_probe", "medium", f"Bot/CMS zafiyet taraması: {yol[:120]}"
    if status_code == 429:
        return "auth_bruteforce", "high", f"Hız sınırı (429) aşıldı: {method} {yol[:100]}"
    if status_code in (401, 403) and (yol.startswith("/api/auth") or yol.startswith("/api/admin")):
        return "auth_bruteforce", "medium", f"Yetkisiz yönetici/oturum denemesi ({status_code}): {yol[:100]}"
    if status_code in (401, 403):
        return "unauthorized_probe", "low", f"Erişim reddi ({status_code}): {yol[:100]}"
    return "normal", "info", ""


class SecurityAccessLog:
    """SQLite WAL tabanlı, thread-safe, isteğe bağlı Cloudflare R2 kalıcı IP/saldırı deposu."""

    def __init__(self, db_path: Path, *, r2_sync: bool = True) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._write_count = 0
        self._blocked_cache: Dict[str, Tuple[str, float]] = {}
        self._r2_sync_enabled = bool(r2_sync)
        self._r2_lock = threading.Lock()
        self._r2_cond = threading.Condition(self._r2_lock)
        self._r2_in_flight = False
        self._r2_dirty = False
        self._r2_last_sync_ts = 0.0
        self._r2_last_attempt_ts = 0.0
        self._r2_restored = False
        self._sync_from_r2_if_missing()
        self._init_db()
        self._refresh_block_cache()

    def _r2_mod(self):
        if not self._r2_sync_enabled:
            return None
        try:
            import cloud_storage
            if cloud_storage.is_configured():
                return cloud_storage
        except Exception:
            return None
        return None

    def _gecerli_sqlite_dosyasi_mi(self, yol: Path) -> bool:
        try:
            if not yol.is_file() or yol.stat().st_size < 100:
                return False
            with yol.open("rb") as fh:
                if fh.read(len(_SQLITE_MAGIC)) != _SQLITE_MAGIC:
                    return False
            conn = sqlite3.connect(str(yol), timeout=3.0)
            try:
                row = conn.execute("PRAGMA quick_check").fetchone()
                return bool(row and str(row[0]).lower() == "ok")
            finally:
                conn.close()
        except Exception:
            return False

    def _decompress_gz_to_db(self, gz_path: Path) -> bool:
        """Gzip sıkıştırmalı R2 yedeğini güvenli boyut sınırıyla veritabanına açar."""
        try:
            with gz_path.open("rb") as raw_fh:
                if raw_fh.read(len(_GZIP_MAGIC)) != _GZIP_MAGIC:
                    return False
            tmp_db = self.db_path.with_name(f".{self.db_path.name}.r2gunzip")
            toplam = 0
            try:
                with gzip.open(gz_path, "rb") as src_fh, tmp_db.open("wb") as dst_fh:
                    while True:
                        parca = src_fh.read(64 * 1024)
                        if not parca:
                            break
                        toplam += len(parca)
                        if toplam > _MAX_RESTORE_BYTES:
                            raise ValueError("Gzip yedek boyut sınırı aşıldı")
                        dst_fh.write(parca)
                os.replace(tmp_db, self.db_path)
                return self.db_path.is_file()
            except Exception:
                tmp_db.unlink(missing_ok=True)
                return False
        except Exception:
            return False

    def _sync_from_r2_if_missing(self) -> None:
        """Yerel veritabanı yoksa Cloudflare R2'den son yedekli anlık görüntüyü geri yükler."""
        if self.db_path.is_file():
            return
        cs = self._r2_mod()
        if cs is None:
            return
        gz_tmp = self.db_path.with_name(f".{self.db_path.name}.r2restore.gz")
        try:
            indirildi = False
            if cs.ensure_local(gz_tmp, key=R2_SECURITY_DB_GZ_KEY):
                indirildi = self._decompress_gz_to_db(gz_tmp)
            if not indirildi:
                # Geriye dönük uyumluluk: eski sıkıştırılmamış R2 anahtarını dene
                indirildi = bool(cs.ensure_local(self.db_path, key=R2_SECURITY_DB_KEY))
            if not indirildi:
                return
            if not self._gecerli_sqlite_dosyasi_mi(self.db_path):
                logger.warning("[R2] İndirilen güvenlik veritabanı geçersiz; temiz tablo oluşturulacak.")
                self.db_path.unlink(missing_ok=True)
                return
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
            self._r2_restored = True
            self._r2_last_sync_ts = time.time()
            self._r2_last_attempt_ts = self._r2_last_sync_ts
            logger.info("[R2] Güvenlik ve IP veritabanı Cloudflare R2'den geri yüklendi.")
        except Exception as exc:
            logger.warning("[R2] Güvenlik veritabanı geri yüklenemedi: %s", exc)
            self.db_path.unlink(missing_ok=True)
        finally:
            gz_tmp.unlink(missing_ok=True)

    def _snapshot_ve_yukle(self) -> bool:
        """SQLite Online Backup API ile tutarlı anlık görüntü alıp gzip sıkıştırmalı R2'ye yükler."""
        cs = self._r2_mod()
        if cs is None:
            return False
        ts_ns = time.time_ns()
        snap_path = self.db_path.with_name(f".{self.db_path.name}.{ts_ns}.r2snap")
        snap_gz_path = self.db_path.with_name(f".{self.db_path.name}.{ts_ns}.r2snap.gz")
        try:
            # SQLite WAL + Online Backup API eşzamanlı okuma/yazmayı kilit olmadan destekler;
            # self._lock tutulmadığı için HTTP istekleri ve ip_engelli_mi hiç bekletilmez.
            src = self._connect()
            dst = sqlite3.connect(str(snap_path), timeout=5.0)
            try:
                src.backup(dst, pages=250, sleep=0.01)
            finally:
                dst.close()
                src.close()
            with snap_path.open("rb") as in_fh, gzip.open(snap_gz_path, "wb", compresslevel=6) as gz_fh:
                shutil.copyfileobj(in_fh, gz_fh, length=64 * 1024)
            ok = bool(
                cs.put_file(
                    snap_gz_path,
                    key=R2_SECURITY_DB_GZ_KEY,
                    content_type="application/gzip",
                )
            )
            if ok:
                with self._r2_lock:
                    self._r2_last_sync_ts = time.time()
            return ok
        except Exception as exc:
            logger.warning("[R2] Güvenlik veritabanı yedekleme hatası: %s", exc)
            return False
        finally:
            snap_path.unlink(missing_ok=True)
            snap_gz_path.unlink(missing_ok=True)

    def r2_yedekle(self, *, force: bool = False, async_mode: bool = True) -> bool:
        """Veritabanını Cloudflare R2'ye yedekler (async_mode=True iken HTTP isteğini bloklamaz)."""
        if self._r2_mod() is None:
            return False
        now = time.time()
        with self._r2_cond:
            son_deneme = max(self._r2_last_sync_ts, self._r2_last_attempt_ts)
            if not force and (now - son_deneme) < _R2_MIN_SYNC_INTERVAL_SEC:
                return False
            if self._r2_in_flight:
                if not async_mode:
                    bitis = time.monotonic() + 15.0
                    while self._r2_in_flight:
                        kalan = bitis - time.monotonic()
                        if kalan <= 0:
                            return False
                        self._r2_cond.wait(timeout=kalan)
                else:
                    if force:
                        self._r2_dirty = True
                    return False
            self._r2_in_flight = True
            self._r2_dirty = False
            self._r2_last_attempt_ts = now

        def _calistir() -> bool:
            son_sonuc = False
            try:
                while True:
                    son_sonuc = self._snapshot_ve_yukle()
                    with self._r2_cond:
                        if self._r2_dirty:
                            self._r2_dirty = False
                            continue
                        self._r2_in_flight = False
                        self._r2_cond.notify_all()
                        break
            except Exception:
                with self._r2_cond:
                    self._r2_in_flight = False
                    self._r2_cond.notify_all()
            return son_sonuc

        if not async_mode:
            return _calistir()
        threading.Thread(target=_calistir, name="sec-r2-sync", daemon=True).start()
        return True

    def r2_durumu(self) -> Dict[str, Any]:
        """Veritabanı kalıcılık durumunu (Cloudflare R2 vs geçici disk) dürüstçe döner."""
        r2_ok = self._r2_mod() is not None
        is_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
        return {
            "backend": "cloudflare_r2" if r2_ok else "local_disk",
            "persistent": bool(r2_ok or not is_render),
            "r2_configured": r2_ok,
            "restored_from_r2": bool(self._r2_restored),
            "last_sync_ts": float(self._r2_last_sync_ts),
            "object_key": R2_SECURITY_DB_KEY if r2_ok else "",
        }

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS access_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        ip TEXT NOT NULL,
                        method TEXT NOT NULL,
                        path TEXT NOT NULL,
                        query_redacted TEXT NOT NULL DEFAULT '',
                        status_code INTEGER NOT NULL,
                        user_agent TEXT NOT NULL DEFAULT '',
                        attack_type TEXT NOT NULL DEFAULT 'normal',
                        severity TEXT NOT NULL DEFAULT 'info',
                        country_hint TEXT NOT NULL DEFAULT '',
                        details TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sec_ts ON access_events(ts DESC)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sec_ip ON access_events(ip)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sec_sev ON access_events(severity)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS blocked_ips (
                        ip TEXT PRIMARY KEY,
                        reason TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        blocked_by TEXT NOT NULL DEFAULT 'admin'
                    )
                    """
                )

    def _refresh_block_cache(self) -> None:
        now = time.time()
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM blocked_ips WHERE expires_at > 0 AND expires_at <= ?", (now,))
                rows = conn.execute("SELECT ip, reason, expires_at FROM blocked_ips").fetchall()
                self._blocked_cache = {str(r["ip"]): (str(r["reason"]), float(r["expires_at"])) for r in rows}

    def ip_engelli_mi(self, ip: str) -> Tuple[bool, str]:
        """IP aktif engel listesindeyse (True, gerekçe) döner (O(1) bellek içi kontrol)."""
        temiz = str(ip or "").strip()
        if not temiz:
            return False, ""
        with self._lock:
            kayit = self._blocked_cache.get(temiz)
            if not kayit:
                return False, ""
            reason, exp = kayit
            if exp > 0 and time.time() >= exp:
                self._blocked_cache.pop(temiz, None)
                try:
                    with self._connect() as conn:
                        conn.execute("DELETE FROM blocked_ips WHERE ip = ?", (temiz,))
                except sqlite3.Error:
                    pass
                return False, ""
            return True, reason

    def ip_engelle(
        self,
        ip: str,
        reason: str = "Yönetici tarafından engellendi",
        *,
        hours: float = 24.0,
        blocked_by: str = "admin",
        caller_ip: str = "",
    ) -> Dict[str, Any]:
        """Geçerli bir harici IP adresini süreli veya kalıcı olarak engel listesine alır."""
        temiz_ip = str(ip or "").strip()
        try:
            ip_obj = ipaddress.ip_address(temiz_ip)
        except ValueError as exc:
            raise ValueError(f"Geçersiz IP adresi: {temiz_ip!r}") from exc
        if ip_obj.is_loopback:
            raise ValueError("Yerel loopback adresi (127.0.0.1 / ::1) engellenemez.")
        if caller_ip and temiz_ip == caller_ip.strip():
            raise ValueError("Kendi aktif yönetici IP adresinizi engelleyemezsiniz.")

        saat = max(0.0, min(float(hours), 24.0 * 365.0))
        simdi = time.time()
        bitis = (simdi + saat * 3600.0) if saat > 0 else 0.0
        temiz_neden = str(reason or "Yönetici engeli").strip()[:200]
        yapan = str(blocked_by or "admin").strip()[:40]

        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO blocked_ips(ip, reason, created_at, expires_at, blocked_by)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(ip) DO UPDATE SET
                        reason=excluded.reason,
                        created_at=excluded.created_at,
                        expires_at=excluded.expires_at,
                        blocked_by=excluded.blocked_by
                    """,
                    (temiz_ip, temiz_neden, simdi, bitis, yapan),
                )
            self._blocked_cache[temiz_ip] = (temiz_neden, bitis)
        self.r2_yedekle(force=True)
        return {"ip": temiz_ip, "reason": temiz_neden, "expires_at": bitis, "blocked_by": yapan}

    def ip_engeli_kaldir(self, ip: str) -> bool:
        """Verilen IP adresinin engelini kaldırır."""
        temiz_ip = str(ip or "").strip()
        with self._lock:
            self._blocked_cache.pop(temiz_ip, None)
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM blocked_ips WHERE ip = ?", (temiz_ip,))
                kaldirildi = cur.rowcount > 0
        if kaldirildi:
            self.r2_yedekle(force=True)
        return kaldirildi

    def kaydet(
        self,
        *,
        ip: str,
        method: str,
        path: str,
        query: str = "",
        status_code: int = 200,
        user_agent: str = "",
        country_hint: str = "",
    ) -> Optional[Dict[str, Any]]:
        """İsteği saldırı sınıflandırmasıyla kaydeder; sağlık ping'lerini ve normal statik gürültüyü atlar."""
        yol = str(path or "/")[:300]
        attack_type, severity, details = siniflandir_istek(method, yol, query, user_agent, int(status_code))
        if attack_type == "normal":
            if yol in _PING_YOLLARI or yol.startswith(_STATIK_YOL_ONEKLERI):
                return None
            if yol.startswith("/api/admin/security"):
                return None

        simdi = time.time()
        q_temiz = _sorgu_redakte_et(query)
        ua_temiz = str(user_agent or "")[:200]
        ulke = str(country_hint or "").strip().upper()[:8]
        temiz_ip = str(ip or "0.0.0.0").strip()[:64]
        temiz_metot = str(method or "GET").upper()[:12]

        with self._lock:
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO access_events(
                            ts, ip, method, path, query_redacted, status_code,
                            user_agent, attack_type, severity, country_hint, details
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            simdi, temiz_ip, temiz_metot, yol, q_temiz, int(status_code),
                            ua_temiz, attack_type, severity, ulke, details[:240],
                        ),
                    )
                    self._write_count += 1
                    if self._write_count % 250 == 0:
                        conn.execute(
                            "DELETE FROM access_events WHERE id NOT IN "
                            "(SELECT id FROM access_events ORDER BY id DESC LIMIT ?)",
                            (_MAKS_KAYIT,),
                        )
            except sqlite3.Error as exc:
                logger.debug("Güvenlik erişim kaydı yazılamadı: %s", exc)
                return None

        # Bot/saldırı taramalarında force=True fırtınasını önle: yalnızca aralıklı eşzamanlama
        self.r2_yedekle(force=False)

        return {
            "ts": simdi,
            "ip": temiz_ip,
            "method": temiz_metot,
            "path": yol,
            "status_code": int(status_code),
            "attack_type": attack_type,
            "severity": severity,
            "details": details,
        }

    def ozet_getir(self, *, saat: int = 24) -> Dict[str, Any]:
        """Son N saatlik trafik, tekil IP, saldırı dağılımı, en aktif IP'ler ve engelli listesini döner."""
        pencere = max(1, min(int(saat), 24 * 30))
        bas_ts = time.time() - (pencere * 3600.0)
        self._refresh_block_cache()

        with self._lock:
            with self._connect() as conn:
                toplam = conn.execute(
                    "SELECT COUNT(*) AS c, COUNT(DISTINCT ip) AS u FROM access_events WHERE ts >= ?",
                    (bas_ts,),
                ).fetchone()
                saldiri_satirlari = conn.execute(
                    """
                    SELECT attack_type, severity, COUNT(*) AS adet
                    FROM access_events
                    WHERE ts >= ? AND attack_type != 'normal'
                    GROUP BY attack_type, severity
                    ORDER BY adet DESC
                    """,
                    (bas_ts,),
                ).fetchall()
                top_ipler = conn.execute(
                    """
                    SELECT
                        ip,
                        COUNT(*) AS toplam_istek,
                        SUM(CASE WHEN attack_type != 'normal' THEN 1 ELSE 0 END) AS saldiri_sayisi,
                        MAX(ts) AS son_gorulme,
                        MAX(country_hint) AS ulke,
                        MAX(CASE WHEN attack_type != 'normal' THEN attack_type ELSE '' END) AS son_saldiri_tipi
                    FROM access_events
                    WHERE ts >= ?
                    GROUP BY ip
                    ORDER BY saldiri_sayisi DESC, toplam_istek DESC
                    LIMIT 25
                    """,
                    (bas_ts,),
                ).fetchall()
                engelli_satirlar = conn.execute(
                    "SELECT ip, reason, created_at, expires_at, blocked_by FROM blocked_ips ORDER BY created_at DESC"
                ).fetchall()

        dagilim = [
            {"attack_type": r["attack_type"], "severity": r["severity"], "count": int(r["adet"])}
            for r in saldiri_satirlari
        ]
        toplam_saldiri = sum(x["count"] for x in dagilim)
        kritik_yuksek = sum(x["count"] for x in dagilim if x["severity"] in ("critical", "high"))
        engelli_set = {str(r["ip"]) for r in engelli_satirlar}

        return {
            "window_hours": pencere,
            "total_requests": int(toplam["c"] if toplam else 0),
            "unique_ips": int(toplam["u"] if toplam else 0),
            "total_attacks": toplam_saldiri,
            "critical_high_attacks": kritik_yuksek,
            "blocked_count": len(engelli_satirlar),
            "storage": self.r2_durumu(),
            "attack_breakdown": dagilim,
            "top_ips": [
                {
                    "ip": r["ip"],
                    "requests": int(r["toplam_istek"]),
                    "attacks": int(r["saldiri_sayisi"] or 0),
                    "last_seen": float(r["son_gorulme"] or 0),
                    "country": str(r["ulke"] or ""),
                    "last_attack_type": str(r["son_saldiri_tipi"] or ""),
                    "blocked": str(r["ip"]) in engelli_set,
                }
                for r in top_ipler
            ],
            "blocked_ips": [
                {
                    "ip": r["ip"],
                    "reason": r["reason"],
                    "created_at": float(r["created_at"]),
                    "expires_at": float(r["expires_at"]),
                    "blocked_by": r["blocked_by"],
                }
                for r in engelli_satirlar
            ],
        }

    def olaylari_listele(
        self,
        *,
        limit: int = 100,
        severity: str = "",
        attack_type: str = "",
        ip: str = "",
        only_attacks: bool = False,
    ) -> List[Dict[str, Any]]:
        """Filtrelenebilir son erişim ve saldırı olaylarını en yeniden eskiye listeler."""
        sinir = max(1, min(int(limit), 500))
        kosullar: List[str] = []
        paramlar: List[Any] = []
        if only_attacks:
            kosullar.append("attack_type != 'normal'")
        if severity.strip():
            kosullar.append("severity = ?")
            paramlar.append(severity.strip().lower())
        if attack_type.strip():
            kosullar.append("attack_type = ?")
            paramlar.append(attack_type.strip().lower())
        if ip.strip():
            kosullar.append("ip = ?")
            paramlar.append(ip.strip())

        where_sql = (" WHERE " + " AND ".join(kosullar)) if kosullar else ""
        sql = f"SELECT * FROM access_events{where_sql} ORDER BY id DESC LIMIT ?"
        paramlar.append(sinir)

        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql, paramlar).fetchall()
                engelli_set = set(self._blocked_cache.keys())

        return [
            {
                "id": int(r["id"]),
                "ts": float(r["ts"]),
                "ip": r["ip"],
                "method": r["method"],
                "path": r["path"],
                "query": r["query_redacted"],
                "status_code": int(r["status_code"]),
                "user_agent": r["user_agent"],
                "attack_type": r["attack_type"],
                "severity": r["severity"],
                "country": r["country_hint"],
                "details": r["details"],
                "blocked": str(r["ip"]) in engelli_set,
            }
            for r in rows
        ]
