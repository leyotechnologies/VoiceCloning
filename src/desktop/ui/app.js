(function () {
  "use strict";

  const ROUTE_META = {
    dashboard: ["Dashboard", "Workspace overview, runtime health, and hardware capabilities"],
    "voice-studio": ["Voice Studio", "OmniVoice Tamil, English, and Tanglish speech synthesis"],
    "voice-profiles": ["Voice Profiles", "Encrypted profile requirements and consent policies"],
    "emotion-studio": ["Emotion Studio", "Canonical WS12.1.2 emotion contract and taxonomy"],
    "audio-library": ["Audio Library", "Generated WAV audio stored in your local AppData outputs folder"],
    "model-manager": ["Model Manager", "Model readiness, hardware checks, and CC-BY-NC licensing"],
    diagnostics: ["System Diagnostics", "Genuine hardware, backend, storage, and redacted runtime logs"],
    settings: ["Settings", "Per-user storage paths and active loopback security guarantees"],
    about: ["About VOXORA", "Application metadata, privacy commitment, and upstream licenses"],
  };

  const MAX_WAV_BYTES = 25 * 1024 * 1024;
  let sessionToken = null;
  let selectedRefFile = null;
  let studioBlobUrl = null;
  let libraryBlobUrl = null;
  let synthesisBusy = false;

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) {
      el.textContent = value;
    }
  }

  function renderChips(containerId, items) {
    const el = document.getElementById(containerId);
    if (!el) return;
    el.innerHTML = "";
    for (const item of items || []) {
      const span = document.createElement("span");
      span.className = "chip";
      span.textContent = item;
      el.appendChild(span);
    }
  }

  function setStudioStatus(kind, message) {
    const box = document.getElementById("studio-status");
    if (!box) return;
    if (!message) {
      box.className = "studio-status hidden";
      box.textContent = "";
      return;
    }
    const cls =
      kind === "ok"
        ? "studio-status studio-status-ok"
        : kind === "err"
          ? "studio-status studio-status-err"
          : "studio-status studio-status-busy";
    box.className = cls;
    box.textContent = message;
  }

  function navigateTo(route) {
    const targetRoute = ROUTE_META[route] ? route : "dashboard";
    const meta = ROUTE_META[targetRoute];
    setText("page-title", meta[0]);
    setText("page-subtitle", meta[1]);

    document.querySelectorAll(".nav-item").forEach((btn) => {
      const isActive = btn.dataset.route === targetRoute;
      btn.classList.toggle("active", isActive);
      if (isActive) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
    document.querySelectorAll(".view").forEach((section) => {
      section.classList.toggle("active", section.dataset.view === targetRoute);
    });
  }

  async function fetchAuthenticatedAudioBlob(audioUrl) {
    if (!sessionToken) {
      throw new Error("Desktop session token unavailable.");
    }
    const resp = await fetch(audioUrl, {
      headers: { "X-Voxora-Session": sessionToken },
    });
    if (!resp.ok) {
      throw new Error(`Unable to load WAV (${resp.status})`);
    }
    return await resp.blob();
  }

  async function playLibraryItem(item) {
    const player = document.getElementById("library-audio");
    if (!player || !item || !item.audio_url) return;
    try {
      setText("library-now-playing", `Loading ${item.name}...`);
      const blob = await fetchAuthenticatedAudioBlob(item.audio_url);
      if (libraryBlobUrl) {
        URL.revokeObjectURL(libraryBlobUrl);
      }
      libraryBlobUrl = URL.createObjectURL(blob);
      player.src = libraryBlobUrl;
      player.classList.remove("hidden");
      setText("library-now-playing", item.name);
      player.play().catch(() => {});
    } catch (err) {
      setText("library-now-playing", `Playback failed: ${err.message || err}`);
    }
  }

  async function downloadLibraryItem(item) {
    if (!item || !item.audio_url) return;
    try {
      const blob = await fetchAuthenticatedAudioBlob(`${item.audio_url}?download=1`);
      const tempUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = tempUrl;
      a.download = item.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(tempUrl), 10000);
    } catch (err) {
      setText("library-now-playing", `Export failed: ${err.message || err}`);
    }
  }

  function applyStatus(data) {
    const app = data.app || {};
    const demo = data.demo_mode || {};
    const backend = data.backend || {};
    const hw = data.hardware || {};
    const paths = data.paths || {};
    const tax = data.taxonomy || {};
    const sec = data.security || {};
    const lib = data.audio_library || {};
    const logs = data.logs || {};

    setText("sidebar-version", `v${app.version || "0.1.0"} (${app.milestone || "WS13.2"})`);
    setText("dash-version", `v${app.version || "0.1.0"}`);
    setText("dash-shell", app.shell || "pywebview (WebView2)");
    setText("about-version", `Version ${app.version || "0.1.0"} · Milestone ${app.milestone || "WS13.2"} Desktop Studio`);

    const engineBadge = document.getElementById("badge-engine");
    const errBanner = document.getElementById("error-banner");
    if (backend.running && backend.health && backend.health.ok) {
      engineBadge.textContent = "Engine: Running (Loopback)";
      engineBadge.className = "badge badge-ok";
      setText("dash-engine", "Running");
      setText("dash-ready", backend.ready && backend.ready.ok ? "Backend /ready OK" : "Not ready (check diagnostics)");
      errBanner.classList.add("hidden");
    } else {
      engineBadge.textContent = "Engine: Offline";
      engineBadge.className = "badge badge-err";
      setText("dash-engine", "Offline");
      setText("dash-ready", backend.startup_error || "Backend failed to respond");
      setText("error-banner-text", backend.startup_error || "Local backend health check failed.");
      errBanner.classList.remove("hidden");
    }

    const demoBanner = document.getElementById("demo-banner");
    const demoBadge = document.getElementById("badge-demo");
    const studioPill = document.getElementById("studio-readiness-pill");
    const studioNote = document.getElementById("studio-readiness-note");
    const studioModelBadge = document.getElementById("studio-model-state");
    const studioGpuBadge = document.getElementById("studio-gpu-state");

    if (demo.active) {
      demoBadge.className = "badge badge-warn";
      demoBadge.textContent = "Demo Mode Active";
      const reasons = (demo.reasons || []).join(" · ");
      setText("demo-banner-text", reasons || "Demo mode active without AI weights.");
      demoBanner.classList.remove("hidden");
      if (studioPill) {
        studioPill.textContent = "Demo Mode — Setup Required for Live Synthesis";
      }
      if (studioNote) {
        studioNote.textContent = reasons || "Install CUDA GPU drivers and OmniVoice CC-BY-NC weights to synthesize audio.";
      }
    } else {
      demoBadge.className = "badge badge-ok";
      demoBadge.textContent = "Live Runtime Ready";
      demoBanner.classList.add("hidden");
      if (studioPill) {
        studioPill.textContent = "WS13.2 Voice Studio — OmniVoice Ready";
      }
      if (studioNote) {
        studioNote.textContent =
          "GPU and OmniVoice weights detected. Ready for Tamil, English, and Tanglish synthesis.";
      }
    }

    const gpuBadge = document.getElementById("badge-gpu");
    if (hw.cuda_available) {
      gpuBadge.textContent = `GPU: ${hw.gpu_name || "CUDA"}`;
      gpuBadge.className = "badge badge-ok";
      if (studioGpuBadge) {
        studioGpuBadge.textContent = `GPU: ${hw.gpu_name || "CUDA"} (${hw.free_vram_gb ?? "?"} GB free)`;
        studioGpuBadge.className = "badge badge-ok";
      }
      setText("dash-hardware", hw.gpu_name || "CUDA GPU");
      setText("dash-vram", `${hw.free_vram_gb ?? "?"} GB free / ${hw.total_vram_gb ?? "?"} GB total`);
      setText("diag-gpu", hw.gpu_name || "CUDA Available");
      setText("diag-vram", `${hw.free_vram_gb ?? "?"} GB / ${hw.total_vram_gb ?? "?"} GB`);
    } else {
      gpuBadge.textContent = "Hardware: CPU Only";
      gpuBadge.className = "badge badge-warn";
      if (studioGpuBadge) {
        studioGpuBadge.textContent = "GPU: Unavailable (CPU unsupported)";
        studioGpuBadge.className = "badge badge-warn";
      }
      setText("dash-hardware", "CPU Only");
      setText("dash-vram", "No NVIDIA CUDA GPU detected");
      setText("diag-gpu", "No NVIDIA CUDA GPU detected");
      setText("diag-vram", "N/A (CPU only)");
    }

    const weightsText = hw.omnivoice_weights_present ? "Installed" : "Not Installed";
    if (studioModelBadge) {
      if (backend.model_loaded) {
        studioModelBadge.textContent = "Model: Loaded on GPU";
        studioModelBadge.className = "badge badge-ok";
      } else if (hw.omnivoice_weights_present) {
        studioModelBadge.textContent = "Model: Weights Ready (Loads on First Run)";
        studioModelBadge.className = "badge badge-ok";
      } else {
        studioModelBadge.textContent = "Model: Weights Missing";
        studioModelBadge.className = "badge badge-warn";
      }
    }

    setText("dash-model", weightsText);
    setText("dash-disk", hw.disk_free_gb != null ? `${hw.disk_free_gb} GB disk free` : "Disk free unknown");
    setText("mm-model-dir", hw.omnivoice_model_dir || "");
    setText("mm-pkg", hw.omnivoice_package_installed ? "Yes (omnivoice)" : "Not installed in runtime");
    setText("mm-weights", weightsText);
    setText("mm-disk", hw.disk_free_gb != null ? `${hw.disk_free_gb} GB free` : "Unknown");

    setText("diag-os", hw.os || "Windows");
    setText("diag-py", hw.python_version || "3.11");
    setText("diag-cpu", `${hw.cpu_count || "?"} logical cores`);
    setText(
      "diag-backend",
      backend.running ? `http://${backend.loopback_host}:${backend.port} (Authenticated)` : "Not running"
    );

    setText("path-config", paths.config_dir || "");
    setText("path-storage", paths.storage_dir || "");
    setText("path-outputs", paths.outputs_dir || "");
    setText("path-models", paths.models_dir || "");
    setText("path-cache", paths.cache_dir || "");
    setText("path-logs", paths.logs_dir || "");
    setText("set-data-dir", paths.base_dir || "");
    setText("set-loopback", sec.loopback_only ? "127.0.0.1 Loopback Only" : "Unverified");
    setText("set-auth", sec.per_launch_session_auth ? "Per-Launch Random Session Token" : "Disabled");
    setText("set-dpapi", sec.dpapi_protected ? "Windows DPAPI Active" : "File Storage");

    renderChips("emo-canonical", tax.emotions || []);
    renderChips("emo-styles", tax.delivery_styles || []);
    renderChips("emo-tags", tax.contextual_tags || []);
    renderChips("emo-undetermined", tax.undetermined_states || []);
    setText("emotion-status-note", tax.status_note || "");

    setText("library-count", String(lib.count || 0));
    const dashHistory = document.getElementById("dash-history");
    if (dashHistory) {
      if ((lib.items || []).length === 0) {
        dashHistory.className = "empty-state";
        dashHistory.innerHTML =
          "<strong>No synthesis runs recorded</strong><p>Use Voice Studio to generate Tamil, English, or Tanglish speech saved to your local outputs directory.</p>";
      } else {
        dashHistory.className = "clean-list";
        dashHistory.innerHTML = "";
        for (const item of (lib.items || []).slice(0, 5)) {
          const row = document.createElement("div");
          row.className = "chip";
          row.textContent = `${item.name} (${Math.max(1, Math.round((item.size_bytes || 0) / 1024))} KB)`;
          dashHistory.appendChild(row);
        }
      }
    }

    const libBody = document.getElementById("library-body");
    if (libBody) {
      if ((lib.items || []).length === 0) {
        libBody.className = "empty-state";
        libBody.innerHTML =
          "<strong>No generated audio files yet</strong><p>Generated files will appear here once Voice Studio synthesis runs.</p>";
      } else {
        libBody.className = "clean-list";
        libBody.innerHTML = "";
        for (const item of lib.items) {
          const row = document.createElement("div");
          row.className = "library-row";

          const meta = document.createElement("div");
          meta.className = "library-meta";
          const title = document.createElement("strong");
          title.textContent = item.name;
          const sub = document.createElement("span");
          sub.className = "muted";
          sub.textContent = `${Math.max(1, Math.round((item.size_bytes || 0) / 1024))} KB · ${item.modified_at || "Local WAV"}`;
          meta.appendChild(title);
          meta.appendChild(sub);

          const btns = document.createElement("div");
          btns.className = "library-btns";
          const playBtn = document.createElement("button");
          playBtn.type = "button";
          playBtn.className = "btn-secondary btn-sm";
          playBtn.textContent = "Play";
          playBtn.addEventListener("click", () => playLibraryItem(item));

          const dlBtn = document.createElement("button");
          dlBtn.type = "button";
          dlBtn.className = "btn-secondary btn-sm";
          dlBtn.textContent = "Export WAV";
          dlBtn.addEventListener("click", () => downloadLibraryItem(item));

          btns.appendChild(playBtn);
          btns.appendChild(dlBtn);
          row.appendChild(meta);
          row.appendChild(btns);
          libBody.appendChild(row);
        }
      }
    }

    const logLines = []
      .concat(["--- Desktop Shell Log ---"], logs.desktop_tail || ["(no entries)"])
      .concat(["", "--- Backend Log ---"], logs.backend_tail || ["(no entries)"]);
    setText("diag-logs", logLines.join("\n"));
  }

  async function refreshProfiles() {
    if (!sessionToken) return;
    const select = document.getElementById("studio-profile");
    const note = document.getElementById("studio-profile-note");
    if (!select) return;
    try {
      const resp = await fetch("/desktop/api/studio/profiles", {
        headers: { "X-Voxora-Session": sessionToken },
      });
      const data = await resp.json();
      select.innerHTML = "";
      const list = data.profiles || [];
      if (list.length === 0) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "No enrolled backend profiles found";
        select.appendChild(opt);
        if (note) {
          note.textContent = "Use Reference WAV (Zero-Shot Own Voice) or enroll a profile via API.";
        }
        return;
      }
      for (const prof of list) {
        const opt = document.createElement("option");
        opt.value = prof.profile_id;
        const statusTag = prof.synthesizable ? "ready" : `blocked: ${prof.status}`;
        opt.textContent = `${prof.name} (${prof.subject_type}, ${statusTag})`;
        select.appendChild(opt);
      }
      if (note) {
        note.textContent = `${list.length} profile(s) loaded from encrypted local backend storage.`;
      }
    } catch (err) {
      if (note) {
        note.textContent = `Could not query profiles (${err.message || err}).`;
      }
    }
  }

  async function refreshStatus() {
    if (!sessionToken) {
      return;
    }
    try {
      const resp = await fetch("/desktop/api/status", {
        headers: { "X-Voxora-Session": sessionToken },
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = await resp.json();
      applyStatus(data);
    } catch (err) {
      const errBanner = document.getElementById("error-banner");
      setText("error-banner-text", `Failed to refresh local status (${err.message || err}).`);
      errBanner.classList.remove("hidden");
    }
  }

  function updateSourceModeUI() {
    const isProfile = Boolean(document.getElementById("mode-profile")?.checked);
    document.getElementById("panel-ref-source")?.classList.toggle("hidden", isProfile);
    document.getElementById("panel-profile-source")?.classList.toggle("hidden", !isProfile);
    if (isProfile) {
      refreshProfiles();
    }
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const chunk = 0x8000;
    const parts = [];
    for (let i = 0; i < bytes.length; i += chunk) {
      parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + chunk)));
    }
    return btoa(parts.join(""));
  }

  async function displayStudioOutput(result) {
    const empty = document.getElementById("studio-output-empty");
    const audioEl = document.getElementById("studio-audio");
    const metaEl = document.getElementById("studio-output-meta");
    const dlEl = document.getElementById("studio-download");

    setText("out-filename", result.filename || "-");
    setText("out-dir", result.output_dir || "-");
    setText("out-format", `${result.duration_s ?? "?"}s · ${result.sample_rate ?? 24000} Hz mono WAV`);
    setText("out-elapsed", `${result.elapsed_s ?? "?"}s`);
    setText("out-watermark", result.watermark_present ? "Embedded (Spread-LSB)" : "Disabled");

    empty?.classList.add("hidden");
    metaEl?.classList.remove("hidden");

    const blob = await fetchAuthenticatedAudioBlob(result.audio_url);
    if (studioBlobUrl) {
      URL.revokeObjectURL(studioBlobUrl);
    }
    studioBlobUrl = URL.createObjectURL(blob);
    if (audioEl) {
      audioEl.src = studioBlobUrl;
      audioEl.classList.remove("hidden");
    }
    if (dlEl) {
      dlEl.href = studioBlobUrl;
      dlEl.download = result.filename || "voxora_output.wav";
      dlEl.classList.remove("hidden");
    }
  }

  async function handleSynthesize() {
    if (synthesisBusy) return;
    if (!sessionToken) {
      setStudioStatus("err", "Desktop session token unavailable. Relaunch VOXORA desktop.");
      return;
    }

    const text = (document.getElementById("studio-text")?.value || "").trim();
    if (!text) {
      setStudioStatus("err", "Enter text in Tamil, English, or Tanglish before synthesizing.");
      return;
    }
    if (text.length > 2000) {
      setStudioStatus("err", "Input text exceeds the 2,000-character limit.");
      return;
    }

    const isProfile = Boolean(document.getElementById("mode-profile")?.checked);
    const language = document.getElementById("studio-lang")?.value || "en";
    const deliveryStyle = document.getElementById("studio-delivery")?.value || "normal";
    const speedRatio = parseFloat(document.getElementById("studio-speed")?.value || "1.0");
    const normalizeText = Boolean(document.getElementById("studio-normalize-text")?.checked);
    const normalizeLoudness = Boolean(document.getElementById("studio-normalize-loudness")?.checked);

    const payload = {
      mode: isProfile ? "profile" : "reference",
      text,
      language,
      delivery_style: deliveryStyle,
      speed_ratio: Number.isFinite(speedRatio) ? speedRatio : 1.0,
      normalize_text: normalizeText,
      normalize_loudness: normalizeLoudness,
      watermark: true,
    };

    if (isProfile) {
      const pid = (document.getElementById("studio-profile")?.value || "").trim();
      if (!pid) {
        setStudioStatus("err", "Select an authorized voice profile or switch to Reference WAV mode.");
        return;
      }
      payload.voice_profile_id = pid;
    } else {
      const consentChecked = Boolean(document.getElementById("studio-consent-confirm")?.checked);
      if (!consentChecked) {
        setStudioStatus("err", "Please confirm voice ownership and synthesis consent before generating speech.");
        return;
      }
      if (!selectedRefFile) {
        setStudioStatus("err", "Select a reference WAV file (5-60s, >= 16 kHz) first.");
        return;
      }
      if (selectedRefFile.size > MAX_WAV_BYTES) {
        setStudioStatus("err", "Selected WAV exceeds the 25 MB upload limit.");
        return;
      }
      const buf = await selectedRefFile.arrayBuffer();
      payload.reference_audio_b64 = arrayBufferToBase64(buf);
      payload.reference_filename = selectedRefFile.name;
      payload.reference_text = (document.getElementById("studio-ref-text")?.value || "").trim();
      payload.subject_type = "self";
      payload.consent_confirmed = true;
    }

    const btn = document.getElementById("btn-synthesize");
    synthesisBusy = true;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Synthesizing on GPU...";
    }
    setStudioStatus("busy", "Loading OmniVoice (if needed) and synthesizing audio locally...");

    try {
      const resp = await fetch("/desktop/api/studio/synthesize", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Voxora-Session": sessionToken,
        },
        body: JSON.stringify(payload),
      });
      const result = await resp.json();
      if (!resp.ok || !result.ok) {
        setStudioStatus("err", result.detail || `Synthesis failed (HTTP ${resp.status}).`);
        return;
      }
      await displayStudioOutput(result);
      setStudioStatus("ok", `Generated ${result.filename} (${result.duration_s}s) in ${result.elapsed_s}s.`);
      refreshStatus();
    } catch (err) {
      setStudioStatus("err", `Synthesis request failed: ${err.message || err}`);
    } finally {
      synthesisBusy = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Synthesize Speech";
      }
    }
  }

  window.__voxoraBootstrapToken = function (token) {
    if (sessionToken) {
      delete window.__voxoraBootstrapToken;
      return;
    }
    if (typeof token === "string" && token.length > 0) {
      sessionToken = token;
      delete window.__voxoraBootstrapToken;
      refreshStatus();
      refreshProfiles();
    }
  };

  async function initBridge() {
    if (sessionToken) {
      return;
    }
    if (window.pywebview && window.pywebview.api && window.pywebview.api.get_session_context) {
      try {
        const ctx = await window.pywebview.api.get_session_context();
        if (ctx && ctx.token && !ctx.consumed) {
          window.__voxoraBootstrapToken && window.__voxoraBootstrapToken(ctx.token);
        }
      } catch (_err) {
        // Fallback relies on loaded event injection
      }
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => navigateTo(btn.dataset.route));
    });
    document.querySelectorAll("[data-nav-jump]").forEach((btn) => {
      btn.addEventListener("click", () => navigateTo(btn.dataset.navJump));
    });
    document.getElementById("btn-refresh")?.addEventListener("click", refreshStatus);
    document.getElementById("btn-refresh-profiles")?.addEventListener("click", refreshProfiles);
    document.getElementById("btn-synthesize")?.addEventListener("click", handleSynthesize);

    document.getElementById("mode-reference")?.addEventListener("change", updateSourceModeUI);
    document.getElementById("mode-profile")?.addEventListener("change", updateSourceModeUI);

    document.getElementById("studio-ref-file")?.addEventListener("change", (ev) => {
      const file = ev.target?.files?.[0] || null;
      selectedRefFile = file;
      if (!file) {
        setText("studio-ref-file-info", "No WAV file selected.");
      } else {
        setText(
          "studio-ref-file-info",
          `Selected: ${file.name} (${Math.max(1, Math.round(file.size / 1024))} KB)`
        );
      }
    });

    const textEl = document.getElementById("studio-text");
    textEl?.addEventListener("input", () => {
      setText("studio-char-count", `${textEl.value.length} / 2000`);
    });

    const speedEl = document.getElementById("studio-speed");
    speedEl?.addEventListener("input", () => {
      setText("studio-speed-val", `${parseFloat(speedEl.value || "1.0").toFixed(2)}x`);
    });

    navigateTo("dashboard");
    initBridge();
    setTimeout(() => {
      if (!sessionToken) {
        const errBanner = document.getElementById("error-banner");
        setText(
          "error-banner-text",
          "Desktop session token unavailable. Open VOXORA from the desktop application launcher."
        );
        if (errBanner) {
          errBanner.classList.remove("hidden");
        }
      }
    }, 2500);
  });

  window.addEventListener("pywebviewready", initBridge);
})();
