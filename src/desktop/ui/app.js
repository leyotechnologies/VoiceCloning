(function () {
  "use strict";

  const ROUTE_META = {
    dashboard: ["Dashboard", "Workspace overview, runtime health, and hardware capabilities"],
    "voice-studio": ["Voice Studio", "Speech synthesis workspace (WS13.1 shell preview)"],
    "voice-profiles": ["Voice Profiles", "Encrypted profile requirements and consent policies"],
    "emotion-studio": ["Emotion Studio", "Canonical WS12.1.2 emotion contract and taxonomy"],
    "audio-library": ["Audio Library", "Generated WAV audio stored in your local AppData outputs folder"],
    "model-manager": ["Model Manager", "Model readiness, hardware checks, and CC-BY-NC licensing"],
    diagnostics: ["System Diagnostics", "Genuine hardware, backend, storage, and redacted runtime logs"],
    settings: ["Settings", "Per-user storage paths and active loopback security guarantees"],
    about: ["About VOXORA", "Application metadata, privacy commitment, and upstream licenses"],
  };

  let sessionToken = null;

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

    setText("sidebar-version", `v${app.version || "0.1.0"} (${app.milestone || "WS13.1"})`);
    setText("dash-version", `v${app.version || "0.1.0"}`);
    setText("dash-shell", app.shell || "pywebview (WebView2)");
    setText("about-version", `Version ${app.version || "0.1.0"} · Milestone ${app.milestone || "WS13.1"} Desktop Shell`);

    const engineBadge = document.getElementById("badge-engine");
    const errBanner = document.getElementById("error-banner");
    if (backend.running && backend.health && backend.health.ok) {
      engineBadge.textContent = "Engine: Running (Loopback)";
      engineBadge.className = "badge badge-ok";
      setText("dash-engine", "Running");
      setText("dash-ready", backend.ready && backend.ready.ok ? "Backend /ready OK" : "Not ready (no weights)");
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
    if (demo.active) {
      demoBadge.className = "badge badge-warn";
      demoBadge.textContent = "Demo Mode Active";
      const reasons = (demo.reasons || []).join(" · ");
      setText("demo-banner-text", reasons || "Demo mode active without AI weights.");
      demoBanner.classList.remove("hidden");
    } else {
      demoBadge.className = "badge badge-ok";
      demoBadge.textContent = "Live Runtime Ready";
      demoBanner.classList.add("hidden");
    }

    const gpuBadge = document.getElementById("badge-gpu");
    if (hw.cuda_available) {
      gpuBadge.textContent = `GPU: ${hw.gpu_name || "CUDA"}`;
      gpuBadge.className = "badge badge-ok";
      setText("dash-hardware", hw.gpu_name || "CUDA GPU");
      setText("dash-vram", `${hw.free_vram_gb ?? "?"} GB free / ${hw.total_vram_gb ?? "?"} GB total`);
      setText("diag-gpu", hw.gpu_name || "CUDA Available");
      setText("diag-vram", `${hw.free_vram_gb ?? "?"} GB / ${hw.total_vram_gb ?? "?"} GB`);
    } else {
      gpuBadge.textContent = "Hardware: CPU Only";
      gpuBadge.className = "badge badge-warn";
      setText("dash-hardware", "CPU Only");
      setText("dash-vram", "No NVIDIA CUDA GPU detected");
      setText("diag-gpu", "No NVIDIA CUDA GPU detected");
      setText("diag-vram", "N/A (CPU only)");
    }

    const weightsText = hw.omnivoice_weights_present ? "Installed" : "Not Installed";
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
          row.className = "chip";
          row.textContent = `${item.name} (${Math.round((item.size_bytes || 0) / 1024)} KB)`;
          libBody.appendChild(row);
        }
      }
    }

    const logLines = []
      .concat(["--- Desktop Shell Log ---"], logs.desktop_tail || ["(no entries)"])
      .concat(["", "--- Backend Log ---"], logs.backend_tail || ["(no entries)"]);
    setText("diag-logs", logLines.join("\n"));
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

  window.__voxoraBootstrapToken = function (token) {
    if (sessionToken) {
      delete window.__voxoraBootstrapToken;
      return;
    }
    if (typeof token === "string" && token.length > 0) {
      sessionToken = token;
      delete window.__voxoraBootstrapToken;
      refreshStatus();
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
    const refreshBtn = document.getElementById("btn-refresh");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", refreshStatus);
    }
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
