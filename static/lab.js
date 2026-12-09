/* lab.js — Birleşik Üretim Stüdyosu (Video, Gemini TTS, YouTube v3, GPU İşçisi, Mac Port-443 Köprüsü)
 *
 * Sıfır yetkisiz 401: Önce /api/auth/check ile oturum doğrulanır; oturum yoksa
 * hiçbir özel API isteği yapılmaz ve temiz giriş kapısı gösterilir.
 */
(function () {
  'use strict';

  var TOKEN_KEY = 'fabrika_token';
  var _liveGpuWorkersCount = 0;
  var _liveMacWorkersCount = 0;
  var _liveCloudGpuWorkersCount = 0;
  var _hfHealthyKeysCount = 0;
  var _hfTotalKeysCount = 0;
  var _studioCatalogCache = null;
  var _studioVideoUploadedB64 = null;
  var _burcCatalogLoaded = false;
  var _filmCanvasState = null;

  function token() {
    try { return localStorage.getItem(TOKEN_KEY) || localStorage.getItem('cockpit_token') || ''; } catch (e) { return ''; }
  }
  window.token = token;

  function esc(metin) {
    return String(metin === null || metin === undefined ? '' : metin)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }
  window.esc = esc;

  function _safeJson(r) {
    return r.text().then(function (txt) {
      var parsed = null;
      try {
        parsed = txt ? JSON.parse(txt) : {};
      } catch (_e) {
        var snippet = String(txt || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 140);
        parsed = {
          success: false,
          detail: 'Sunucu geçerli JSON döndürmedi (HTTP ' + r.status + (snippet ? (' — ' + snippet) : '') + '). Bulut zaman aşımı veya yeniden başlatma olabilir; lütfen tekrar deneyin.'
        };
      }
      return { ok: r.ok, status: r.status, d: parsed || {} };
    });
  }

  function _compressImageFileToDataUrl(file, cb) {
    var reader = new FileReader();
    reader.onload = function (ev) {
      var rawUrl = ev.target.result;
      if (!file || (file.size || 0) <= 650 * 1024) {
        cb(rawUrl);
        return;
      }
      try {
        var img = new Image();
        img.onload = function () {
          var maxSide = 1280;
          var w = img.naturalWidth || img.width || 0;
          var h = img.naturalHeight || img.height || 0;
          if (!w || !h) { cb(rawUrl); return; }
          var scale = Math.min(1, maxSide / Math.max(w, h));
          var cw = Math.max(64, Math.round(w * scale));
          var ch = Math.max(64, Math.round(h * scale));
          var canvas = document.createElement('canvas');
          canvas.width = cw;
          canvas.height = ch;
          var ctx = canvas.getContext('2d');
          if (!ctx) { cb(rawUrl); return; }
          ctx.drawImage(img, 0, 0, cw, ch);
          var outUrl = canvas.toDataURL('image/jpeg', 0.88);
          cb(outUrl && outUrl.length < rawUrl.length ? outUrl : rawUrl);
        };
        img.onerror = function () { cb(rawUrl); };
        img.src = rawUrl;
      } catch (_err) {
        cb(rawUrl);
      }
    };
    reader.readAsDataURL(file);
  }

  function _authFetchWithRetry(url, opts, retriesLeft) {
    var left = typeof retriesLeft === 'number' ? retriesLeft : 1;
    return window.authFetch(url, opts).catch(function (err) {
      if (left > 0) {
        return new Promise(function (resolve) { setTimeout(resolve, 1800); }).then(function () {
          return _authFetchWithRetry(url, opts, left - 1);
        });
      }
      throw new Error('Sunucuya bağlanılamadı (ağ kesintisi veya Render yeniden başlatılıyor olabilir). Lütfen 15 sn sonra tekrar deneyin. [' + (err && err.message ? err.message : 'NetworkError') + ']');
    });
  }

  function showAuthGate(msg) {
    var gate = document.getElementById('labAuthGate');
    var shell = document.getElementById('labAppShell');
    var mobBar = document.getElementById('labMobileTabbar');
    var err = document.getElementById('labLoginError');
    if (shell) shell.hidden = true;
    if (mobBar) mobBar.hidden = true;
    if (gate) gate.hidden = false;
    if (err && msg) err.textContent = msg;
    var inp = document.getElementById('labLoginSecret');
    if (inp) inp.focus();
  }

  function showAppShell() {
    var gate = document.getElementById('labAuthGate');
    var shell = document.getElementById('labAppShell');
    var mobBar = document.getElementById('labMobileTabbar');
    if (gate) gate.hidden = true;
    if (shell) shell.hidden = false;
    if (mobBar) mobBar.hidden = false;
    var nav = document.getElementById('labTopNav');
    if (nav && nav.offsetHeight > 0) {
      document.documentElement.style.setProperty('--site-nav-offset', (nav.offsetHeight + 8) + 'px');
    }
  }

  window.authFetch = function (url, opts) {
    var options = Object.assign({}, opts || {});
    var cur = token();
    if (!cur) {
      showAuthGate('Oturum gerekli. Lütfen giriş yapın.');
      return Promise.resolve(new Response(JSON.stringify({ detail: 'Yetkilendirme gerekli.' }), { status: 401 }));
    }
    var headers = Object.assign({}, options.headers || {});
    headers['Authorization'] = 'Bearer ' + cur;
    return fetch(url, Object.assign({}, options, { headers: headers })).then(function (res) {
      if (res.status === 401) {
        try { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem('cockpit_token'); } catch (e) { }
        showAuthGate('Oturum süresi doldu; lütfen tekrar giriş yapın.');
      }
      return res;
    });
  };

  /* ── GİRİŞ & ÇIKIŞ ──────────────────────────────────────────────────── */
  var loginForm = document.getElementById('labLoginForm');
  if (loginForm) {
    loginForm.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var userInp = document.getElementById('labLoginUsername');
      var inp = document.getElementById('labLoginSecret');
      var err = document.getElementById('labLoginError');
      var btn = document.getElementById('labLoginSubmit');
      var username = userInp ? userInp.value.trim() : '';
      var val = inp ? inp.value.trim() : '';
      if (!val) { if (err) err.textContent = 'Parola veya 6 haneli PIN girin.'; return; }
      if (err) err.textContent = '';
      if (btn) { btn.disabled = true; btn.textContent = 'Doğrulanıyor…'; }

      var isPin = (!username && /^\d{6}$/.test(val));
      fetch(isPin ? '/api/auth/verify_pin' : '/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(isPin ? { pin: val } : { username: username, password: val })
      })
        .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (res.ok && res.d && res.d.token) {
            try {
              localStorage.setItem(TOKEN_KEY, res.d.token);
              localStorage.setItem('cockpit_token', res.d.token);
            } catch (e) { }
            if (inp) inp.value = '';
            bootstrapStudio({
              username: res.d.account_username || res.d.username || 'owner',
              display_name: res.d.display_name || res.d.username || 'Yusuf Şahin',
              role: res.d.role || 'admin',
              sections: res.d.sections || ['fabrika', 'video', 'muzik'],
              is_owner: Boolean(res.d.is_owner)
            });
          } else {
            if (err) err.textContent = (res.d && (res.d.detail || res.d.message)) || 'Giriş başarısız.';
          }
        })
        .catch(function () { if (err) err.textContent = 'Sunucuya ulaşılamadı.'; })
        .finally(function () { if (btn) { btn.disabled = false; btn.textContent = 'Giriş Yap'; } });
    });
  }

  var logoutBtn = document.getElementById('labLogoutBtn');
  if (logoutBtn) {
    logoutBtn.addEventListener('click', function () {
      var tk = token();
      if (tk) fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: 'Bearer ' + tk } }).catch(function () { });
      try { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem('cockpit_token'); } catch (e) { }
      showAuthGate('Oturum kapatıldı.');
    });
  }

  /* ── SEKME GEÇİŞİ (3-BUTON ANA PANEL + FABRİKA / VİDEO / MÜZİK) ─────── */
  window.openSectionUsers = function (viewKey, slotId) {
    window.switchStudioView(viewKey);
    setTimeout(function () {
      var el = document.getElementById(slotId);
      if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 80);
  };

  window.switchStudioView = function (viewKey) {
    var viewMap = {
      hub: 'viewAdminHub',
      video: 'viewVideoStudio',
      music: 'viewMusicStudio',
      audio: 'viewAudioStudio',
      channels: 'viewChannelsStudio',
      gpu: 'viewGpuStudio',
      mac: 'viewMacStudio',
      security: 'viewSecurityStudio'
    };
    var tabMap = {
      hub: 'tabNavHub',
      video: 'tabNavVideo',
      music: 'tabNavMusic',
      audio: 'tabNavAudio',
      channels: 'tabNavChannels',
      gpu: 'tabNavGpu',
      mac: 'tabNavMac',
      security: 'tabNavSecurity'
    };
    var mobMap = {
      hub: 'mobTabHub',
      video: 'mobTabVideo',
      music: 'mobTabMusic',
      channels: 'mobTabChannels',
      mac: 'mobTabMac'
    };
    if (!viewMap[viewKey]) viewKey = 'hub';
    Object.keys(viewMap).forEach(function (k) {
      var vEl = document.getElementById(viewMap[k]);
      var tEl = document.getElementById(tabMap[k]);
      var mEl = document.getElementById(mobMap[k]);
      if (vEl) vEl.hidden = (k !== viewKey);
      if (tEl) {
        if (k === viewKey) tEl.classList.add('active');
        else tEl.classList.remove('active');
      }
      if (mEl) {
        if (k === viewKey) mEl.classList.add('active');
        else mEl.classList.remove('active');
      }
    });
    if (window.innerWidth <= 820 && window.scrollTo) {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    if (viewKey === 'hub') {
      if (window.refreshAllUserLists) window.refreshAllUserLists();
    } else if (viewKey === 'video') {
      window.loadChannelsCatalog(false);
      window.loadCharacterVault();
      window.loadCanvasMusicOptions();
      window.loadStudioQueue();
      window.loadVideoHistory();
    } else if (viewKey === 'music') {
      if (window.loadMusicStudio) window.loadMusicStudio();
    } else if (viewKey === 'audio') {
      window.loadAudioHistory();
    } else if (viewKey === 'channels') {
      window.loadChannelsCatalog(true);
    } else if (viewKey === 'gpu') {
      window.refreshGpuStatus();
    } else if (viewKey === 'mac') {
      window.refreshMacBridgeStatus();
      window.refreshLabReaHistory();
      var sess = window.getStudioSession ? window.getStudioSession() : null;
      if (!sess || sess.role === 'admin') {
        window.loadContactInbox();
        if (window.loadContactRecipients) window.loadContactRecipients();
      }
    }
  };

  /* ── VİDEO STÜDYOSU YARDIMCILARI ────────────────────────────────────── */
  window.setStudioPrompt = function (txt) {
    var el = document.getElementById('videoPromptInput');
    if (el) { el.value = txt; el.focus(); }
  };

  window.switchVideoStudioMode = function (mode) {
    var isCanvas = mode === 'canvas';
    var qBtn = document.getElementById('vModeQuickBtn');
    var cBtn = document.getElementById('vModeCanvasBtn');
    var qAct = document.getElementById('vstudioQuickActions');
    var cAct = document.getElementById('vstudioCanvasActions');
    var pLbl = document.getElementById('videoPromptLabel');
    var pInp = document.getElementById('videoPromptInput');
    if (qBtn) { qBtn.classList.toggle('active', !isCanvas); qBtn.setAttribute('aria-selected', String(!isCanvas)); }
    if (cBtn) { cBtn.classList.toggle('active', isCanvas); cBtn.setAttribute('aria-selected', String(isCanvas)); }
    if (qAct) qAct.hidden = isCanvas;
    if (cAct) cAct.hidden = !isCanvas;
    if (pLbl) pLbl.textContent = isCanvas ? 'Film Fikri (Tek Cümle)' : 'Sahne Fikri';
    if (pInp) {
      pInp.placeholder = isCanvas
        ? 'Tek cümleyle filmini tarif et (karakterler ve sahneler otomatik kurulur)...'
        : 'Tek cümleyle sahneni veya film fikrini yaz...';
    }
    var durSel = document.getElementById('videoDurationSelect');
    if (isCanvas && durSel && Number(durSel.value) < 8) {
      durSel.value = '10';
    }
  };

  var _studioEndImageB64 = null;
  var _characterVaultItems = [];
  var _canvasMusicHistoryItems = [];
  var _studioSceneBeats = [];

  var _STUDIO_CAM_LABELS = {
    otomatik: 'Otomatik',
    push_in: 'Push-In',
    pull_out: 'Pull-Out',
    orbital: '360° Orbital',
    pan_right: 'Pan Right',
    pan_left: 'Pan Left',
    crane_up: 'Crane Up',
    crane_down: 'Crane Down',
    dolly_zoom: 'Dolly Zoom (Vertigo)',
    crash_zoom: 'Crash Zoom',
    whip_pan: 'Whip Pan',
    fpv_drone: 'FPV Drone',
    handheld_track: 'Handheld Takip',
    bullet_time: 'Bullet Time',
    wind_cloth_glow: 'Sabit + Rüzgar'
  };

  window.selectStudioAspect = function (ratio) {
    var sel = document.getElementById('videoAspectSelect');
    if (sel) sel.value = ratio;
    var wrap = document.getElementById('vstudioRatioPills');
    if (wrap) {
      Array.prototype.forEach.call(wrap.querySelectorAll('.vstudio-ratio-pill'), function (btn) {
        btn.classList.toggle('active', btn.getAttribute('data-ratio') === ratio);
      });
    }
    if (_filmCanvasState) {
      _filmCanvasState.aspect_ratio = ratio;
      _renderFilmCanvas();
    }
  };

  window.selectStudioCamera = function (camId) {
    var sel = document.getElementById('videoCameraSelect');
    if (sel) sel.value = camId;
    var strip = document.getElementById('vstudioCameraStrip');
    if (strip) {
      Array.prototype.forEach.call(strip.querySelectorAll('.vstudio-cam-chip'), function (btn) {
        btn.classList.toggle('active', btn.getAttribute('data-cam') === camId);
      });
    }
    var lbl = document.getElementById('vstudioCameraActiveLabel');
    if (lbl) lbl.textContent = _STUDIO_CAM_LABELS[camId] || camId;
  };

  function _renderStudioSceneBeats() {
    var listEl = document.getElementById('vstudioSceneBeatsList');
    var badgeEl = document.getElementById('vstudioBeatsTotalBadge');
    if (!listEl) return;
    if (!_studioSceneBeats.length) {
      listEl.innerHTML = '';
      if (badgeEl) badgeEl.textContent = '(tek sahne — ara sahne eklenmedi)';
      return;
    }
    var rawBaseDur = Number((document.getElementById('videoDurationSelect') || {}).value || 5);
    var baseDur = Math.max(2, Math.min(10, Number.isFinite(rawBaseDur) ? rawBaseDur : 5));
    var total = baseDur + _studioSceneBeats.reduce(function (s, b) {
      var bd = Number(b.duration_sec);
      return s + (Number.isFinite(bd) ? Math.max(2, Math.min(10, bd)) : 4);
    }, 0);
    if (badgeEl) badgeEl.textContent = '· ' + (_studioSceneBeats.length + 1) + ' sahne (~' + total.toFixed(0) + ' sn)';

    var camOpts = Object.keys(_STUDIO_CAM_LABELS).map(function (k) {
      return { id: k, ad: _STUDIO_CAM_LABELS[k] };
    });

    listEl.innerHTML = _studioSceneBeats.map(function (b, idx) {
      var optHtml = camOpts.map(function (c) {
        return '<option value="' + esc(c.id) + '"' + (b.camera_motion === c.id ? ' selected' : '') + '>' + esc(c.ad) + '</option>';
      }).join('');
      return (
        '<div class="vstudio-beat-card">' +
          '<div class="vstudio-beat-head">' +
            '<span>🎬 Sahne ' + (idx + 2) + ' (Ara Geçiş)</span>' +
            '<div style="display:flex; gap:6px; align-items:center;">' +
              '<label style="display:flex; align-items:center; gap:4px; font-weight:500; font-size:0.72rem; cursor:pointer; color:var(--site-text-dim);">' +
                '<input type="checkbox"' + (b.change_scene ? ' checked' : '') + ' onchange="updateStudioSceneBeat(' + idx + ', \'change_scene\', this.checked)" style="width:auto; accent-color:var(--site-accent);" />' +
                '<span>🔄 Yeni Mekan/Sahne</span>' +
              '</label>' +
              '<button type="button" class="site-chip-btn" onclick="removeStudioSceneBeat(' + idx + ')">✕</button>' +
            '</div>' +
          '</div>' +
          '<input type="text" class="site-input" style="font-size:0.78rem; padding:6px 9px;" ' +
            'placeholder="Bu aradaki yeni sahne veya eylem (ör. ayağa kalkıp dans etsin / neon yağmurlu sokağa geçsin)" ' +
            'value="' + esc(b.prompt || '') + '" oninput="updateStudioSceneBeat(' + idx + ', \'prompt\', this.value)" />' +
          '<div class="vstudio-beat-controls">' +
            '<input type="number" min="2" max="30" step="1" class="site-input" style="font-size:0.75rem; padding:5px 7px;" ' +
              'value="' + esc(b.duration_sec || 5) + '" onchange="updateStudioSceneBeat(' + idx + ', \'duration_sec\', this.value)" title="Sahne süresi (sn)" />' +
            '<select class="site-select" style="font-size:0.75rem; padding:5px 7px;" onchange="updateStudioSceneBeat(' + idx + ', \'camera_motion\', this.value)">' + optHtml + '</select>' +
            '<label class="site-chip-btn" style="cursor:pointer; margin:0;" title="Bu ara sahne için özel görsel yükle">' +
              (b.image_base64 ? '✅ Görsel' : '📎 Görsel') +
              '<input type="file" accept="image/png,image/jpeg,image/webp" class="site-hidden" onchange="uploadStudioBeatImage(' + idx + ', this)" />' +
            '</label>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  window.addStudioSceneBeat = function () {
    if (_studioSceneBeats.length >= 23) {
      alert('En fazla 23 ara sahne (toplam 24 sahne / 180 sn) eklenebilir.');
      return;
    }
    _studioSceneBeats.push({
      prompt: '',
      duration_sec: 5,
      camera_motion: (document.getElementById('videoCameraSelect') || {}).value || 'otomatik',
      change_scene: true,
      image_base64: null
    });
    _renderStudioSceneBeats();
  };

  window.removeStudioSceneBeat = function (idx) {
    _studioSceneBeats.splice(idx, 1);
    _renderStudioSceneBeats();
  };

  window.updateStudioSceneBeat = function (idx, field, val) {
    if (!_studioSceneBeats[idx]) return;
    if (field === 'duration_sec') {
      var parsed = Number(val);
      _studioSceneBeats[idx].duration_sec = Number.isFinite(parsed) ? Math.max(2, Math.min(60, parsed)) : 5;
      _renderStudioSceneBeats();
    } else if (field === 'change_scene') {
      _studioSceneBeats[idx].change_scene = Boolean(val);
    } else {
      _studioSceneBeats[idx][field] = String(val || '');
    }
  };

  window.uploadStudioBeatImage = function (idx, inputEl) {
    var f = inputEl && inputEl.files && inputEl.files[0];
    if (!f || !_studioSceneBeats[idx]) return;
    if (!/^image\/(png|jpeg|webp)$/i.test(f.type || '')) {
      alert('Yalnızca PNG, JPEG veya WEBP görsel yüklenebilir.');
      inputEl.value = '';
      return;
    }
    if (f.size > 15 * 1024 * 1024) {
      alert('Ara sahne görseli en fazla 15 MB olabilir.');
      inputEl.value = '';
      return;
    }
    _compressImageFileToDataUrl(f, function (dataUrl) {
      _studioSceneBeats[idx].image_base64 = dataUrl;
      _renderStudioSceneBeats();
    });
  };

  window.loadCanvasMusicOptions = function () {
    window.authFetch('/api/music/history?limit=20')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && Array.isArray(d.items)) _canvasMusicHistoryItems = d.items;
      })
      .catch(function () { });
  };

  window.handleDeleteCharacterProfile = function () {
    var sel = document.getElementById('videoCharacterSelect');
    var cid = sel ? sel.value : '';
    if (!cid) { alert('Silmek için önce kasadan bir karakter seçin.'); return; }
    if (!confirm('Seçili karakter profili silinsin mi?')) return;
    window.authFetch('/api/studio/characters/' + encodeURIComponent(cid), { method: 'DELETE' })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d || !res.d.success) {
          alert('Silinemedi: ' + ((res.d && res.d.detail) || 'Hata'));
          return;
        }
        window.loadCharacterVault();
      })
      .catch(function (err) { alert('Hata: ' + err.message); });
  };

  window.loadCharacterVault = function () {
    var sel = document.getElementById('videoCharacterSelect');
    if (!sel) return;
    window.authFetch('/api/studio/characters')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !Array.isArray(d.items)) return;
        _characterVaultItems = d.items;
        var prev = sel.value;
        sel.innerHTML = '<option value="">🎭 Kayıtlı Karakter Kasası (' + d.items.length + ' karakter)…</option>' +
          d.items.map(function (c) {
            return '<option value="' + esc(c.id) + '">🔒 ' + esc(c.name) + (c.has_reference_image ? ' [Portreli]' : '') + '</option>';
          }).join('');
        if (prev) sel.value = prev;
      })
      .catch(function () { });
  };

  window.applySelectedCharacter = function () {
    var sel = document.getElementById('videoCharacterSelect');
    var cid = sel ? sel.value : '';
    var found = _characterVaultItems.find(function (c) { return c.id === cid; });
    if (!found) return;
    var lockEl = document.getElementById('videoCharLockInput');
    if (lockEl && found.character_bible) lockEl.value = found.character_bible;
    var stEl = document.getElementById('videoStyleSelect');
    if (stEl && found.style_preset) stEl.value = found.style_preset;
  };

  window.handleSaveCharacterProfile = function () {
    var bible = ((document.getElementById('videoCharLockInput') || {}).value || '').trim();
    if (!bible || bible.length < 6) {
      alert('Önce karakter kilidi kutusuna karakterin yüz, saç ve kıyafet tanımını yazın.');
      return;
    }
    var name = prompt('Karakter adı (ör. Kaptan Demir):', '');
    if (!name || name.trim().length < 2) return;
    window.authFetch('/api/studio/characters', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: name.trim(),
        character_bible: bible,
        style_preset: (document.getElementById('videoStyleSelect') || {}).value || 'cinematic_realism',
        image_base64: _studioVideoUploadedB64 || null
      })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d || !res.d.success) {
          alert('Karakter kaydedilemedi: ' + ((res.d && res.d.detail) || 'Hata'));
          return;
        }
        window.loadCharacterVault();
        var hud = document.getElementById('studioHudLog');
        if (hud) hud.textContent = '✅ Karakter kasaya kaydedildi: ' + res.d.character.name + ' (seed #' + res.d.character.seed + ')';
      })
      .catch(function (err) { alert('Hata: ' + err.message); });
  };

  function _bindUploadAndExtras() {
    var imgInp = document.getElementById('studioVideoImageInput');
    if (imgInp && !imgInp.getAttribute('data-bound')) {
      imgInp.setAttribute('data-bound', '1');
      imgInp.addEventListener('change', function () {
        var f = imgInp.files && imgInp.files[0];
        if (!f) return;
        _compressImageFileToDataUrl(f, function (dataUrl) {
          _studioVideoUploadedB64 = dataUrl;
          var w = document.getElementById('studioVideoUploadedWrap');
          var img = document.getElementById('studioVideoUploadedImg');
          if (img) img.src = _studioVideoUploadedB64;
          if (w) w.hidden = false;
        });
      });
    }
    var clr = document.getElementById('studioVideoClearImgBtn');
    if (clr && !clr.getAttribute('data-bound')) {
      clr.setAttribute('data-bound', '1');
      clr.addEventListener('click', function () {
        _studioVideoUploadedB64 = null;
        var inp = document.getElementById('studioVideoImageInput');
        if (inp) inp.value = '';
        var w = document.getElementById('studioVideoUploadedWrap');
        if (w) w.hidden = true;
      });
    }
    var endInp = document.getElementById('studioEndImageInput');
    if (endInp && !endInp.getAttribute('data-bound')) {
      endInp.setAttribute('data-bound', '1');
      endInp.addEventListener('change', function () {
        var f = endInp.files && endInp.files[0];
        if (!f) return;
        _compressImageFileToDataUrl(f, function (dataUrl) {
          _studioEndImageB64 = dataUrl;
          var w = document.getElementById('studioEndUploadedWrap');
          var img = document.getElementById('studioEndUploadedImg');
          if (img) img.src = _studioEndImageB64;
          if (w) w.hidden = false;
        });
      });
    }
    var endClr = document.getElementById('studioEndClearImgBtn');
    if (endClr && !endClr.getAttribute('data-bound')) {
      endClr.setAttribute('data-bound', '1');
      endClr.addEventListener('click', function () {
        _studioEndImageB64 = null;
        var inp = document.getElementById('studioEndImageInput');
        if (inp) inp.value = '';
        var w = document.getElementById('studioEndUploadedWrap');
        if (w) w.hidden = true;
      });
    }
    var wfSel = document.getElementById('videoMethodSelect');
    var urlWrap = document.getElementById('videoSourceUrlWrap');
    var endRow = document.getElementById('studioEndFrameRow');
    if (wfSel && !wfSel.getAttribute('data-bound')) {
      wfSel.setAttribute('data-bound', '1');
      var syncWf = function () {
        if (urlWrap) urlWrap.hidden = !(wfSel.value === 'product_launch' || wfSel.value === 'hyperframes_motion');
        if (endRow) endRow.hidden = (wfSel.value !== 'flf2v');
      };
      wfSel.addEventListener('change', syncWf);
      syncWf();
    }
    var modelSel = document.getElementById('videoI2vModelSelect');
    if (modelSel && !modelSel.getAttribute('data-bound')) {
      modelSel.setAttribute('data-bound', '1');
      modelSel.addEventListener('change', function () {
        if (window.updateVideoModelRouteHint) window.updateVideoModelRouteHint();
      });
      if (window.updateVideoModelRouteHint) window.updateVideoModelRouteHint();
    }
  }

  window.updateVideoModelRouteHint = function () {
    var hint = document.getElementById('videoModelRouteHint');
    var sel = document.getElementById('videoI2vModelSelect');
    if (!hint || !sel) return;
    var m = (sel.value || '').toLowerCase();
    var isLocal = (m === 'ltx-2.5-mlx' || m === 'wan2.2-ti2v-5b');
    var isCloud = (m === 'wan2.2-i2v-14b-lightning' || m === 'ltx-video');
    if (isLocal) {
      var macTxt = _liveMacWorkersCount > 0
        ? '<strong style="color:var(--site-accent);">🟢 Mac Yerel İşçi Çevrimiçi</strong> — Doğrudan bilgisayarınızda kotasız/sınırsız üretilecek.'
        : '<strong>⚪ Mac Yerel İşçi Çevrimdışı</strong> — HF ZeroGPU kotası kullanmaz; Mac\'te <code>mac_video_worker.py</code> açılınca otomatik işlenir.';
      hint.innerHTML = '🍎 <strong>Yerel Apple Silicon Modu</strong> (0 ZeroGPU kotası · 60–180 sn): ' + macTxt;
    } else if (isCloud) {
      var wfInfo = _hfTotalKeysCount > 0
        ? ('<strong>' + _hfHealthyKeysCount + '/' + _hfTotalKeysCount + ' aktif HF hesabı</strong>')
        : 'HF_TOKEN şelalesi';
      hint.innerHTML = '☁️ <strong>Bulut ZeroGPU Şelalesi</strong> (' + wfInfo + ' · ücretsiz ~300 sn/hesap/gün). Uzun/kotasız video için <strong>🍎 Mac Yerel</strong> seçin veya API Şelalesi\'ne ek <code>HF_TOKEN</code> ekleyin.';
    } else {
      var gpuTxt = _liveCloudGpuWorkersCount > 0
        ? '<strong style="color:var(--site-accent);">🟢 Kaggle/Colab GPU Bağlı</strong> — Görev doğrudan GPU işçisine aktarılacak.'
        : '<strong>📦 Kaggle/Colab GPU Kuyruğu</strong> — HF ZeroGPU kullanmaz; <code>gpu_worker.py</code> bağlandığında işlenir (hemen üretim için <strong>🍎 Mac Yerel</strong> seçebilirsiniz).';
      hint.innerHTML = '⚡ <strong>Harici GPU Modeli</strong>: ' + gpuTxt;
    }
  };

  window.switchModelAndRetry = function (newModelId) {
    var sel = document.getElementById('videoI2vModelSelect');
    if (sel && newModelId) {
      sel.value = newModelId;
      window.updateVideoModelRouteHint();
    }
    window.handleStudioVideoSubmit(null);
  };

  window.openHfWaterfallPanel = function () {
    window.switchStudioView('music');
    setTimeout(function () {
      var ta = document.getElementById('musicKeyHfToken');
      if (ta) {
        var det = ta.closest('details');
        if (det) det.open = true;
        ta.scrollIntoView({ behavior: 'smooth', block: 'center' });
        ta.focus();
      }
    }, 120);
  };

  function loadBurcCatalog() {
    if (_burcCatalogLoaded) return;
    fetch('/api/burc/list')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var sel = document.getElementById('burcSignSelect');
        if (!sel || !d || !Array.isArray(d.items)) return;
        _burcCatalogLoaded = true;
        sel.innerHTML = '<option value="">— Genel (Burç şablonu yok) —</option>' +
          d.items.map(function (burc) {
            return '<option value="' + esc(burc.slug) + '">' + esc((burc.simge || '') + ' ' + burc.ad + ' (' + burc.tarih + ')') + '</option>';
          }).join('');
      })
      .catch(function () { });
  }

  function _setSteps(doneUpTo, activeIdx) {
    for (var i = 1; i <= 4; i++) {
      var el = document.getElementById('step' + i);
      if (!el) continue;
      if (i <= doneUpTo) el.className = 'site-pipeline-step done';
      else if (i === activeIdx) el.className = 'site-pipeline-step active';
      else el.className = 'site-pipeline-step';
    }
  }

  function _renderPreviewApprove(task, i2vModel, tok) {
    var stage = document.getElementById('studioStageArea');
    var badge = document.getElementById('studioTaskBadge');
    var rawPrev = task.preview_image_url || task.output_url || '';
    var pUrl = rawPrev + (rawPrev.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tok || '');
    _setSteps(2, 3);
    if (badge) badge.textContent = '🖼️ Görsel Hazır (Onay Bekliyor)';
    if (stage) {
      stage.innerHTML =
        '<div style="padding:10px; width:100%; text-align:center;">' +
        '<img src="' + esc(pUrl) + '" alt="Anahtar kare önizleme">' +
        '<div style="display:flex; gap:8px; flex-wrap:wrap; justify-content:center; margin-top:10px;">' +
        '<button type="button" id="studioApproveI2vBtn" class="site-btn site-btn-primary">✅ Beğendim → ' + esc(i2vModel) + ' ile Videoya Çevir</button>' +
        '<button type="button" id="studioRegenImgBtn" class="site-btn site-btn-ghost">🔄 Yeniden Üret</button>' +
        '</div></div>';
      var aBtn = document.getElementById('studioApproveI2vBtn');
      if (aBtn) aBtn.onclick = function () {
        var mod = (_liveGpuWorkersCount > 0) ? 'gpu_queue' : 'real_i2v';
        window.handleStudioVideoSubmit(null, 'wan_i2v', rawPrev, mod);
      };
      var rBtn = document.getElementById('studioRegenImgBtn');
      if (rBtn) rBtn.onclick = function () { window.handleStudioVideoSubmit(null, 'image_first_preview'); };
    }
  }

  // ---------------------------------------------------------------------------
  // Ayrıntılı üretim logu (sorun analizi): /api/studio/job/<id>/logs akışı
  // ---------------------------------------------------------------------------
  var _studioLogTimers = {};

  function _studioLogLevelStyle(level) {
    var lv = String(level || 'info').toLowerCase();
    if (lv === 'hata') return 'color:var(--site-danger);';
    if (lv === 'uyari') return 'color:#f59e0b;';
    if (lv === 'basarili') return 'color:#22c55e;';
    return 'color:var(--site-text-dim);';
  }

  function _studioLogHtml(logs) {
    if (!logs || !logs.length) {
      return '<span style="color:var(--site-text-faint);">Henüz log kaydı yok…</span>';
    }
    return logs.map(function (ev) {
      var saat = esc(ev.saat || '');
      var asama = esc(ev.asama || 'genel');
      var mesaj = esc(ev.mesaj || '');
      return '<div style="' + _studioLogLevelStyle(ev.duzey) + ' padding:1px 0;">' +
        '<span style="color:var(--site-text-faint);">' + saat + '</span> ' +
        '<strong>[' + asama + ']</strong> ' + mesaj + '</div>';
    }).join('');
  }

  window.startStudioJobLogStream = function (jobId) {
    if (!jobId) return;
    window.stopStudioJobLogStream(jobId);
    var tick = function () {
      window.authFetch('/api/studio/job/' + encodeURIComponent(jobId) + '/logs?limit=150')
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          if (!d || !d.success) return;
          var box = document.getElementById('studioJobLogPanel');
          if (!box) return;
          box.innerHTML = _studioLogHtml(d.logs || []);
          box.scrollTop = box.scrollHeight;
        })
        .catch(function () { });
    };
    tick();
    _studioLogTimers[jobId] = setInterval(tick, 2500);
  };

  window.stopStudioJobLogStream = function (jobId) {
    var t = _studioLogTimers[jobId];
    if (t) { clearInterval(t); delete _studioLogTimers[jobId]; }
  };

  window.openStudioJobLog = function (jobId) {
    var holder = document.getElementById('studioJobLogHolder');
    if (!holder) {
      var stage = document.getElementById('studioStageArea');
      if (!stage) return;
      holder = document.createElement('div');
      holder.id = 'studioJobLogHolder';
      stage.appendChild(holder);
    }
    holder.innerHTML = _studioLogPanelHtml(jobId);
    window.startStudioJobLogStream(jobId);
    setTimeout(function () { window.stopStudioJobLogStream(jobId); }, 8000);
  };

  window.copyStudioJobLog = function (jobId) {
    var box = document.getElementById('studioJobLogPanel');
    if (!box) return;
    var txt = box.innerText || '';
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function () {
        var btn = document.getElementById('studioJobLogCopyBtn');
        if (btn) { btn.textContent = '✅ Kopyalandı'; setTimeout(function () { btn.textContent = '📋 Logu Kopyala'; }, 1800); }
      }).catch(function () { });
    }
  };

  function _studioLogPanelHtml(jobId) {
    return '<details open style="margin-top:10px; text-align:left; width:100%; max-width:640px; margin-left:auto; margin-right:auto;">' +
      '<summary style="cursor:pointer; font-size:0.78rem; color:var(--site-accent);">🔍 Ayrıntılı Üretim Logu (sorun analizi)</summary>' +
      '<div style="display:flex; justify-content:flex-end; margin:6px 0;">' +
      '<button type="button" id="studioJobLogCopyBtn" class="site-chip-btn" onclick="copyStudioJobLog(\'' + esc(jobId) + '\')">📋 Logu Kopyala</button>' +
      '</div>' +
      '<pre id="studioJobLogPanel" style="max-height:220px; overflow:auto; font-size:0.72rem; line-height:1.5; ' +
      'background:rgba(2,6,23,0.65); border:1px solid var(--site-border); border-radius:8px; padding:8px; ' +
      'white-space:pre-wrap; word-break:break-word; margin:0;">Yükleniyor…</pre>' +
      '</details>';
  }

  function _renderVideoPlayer(task, tok) {
    var stage = document.getElementById('studioStageArea');
    var badge = document.getElementById('studioTaskBadge');
    var hud = document.getElementById('studioHudLog');
    var outUrl = task.output_url || '';
    var tamUrl = outUrl ? (outUrl + (outUrl.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tok)) : '';
    var indirUrl = tamUrl ? (tamUrl + '&download=1') : '';
    var boyut = (task.artifacts && task.artifacts.file_size_bytes) || task.file_size_bytes || 0;
    var kb = boyut ? (Number(boyut) / 1024).toFixed(0) + ' KB' : '';
    _setSteps(3, 4);

    var label = task.video_difuzyonu
      ? '✅ Gerçek I2V Video'
      : (task.simulasyon ? '🎞️ 2D Önizleme' : '✅ Video Hazır');
    var realDur = Number(task.duration_sec || (task.kalite_raporu && task.kalite_raporu.sure_sn) || task.sure_sn || 0);
    var durText = realDur > 0 ? (' · ' + realDur.toFixed(1) + ' sn') : '';
    if (badge) {
      badge.textContent = label + durText;
      badge.className = task.simulasyon ? 'site-badge site-badge-auto' : 'site-badge site-badge-free';
    }
    if (hud) {
      var ttsNote = '';
      var ttsObj = task.tts || (task.artifacts && task.artifacts.tts);
      if (ttsObj && ttsObj.ok) {
        ttsNote = ' · 🎙️ ' + esc(ttsObj.engine || 'TTS') + ' (' + esc(ttsObj.duration_sec || '?') + ' sn)';
      }
      var warnTxt = task.duration_warning ? ('<br>⚠️ ' + esc(task.duration_warning)) : '';
      var motScore = (task.motion_score !== undefined && task.motion_score !== null)
        ? (' · 🌊 Hareket: ' + Number(task.motion_score).toFixed(2) + '/255') : '';
      var engineNote = task.kaynak ? (' · 🤖 ' + esc(task.kaynak)) : '';
      var resNote = task.resolution ? (' · 📐 ' + esc(task.resolution)) : '';
      var sesObj = task.audio || {};
      var sesNote = '';
      if (sesObj.stream_present === true) {
        sesNote = ' · 🔊 Ses var';
      } else if (sesObj.requested === false || sesObj.stream_present === false) {
        sesNote = ' · 🔇 Ses yok';
      } else if (ttsObj && ttsObj.ok === false && ttsObj.neden) {
        sesNote = ' · 🔇 Ses üretilemedi: ' + esc(String(ttsObj.neden).slice(0, 90));
      }
      var istekSure = Number(task.sure_sn || task.duration || 0);
      var sureKisa = (istekSure > 0 && realDur > 0 && (istekSure - realDur) > 1.5)
        ? (' · ⚠️ İstenen ' + istekSure.toFixed(0) + ' sn')
        : '';
      var simNote = task.simulasyon ? ' · 2D önizleme (gerçek AI hareket için Gerçek AI Video Üret kullanın)' : '';
      hud.innerHTML = '✅ <code>' + esc(task.job_id) + '</code>' + esc(durText) + esc(sureKisa) + (kb ? ' · ' + esc(kb) : '') + motScore + engineNote + resNote + ttsNote + sesNote + simNote + warnTxt;
    }
    if (stage) {
      stage.innerHTML =
        '<div style="padding:8px; width:100%;">' +
        '<video controls autoplay playsinline preload="metadata" src="' + esc(tamUrl) + '" style="background:#000; margin-bottom:10px;"></video>' +
        '<div style="display:flex; gap:8px; flex-wrap:wrap; justify-content:center;">' +
        '<a href="' + esc(indirUrl) + '" download="video-' + esc(task.job_id) + '.mp4" class="site-btn site-btn-primary" style="padding:8px 14px; font-size:0.82rem;">⬇️ MP4 İndir</a>' +
        '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 14px; font-size:0.82rem;" onclick="requeueStudioJob(\'' + esc(task.job_id) + '\')">🚀 GPU Yükselt</button>' +
        '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 14px; font-size:0.82rem;" onclick="publishJobToYoutube(\'' + esc(task.job_id) + '\')">📤 YouTube\'a Yükle</button>' +
        '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 14px; font-size:0.82rem;" onclick="openStudioJobLog(\'' + esc(task.job_id) + '\')">🔍 Detaylı Log</button>' +
        '</div>' +
        '<div id="studioJobLogHolder"></div></div>';
    }
    window.loadVideoHistory();
    window.loadStudioQueue();
  }

  window.pollLabJob = function (jobId, onUpdate, onFail, maxAttempts) {
    var tries = 0;
    var limit = maxAttempts || 120;
    var timer = setInterval(function () {
      tries += 1;
      if (tries > limit) {
        clearInterval(timer);
        if (onFail) onFail('Zaman aşımı: GPU işçisi yanıt vermedi.');
        return;
      }
      window.authFetch('/api/lab/job/' + encodeURIComponent(jobId))
        .then(function (r) {
          if (!r.ok) return null;
          return r.text().then(function (t) { try { return t ? JSON.parse(t) : null; } catch (_e) { return null; } });
        })
        .then(function (data) {
          if (!data || !data.success || !data.job) return;
          var j = data.job;
          if (onUpdate) onUpdate(j);
          if (j.gpu_durum === 'basarisiz' || j.status === 'basarisiz' || j.gpu_durum === 'iptal') {
            clearInterval(timer);
            if (onFail) onFail(j.error || 'İş tamamlanamadı.');
            return;
          }
          if (j.output_url || ((j.mode === 'flux2_resim' || j.mode === 'image_first_preview') && j.preview_image_url)) {
            clearInterval(timer);
          }
        })
        .catch(function () { });
    }, 4000);
  };

  window.handleStudioVideoSubmit = function (e, forcedWorkflow, approvedImageUrl, forcedExecMode) {
    if (e && e.preventDefault) e.preventDefault();
    var channel = (document.getElementById('videoChannelSelect') || {}).value || 'Tech_AI_Fabrika';
    var workflow = forcedWorkflow || (document.getElementById('videoMethodSelect') || {}).value || 'image_then_i2v';
    if (approvedImageUrl && workflow !== 'wan_i2v') workflow = 'wan_i2v';
    if (!approvedImageUrl && _studioVideoUploadedB64 && _studioEndImageB64 && forcedExecMode !== 'camera_motion_only') {
      workflow = 'flf2v';
    } else if (!approvedImageUrl && _studioVideoUploadedB64 && (workflow === 'image_first_preview' || workflow === 'image_then_i2v')) {
      workflow = 'wan_i2v';
    }

    var burcSlug = (document.getElementById('burcSignSelect') || {}).value || '';
    var rawCheckEl = document.getElementById('burcRawPromptCheck');
    var rawPrompt = rawCheckEl ? Boolean(rawCheckEl.checked) : true;
    var stylePreset = (document.getElementById('videoStyleSelect') || {}).value || 'cinematic_realism';
    var imageModel = (document.getElementById('videoImageModelSelect') || {}).value || 'flux2-klein';
    var i2vModel = (document.getElementById('videoI2vModelSelect') || {}).value || 'wan2.2-i2v-14b-lightning';
    var aspect = (document.getElementById('videoAspectSelect') || {}).value || '16:9';
    var duration = Number((document.getElementById('videoDurationSelect') || {}).value || 5);
    var cameraMotion = (document.getElementById('videoCameraSelect') || {}).value || 'otomatik';
    var playbackSpeed = Number((document.getElementById('videoPlaybackSpeedSelect') || {}).value || 1.0);
    if (!Number.isFinite(playbackSpeed) || playbackSpeed < 0.5 || playbackSpeed > 2.0) playbackSpeed = 1.0;
    var paceMode = (document.getElementById('videoPaceModeSelect') || {}).value || 'constant';
    var motionIntensity = (document.getElementById('videoMotionIntensitySelect') || {}).value || 'medium';
    var lightingVal = (document.getElementById('videoLightingSelect') || {}).value || 'auto';
    var lensVal = (document.getElementById('videoLensSelect') || {}).value || 'auto';
    var voiceVal = (document.getElementById('videoVoiceSelect') || {}).value || 'none';
    var promptVal = ((document.getElementById('videoPromptInput') || {}).value || '').trim();
    var charLockVal = ((document.getElementById('videoCharLockInput') || {}).value || '').trim();
    var characterIdVal = ((document.getElementById('videoCharacterSelect') || {}).value || '').trim();
    var negVal = ((document.getElementById('videoNegPromptInput') || {}).value || '').trim();
    var sourceUrlVal = ((document.getElementById('videoSourceUrlInput') || {}).value || '').trim();
    var execMode = forcedExecMode || (document.getElementById('videoExecModeSelect') || {}).value || 'real_i2v';
    if (!forcedExecMode && (workflow === 'wan_i2v' || workflow === 'image_then_i2v' || workflow === 'flf2v') && execMode === 'auto' && _liveGpuWorkersCount <= 0) {
      execMode = 'real_i2v';
    }

    if (!promptVal && !burcSlug && !approvedImageUrl && !_studioVideoUploadedB64 && !sourceUrlVal && !characterIdVal) {
      alert('Lütfen sahne promptu yazın, kayıtlı karakter veya burç şablonu seçin ya da görsel yükleyin.');
      return;
    }

    var builtBeats = null;
    if (_studioSceneBeats.length > 0 && workflow !== 'image_first_preview') {
      var mappedExtra = _studioSceneBeats.map(function (b) {
        return {
          prompt: (b.prompt || '').trim() || promptVal || 'dynamic scene continuation',
          duration_sec: Math.max(2, Math.min(60, Number(b.duration_sec) || 5)),
          camera_motion: b.camera_motion || cameraMotion,
          change_scene: Boolean(b.change_scene),
          image_base64: b.image_base64 || null
        };
      });
      var extraSum = mappedExtra.reduce(function (acc, item) { return acc + item.duration_sec; }, 0);
      var firstDur = duration > (extraSum + 2) ? Math.min(180, duration - extraSum) : Math.max(2, Math.min(10, duration));
      builtBeats = [{
        prompt: promptVal || 'organic coherent scene motion',
        duration_sec: firstDur,
        camera_motion: cameraMotion,
        change_scene: false
      }].concat(mappedExtra);
      duration = Math.min(180, builtBeats.reduce(function (acc, item) { return acc + item.duration_sec; }, 0));
    }

    var badge = document.getElementById('studioTaskBadge');
    var hud = document.getElementById('studioHudLog');
    var stage = document.getElementById('studioStageArea');
    if (badge) { badge.textContent = '⏳ Gerçek AI Video Üretiliyor…'; badge.className = 'site-badge site-badge-auto'; }
    if (hud) {
      var beatInfo = builtBeats ? (' · ' + builtBeats.length + ' sahne') : '';
      var speedInfo = ' · ⏩ ' + playbackSpeed.toFixed(2).replace(/\.00$/, '.0') + 'x (' + (paceMode === 'eased' ? 'Yumuşak' : 'Sabit Hız') + ')';
      hud.innerHTML = '⏳ ' + esc(aspect) + ' · ' + esc(duration) + ' sn' + beatInfo + esc(speedInfo) + ' · ' + esc(i2vModel) + ' · ' + esc(_STUDIO_CAM_LABELS[cameraMotion] || cameraMotion);
    }
    _setSteps(1, 2);

    var useBurcEndpoint = Boolean(burcSlug) && !builtBeats && workflow !== 'product_launch' && workflow !== 'hyperframes_motion' && workflow !== 'vace_r2v' && workflow !== 'flf2v';
    var endpoint = useBurcEndpoint ? '/api/burc/video/generate' : '/api/studio/video/generate';
    var payload = useBurcEndpoint
      ? {
          burc_kodu: burcSlug,
          konu: promptVal,
          raw_prompt: rawPrompt,
          sure_sn: duration,
          aspect_ratio: aspect,
          image_model: imageModel,
          i2v_model: i2vModel,
          method: workflow === 'image_first_preview' ? 'flux2_resim' : workflow,
          execution_mode: execMode,
          camera_motion: cameraMotion,
          playback_speed: playbackSpeed,
          pace_mode: paceMode,
          voice: voiceVal,
          character_lock: charLockVal,
          image_base64: approvedImageUrl ? null : _studioVideoUploadedB64,
          input_image_url: approvedImageUrl || null,
          async_job: workflow !== 'image_first_preview'
        }
      : {
          channel: channel,
          workflow: workflow,
          method: workflow,
          execution_mode: execMode,
          async_job: workflow !== 'image_first_preview',
          style_preset: stylePreset,
          image_model: imageModel,
          i2v_model: i2vModel,
          render_target: (i2vModel === 'ltx-2.5-mlx' || i2vModel === 'wan2.2-ti2v-5b') ? 'mac_local' : 'kaggle_32gb',
          aspect_ratio: aspect,
          duration: duration,
          camera_motion: cameraMotion,
          playback_speed: playbackSpeed,
          pace_mode: paceMode,
          motion_intensity: motionIntensity,
          lighting: lightingVal,
          lens: lensVal,
          scene_beats: builtBeats,
          prompt: promptVal || 'organic coherent scene motion from reference image',
          character_id: characterIdVal || null,
          character_lock: charLockVal,
          negative_prompt: negVal,
          source_url: sourceUrlVal || null,
          voice: voiceVal,
          image_base64: approvedImageUrl ? null : _studioVideoUploadedB64,
          input_image_url: approvedImageUrl || null,
          end_image_base64: _studioEndImageB64 || null
        };

    _authFetchWithRetry(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }, 1)
      .then(_safeJson)
      .then(function (res) {
        var data = res.d || {};
        var task = data.task || data;
        if (!res.ok || !data.success || !task || !task.job_id) {
          if (badge) badge.textContent = '❌ Başarısız';
          if (hud) hud.innerHTML += '<br><span style="color:var(--site-danger);">❌ ' + esc(data.detail || data.message || 'Üretim başlatılamadı') + '</span>';
          return;
        }
        var tk = token();
        if (hud && task.image_prompt) {
          hud.innerHTML += '<br>• 🎨 Sahne: <code>' + esc(task.image_prompt) + '</code>';
        }
        if (task.status === 'onizleme_hazir' && (task.preview_image_url || task.output_url)) {
          _renderPreviewApprove(task, i2vModel, tk);
          return;
        }
        if (task.output_url) {
          _renderVideoPlayer(task, tk);
          return;
        }
        if (data.async_job || task.async_job || task.status === 'uretimde') {
          if (badge) { badge.textContent = '⏳ Üretiliyor (%' + esc(task.progress_pct || 5) + ')'; badge.className = 'site-badge site-badge-auto'; }
          if (stage) {
            stage.innerHTML =
              '<div style="text-align:center; padding:18px;">' +
              '<strong>🎬 Gerçek AI Video Üretiliyor</strong>' +
              '<p id="studioAsyncProgMsg" style="margin:8px 0; font-size:0.84rem; color:var(--site-accent);">' + esc(task.message || 'Sahneler sentezleniyor…') + '</p>' +
              '<div style="height:8px; max-width:340px; margin:8px auto; background:rgba(148,163,184,0.2); border-radius:999px; overflow:hidden;">' +
              '<div id="studioAsyncProgBar" style="height:100%; width:' + Math.max(5, Number(task.progress_pct || 5)) + '%; background:var(--site-accent); transition:width 0.4s ease;"></div>' +
              '</div>' +
              '<div style="font-size:0.74rem; color:var(--site-text-dim);">Bilet: <code>' + esc(task.job_id) + '</code> · Uzun (60–180 sn) videolar arka planda kesintisiz hazırlanır.</div>' +
              _studioLogPanelHtml(task.job_id) +
              '</div>';
          window.startStudioJobLogStream(task.job_id);
          }
          window.pollLabJob(task.job_id, function (guncel) {
            var liveTk = token();
            var pct = Math.max(5, Math.min(100, Number(guncel.progress_pct || 10)));
            if (badge && !guncel.output_url) badge.textContent = '⏳ Üretiliyor (%' + pct + ')';
            var pMsg = document.getElementById('studioAsyncProgMsg');
            var pBar = document.getElementById('studioAsyncProgBar');
            if (pMsg && guncel.message) pMsg.textContent = guncel.message;
            if (pBar) pBar.style.width = pct + '%';
            if (guncel.output_url && guncel.status !== 'onizleme_hazir') {
              window.stopStudioJobLogStream(task.job_id);
              _renderVideoPlayer(guncel, liveTk);
            } else if (guncel.preview_image_url && guncel.status === 'onizleme_hazir') {
              window.stopStudioJobLogStream(task.job_id);
              _renderPreviewApprove(guncel, i2vModel, liveTk);
            }
          }, function (errMsg) {
            if (badge) { badge.textContent = '❌ Başarısız'; badge.className = 'site-badge site-badge-sim'; }
            if (hud) hud.innerHTML += '<br><span style="color:var(--site-danger);">❌ ' + esc(errMsg) + '</span>';
            if (stage) {
              var isQuota = /quota|zerogpu|kota/i.test(String(errMsg || ''));
              var recoveryBtns = isQuota
                ? '<div style="display:flex; gap:8px; flex-wrap:wrap; justify-content:center; margin-top:12px;">' +
                  '<button type="button" class="site-btn site-btn-primary" style="padding:8px 13px; font-size:0.8rem;" onclick="switchModelAndRetry(\'wan2.2-ti2v-5b\')">🍎 Mac Yerel (Wan 2.2 5B · Kotasız)</button>' +
                  '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 13px; font-size:0.8rem;" onclick="switchModelAndRetry(\'ltx-2.5-mlx\')">🍎 Mac Yerel (LTX-2.5 MLX)</button>' +
                  '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 13px; font-size:0.8rem;" onclick="handleStudioVideoSubmit(null, \'image_then_i2v\', null, \'camera_motion_only\')">⚡ 2D Önizleme (Simülasyon)</button>' +
                  '<button type="button" class="site-btn site-btn-ghost" style="padding:8px 13px; font-size:0.8rem;" onclick="openHfWaterfallPanel()">🔑 Ek HF_TOKEN Ekle</button>' +
                  '</div>'
                : '';
              stage.innerHTML = '<div style="text-align:center; padding:16px;"><div style="color:var(--site-danger); font-size:0.86rem;">❌ ' + esc(errMsg) + '</div>' + recoveryBtns + _studioLogPanelHtml(task.job_id) + '</div>';
              window.startStudioJobLogStream(task.job_id);
              setTimeout(function () { window.stopStudioJobLogStream(task.job_id); }, 5000);
            }
          }, 300);
          return;
        }
        var isMacTarget = (task.render_target === 'mac_local' || task.execution_backend === 'mac_local');
        if (badge) {
          badge.textContent = isMacTarget
            ? (task.mac_worker_online ? '🍎 Mac Yerel Üretimde' : '🍎 Mac İşçi Bekleniyor')
            : '📦 GPU Kuyruğunda';
          badge.className = isMacTarget && task.mac_worker_online ? 'site-badge site-badge-free' : 'site-badge site-badge-auto';
        }
        if (stage) {
          var qTitle = isMacTarget
            ? (task.mac_worker_online ? '🍎 Mac Apple Silicon Yerel İşçi Çalışıyor (Sıfır Kota)' : '🍎 Mac Yerel İşçi Bekleniyor (0 HF Kotası)')
            : '⚡ Kaggle/Colab GPU İşçisi Bekleniyor (HF ZeroGPU Kullanmaz)';
          var altBtn = !isMacTarget
            ? '<button type="button" class="site-btn site-btn-primary" style="padding:7px 12px; font-size:0.8rem;" onclick="switchModelAndRetry(\'wan2.2-ti2v-5b\')">🍎 Mac Yerel ile Şimdi Üret</button>'
            : '';
          stage.innerHTML =
            '<div style="text-align:center; padding:18px;">' +
            '<strong>' + qTitle + '</strong>' +
            '<p id="studioAsyncProgMsg" style="margin:8px 0; font-size:0.82rem; color:var(--site-accent);">' + esc(task.message || '') + '</p>' +
            '<div style="height:8px; max-width:340px; margin:8px auto; background:rgba(148,163,184,0.2); border-radius:999px; overflow:hidden;">' +
            '<div id="studioAsyncProgBar" style="height:100%; width:' + Math.max(4, Number(task.progress_pct || 4)) + '%; background:var(--site-accent); transition:width 0.4s ease;"></div>' +
            '</div>' +
            '<div style="font-size:0.74rem; color:var(--site-text-dim); margin-bottom:10px;">Bilet: <code>' + esc(task.job_id) + '</code></div>' +
            '<div style="display:flex; gap:8px; flex-wrap:wrap; justify-content:center;">' +
            altBtn +
            '<button type="button" class="site-btn site-btn-ghost" style="padding:7px 12px; font-size:0.8rem;" onclick="instantRenderQueuedJob(\'' + esc(task.job_id) + '\')">🎞️ Anında 2D Önizleme (Simülasyon)</button>' +
            '</div>' + _studioLogPanelHtml(task.job_id) + '</div>';
        }
        window.loadStudioQueue();
        window.startStudioJobLogStream(task.job_id);
        window.pollLabJob(task.job_id, function (guncel) {
          var liveTk = token();
          var pct = Math.max(4, Math.min(100, Number(guncel.progress_pct || 4)));
          var pMsg = document.getElementById('studioAsyncProgMsg');
          var pBar = document.getElementById('studioAsyncProgBar');
          var liveText = guncel.current_stage || guncel.message || guncel.status || '';
          if (pMsg && liveText) pMsg.textContent = liveText;
          if (pBar) pBar.style.width = pct + '%';
          if (badge && !guncel.output_url && guncel.gpu_durum === 'isleniyor') {
            badge.textContent = (isMacTarget ? '🍎 Mac Render (%' : '⚡ GPU Render (%') + pct + ')';
            badge.className = 'site-badge site-badge-free';
          }
          if (guncel.output_url && guncel.status !== 'onizleme_hazir') {
            window.stopStudioJobLogStream(task.job_id);
            _renderVideoPlayer(guncel, liveTk);
          } else if (guncel.preview_image_url && guncel.status === 'onizleme_hazir') {
            window.stopStudioJobLogStream(task.job_id);
            _renderPreviewApprove(guncel, i2vModel, liveTk);
          }
        }, function (errMsg) {
          if (badge) { badge.textContent = '❌ Başarısız'; badge.className = 'site-badge site-badge-sim'; }
          if (hud) hud.innerHTML += '<br><span style="color:var(--site-danger);">❌ ' + esc(errMsg) + '</span>';
          if (stage) stage.innerHTML = '<div style="text-align:center; padding:16px; color:var(--site-danger);">❌ ' + esc(errMsg) + '</div>' + _studioLogPanelHtml(task.job_id);
          window.startStudioJobLogStream(task.job_id);
          setTimeout(function () { window.stopStudioJobLogStream(task.job_id); }, 5000);
        }, 450);
      })
      .catch(function (err) {
        if (badge) badge.textContent = '❌ Hata';
        if (hud) hud.innerHTML += '<br><span style="color:var(--site-danger);">❌ ' + esc(err.message) + '</span>';
      });
  };

  window.handleInstantCloudPreview = function (customPrompt) {
    var promptVal = (typeof customPrompt === 'string' && customPrompt.trim())
      ? customPrompt.trim()
      : (((document.getElementById('videoPromptInput') || {}).value || '').trim());
    if (!promptVal) { alert('Önizleme için sahne promptu girin.'); return; }
    var badge = document.getElementById('studioTaskBadge');
    var hud = document.getElementById('studioHudLog');
    var i2vModel = (document.getElementById('videoI2vModelSelect') || {}).value || 'wan2.1-i2v-14b';
    var charLock = ((document.getElementById('videoCharLockInput') || {}).value || '').trim();
    if (badge) badge.textContent = '⚡ Görsel Üretiliyor…';
    if (hud) hud.innerHTML = '⏳ Anahtar kare çiziliyor…';

    window.authFetch('/api/studio/preview-image', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        channel: (document.getElementById('videoChannelSelect') || {}).value || 'Tech_AI_Fabrika',
        prompt: promptVal,
        character_lock: charLock,
        style_preset: (document.getElementById('videoStyleSelect') || {}).value || 'cinematic_realism',
        camera_motion: (document.getElementById('videoCameraSelect') || {}).value || 'otomatik',
        aspect_ratio: (document.getElementById('videoAspectSelect') || {}).value || '16:9'
      })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d || !res.d.success) {
          if (badge) badge.textContent = '❌ Hata';
          if (hud) hud.innerHTML = '<span style="color:var(--site-danger);">❌ ' + esc((res.d && res.d.detail) || 'Üretilemedi') + '</span>';
          return;
        }
        if (hud) hud.innerHTML = '✅ Görsel hazır (' + esc(res.d.provider || 'cloud') + ')';
        _renderPreviewApprove({ status: 'onizleme_hazir', preview_image_url: res.d.preview_image_url }, i2vModel, token());
      })
      .catch(function (err) {
        if (badge) badge.textContent = '❌ Hata';
        if (hud) hud.innerHTML = '❌ ' + esc(err.message);
      });
  };

  /* ── AI FILM CANVAS (Buzzy AI Tarzı Karakter + Sahne Tuvali) ────────── */
  function _canvasTotalDuration() {
    if (!_filmCanvasState || !Array.isArray(_filmCanvasState.scenes)) return 0;
    return _filmCanvasState.scenes.reduce(function (acc, s) { return acc + (Number(s.duration_sec) || 3); }, 0);
  }

  function _canvasAnchorRefUrl(excludeIdx) {
    if (!_filmCanvasState || !Array.isArray(_filmCanvasState.scenes)) return null;
    for (var i = 0; i < _filmCanvasState.scenes.length; i++) {
      if (i !== excludeIdx && _filmCanvasState.scenes[i].preview_image_url) {
        return _filmCanvasState.scenes[i].preview_image_url;
      }
    }
    return null;
  }

  function _renderFilmCanvas() {
    var box = document.getElementById('studioStoryboardBox');
    if (!box || !_filmCanvasState) return;
    var st = _filmCanvasState;
    var tk = token();
    var ratio = st.aspect_ratio || '16:9';
    var thumbCls = ratio === '9:16' ? ' portrait' : (ratio === '1:1' ? ' square' : (ratio === '4:5' ? ' ig' : (ratio === '21:9' ? ' cinema' : '')));
    var totalDur = _canvasTotalDuration().toFixed(1);
    var drawnCount = st.scenes.filter(function (s) { return Boolean(s.preview_image_url); }).length;

    var charChipsHtml = (st.characters && st.characters.length)
      ? '<div class="vstudio-char-strip">' + st.characters.map(function (c) {
          return '<div class="vstudio-char-chip">' +
            '<strong>🎭 ' + esc(c.name || 'Karakter') + (c.role ? ' · ' + esc(c.role) : '') + '</strong>' +
            '<span>' + esc(c.visual_anchor || '') + '</span></div>';
        }).join('') + '</div>'
      : '';

    var shotsHtml = st.scenes.map(function (sc, idx) {
      var imgTag = sc.preview_image_url
        ? '<img src="' + esc(sc.preview_image_url + (sc.preview_image_url.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tk)) + '" alt="Sahne ' + (idx + 1) + '">'
        : '<div style="text-align:center; padding:14px; color:var(--site-text-faint); font-size:0.78rem;">' +
            (sc.busy ? '⏳ Çiziliyor…' : '🖼️ Henüz çizilmedi') + '</div>';

      var shotCam = sc.camera_motion || st.camera_motion || 'otomatik';
      var shotTr = sc.transition || 'cut';
      var camSelOpts = Object.keys(_STUDIO_CAM_LABELS).map(function (k) {
        return '<option value="' + esc(k) + '"' + (shotCam === k ? ' selected' : '') + '>' + esc(_STUDIO_CAM_LABELS[k]) + '</option>';
      }).join('');

      var chatBlock = sc.chatOpen
        ? '<div class="vstudio-shot-chat">' +
            '<input type="text" class="site-input" id="canvasShotChatInp_' + idx + '" style="font-size:0.78rem; padding:7px 10px;" ' +
              'placeholder="Nasıl değiştirelim? (ör. daha yakın, gece ışığı)" value="' + esc(sc.lastInstruction || '') + '" />' +
            '<div style="display:flex; gap:6px;">' +
              '<button type="button" class="site-btn site-btn-primary" style="flex:1; padding:6px 10px; font-size:0.76rem;" onclick="reviseCanvasShot(' + idx + ')"' + (sc.busy ? ' disabled' : '') + '>✨ Uygula</button>' +
              '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 10px; font-size:0.76rem;" onclick="toggleCanvasShotChat(' + idx + ')">Kapat</button>' +
            '</div>' +
          '</div>'
        : '';

      return '<article class="vstudio-shot-card">' +
        '<div class="vstudio-shot-thumb' + thumbCls + '">' + imgTag + '</div>' +
        '<div class="vstudio-shot-meta">' +
          '<strong>' + esc((idx + 1) + '. ' + (sc.title || ('Sahne ' + (idx + 1)))) + '</strong>' +
          '<label style="display:flex; align-items:center; gap:4px; color:var(--site-text-dim);">' +
            '<input type="number" min="1.5" max="10" step="0.5" class="site-input vstudio-shot-dur" value="' + esc(sc.duration_sec || 4) + '" onchange="updateCanvasShotDuration(' + idx + ', this.value)" />sn' +
          '</label>' +
        '</div>' +
        '<div style="display:grid; grid-template-columns:1fr auto; gap:6px;">' +
          '<select class="site-select" style="font-size:0.72rem; padding:4px 6px;" onchange="updateCanvasShotCamera(' + idx + ', this.value)" title="Sahne kamera hareketi">' + camSelOpts + '</select>' +
          '<select class="site-select" style="font-size:0.72rem; padding:4px 6px;" onchange="updateCanvasShotTransition(' + idx + ', this.value)" title="Sonraki sahneye geçiş">' +
            '<option value="cut"' + (shotTr === 'cut' ? ' selected' : '') + '>✂️ Kesme</option>' +
            '<option value="morph"' + (shotTr === 'morph' ? ' selected' : '') + '>✨ Morf (FLF2V)</option>' +
          '</select>' +
        '</div>' +
        '<div style="display:flex; gap:6px; flex-wrap:wrap;">' +
          '<button type="button" class="site-chip-btn" onclick="renderCanvasShot(' + idx + ')"' + (sc.busy ? ' disabled' : '') + '>' + (sc.preview_image_url ? '🔄 Yeniden' : '⚡ Çiz') + '</button>' +
          '<button type="button" class="site-chip-btn" onclick="toggleCanvasShotChat(' + idx + ')">✏️ Düzenle</button>' +
          (sc.preview_image_url ? '<button type="button" class="site-chip-btn" onclick="animateCanvasShot(' + idx + ')">🎬 Gerçek I2V</button>' : '') +
        '</div>' +
        (sc.error ? '<div style="font-size:0.72rem; color:var(--site-danger);">' + esc(sc.error) + '</div>' : '') +
        chatBlock +
        '</article>';
    }).join('');

    box.hidden = false;
    box.innerHTML =
      '<div class="vstudio-canvas-header">' +
        '<div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">' +
          '<h3 style="margin:0; font-size:1.05rem;">🎞️ AI Film Canvas</h3>' +
          '<span class="site-badge">' + st.scenes.length + ' Sahne · ' + esc(totalDur) + ' sn</span>' +
          '<span class="site-badge">🔒 Tohum #' + esc(st.seed) + '</span>' +
        '</div>' +
        '<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">' +
          '<div class="vstudio-ratio-pills" role="group" aria-label="Film en-boy oranı">' +
            ['16:9', '9:16', '1:1', '4:5', '21:9'].map(function (r) {
              return '<button type="button" class="vstudio-ratio-pill' + (ratio === r ? ' active' : '') + '" onclick="setFilmCanvasAspect(\'' + r + '\')">' + r + '</button>';
            }).join('') +
          '</div>' +
          '<button type="button" class="site-btn site-btn-ghost" style="padding:7px 12px; font-size:0.8rem;" onclick="renderAllCanvasShots()">⚡ Tüm Sahneleri Çiz (' + drawnCount + '/' + st.scenes.length + ')</button>' +
          '<button type="button" class="site-btn site-btn-primary" style="padding:7px 14px; font-size:0.8rem;" onclick="stitchFilmCanvas(\'real_i2v\')">🎬 Gerçek AI I2V ile Birleştir</button>' +
          '<button type="button" class="site-btn site-btn-ghost" style="padding:7px 12px; font-size:0.78rem;" onclick="stitchFilmCanvas(\'camera_preview\')">⚡ 2D Önizleme</button>' +
        '</div>' +
      '</div>' +
      charChipsHtml +
      '<div class="site-studio-row-2" style="gap:10px; margin-bottom:4px;">' +
        '<div class="site-field" style="margin:0;">' +
          '<label for="canvasCharBibleInput">🔒 Karakter Kimlik Kilidi (Tüm Sahnelerde Sabit)</label>' +
          '<input id="canvasCharBibleInput" type="text" class="site-input" style="font-size:0.8rem; padding:8px 10px;" value="' + esc(st.character_bible || '') + '" oninput="updateCanvasCharBible(this.value)" />' +
        '</div>' +
        '<div class="site-field" style="margin:0;">' +
          '<label for="canvasNarrationInput">🎙️ Film Seslendirme Metni</label>' +
          '<input id="canvasNarrationInput" type="text" class="site-input" style="font-size:0.8rem; padding:8px 10px;" value="' + esc(st.narration_text || '') + '" oninput="updateCanvasNarration(this.value)" />' +
        '</div>' +
      '</div>' +
      '<div class="site-field" style="margin:6px 0 8px;">' +
        '<label for="canvasBgMusicSelect">🎵 AI Arka Plan Müziği (Opsiyonel · Müzik Stüdyosu Arşivi)</label>' +
        '<select id="canvasBgMusicSelect" class="site-select" style="font-size:0.8rem; padding:7px 10px;" onchange="updateCanvasMusicJob(this.value)">' +
          '<option value="">— Arka Plan Müziği Yok —</option>' +
          _canvasMusicHistoryItems.map(function (m) {
            var selAttr = (st.music_job_id && st.music_job_id === m.job_id) ? ' selected' : '';
            return '<option value="' + esc(m.job_id) + '"' + selAttr + '>🎵 ' + esc((m.prompt || m.job_id).slice(0, 60)) + ' (' + esc(m.duration_sec || 30) + ' sn)</option>';
          }).join('') +
        '</select>' +
      '</div>' +
      '<div class="vstudio-shots-grid">' + shotsHtml + '</div>';
  }

  window.updateCanvasMusicJob = function (val) {
    if (_filmCanvasState) _filmCanvasState.music_job_id = String(val || '').trim() || null;
  };

  window.updateCanvasCharBible = function (val) {
    if (_filmCanvasState) _filmCanvasState.character_bible = String(val || '').trim();
  };
  window.updateCanvasNarration = function (val) {
    if (_filmCanvasState) _filmCanvasState.narration_text = String(val || '').trim();
  };
  window.updateCanvasShotDuration = function (idx, val) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    var n = Math.max(1.5, Math.min(20, Number(val) || 3));
    _filmCanvasState.scenes[idx].duration_sec = n;
    _renderFilmCanvas();
  };
  window.updateCanvasShotCamera = function (idx, val) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    _filmCanvasState.scenes[idx].camera_motion = String(val || 'otomatik');
  };
  window.updateCanvasShotTransition = function (idx, val) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    _filmCanvasState.scenes[idx].transition = String(val || 'cut');
  };
  window.setFilmCanvasAspect = function (ratio) {
    if (!_filmCanvasState) return;
    _filmCanvasState.aspect_ratio = ratio;
    window.selectStudioAspect(ratio);
  };
  window.toggleCanvasShotChat = function (idx) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    _filmCanvasState.scenes[idx].chatOpen = !_filmCanvasState.scenes[idx].chatOpen;
    _renderFilmCanvas();
    if (_filmCanvasState.scenes[idx].chatOpen) {
      var inp = document.getElementById('canvasShotChatInp_' + idx);
      if (inp) inp.focus();
    }
  };

  window.renderCanvasShot = function (idx) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return Promise.resolve(false);
    var st = _filmCanvasState;
    var sc = st.scenes[idx];
    sc.busy = true;
    sc.error = '';
    _renderFilmCanvas();

    var refUrl = _canvasAnchorRefUrl(idx);
    return window.authFetch('/api/studio/preview-image', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        channel: (document.getElementById('videoChannelSelect') || {}).value || 'Tech_AI_Fabrika',
        prompt: sc.image_prompt,
        use_planner: false,
        character_lock: st.character_bible || '',
        seed: st.seed,
        reference_image_url: refUrl,
        style_preset: st.style_preset,
        camera_motion: st.camera_motion,
        aspect_ratio: st.aspect_ratio
      })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        sc.busy = false;
        if (!res.ok || !res.d || !res.d.success) {
          sc.error = (res.d && res.d.detail) || 'Görsel üretilemedi.';
          _renderFilmCanvas();
          return false;
        }
        sc.preview_image_url = res.d.preview_image_url;
        sc.preview_job_id = res.d.job_id;
        _renderFilmCanvas();
        return true;
      })
      .catch(function (err) {
        sc.busy = false;
        sc.error = err.message;
        _renderFilmCanvas();
        return false;
      });
  };

  window.renderAllCanvasShots = function () {
    if (!_filmCanvasState || !_filmCanvasState.scenes.length) return Promise.resolve();
    var chain = Promise.resolve();
    _filmCanvasState.scenes.forEach(function (_sc, idx) {
      chain = chain.then(function () { return window.renderCanvasShot(idx); });
    });
    return chain;
  };

  window.reviseCanvasShot = function (idx) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    var st = _filmCanvasState;
    var sc = st.scenes[idx];
    var inp = document.getElementById('canvasShotChatInp_' + idx);
    var inst = ((inp && inp.value) || '').trim();
    if (!inst) { alert('Değişiklik talimatı yazın (ör. daha yakın, gece olsun).'); return; }
    sc.lastInstruction = inst;
    sc.busy = true;
    sc.error = '';
    _renderFilmCanvas();

    window.authFetch('/api/studio/storyboard/revise-shot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        scene_index: idx,
        image_prompt: sc.image_prompt,
        motion_prompt: sc.motion_prompt,
        instruction: inst,
        character_bible: st.character_bible || '',
        style_preset: st.style_preset,
        camera_motion: st.camera_motion,
        aspect_ratio: st.aspect_ratio,
        seed: st.seed,
        reference_image_url: _canvasAnchorRefUrl(idx),
        regenerate_preview: true
      })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        sc.busy = false;
        if (!res.ok || !res.d || !res.d.success) {
          sc.error = (res.d && res.d.detail) || 'Revize başarısız.';
          _renderFilmCanvas();
          return;
        }
        sc.image_prompt = res.d.image_prompt || sc.image_prompt;
        sc.motion_prompt = res.d.motion_prompt || sc.motion_prompt;
        if (res.d.preview_image_url) {
          sc.preview_image_url = res.d.preview_image_url;
          sc.chatOpen = false;
        } else if (res.d.preview_error) {
          sc.error = res.d.preview_error;
        }
        _renderFilmCanvas();
      })
      .catch(function (err) {
        sc.busy = false;
        sc.error = err.message;
        _renderFilmCanvas();
      });
  };

  window.animateCanvasShot = function (idx) {
    if (!_filmCanvasState || !_filmCanvasState.scenes[idx]) return;
    var sc = _filmCanvasState.scenes[idx];
    if (!sc.preview_image_url) { alert('Önce bu sahneyi çizin.'); return; }
    var durSel = document.getElementById('videoDurationSelect');
    if (durSel && sc.duration_sec) {
      var rounded = Math.max(4, Math.min(10, Math.round(Number(sc.duration_sec))));
      if (Array.prototype.some.call(durSel.options, function (o) { return Number(o.value) === rounded; })) {
        durSel.value = String(rounded);
      }
    }
    var mod = (_liveGpuWorkersCount > 0) ? 'gpu_queue' : 'real_i2v';
    window.handleStudioVideoSubmit(null, 'wan_i2v', sc.preview_image_url, mod);
  };

  window.stitchFilmCanvas = function (renderMode) {
    if (!_filmCanvasState || !_filmCanvasState.scenes.length) return;
    var st = _filmCanvasState;
    var mode = renderMode || 'real_i2v';
    var readyShots = st.scenes.filter(function (s) { return Boolean(s.preview_image_url); });
    if (!readyShots.length) {
      alert('Önce "Tüm Sahneleri Çiz" ile sahne görsellerini oluşturun.');
      return;
    }
    var badge = document.getElementById('studioTaskBadge');
    var hud = document.getElementById('studioHudLog');
    if (badge) {
      badge.textContent = (mode === 'real_i2v') ? '🎬 Gerçek AI I2V Film Üretiliyor…' : '⚡ 2D Önizleme Birleştiriliyor…';
      badge.className = 'site-badge site-badge-auto';
    }
    if (hud) {
      hud.innerHTML = '⏳ ' + readyShots.length + ' sahne (' + _canvasTotalDuration().toFixed(1) + ' sn) ' +
        (mode === 'real_i2v' ? 'gerçek AI I2V ile canlandırılıp birleştiriliyor…' : '2D kamera önizlemesiyle birleştiriliyor…');
    }

    _authFetchWithRetry('/api/studio/stitch-clips', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        channel: (document.getElementById('videoChannelSelect') || {}).value || 'Tech_AI_Fabrika',
        prompt: st.prompt,
        narration_text: st.narration_text,
        character_bible: st.character_bible,
        aspect_ratio: st.aspect_ratio,
        render_mode: mode,
        async_job: (mode === 'real_i2v'),
        style_preset: st.style_preset || ((document.getElementById('videoStyleSelect') || {}).value || 'cinematic_realism'),
        motion_intensity: (document.getElementById('videoMotionIntensitySelect') || {}).value || 'medium',
        lighting: (document.getElementById('videoLightingSelect') || {}).value || 'auto',
        lens: (document.getElementById('videoLensSelect') || {}).value || 'auto',
        playback_speed: Number((document.getElementById('videoPlaybackSpeedSelect') || {}).value || 1.0) || 1.0,
        pace_mode: (document.getElementById('videoPaceModeSelect') || {}).value || 'constant',
        i2v_model: (document.getElementById('videoI2vModelSelect') || {}).value || 'wan2.2-i2v-14b-lightning',
        voice: (document.getElementById('videoVoiceSelect') || {}).value || 'none',
        music_job_id: st.music_job_id || ((document.getElementById('canvasBgMusicSelect') || {}).value || '') || null,
        shots: readyShots.map(function (s) {
          return {
            preview_image_url: s.preview_image_url,
            duration_sec: Number(s.duration_sec) || 4.0,
            camera_motion: s.camera_motion || st.camera_motion || 'otomatik',
            motion_prompt: s.motion_prompt || '',
            transition: s.transition || 'cut'
          };
        })
      })
    }, 1)
      .then(_safeJson)
      .then(function (res) {
        if (!res.ok || !res.d || !res.d.success || !res.d.job) {
          if (badge) badge.textContent = '❌ Birleştirme Hatası';
          if (hud) hud.innerHTML = '<span style="color:var(--site-danger);">❌ ' + esc((res.d && res.d.detail) || 'Film birleştirilemedi.') + '</span>';
          return;
        }
        var jb = res.d.job;
        if ((res.d.async_job || jb.status === 'uretimde') && !jb.output_url) {
          var stg = document.getElementById('studioStageArea');
          if (badge) badge.textContent = '⏳ Film Birleştiriliyor (%' + esc(jb.progress_pct || 5) + ')';
          if (stg) {
            stg.innerHTML = '<div style="text-align:center; padding:18px;"><strong>🎬 AI Film Canvas Birleştiriliyor</strong><p id="studioAsyncProgMsg" style="margin:8px 0; font-size:0.84rem; color:var(--site-accent);">' + esc(jb.message || 'Sahneler canlandırılıyor…') + '</p></div>';
          }
          window.pollLabJob(jb.job_id, function (g) {
            if (badge && !g.output_url) badge.textContent = '⏳ Film Birleştiriliyor (%' + Math.max(5, Number(g.progress_pct || 10)) + ')';
            var pm = document.getElementById('studioAsyncProgMsg');
            if (pm && g.message) pm.textContent = g.message;
            if (g.output_url) _renderVideoPlayer(g, token());
          }, function (em) {
            if (badge) badge.textContent = '❌ Birleştirme Hatası';
            if (hud) hud.innerHTML = '<span style="color:var(--site-danger);">❌ ' + esc(em) + '</span>';
          }, 300);
          return;
        }
        _renderVideoPlayer(jb, token());
        var stage = document.getElementById('studioStageArea');
        if (stage && stage.scrollIntoView) stage.scrollIntoView({ behavior: 'smooth', block: 'center' });
      })
      .catch(function (err) {
        if (badge) badge.textContent = '❌ Hata';
        if (hud) hud.innerHTML = '❌ ' + esc(err.message);
      });
  };

  window.handlePlanStoryboard = function () {
    var promptVal = ((document.getElementById('videoPromptInput') || {}).value || '').trim();
    var box = document.getElementById('studioStoryboardBox');
    if (!promptVal || !box) { alert('Film fikri / konu yazın.'); return; }
    var stylePreset = (document.getElementById('videoStyleSelect') || {}).value || 'cinematic_realism';
    var camMotion = (document.getElementById('videoCameraSelect') || {}).value || 'otomatik';
    var aspect = (document.getElementById('videoAspectSelect') || {}).value || '16:9';
    var duration = Number((document.getElementById('videoDurationSelect') || {}).value || 12);
    var sceneCount = Number((document.getElementById('canvasSceneCountSelect') || {}).value || 4);
    var charLock = ((document.getElementById('videoCharLockInput') || {}).value || '').trim();

    box.hidden = false;
    box.innerHTML = '<div style="font-size:0.86rem; color:var(--site-accent); padding:10px;">⏳ Karakterler ve ' + sceneCount + ' sahneli film planı oluşturuluyor…</div>';

    window.authFetch('/api/studio/storyboard', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt: promptVal,
        character_lock: charLock,
        style_preset: stylePreset,
        camera_motion: camMotion,
        aspect_ratio: aspect,
        scene_count: sceneCount,
        duration: duration
      })
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.success || !Array.isArray(d.scenes)) {
          box.innerHTML = '<span style="color:var(--site-danger);">' + esc((d && d.detail) || 'Film planı oluşturulamadı.') + '</span>';
          return;
        }
        _filmCanvasState = {
          prompt: promptVal,
          narration_text: d.narration_text || promptVal,
          character_bible: d.character_bible || charLock || '',
          characters: Array.isArray(d.characters) ? d.characters : [],
          style_anchor: d.style_anchor || '',
          seed: d.seed || 42,
          aspect_ratio: d.aspect_ratio || aspect,
          style_preset: stylePreset,
          camera_motion: camMotion,
          scenes: d.scenes.map(function (s, idx) {
            return {
              index: idx + 1,
              title: s.title || ('Sahne ' + (idx + 1)),
              shot_type: s.shot_type || 'wide',
              duration_sec: Number(s.duration_sec) || Number((duration / d.scenes.length).toFixed(1)),
              image_prompt: s.image_prompt || '',
              motion_prompt: s.motion_prompt || '',
              preview_image_url: null,
              chatOpen: false,
              busy: false,
              error: ''
            };
          })
        };
        var lockInp = document.getElementById('videoCharLockInput');
        if (lockInp && !lockInp.value.trim() && _filmCanvasState.character_bible) {
          lockInp.value = _filmCanvasState.character_bible;
        }
        _renderFilmCanvas();
      })
      .catch(function (err) { box.innerHTML = '<span style="color:var(--site-danger);">' + esc(err.message) + '</span>'; });
  };

  /* ── KUYRUK & VİDEO GALERİSİ ────────────────────────────────────────── */
  window.loadStudioQueue = function () {
    var el = document.getElementById('studioQueueList');
    if (!el) return;
    window.authFetch('/api/studio/queue?status=bekliyor&limit=30')
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (d) {
        var items = (d && Array.isArray(d.items)) ? d.items : [];
        if (!items.length) {
          el.innerHTML = '<div class="site-empty">Bekleyen GPU bileti yok.</div>';
          return;
        }
        el.innerHTML = items.map(function (it) {
          return '<article class="site-card">' +
            '<div style="display:flex; justify-content:space-between; gap:6px; margin-bottom:6px; flex-wrap:wrap;">' +
            '<span class="site-badge site-badge-auto">⏳ ' + esc(it.gpu_durum || 'bekliyor') + '</span>' +
            '<code style="font-size:0.74rem; color:var(--site-text-faint);">' + esc(it.job_id) + '</code></div>' +
            '<h3 style="font-size:0.94rem;">' + esc(it.channel || 'Video') + ' · ' + esc(it.aspect_ratio || '16:9') + '</h3>' +
            '<p style="font-size:0.8rem;">' + esc(it.prompt || '') + '</p>' +
            '<div style="display:flex; gap:8px; flex-wrap:wrap;">' +
            '<button type="button" class="site-btn site-btn-primary" style="padding:6px 12px; font-size:0.78rem;" onclick="instantRenderQueuedJob(\'' + esc(it.job_id) + '\')">⚡ Bulutta Render</button>' +
            '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 12px; font-size:0.78rem;" onclick="cancelQueuedJob(\'' + esc(it.job_id) + '\')">✖ İptal</button>' +
            '</div></article>';
        }).join('');
      })
      .catch(function () { el.innerHTML = '<div class="site-empty">Kuyruk okunamadı.</div>'; });
  };

  window.instantRenderQueuedJob = function (jobId) {
    var badge = document.getElementById('studioTaskBadge');
    if (badge) badge.textContent = '⚡ Bulutta İşleniyor…';
    window.authFetch('/api/studio/queue/' + encodeURIComponent(jobId) + '/instant-render', { method: 'POST' })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d || !res.d.task) {
          if (badge) badge.textContent = '❌ Başarısız';
          return;
        }
        var t = res.d.task;
        if (t.status === 'onizleme_hazir') _renderPreviewApprove(t, t.i2v_model || 'wan2.1-i2v-14b', token());
        else _renderVideoPlayer(t, token());
      });
  };

  window.requeueStudioJob = function (jobId) {
    window.authFetch('/api/studio/queue/' + encodeURIComponent(jobId) + '/requeue-gpu', { method: 'POST' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var hud = document.getElementById('studioHudLog');
        if (hud) hud.innerHTML += '<br>• 🚀 ' + esc((d && d.message) || 'GPU kuyruğuna alındı');
        window.loadStudioQueue();
      });
  };

  window.cancelQueuedJob = function (jobId) {
    window.authFetch('/api/studio/queue/' + encodeURIComponent(jobId) + '/cancel', { method: 'POST' })
      .then(function () { window.loadStudioQueue(); });
  };

  window.loadVideoHistory = function () {
    var grid = document.getElementById('studioVideoHistoryGrid');
    if (!grid) return;
    var tk = token();
    window.authFetch('/api/lab/history?limit=24')
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (data) {
        var items = (data && data.items) || [];
        if (!items.length) {
          grid.innerHTML = '<div class="site-empty">Henüz üretilmiş video yok.</div>';
          return;
        }
        grid.innerHTML = items.map(function (it) {
          var u = it.output_url || '';
          var tam = u ? (u + (u.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tk)) : '';
          var kb = it.size_kb || (it.file_size_bytes ? Math.round(Number(it.file_size_bytes) / 1024) : 0);
          var durS = Number(it.duration_sec || (it.kalite_raporu && it.kalite_raporu.sure_sn) || it.sure_sn || 0);
          var metaTxt = [it.resolution || '', durS > 0 ? (durS.toFixed(1) + ' sn') : '', kb ? (kb + ' KB') : ''].filter(Boolean).join(' · ');
          return '<article class="site-card">' +
            '<div style="display:flex; justify-content:space-between; gap:6px; margin-bottom:8px; flex-wrap:wrap;">' +
            '<span class="site-badge ' + (it.simulasyon ? 'site-badge-auto' : 'site-badge-free') + '">' + esc(it.status || 'hazır') + '</span>' +
            '<span style="font-size:0.74rem; color:var(--site-text-faint);">' + esc(metaTxt) + '</span></div>' +
            '<video controls playsinline preload="metadata" src="' + esc(tam) + '" style="width:100%; max-height:220px; border-radius:8px; background:#000; margin-bottom:8px;"></video>' +
            '<p style="font-size:0.8rem; margin:0 0 10px;">' + esc(it.prompt || it.job_id) + '</p>' +
            '<div style="display:flex; gap:6px; flex-wrap:wrap;">' +
            '<a href="' + esc(tam + '&download=1') + '" download="video-' + esc(it.job_id) + '.mp4" class="site-btn site-btn-primary" style="padding:6px 12px; font-size:0.78rem;">⬇️ İndir</a>' +
            '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 10px; font-size:0.78rem;" onclick="publishJobToYoutube(\'' + esc(it.job_id) + '\')">📤 YouTube</button>' +
            '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 10px; font-size:0.78rem;" onclick="requeueStudioJob(\'' + esc(it.job_id) + '\')">🚀 GPU</button>' +
            '</div></article>';
        }).join('');
      })
      .catch(function () { grid.innerHTML = '<div class="site-empty">Video geçmişi alınamadı.</div>'; });
  };

  /* ── SESLENDİRME (GERÇEK GEMINI TTS) ────────────────────────────────── */
  window.handleAudioSubmit = function (e) {
    e.preventDefault();
    var text = ((document.getElementById('audioPromptInput') || {}).value || '').trim();
    var voice = (document.getElementById('audioVoiceSelect') || {}).value || 'Aoede';
    var badge = document.getElementById('audioTaskBadge');
    var stage = document.getElementById('audioStageArea');
    var hud = document.getElementById('audioOutputHud');
    if (!text) { alert('Lütfen seslendirilecek metni yazın.'); return; }

    if (badge) badge.textContent = '⏳ Sentezleniyor…';
    if (hud) hud.innerHTML = 'Gemini 2.5 Neural TTS (' + esc(voice) + ') çalıştırılıyor…';

    window.authFetch('/api/audio/process', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'voice_clone_tts', params: { text: text, voice: voice } })
    })
      .then(function (r) { return r.json(); })
      .then(function (resp) {
        if (!resp || !resp.success || !resp.data || !resp.data.output_url) {
          if (badge) badge.textContent = '❌ Başarısız';
          if (hud) hud.innerHTML = '❌ ' + esc((resp && (resp.detail || resp.error)) || 'Ses üretilemedi.');
          return;
        }
        var d = resp.data;
        var tk = token();
        var tam = d.output_url + (d.output_url.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tk);
        if (badge) {
          badge.textContent = d.simulasyon ? '⚠️ Önizleme (simülasyon)' : '✅ Hazır (WAV)';
          badge.className = d.simulasyon ? 'site-badge site-badge-auto' : 'site-badge site-badge-free';
        }
        if (hud) hud.innerHTML = '✅ Motor: <strong>' + esc(d.engine || '-') + '</strong> · Süre: <strong>' + esc(d.duration_sec || '-') + ' sn</strong>';
        if (stage) {
          stage.innerHTML =
            '<div style="width:100%; padding:10px;">' +
            '<audio controls autoplay preload="metadata" src="' + esc(tam) + '" style="width:100%; margin-bottom:10px;"></audio>' +
            '<a href="' + esc(tam + '&download=1') + '" download="tts-' + esc(d.job_id) + '.wav" class="site-btn site-btn-primary" style="padding:8px 16px; font-size:0.82rem;">⬇️ WAV İndir</a>' +
            '</div>';
        }
        window.loadAudioHistory();
      })
      .catch(function (err) {
        if (badge) badge.textContent = '❌ Hata';
        if (hud) hud.innerHTML = '❌ ' + esc(err.message);
      });
  };

  window.loadAudioHistory = function () {
    var grid = document.getElementById('studioAudioHistoryGrid');
    if (!grid) return;
    var tk = token();
    window.authFetch('/api/audio/history?limit=18')
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (data) {
        var items = (data && data.items) || [];
        if (!items.length) { grid.innerHTML = '<div class="site-empty">Henüz ses kaydı yok.</div>'; return; }
        grid.innerHTML = items.map(function (it) {
          var u = it.output_url || '';
          var tam = u ? (u + (u.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tk)) : '';
          return '<article class="site-card">' +
            '<div style="display:flex; justify-content:space-between; gap:6px; margin-bottom:6px;">' +
            '<span class="site-badge ' + (it.simulasyon ? 'site-badge-auto' : 'site-badge-free') + '">' + esc(it.status || 'hazır') + '</span>' +
            '<span style="font-size:0.74rem; color:var(--site-text-faint);">' + esc(it.duration_sec || '') + ' sn</span></div>' +
            '<p style="font-size:0.8rem; margin:0 0 8px;">' + esc(it.prompt || it.job_id) + '</p>' +
            '<audio controls preload="none" src="' + esc(tam) + '" style="width:100%; margin-bottom:8px;"></audio>' +
            '<a href="' + esc(tam + '&download=1') + '" download="' + esc(it.job_id) + '.wav" class="site-btn site-btn-ghost" style="padding:6px 12px; font-size:0.78rem;">⬇️ WAV İndir</a>' +
            '</article>';
        }).join('');
      })
      .catch(function () { grid.innerHTML = '<div class="site-empty">Ses geçmişi alınamadı.</div>'; });
  };

  /* ── YOUTUBE KANALLARI & CANLI YÜKLEME ──────────────────────────────── */
  function _fillSelect(selectId, items, labelKey) {
    var sel = document.getElementById(selectId);
    if (!sel || !Array.isArray(items)) return;
    var prev = sel.value;
    sel.innerHTML = items.map(function (it) {
      return '<option value="' + esc(it.id || '') + '">' + esc(it[labelKey] || it.name || it.ad || it.id) + '</option>';
    }).join('');
    if (prev && items.some(function (it) { return it.id === prev; })) sel.value = prev;
  }

  window.loadChannelsCatalog = function (force) {
    if (_studioCatalogCache && !force) return Promise.resolve(_studioCatalogCache);
    return window.authFetch('/api/studio/catalog')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.success) return d;
        _studioCatalogCache = d;
        _fillSelect('videoChannelSelect', d.channels, 'name');
        _fillSelect('videoStyleSelect', d.styles, 'ad');
        _fillSelect('videoImageModelSelect', d.image_models, 'ad');
        _fillSelect('videoI2vModelSelect', d.i2v_models, 'ad');
        _fillSelect('chImageModelSelect', d.image_models, 'ad');
        _fillSelect('chI2vModelSelect', d.i2v_models, 'ad');
        renderChannelsManager(d);
        return d;
      })
      .catch(function () { });
  };

  function renderChannelsManager(d) {
    var grid = document.getElementById('channelsListGrid');
    var ytBox = document.getElementById('youtubeAuthBox');
    var ytBadge = document.getElementById('ytAuthBadge');
    var yt = (d && d.youtube_auth) || {};
    if (ytBadge) {
      ytBadge.textContent = yt.ready_for_live_upload ? '🟢 Canlı YouTube API Hazır' : '🟡 OAuth Gerekli';
      ytBadge.className = yt.ready_for_live_upload ? 'site-badge site-badge-free' : 'site-badge site-badge-auto';
    }
    if (ytBox) {
      ytBox.innerHTML =
        '• Durum: <strong>' + esc(yt.ready_for_live_upload ? 'Aktif (Saf HTTP Resumable v3)' : 'Bağlı Değil') + '</strong><br>' +
        '• Kalıcılık: <code>' + esc(yt.persistence_mode || 'none') + '</code> · Client Secret: <strong>' + (yt.client_secret_present ? 'Var' : 'Yok') + '</strong> · Token: <strong>' + (yt.oauth_token_present ? 'Var' : 'Yok') + '</strong><br>' +
        '• ' + esc(yt.message || '');
    }
    if (!grid || !Array.isArray(d.channels)) return;
    grid.innerHTML = d.channels.map(function (ch) {
      return '<div class="site-channel-card">' +
        '<div style="display:flex; justify-content:space-between; gap:6px;">' +
        '<div><strong>' + esc(ch.name) + '</strong><div style="font-size:0.75rem; color:var(--site-text-dim);">' + esc(ch.handle || ch.id) + ' · ' + esc(ch.aspect_ratio) + '</div></div>' +
        '<span class="site-badge">' + (ch.youtube_connected ? '🟢 YT' : '⚪ Taslak') + '</span></div>' +
        '<div style="font-size:0.76rem; color:var(--site-text-dim);">' + esc(ch.image_model) + ' → ' + esc(ch.i2v_model) + ' · Ses: ' + esc(ch.voice) + '</div>' +
        '<div style="display:flex; gap:6px; margin-top:auto;">' +
        '<button type="button" class="site-btn site-btn-primary" style="padding:6px 10px; font-size:0.76rem; flex:1;" onclick="useChannelInStudio(\'' + esc(ch.id) + '\')">🎬 Kullan</button>' +
        '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 10px; font-size:0.76rem;" onclick="editChannel(\'' + esc(ch.id) + '\')">✏️</button>' +
        '<button type="button" class="site-btn site-btn-ghost" style="padding:6px 10px; font-size:0.76rem;" onclick="deleteChannel(\'' + esc(ch.id) + '\')">🗑️</button>' +
        '</div></div>';
    }).join('');
  }

  window.useChannelInStudio = function (chId) {
    var sel = document.getElementById('videoChannelSelect');
    if (sel) sel.value = chId;
    window.switchStudioView('video');
  };

  window.editChannel = function (chId) {
    if (!_studioCatalogCache) return;
    var ch = (_studioCatalogCache.channels || []).find(function (c) { return c.id === chId; });
    if (!ch) return;
    document.getElementById('chEditIdInput').value = ch.id || '';
    document.getElementById('chNameInput').value = ch.name || '';
    document.getElementById('chHandleInput').value = ch.handle || '';
    document.getElementById('chStyleSelect').value = ch.style_preset || 'cinematic_realism';
    document.getElementById('chWorkflowSelect').value = ch.workflow || 'image_first_preview';
    document.getElementById('chImageModelSelect').value = ch.image_model || 'flux2-klein';
    document.getElementById('chI2vModelSelect').value = ch.i2v_model || 'wan2.1-i2v-14b';
    document.getElementById('chAspectSelect').value = ch.aspect_ratio || '16:9';
    document.getElementById('chVoiceSelect').value = ch.voice || 'Aoede';
    document.getElementById('chPrivacySelect').value = ch.privacy || 'private';
    document.getElementById('chYoutubeIdInput').value = ch.youtube_channel_id || '';
    document.getElementById('chTagsInput').value = Array.isArray(ch.tags) ? ch.tags.join(', ') : '';
    document.getElementById('chDefaultPromptInput').value = ch.default_prompt || '';
  };

  window.resetChannelForm = function () {
    var f = document.getElementById('channelManagerForm');
    if (f) f.reset();
    document.getElementById('chEditIdInput').value = '';
  };

  window.handleSaveChannel = function (ev) {
    ev.preventDefault();
    var msgEl = document.getElementById('channelFormMsg');
    var payload = {
      id: (document.getElementById('chEditIdInput') || {}).value || undefined,
      name: (document.getElementById('chNameInput') || {}).value,
      handle: (document.getElementById('chHandleInput') || {}).value,
      style_preset: (document.getElementById('chStyleSelect') || {}).value,
      workflow: (document.getElementById('chWorkflowSelect') || {}).value,
      image_model: (document.getElementById('chImageModelSelect') || {}).value,
      i2v_model: (document.getElementById('chI2vModelSelect') || {}).value,
      aspect_ratio: (document.getElementById('chAspectSelect') || {}).value,
      voice: (document.getElementById('chVoiceSelect') || {}).value,
      privacy: (document.getElementById('chPrivacySelect') || {}).value,
      youtube_channel_id: (document.getElementById('chYoutubeIdInput') || {}).value,
      tags: (document.getElementById('chTagsInput') || {}).value,
      default_prompt: (document.getElementById('chDefaultPromptInput') || {}).value
    };
    window.authFetch('/api/channels', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (d) {
      if (d && d.success) {
        if (msgEl) msgEl.textContent = '✅ Kaydedildi: ' + (d.channel && d.channel.name);
        window.resetChannelForm();
        window.loadChannelsCatalog(true);
      } else {
        if (msgEl) msgEl.textContent = '❌ ' + ((d && d.detail) || 'Kaydedilemedi');
      }
    });
  };

  window.deleteChannel = function (chId) {
    if (!confirm(chId + ' kanalını silmek istiyor musunuz?')) return;
    window.authFetch('/api/channels/' + encodeURIComponent(chId), { method: 'DELETE' })
      .then(function () { window.loadChannelsCatalog(true); });
  };

  window.handleSaveYtSecret = function () {
    var raw = ((document.getElementById('ytSecretJsonInput') || {}).value || '').trim();
    if (!raw) { alert('client_secret.json içeriğini yapıştırın.'); return; }
    window.authFetch('/api/youtube/oauth-secret', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_secret_json: raw })
    }).then(function (r) { return r.json(); }).then(function (d) {
      alert(d.success ? ('✅ ' + d.message) : ('❌ ' + (d.detail || d.message)));
      window.loadChannelsCatalog(true);
    });
  };

  window.handleStartYoutubeOAuth = function () {
    var cid = ((document.getElementById('chEditIdInput') || {}).value || '').trim()
      || ((document.getElementById('videoChannelSelect') || {}).value || '').trim();
    window.authFetch('/api/youtube/oauth/start?channel_id=' + encodeURIComponent(cid))
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (res.ok && res.d && res.d.auth_url) window.open(res.d.auth_url, '_blank', 'noopener');
        else alert((res.d && res.d.detail) || 'Önce client_secret.json kaydedin.');
      });
  };

  window.publishJobToYoutube = function (jobId) {
    var hud = document.getElementById('studioHudLog');
    window.authFetch('/api/youtube/publish/' + encodeURIComponent(jobId), { method: 'POST' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var msg = (d.youtube_url ? ('✅ YouTube: ' + d.youtube_url) : (d.message || d.status || 'İşlem tamamlandı'));
        if (hud) hud.innerHTML += '<br>• 📺 ' + esc(msg);
        alert(msg);
      });
  };

  /* ── GPU İŞÇİSİ & DEPOLAMA DURUMU ───────────────────────────────────── */
  window.refreshGpuStatus = function () {
    window.authFetch('/api/gpu/cluster/status')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (resp) {
        if (!resp || !resp.status) return;
        var s = resp.status;
        _liveGpuWorkersCount = Number(s.active_workers_count || 0);
        _liveMacWorkersCount = Number(s.mac_workers_count || 0);
        _liveCloudGpuWorkersCount = Number(s.cloud_gpu_workers_count || 0);
        if (s.hf_waterfall) {
          _hfHealthyKeysCount = Number(s.hf_waterfall.healthy_keys || 0);
          _hfTotalKeysCount = Number(s.hf_waterfall.total_keys || 0);
        }
        var topBadge = document.getElementById('topGpuBadge');
        var warn = document.getElementById('studioGpuWorkerWarn');
        var hud = document.getElementById('gpuOutputHud');
        if (topBadge) {
          if (_liveCloudGpuWorkersCount > 0) {
            topBadge.textContent = '🟢 GPU: ' + _liveCloudGpuWorkersCount + (_liveMacWorkersCount > 0 ? (' · 🍎 Mac: ' + _liveMacWorkersCount) : '');
            topBadge.className = 'site-badge site-badge-free';
          } else if (_liveMacWorkersCount > 0) {
            topBadge.textContent = '🍎 Mac Yerel: Bağlı';
            topBadge.className = 'site-badge site-badge-free';
          } else {
            topBadge.textContent = '⚡ GPU: 0 (Standby)';
            topBadge.className = 'site-badge';
          }
        }
        if (warn) {
          if (_liveMacWorkersCount > 0 && _liveCloudGpuWorkersCount > 0) {
            warn.textContent = '🟢 Mac + GPU Bağlı';
            warn.className = 'site-badge site-badge-free';
          } else if (_liveMacWorkersCount > 0) {
            warn.textContent = '🟢 🍎 Mac Yerel Bağlı (Kotasız)';
            warn.className = 'site-badge site-badge-free';
          } else if (_liveCloudGpuWorkersCount > 0) {
            warn.textContent = '🟢 Canlı GPU: ' + _liveCloudGpuWorkersCount;
            warn.className = 'site-badge site-badge-free';
          } else {
            warn.textContent = '⚡ GPU: 0 (Bulut + Kuyruk)';
            warn.className = 'site-badge site-badge-auto';
          }
        }
        if (window.updateVideoModelRouteHint) window.updateVideoModelRouteHint();
        if (hud) {
          hud.innerHTML =
            '• Durum: <strong>' + esc(s.cluster_status) + '</strong><br>' +
            '• Bağlı vRAM: <strong>' + esc(s.allocated_vram_gb) + ' GB</strong> · İşçi: <strong>' + esc(_liveGpuWorkersCount) + '</strong><br>' +
            '• ' + esc(s.message || '');
        }
      });

    window.authFetch('/api/system/stats')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (st) {
        var sh = document.getElementById('storageStatusHud');
        if (sh && st && st.storage) {
          sh.innerHTML = '💾 Depolama: <strong>' + esc(st.storage.backend) + '</strong> (' + (st.storage.persistent ? 'Kalıcı' : 'Geçici Disk') + ')<br>' + esc(st.storage.message || '');
        }
      });
  };

  window.loadGpuWorkerSetup = function () {
    window.authFetch('/api/gpu/worker-setup')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.success) return;
        var cmd = 'curl -sS ' + d.worker_script_url + ' -o gpu_worker.py && FABRIKA_WORKER_KEY=' +
          d.worker_key + ' python3 gpu_worker.py --server ' + d.server + ' --token ' + d.worker_key;
        var codeEl = document.getElementById('gpuWorkerCmdCode');
        if (codeEl) codeEl.textContent = cmd;
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(cmd).catch(function () { });
      });
  };

  window.handleGpuModeChange = function (newMode) {
    window.authFetch('/api/gpu/cluster/mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: newMode })
    }).then(function () { window.refreshGpuStatus(); });
  };

  /* ── CANLI MAC FABRİKA KÖPRÜSÜ (PORT-443) + AST REA ─────────────────── */
  function _appendMacMsg(role, sender, text) {
    var box = document.getElementById('macChatLog');
    if (!box) return;
    var div = document.createElement('div');
    div.className = 'site-mac-msg ' + role;
    div.innerHTML = '<span class="site-mac-msg-sender">' + esc(sender) + '</span>' + esc(text);
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
  }

  window.refreshMacBridgeStatus = function () {
    window.authFetch('/api/bridge/status')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        var on = Boolean(d.online);
        var topBadge = document.getElementById('topMacBadge');
        var panelBadge = document.getElementById('macPanelBadge');
        if (topBadge) {
          topBadge.textContent = on ? '🟢 Mac Fabrika Bağlı' : '⚪ Mac Çevrimdışı';
          topBadge.className = on ? 'site-badge site-badge-free' : 'site-badge';
        }
        if (panelBadge) {
          panelBadge.textContent = on ? '🟢 Çevrimiçi (Port 443)' : '⚪ Çevrimdışı';
          panelBadge.className = on ? 'site-badge site-badge-free' : 'site-badge';
        }
        var cpuEl = document.getElementById('macCpuVal');
        var ramEl = document.getElementById('macRamVal');
        var seenEl = document.getElementById('macSeenVal');
        if (cpuEl) cpuEl.textContent = (on && d.cpu !== null && d.cpu !== undefined) ? ('%' + d.cpu) : '—';
        if (ramEl) ramEl.textContent = (on && d.ram !== null && d.ram !== undefined) ? ('%' + d.ram) : '—';
        if (seenEl) seenEl.textContent = (d.last_seen_sec_ago !== null && d.last_seen_sec_ago !== undefined) ? (d.last_seen_sec_ago + ' sn önce') : 'Bağlanmadı';
      });
  };

  window.sendQuickMacCmd = function (cmd) {
    var inp = document.getElementById('macCmdInput');
    if (inp) inp.value = cmd;
    window.handleMacCommandSubmit(null);
  };

  window.handleMacCommandSubmit = function (ev) {
    if (ev && ev.preventDefault) ev.preventDefault();
    var inp = document.getElementById('macCmdInput');
    var btn = document.getElementById('macCmdSendBtn');
    var text = inp ? inp.value.trim() : '';
    if (!text) return;
    inp.value = '';
    _appendMacMsg('user', 'Siz', text);
    if (btn) { btn.disabled = true; btn.textContent = '…'; }

    window.authFetch('/api/bridge/command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: text })
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        _appendMacMsg('agent', (d && d.sender) || 'Mac Köprüsü', (d && d.text) || 'Yanıt alınamadı.');
        window.refreshMacBridgeStatus();
      })
      .catch(function (err) { _appendMacMsg('agent', 'Hata', err.message); })
      .finally(function () { if (btn) { btn.disabled = false; btn.textContent = 'Gönder'; } });
  };

  window.refreshLabReaHistory = function () {
    window.authFetch('/api/rea/history')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var b = document.getElementById('reaHistBadge');
        if (b && d) b.textContent = 'Tarama: ' + (d.toplam_tarama || 0) + (d.ort_skor !== null && d.ort_skor !== undefined ? (' · Ort: ' + d.ort_skor) : '');
      });
  };

  window.handleLabReaScan = function () {
    var code = ((document.getElementById('labReaCodeInput') || {}).value || '').trim();
    var hud = document.getElementById('labReaResultHud');
    if (!code) { alert('Taranacak kodu yapıştırın.'); return; }
    if (hud) hud.textContent = 'AST analizi çalışıyor…';
    window.authFetch('/api/rea/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ hedef: code, persona: 'kys' })
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (hud) hud.textContent = (d && d.rapor) ? d.rapor : JSON.stringify(d, null, 2);
        window.refreshLabReaHistory();
      })
      .catch(function (err) { if (hud) hud.textContent = 'Hata: ' + err.message; });
  };

  window.saveContactMailConfig = function () {
    var passEl = document.getElementById('mailCfgAppPass');
    var resendEl = document.getElementById('mailCfgResendKey');
    var stEl = document.getElementById('mailCfgStatusText');
    var smtpPass = passEl ? passEl.value.trim() : '';
    var resendKey = resendEl ? resendEl.value.trim() : '';
    if (!smtpPass && !resendKey) {
      if (stEl) stEl.textContent = '⚠️ Lütfen Google Uygulama Şifresi veya RESEND_API_KEY girin.';
      return;
    }
    if (stEl) stEl.textContent = '⏳ Kaydediliyor…';
    window.authFetch('/api/contact/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ smtp_pass: smtpPass, resend_api_key: resendKey, to_email: 'ys@yusasufhin.com' })
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (passEl) passEl.value = '';
        if (resendEl) resendEl.value = '';
        if (stEl) {
          stEl.textContent = d && d.success
            ? ('✅ Kaydedildi' + (d.pushed_to_mac ? ' ve Mac köprüsüne aktarıldı!' : '! Şimdi Test Maili Gönder düğmesine basabilirsiniz.'))
            : ('❌ ' + ((d && d.detail) || 'Kaydedilemedi.'));
        }
        window.loadContactInbox();
      })
      .catch(function (err) { if (stEl) stEl.textContent = '❌ Hata: ' + err.message; });
  };

  window.sendTestContactMail = function () {
    var stEl = document.getElementById('mailCfgStatusText');
    if (stEl) stEl.textContent = '📨 ys@yusasufhin.com adresine test e-postası gönderiliyor…';
    window.authFetch('/api/contact/test', { method: 'POST' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!stEl) return;
        if (d && d.email_sent) {
          stEl.textContent = '✅ Gerçek test e-postası ys@yusasufhin.com adresine iletildi (' + (d.email_provider || 'email') + ')!';
        } else {
          stEl.textContent = '⚠️ Gönderilemedi: ' + ((d && d.email_error) || 'Önce uygulama şifresi veya RESEND_API_KEY kaydedin.');
        }
      })
      .catch(function (err) { if (stEl) stEl.textContent = '❌ Hata: ' + err.message; });
  };

  window.loadContactInbox = function () {
    var listEl = document.getElementById('contactInboxList');
    var hintEl = document.getElementById('contactNotifierHint');
    if (!listEl) return;
    window.authFetch('/api/contact/messages?limit=30')
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        var nf = d.notifier || {};
        if (hintEl) {
          if (nf.smtp_warning && !nf.email_configured) {
            hintEl.textContent = '⚠️ ' + nf.smtp_warning;
          } else {
            hintEl.textContent = nf.any_live_channel
              ? ('🟢 Bildirim aktif — E-posta: ' + (nf.email_configured ? nf.email_method : 'kapalı') + ' · Telegram: ' + (nf.telegram_configured ? 'açık' : 'kapalı'))
              : ('⚠️ ' + (nf.hint || 'Otomatik e-posta/Telegram bağlı değil.'));
          }
        }
        var items = Array.isArray(d.items) ? d.items : [];
        if (!items.length) {
          listEl.innerHTML = '<div class="site-empty">Henüz iletişim formundan gelen mesaj yok.</div>';
          return;
        }
        listEl.innerHTML = items.map(function (m) {
          var tarih = m.timestamp ? new Date(Number(m.timestamp) * 1000).toLocaleString('tr-TR') : '';
          var badges = (m.email_sent ? '📧 Mail gitti ' : '') + (m.telegram_sent ? '📲 Telegram gitti' : (!m.email_sent ? '📥 Yalnızca gelen kutusu' : ''));
          return '<article style="border:1px solid var(--site-border); border-radius:10px; padding:12px; background:color-mix(in srgb, var(--site-bg-soft) 72%, transparent);">' +
            '<div style="display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:6px;">' +
            '<strong>' + esc(m.name || 'Ziyaretçi') + '</strong>' +
            '<span style="font-size:0.74rem; color:var(--site-text-faint);">' + esc(tarih) + ' · ' + esc(badges.trim()) + '</span></div>' +
            '<div style="font-size:0.8rem; color:var(--site-accent); margin-bottom:6px;">' + esc(m.email || '') + '</div>' +
            '<p style="margin:0 0 8px; font-size:0.84rem; white-space:pre-wrap;">' + esc(m.message || '') + '</p>' +
            (m.email ? '<a class="site-chip-btn" style="text-decoration:none;" href="mailto:' + esc(m.email) + '?subject=' + encodeURIComponent('Re: yusasufhin.com mesajınız') + '">✉️ Yanıtla</a>' : '') +
            '</article>';
        }).join('');
      })
      .catch(function () { listEl.innerHTML = '<div class="site-empty">Mesajlar alınamadı.</div>'; });
  };

  /* ── BAŞLATMA (ÖNCE AUTH KONTROLÜ → 3-BUTON ANA PANEL) ─────────────── */
  function bootstrapStudio(sess) {
    showAppShell();
    _bindUploadAndExtras();
    loadBurcCatalog();
    if (window.applySessionToStudio) window.applySessionToStudio(sess || {});
    var role = (sess && sess.role) || 'admin';
    var secs = (sess && Array.isArray(sess.sections)) ? sess.sections : ['fabrika', 'video', 'muzik'];
    if (role === 'admin' || secs.indexOf('video') >= 0) window.refreshGpuStatus();
    if (role === 'admin' || secs.indexOf('fabrika') >= 0) window.refreshMacBridgeStatus();

    var h = (window.location.hash || '').toLowerCase();
    if (h.indexOf('channel') >= 0 || h.indexOf('kanal') >= 0) window.switchStudioView('channels');
    else if (h.indexOf('music') >= 0 || h.indexOf('muzik') >= 0) window.switchStudioView('music');
    else if (h.indexOf('audio') >= 0 || h.indexOf('ses') >= 0) window.switchStudioView('audio');
    else if (h.indexOf('gpu') >= 0) window.switchStudioView('gpu');
    else if (h.indexOf('video') >= 0) window.switchStudioView('video');
    else if (h.indexOf('mac') >= 0 || h.indexOf('fabrika') >= 0) window.switchStudioView('mac');
    else window.switchStudioView('hub');
  }

  function init() {
    var tk = token();
    if (!tk) { showAuthGate(''); return; }
    fetch('/api/auth/check', { headers: { Authorization: 'Bearer ' + tk } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && d.authenticated) bootstrapStudio(d);
        else showAuthGate('');
      })
      .catch(function () { showAuthGate(''); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
