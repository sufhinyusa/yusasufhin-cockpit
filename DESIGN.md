# DESIGN.md — yusasufhin.com Tasarım Sistemi (awesome-design-md standardı)

## 1. Marka ve Görsel Kimlik
- **Ürün:** `yusasufhin.com` — Kişisel AI Mühendislik Vitrini & Fabrika Stüdyo Kokpiti (Fabrika · Video · Müzik · Güvenlik).
- **Ton:** Kurumsal, teknik, yüksek kontrastlı koyu kokpit; gereksiz süsleme ve çocuksu ikon yoğunluğu yok.

## 2. Renk Token'ları
- `--site-bg`: `#070b14` (derin gece tuvali)
- `--site-surface`: `#0f172a` (kart yüzeyi)
- `--site-surface-elevated`: `#152038` (etkileşimli kart / başlık)
- `--site-border`: `rgba(148, 163, 184, 0.16)`
- `--site-accent`: `#2dd4bf` (birincil canlı turkuaz — aktif durum, birincil CTA)
- `--site-accent-2`: `#38bdf8` (ikincil gök mavisi — telemetri, bağlantılar)
- `--site-danger`: `#f87171` (kritik güvenlik uyarısı, IP engelleme)
- `--site-warn`: `#fbbf24` (orta risk, bekleme durumu)

## 3. Tipografi ve Hiyerarşi
- **Başlıklar:** `Space Grotesk` / sistem sans-serif, `letter-spacing: -0.02em`, `font-weight: 700`.
- **Gövde:** `Inter` / `-apple-system`, `14px–15px`, `line-height: 1.55`.
- **Kod / IP / Log:** `JetBrains Mono` / `ui-monospace`, `12px–13px`, tabular-nums hizalaması.

## 4. Mikro-Etkileşim Kuralları (React-Bits esinli, saf CSS)
- Kartlarda yumuşak sınır parlaklığı (`transition: border-color 180ms ease, transform 180ms ease`) ve `prefers-reduced-motion: reduce` saygısı.
- Güvenlik/IP tablosunda ciddiyet rozetleri (`CRITICAL` kırmızı, `HIGH` turuncu, `MEDIUM` sarı, `INFO` gri) ve tek tıkla engelle/kaldır aksiyonları.
- Her yönetici sekmesi `[data-admin-only="1"]` korumasına ve `esc()` XSS kaçışına tabidir.
