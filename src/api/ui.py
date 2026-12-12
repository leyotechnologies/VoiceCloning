"""Static HTML/JS views for VOXORA Web Dashboard (T8.4, T8.3) and Blind Listening Test (T7.1)."""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#38bdf8" />
  <link rel="manifest" href="/manifest.webmanifest" />
  <title>VOXORA — Local Voice Cloning Control Center</title>
  <style>
    :root {
      --bg: #0b1120;
      --surface: #111827;
      --card: #1e293b;
      --card-alt: #0f172a;
      --border: #334155;
      --accent: #38bdf8;
      --accent-strong: #0284c7;
      --ok: #22c55e;
      --warn: #f59e0b;
      --danger: #ef4444;
      --danger-strong: #dc2626;
      --txt: #f1f5f9;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    html { scroll-behavior: smooth; }
    body { margin: 0; background: var(--bg); color: var(--txt); padding: 20px; line-height: 1.45; }
    .skip-link {
      position: absolute; left: -9999px; top: 8px; z-index: 1000;
      background: var(--accent); color: #020617; padding: 8px 14px; border-radius: 6px; font-weight: 700;
    }
    .skip-link:focus { left: 16px; }
    :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    .wrap { max-width: 1240px; margin: 0 auto; display: grid; gap: 18px; }
    header {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px;
      border-bottom: 1px solid var(--border); padding-bottom: 14px;
    }
    .brand h1 { margin: 0; font-size: 1.45rem; letter-spacing: 0.02em; }
    .brand small { color: var(--muted); display: block; margin-top: 2px; }
    nav.top-nav { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    nav.top-nav a {
      color: var(--accent); text-decoration: none; font-size: 0.85rem; padding: 6px 10px;
      border: 1px solid var(--border); border-radius: 8px; background: var(--card-alt);
    }
    nav.top-nav a:hover { border-color: var(--accent); background: #162238; }
    .auth-bar {
      display: grid; grid-template-columns: 1fr auto; gap: 12px; align-items: end;
      background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 18px;
    }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 18px; }
    .card {
      background: var(--card); border-radius: 12px; padding: 18px; border: 1px solid var(--border);
      display: flex; flex-direction: column; gap: 8px;
    }
    .card.full-span { grid-column: 1 / -1; }
    h2 { margin: 0 0 4px; font-size: 1.08rem; color: var(--accent); display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    h3 { margin: 8px 0 2px; font-size: 0.92rem; color: #cbd5e1; }
    label { display: block; font-size: 0.82rem; color: var(--muted); margin: 4px 0 2px; font-weight: 500; }
    input, select, textarea, button {
      width: 100%; padding: 9px 10px; border-radius: 8px; border: 1px solid #475569;
      background: var(--card-alt); color: var(--txt); font-size: 0.9rem;
    }
    input[type="checkbox"] { width: auto; accent-color: var(--accent); margin-right: 6px; }
    input[type="range"] { padding: 4px 0; cursor: pointer; accent-color: var(--accent); }
    button {
      background: var(--accent-strong); border-color: var(--accent-strong);
      font-weight: 600; cursor: pointer; transition: opacity 0.15s, background 0.15s;
    }
    button:hover:not(:disabled) { opacity: 0.92; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    button.danger { background: var(--danger-strong); border-color: var(--danger-strong); }
    button.sec { background: #334155; border-color: #475569; }
    button.ok { background: #15803d; border-color: #16a34a; }
    button.sm { padding: 6px 10px; font-size: 0.8rem; width: auto; }
    .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .row > * { flex: 1 1 120px; }
    .row-tight { display: flex; gap: 8px; align-items: center; }
    .check-row { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 4px 0; }
    .check-label { display: inline-flex; align-items: center; font-size: 0.84rem; color: var(--txt); margin: 0; cursor: pointer; }
    pre {
      background: #020617; padding: 10px; border-radius: 8px; font-size: 0.78rem;
      overflow: auto; max-height: 200px; margin: 4px 0 0; border: 1px solid #1e293b; white-space: pre-wrap; word-break: break-word;
    }
    .pill {
      display: inline-block; font-size: 0.74rem; padding: 2px 9px; border-radius: 999px;
      background: #1e3a8a; color: #dbeafe; font-weight: 600; border: 1px solid #3b82f6;
    }
    .pill.ok { background: #14532d; color: #dcfce7; border-color: #22c55e; }
    .pill.warn { background: #78350f; color: #fef3c7; border-color: #f59e0b; }
    .pill.danger { background: #7f1d1d; color: #fee2e2; border-color: #ef4444; }
    .mic-panel {
      background: var(--card-alt); border: 1px solid var(--border); border-radius: 10px; padding: 10px;
      display: flex; flex-direction: column; gap: 8px;
    }
    .meter {
      width: 100%; height: 10px; background: #020617; border-radius: 999px;
      overflow: hidden; border: 1px solid #334155;
    }
    .meter-fill {
      height: 100%; width: 0%; background: linear-gradient(90deg, #22c55e 0%, #38bdf8 65%, #f59e0b 85%, #ef4444 100%);
      transition: width 60ms linear;
    }
    .timer-readout { font-variant-numeric: tabular-nums; font-weight: 700; color: var(--accent); font-size: 0.9rem; }
    .rms-readout { font-variant-numeric: tabular-nums; font-size: 0.78rem; color: var(--muted); }
    .status-line { font-size: 0.82rem; color: var(--warn); min-height: 1.2em; }
    .status-line.ok { color: var(--ok); }
    .status-line.err { color: var(--danger); }
    .subpanel {
      background: var(--card-alt); border: 1px solid var(--border); border-radius: 10px; padding: 12px;
      display: flex; flex-direction: column; gap: 6px;
    }
    .kv-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 8px; }
    .kpi { background: #020617; border: 1px solid #1e293b; border-radius: 8px; padding: 8px 10px; }
    .kpi .k { font-size: 0.72rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .kpi .v { font-size: 0.98rem; font-weight: 700; color: var(--txt); margin-top: 2px; font-variant-numeric: tabular-nums; }
    .chat-log {
      background: #020617; border: 1px solid var(--border); border-radius: 10px; padding: 12px;
      min-height: 180px; max-height: 300px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px;
    }
    .chat-msg { padding: 9px 12px; border-radius: 10px; max-width: 90%; font-size: 0.88rem; }
    .chat-msg.user { align-self: flex-end; background: #1e3a8a; border: 1px solid #2563eb; }
    .chat-msg.assistant { align-self: flex-start; background: #1e293b; border: 1px solid #475569; }
    .chat-meta { font-size: 0.72rem; color: var(--muted); margin-bottom: 4px; display: flex; gap: 8px; align-items: center; }
    audio { width: 100%; margin-top: 4px; }
    code.hash { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.76rem; word-break: break-all; color: #7dd3fc; }
    @media (max-width: 640px) {
      body { padding: 12px; }
      .grid { grid-template-columns: 1fr; }
      .auth-bar { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
<a href="#main-content" class="skip-link">Skip to main content</a>
<div class="wrap">
  <header>
    <div class="brand">
      <h1>VOXORA Control Center</h1>
      <small>Consent-Enforced Local Multilingual Voice Cloning &amp; Agent Studio (OmniVoice v0.2.1 · 6 GB VRAM Safe)</small>
    </div>
    <nav class="top-nav" aria-label="Primary navigation">
      <a href="#sec-register">1. Register</a>
      <a href="#sec-library">2. Library &amp; Consent</a>
      <a href="#sec-studio">3. Synthesis</a>
      <a href="#sec-watermark">4. Watermark</a>
      <a href="#sec-agent">5. Voice Agent</a>
      <a href="#sec-observability">6. Health &amp; Metrics</a>
      <a href="/listening-test">Listening Test UI</a>
      <a href="/docs">OpenAPI Docs</a>
    </nav>
  </header>

  <section class="auth-bar" aria-label="API Authentication and Quick Status">
    <div>
      <label for="apiKey">API Key (leave empty in local open dev mode)</label>
      <div class="row-tight">
        <input id="apiKey" type="password" autocomplete="off" placeholder="X-API-Key if VOXORA_API_KEYS is configured" />
        <button type="button" class="sec sm" id="toggleKeyBtn" aria-pressed="false" onclick="toggleApiKeyVisibility()">Show</button>
      </div>
    </div>
    <div class="row-tight" style="justify-content:flex-end;">
      <span id="topHealthPill" class="pill">Health: checking...</span>
      <span id="topReadyPill" class="pill">Ready: checking...</span>
    </div>
  </section>

  <main id="main-content" class="grid">
    <!-- 1. Register Voice Profile -->
    <section class="card" id="sec-register" aria-labelledby="h-register">
      <h2 id="h-register">1. Register Voice Profile <span class="pill">AES-256-GCM</span></h2>
      <label for="pName">Profile Name</label>
      <input id="pName" value="My Voice" />

      <label for="pSubject">Subject Type</label>
      <select id="pSubject">
        <option value="self">self</option>
        <option value="third_party">third_party</option>
      </select>

      <label for="pRefText">Reference Transcript (recommended to avoid loading Whisper ASR)</label>
      <input id="pRefText" placeholder="Exact spoken text in the reference recording" />

      <div class="check-row" role="group" aria-label="Consent usage scopes">
        <label class="check-label"><input type="checkbox" id="scopeTts" checked />tts_synthesis</label>
        <label class="check-label"><input type="checkbox" id="scopeAgent" checked />voice_agent</label>
      </div>

      <label for="pFile">Select WAV File (5–60s, &ge; 16 kHz)</label>
      <input id="pFile" type="file" accept=".wav,audio/wav" />

      <div class="mic-panel" aria-label="Microphone capture for profile registration">
        <div class="row-tight" style="justify-content:space-between;">
          <span style="font-size:0.82rem;font-weight:600;">Manual Microphone Capture (5–60s)</span>
          <span id="regMicTimer" class="timer-readout">00:00.0</span>
        </div>
        <div class="meter" role="meter" id="regMicMeter" aria-label="Registration microphone RMS level" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
          <div class="meter-fill" id="regMicMeterBar"></div>
        </div>
        <div class="row-tight" style="justify-content:space-between;">
          <span id="regMicRms" class="rms-readout">RMS: 0.000 (-inf dBFS)</span>
          <span class="rms-readout">16 kHz Mono PCM-16</span>
        </div>
        <div class="row">
          <button type="button" class="ok" id="regMicStartBtn" aria-pressed="false" onclick="startMicCapture('reg')">Start Recording</button>
          <button type="button" class="danger" id="regMicStopBtn" disabled onclick="stopMicCapture('reg')">Stop Recording</button>
          <button type="button" class="sec" id="regMicClearBtn" onclick="clearMicCapture('reg')">Clear</button>
        </div>
        <audio id="regMicPreview" controls hidden></audio>
        <div id="micStatus" class="status-line" role="status" aria-live="polite"></div>
      </div>

      <button type="button" onclick="registerProfile()">Register Encrypted Profile</button>
      <pre id="regOut" aria-live="polite">Ready.</pre>
    </section>

    <!-- 2. Voice Library, Search, Consent Verification & Deletion Receipt -->
    <section class="card" id="sec-library" aria-labelledby="h-library">
      <h2 id="h-library">2. Voice Library &amp; Consent Control</h2>

      <label for="pSearch">Search Profiles (?q=)</label>
      <div class="row-tight">
        <input id="pSearch" type="search" placeholder="Filter by profile name or ID..." onkeydown="if(event.key==='Enter')loadProfiles()" />
        <button type="button" class="sec sm" onclick="loadProfiles()">Search</button>
        <button type="button" class="sec sm" onclick="clearProfileSearch()">Reset</button>
      </div>

      <div class="row-tight">
        <button type="button" class="sec" onclick="loadProfiles()">Refresh Profiles</button>
      </div>

      <label for="pList">Select Profile</label>
      <select id="pList" onchange="onProfileSelected()"></select>

      <div id="profileDetailCard" class="subpanel" aria-live="polite">
        <div class="row-tight" style="justify-content:space-between;">
          <strong id="detailName">No profile selected</strong>
          <span id="detailStatusBadge" class="pill">unknown</span>
        </div>
        <div id="detailMeta" style="font-size:0.78rem;color:var(--muted);">Click Refresh Profiles to load voices.</div>
      </div>

      <label for="pRename">Rename or Toggle Primary Active (PATCH /profiles/{id})</label>
      <div class="row-tight">
        <input id="pRename" placeholder="New profile name" />
        <button type="button" class="sec sm" onclick="renameSelectedProfile()">Rename</button>
        <button type="button" class="sm" id="pActiveBtn" onclick="togglePrimaryActive()">Toggle Active</button>
      </div>

      <div class="row">
        <button type="button" class="sec" onclick="exportProfile()">Export Data</button>
        <button type="button" class="sec" onclick="revokeProfile()">Revoke Consent</button>
        <button type="button" class="danger" onclick="deleteProfile()">Delete &amp; Receipt</button>
      </div>

      <div id="deletionReceiptCard" class="subpanel" hidden aria-live="polite">
        <div class="row-tight" style="justify-content:space-between;">
          <strong>SHA-256 Deletion Receipt</strong>
          <span id="receiptStatusPill" class="pill ok">verified</span>
        </div>
        <div id="deletionReceiptMeta" style="font-size:0.78rem;color:var(--muted);"></div>
        <div class="row-tight">
          <code id="receiptSha256" class="hash" style="flex:1;"></code>
          <button type="button" class="sec sm" onclick="copyReceiptHash()">Copy SHA-256</button>
        </div>
      </div>

      <div class="subpanel" id="consentVerifyBox">
        <h3>Spoken Consent Challenge Verification</h3>
        <label for="consentSubjectName">Speaker Name for Challenge</label>
        <div class="row-tight">
          <input id="consentSubjectName" placeholder="Speaker name (e.g. Priya)" />
          <button type="button" class="sec sm" onclick="generateConsentChallengeUI()">Generate Challenge</button>
        </div>
        <div id="consentPhraseBox" style="font-size:0.84rem;color:#7dd3fc;background:#020617;padding:8px;border-radius:8px;border:1px solid #334155;" aria-live="polite">
          Click "Generate Challenge" to issue an anti-replay spoken consent phrase.
        </div>
        <div class="mic-panel" aria-label="Spoken consent microphone capture">
          <div class="row-tight" style="justify-content:space-between;">
            <span style="font-size:0.8rem;font-weight:600;">Record Spoken Consent</span>
            <span id="consentMicTimer" class="timer-readout">00:00.0</span>
          </div>
          <div class="meter" role="meter" id="consentMicMeter" aria-label="Consent microphone RMS level" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
            <div class="meter-fill" id="consentMicMeterBar"></div>
          </div>
          <span id="consentMicRms" class="rms-readout">RMS: 0.000 (-inf dBFS)</span>
          <div class="row">
            <button type="button" class="ok sm" id="consentMicStartBtn" aria-pressed="false" onclick="startMicCapture('consent')">Start</button>
            <button type="button" class="danger sm" id="consentMicStopBtn" disabled onclick="stopMicCapture('consent')">Stop</button>
            <button type="button" class="sec sm" id="consentMicClearBtn" onclick="clearMicCapture('consent')">Clear</button>
          </div>
          <audio id="consentMicPreview" controls hidden></audio>
          <div id="consentMicStatus" class="status-line" role="status" aria-live="polite"></div>
        </div>
        <label for="consentFile">Or Upload Spoken Consent WAV</label>
        <input id="consentFile" type="file" accept=".wav,audio/wav" />
        <button type="button" onclick="verifySpokenConsentUI()">Verify Spoken Consent</button>
        <div class="row-tight" style="justify-content:space-between;">
          <span style="font-size:0.78rem;color:var(--muted);">Verification Status</span>
          <span id="consentVerifyBadge" class="pill">Not Verified</span>
        </div>
        <pre id="consentVerifyOut" aria-live="polite">No verification run yet.</pre>
      </div>

      <pre id="libOut" aria-live="polite">Click Refresh Profiles.</pre>
    </section>

    <!-- 3. Synthesis Studio -->
    <section class="card" id="sec-studio" aria-labelledby="h-studio">
      <h2 id="h-studio">3. Synthesis Studio &amp; WebSocket Stream</h2>

      <div class="row">
        <div>
          <label for="sLang">Language / Mode</label>
          <select id="sLang">
            <option value="en">English (en)</option>
            <option value="ta">Tamil (ta)</option>
            <option value="ta-en">Tanglish (ta-en)</option>
          </select>
        </div>
        <div>
          <label for="sFormat">Output Format</label>
          <select id="sFormat">
            <option value="wav">WAV (24 kHz PCM-16)</option>
            <option value="ulaw_8k">u-law 8 kHz (Telephony)</option>
            <option value="mp3">MP3 (128 kbps)</option>
            <option value="opus">Opus (OGG)</option>
          </select>
        </div>
      </div>

      <label for="sSpeed">Speaking Speed: <strong id="sSpeedVal">1.00x</strong> (0.50x – 2.00x)</label>
      <input id="sSpeed" type="range" step="0.05" min="0.5" max="2.0" value="1.0" oninput="syncSpeedLabel()" />

      <div class="row">
        <div>
          <label for="sEmotion">Emotion / Style (Long &amp; Stream)</label>
          <select id="sEmotion">
            <option value="">Default / None</option>
            <option value="neutral">neutral</option>
            <option value="happy">happy</option>
            <option value="sad">sad</option>
            <option value="angry">angry</option>
            <option value="calm">calm</option>
            <option value="whisper">whisper</option>
          </select>
        </div>
        <div>
          <label for="sRegister">Rewrite Register</label>
          <select id="sRegister">
            <option value="neutral">neutral</option>
            <option value="casual">casual</option>
            <option value="formal">formal</option>
            <option value="slang">slang</option>
          </select>
        </div>
      </div>

      <div class="check-row">
        <label class="check-label"><input type="checkbox" id="sAutoSentiment" />Auto-Sentiment</label>
        <label class="check-label"><input type="checkbox" id="sNormalizeText" checked />Normalize Text</label>
        <label class="check-label"><input type="checkbox" id="sNormalizeLoudness" checked />Normalize Loudness</label>
        <label class="check-label"><input type="checkbox" id="sWatermark" checked />Watermark PCM-16</label>
      </div>

      <label for="sText">Text to Speak (up to 500 chars on /synthesize; 2,000 chars on long/stream)</label>
      <textarea id="sText" rows="4">Hello! Vanakkam, intha VOXORA voice engine nalla work aaguthu.</textarea>

      <div class="row">
        <button type="button" class="sec" onclick="previewPreprocess()">Preview Preprocess</button>
        <button type="button" class="sec" onclick="previewRewrite()">Preview Rewrite</button>
        <button type="button" class="sec" id="applyPreviewBtn" disabled onclick="applyTextPreview()">Apply Preview</button>
      </div>
      <pre id="textPreviewOut" aria-live="polite">Preprocess / rewrite preview will appear here.</pre>

      <div class="row">
        <button type="button" onclick="synthesizeText(false)">Generate Speech</button>
        <button type="button" class="sec" onclick="synthesizeText(true)">Long / Normalized</button>
        <button type="button" class="ok" id="wsStreamBtn" onclick="streamSynthesizeWS()">Stream Live (WS)</button>
        <button type="button" class="danger" id="wsStopBtn" disabled onclick="stopWsStream()">Stop Stream</button>
      </div>

      <div class="subpanel" aria-live="polite">
        <div class="row-tight" style="justify-content:space-between;">
          <span id="wsTtfa" class="pill">TTFA: --</span>
          <span id="wsChunkProgress" style="font-size:0.78rem;color:var(--muted);">WS Idle</span>
        </div>
        <div id="wsClause" style="font-size:0.8rem;color:#cbd5e1;"></div>
      </div>

      <audio id="player" controls></audio>
      <div id="synthStatus" class="status-line ok" role="status" aria-live="polite"></div>
      <pre id="synthProvenance" hidden aria-live="polite"></pre>
    </section>

    <!-- 4. Watermark Verify Inspector -->
    <section class="card" id="sec-watermark" aria-labelledby="h-watermark">
      <h2 id="h-watermark">4. Watermark Verify Inspector <span class="pill">HMAC-SHA256</span></h2>
      <label for="wmFile">Select WAV File to Inspect</label>
      <input id="wmFile" type="file" accept=".wav,audio/wav" />
      <div class="row">
        <button type="button" onclick="verifyWatermarkFile()">Verify Watermark</button>
        <button type="button" class="sec" id="wmUseLastBtn" disabled onclick="verifyLastSynthesized()">Inspect Last Synthesized Audio</button>
      </div>
      <div class="subpanel" aria-live="polite">
        <div class="row-tight" style="justify-content:space-between;">
          <span>Verification Result</span>
          <span id="wmBadge" class="pill">Not Checked</span>
        </div>
        <pre id="wmOut">Upload a WAV file or synthesize audio first.</pre>
      </div>
    </section>

    <!-- 5. Multi-turn Voice Agent Chat -->
    <section class="card" id="sec-agent" aria-labelledby="h-agent">
      <h2 id="h-agent">5. Multi-Turn Voice Agent</h2>
      <div class="row">
        <div>
          <label for="agentSessionId">Session ID</label>
          <input id="agentSessionId" />
        </div>
        <div>
          <label for="agentRegister">Tone Register</label>
          <select id="agentRegister">
            <option value="casual">casual</option>
            <option value="neutral">neutral</option>
            <option value="formal">formal</option>
            <option value="slang">slang</option>
          </select>
        </div>
        <div style="flex:0 0 auto;align-self:end;">
          <button type="button" class="sec sm" onclick="resetAgentSession()">New Session</button>
        </div>
      </div>

      <label for="agentSystemPrompt">Optional System Prompt</label>
      <input id="agentSystemPrompt" placeholder="e.g. Reply concisely in warm conversational Tanglish." />

      <div id="agentTranscript" class="chat-log" role="log" aria-live="polite" aria-label="Voice Agent conversation transcript">
        <div style="font-size:0.82rem;color:var(--muted);">Start a conversation below by text or microphone.</div>
      </div>

      <label for="agentInput">Message to AI Agent (Mic &rarr; ASR &rarr; LLM &rarr; VOXORA Voice)</label>
      <input id="agentInput" placeholder="Ask something in Tamil, Tanglish, or English..." onkeydown="if(event.key==='Enter')sendAgentTurn()" />

      <div class="mic-panel" aria-label="Voice Agent microphone capture">
        <div class="row-tight" style="justify-content:space-between;">
          <span style="font-size:0.8rem;font-weight:600;">Agent Mic Turn</span>
          <span id="agentMicTimer" class="timer-readout">00:00.0</span>
        </div>
        <div class="meter" role="meter" id="agentMicMeter" aria-label="Voice Agent microphone RMS level" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
          <div class="meter-fill" id="agentMicMeterBar"></div>
        </div>
        <span id="agentMicRms" class="rms-readout">RMS: 0.000 (-inf dBFS)</span>
        <div class="row">
          <button type="button" class="ok sm" id="agentMicStartBtn" aria-pressed="false" onclick="startMicCapture('agent')">Start Mic</button>
          <button type="button" class="danger sm" id="agentMicStopBtn" disabled onclick="stopMicCapture('agent')">Stop &amp; Send</button>
        </div>
        <div id="agentMicStatus" class="status-line" role="status" aria-live="polite"></div>
      </div>

      <div class="row">
        <button type="button" onclick="sendAgentTurn()">Send Agent Turn</button>
        <button type="button" class="danger" id="bargeInBtn" onclick="bargeInStop()">Barge-In Stop</button>
      </div>
      <audio id="agentAudio" controls></audio>
    </section>

    <!-- 6. Live Health, Readiness & Metrics Panel -->
    <section class="card full-span" id="sec-observability" aria-labelledby="h-obs">
      <h2 id="h-obs">6. System Health, Readiness &amp; Live Metrics</h2>
      <div class="row-tight" style="flex-wrap:wrap;">
        <button type="button" class="sec sm" onclick="refreshObservability()">Refresh /health, /ready &amp; /metrics</button>
        <button type="button" class="sec sm" onclick="loadMetrics()">Check /metrics</button>
        <label class="check-label"><input type="checkbox" id="obsAutoRefresh" onchange="toggleObsPolling()" />Auto-refresh every 5s</label>
      </div>

      <div class="kv-grid" id="metricsKpis">
        <div class="kpi"><div class="k">Health (/health)</div><div class="v" id="kpiHealth">--</div></div>
        <div class="kpi"><div class="k">Readiness (/ready)</div><div class="v" id="kpiReady">--</div></div>
        <div class="kpi"><div class="k">Requests (OK/Total)</div><div class="v" id="kpiReqs">--</div></div>
        <div class="kpi"><div class="k">Last Latency</div><div class="v" id="kpiLat">--</div></div>
        <div class="kpi"><div class="k">Last TTFA</div><div class="v" id="kpiTtfa">--</div></div>
        <div class="kpi"><div class="k">Last RTF</div><div class="v" id="kpiRtf">--</div></div>
        <div class="kpi"><div class="k">Prompt Cache</div><div class="v" id="kpiCache">--</div></div>
        <div class="kpi"><div class="k">GPU VRAM Free / Total</div><div class="v" id="kpiVram">--</div></div>
      </div>

      <div class="meter" role="meter" id="vramMeter" aria-label="GPU VRAM usage percentage" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
        <div class="meter-fill" id="vramBar"></div>
      </div>

      <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;">
        <div>
          <label for="healthOut">/health &amp; /ready Response</label>
          <pre id="healthOut">Not loaded yet.</pre>
        </div>
        <div>
          <label for="metricsOut">/metrics Snapshot</label>
          <pre id="metricsOut">Metrics not loaded yet.</pre>
        </div>
      </div>
    </section>
  </main>
</div>

<script>
const state = {
  profiles: [],
  lastSynthesizedBlob: null,
  lastPreviewText: "",
  activeChallenge: null,
  agentHistory: [],
  agentController: null,
  wsSocket: null,
  wsAudioCtx: null,
  wsStopRequested: false,
  wsActiveSources: [],
  obsTimer: null,
  recorders: {}
};

function authHeaders() {
  const k = document.getElementById('apiKey').value.trim();
  return k ? {'X-API-Key': k} : {};
}

function toggleApiKeyVisibility() {
  const inp = document.getElementById('apiKey');
  const btn = document.getElementById('toggleKeyBtn');
  const show = inp.type === 'password';
  inp.type = show ? 'text' : 'password';
  btn.textContent = show ? 'Hide' : 'Show';
  btn.setAttribute('aria-pressed', String(show));
}

function formatDuration(ms) {
  const totalSec = Math.max(0, ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = (totalSec % 60).toFixed(1).padStart(4, '0');
  return String(mins).padStart(2, '0') + ':' + secs;
}

function encodeWav(chunks, sr) {
  const len = chunks.reduce((a, c) => a + c.length, 0);
  const buf = new ArrayBuffer(44 + len * 2);
  const v = new DataView(buf);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  ws(0, 'RIFF'); v.setUint32(4, 36 + len * 2, true); ws(8, 'WAVE'); ws(12, 'fmt '); v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true); ws(36, 'data'); v.setUint32(40, len * 2, true);
  let off = 44;
  for (const c of chunks) {
    for (let i = 0; i < c.length; i++) {
      const s = Math.max(-1, Math.min(1, c[i]));
      v.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
      off += 2;
    }
  }
  return new Blob([buf], {type: 'audio/wav'});
}

function micUiIds(slot) {
  if (slot === 'reg') {
    return {
      startBtn: 'regMicStartBtn', stopBtn: 'regMicStopBtn', clearBtn: 'regMicClearBtn',
      timer: 'regMicTimer', meter: 'regMicMeter', meterBar: 'regMicMeterBar',
      rms: 'regMicRms', preview: 'regMicPreview', status: 'micStatus'
    };
  }
  if (slot === 'consent') {
    return {
      startBtn: 'consentMicStartBtn', stopBtn: 'consentMicStopBtn', clearBtn: 'consentMicClearBtn',
      timer: 'consentMicTimer', meter: 'consentMicMeter', meterBar: 'consentMicMeterBar',
      rms: 'consentMicRms', preview: 'consentMicPreview', status: 'consentMicStatus'
    };
  }
  return {
    startBtn: 'agentMicStartBtn', stopBtn: 'agentMicStopBtn', clearBtn: null,
    timer: 'agentMicTimer', meter: 'agentMicMeter', meterBar: 'agentMicMeterBar',
    rms: 'agentMicRms', preview: null, status: 'agentMicStatus'
  };
}

function updateMeterDisplay(slot, rmsVal, peakVal) {
  const ids = micUiIds(slot);
  const pct = Math.min(100, Math.round(rmsVal * 320));
  const dbfs = rmsVal > 1e-6 ? (20 * Math.log10(rmsVal)).toFixed(1) : '-inf';
  const bar = document.getElementById(ids.meterBar);
  const meter = document.getElementById(ids.meter);
  const txt = document.getElementById(ids.rms);
  if (bar) bar.style.width = pct + '%';
  if (meter) meter.setAttribute('aria-valuenow', String(pct));
  if (txt) {
    txt.textContent = 'RMS: ' + rmsVal.toFixed(3) + ' (' + dbfs + ' dBFS)' + (peakVal >= 0.99 ? ' [CLIPPING]' : '');
  }
}

async function startMicCapture(slot) {
  const ids = micUiIds(slot);
  const statusEl = document.getElementById(ids.status);
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Microphone capture requires a secure browser context (HTTPS or localhost).';
    return;
  }
  if (state.recorders[slot] && state.recorders[slot].active) return;
  if (slot === 'agent') bargeInStop();

  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio: true});
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioCtx({sampleRate: 16000});
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(2048, 1, 1);
    const chunks = [];
    const startedAt = performance.now();

    proc.onaudioprocess = ev => {
      const input = ev.inputBuffer.getChannelData(0);
      chunks.push(new Float32Array(input));
      let sumSq = 0;
      let peak = 0;
      for (let i = 0; i < input.length; i++) {
        const v = input[i];
        sumSq += v * v;
        const av = Math.abs(v);
        if (av > peak) peak = av;
      }
      const rms = Math.sqrt(sumSq / Math.max(1, input.length));
      updateMeterDisplay(slot, rms, peak);
    };
    src.connect(proc);
    proc.connect(ctx.destination);

    const timerHandle = setInterval(() => {
      const el = document.getElementById(ids.timer);
      if (el) el.textContent = formatDuration(performance.now() - startedAt);
    }, 100);

    state.recorders[slot] = {
      active: true, stream, ctx, src, proc, chunks, startedAt, timerHandle, blob: null
    };

    const startBtn = document.getElementById(ids.startBtn);
    const stopBtn = document.getElementById(ids.stopBtn);
    if (startBtn) { startBtn.disabled = true; startBtn.setAttribute('aria-pressed', 'true'); }
    if (stopBtn) stopBtn.disabled = false;
    statusEl.className = 'status-line';
    statusEl.textContent = 'Recording... click Stop when finished.';
  } catch (err) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Mic error: ' + (err && err.message ? err.message : String(err));
  }
}

async function stopMicCapture(slot) {
  const rec = state.recorders[slot];
  if (!rec || !rec.active) return null;
  const ids = micUiIds(slot);
  const statusEl = document.getElementById(ids.status);

  rec.active = false;
  clearInterval(rec.timerHandle);
  try { rec.proc.disconnect(); } catch (_) {}
  try { rec.src.disconnect(); } catch (_) {}
  rec.stream.getTracks().forEach(t => t.stop());
  const sr = rec.ctx.sampleRate || 16000;
  try { await rec.ctx.close(); } catch (_) {}

  const elapsedSec = ((performance.now() - rec.startedAt) / 1000).toFixed(1);
  const blob = encodeWav(rec.chunks, sr);
  rec.blob = blob;
  updateMeterDisplay(slot, 0, 0);

  const startBtn = document.getElementById(ids.startBtn);
  const stopBtn = document.getElementById(ids.stopBtn);
  if (startBtn) { startBtn.disabled = false; startBtn.setAttribute('aria-pressed', 'false'); }
  if (stopBtn) stopBtn.disabled = true;

  if (ids.preview) {
    const prev = document.getElementById(ids.preview);
    prev.src = URL.createObjectURL(blob);
    prev.hidden = false;
  }

  statusEl.className = 'status-line ok';
  statusEl.textContent = 'Captured ' + elapsedSec + 's WAV (' + blob.size + ' bytes).';

  if (slot === 'agent') {
    await transcribeAndSendAgent(blob);
  }
  return blob;
}

function clearMicCapture(slot) {
  const rec = state.recorders[slot];
  if (rec && rec.active) stopMicCapture(slot);
  if (state.recorders[slot]) state.recorders[slot].blob = null;
  const ids = micUiIds(slot);
  const timer = document.getElementById(ids.timer);
  if (timer) timer.textContent = '00:00.0';
  updateMeterDisplay(slot, 0, 0);
  if (ids.preview) {
    const prev = document.getElementById(ids.preview);
    prev.removeAttribute('src');
    prev.hidden = true;
  }
  const statusEl = document.getElementById(ids.status);
  statusEl.className = 'status-line';
  statusEl.textContent = 'Recording cleared.';
}

async function registerProfile() {
  const fInput = document.getElementById('pFile');
  const rec = state.recorders.reg;
  const blob = (rec && rec.blob) || (fInput.files && fInput.files[0]);
  if (!blob) {
    document.getElementById('regOut').textContent = 'Choose a WAV file or record a mic sample first.';
    return;
  }
  const scopes = [];
  if (document.getElementById('scopeTts').checked) scopes.push('tts_synthesis');
  if (document.getElementById('scopeAgent').checked) scopes.push('voice_agent');
  if (scopes.length === 0) scopes.push('tts_synthesis');

  const fd = new FormData();
  fd.append('file', blob, 'reference.wav');
  fd.append('name', document.getElementById('pName').value.trim() || 'My Voice');
  fd.append('subject_type', document.getElementById('pSubject').value);
  fd.append('statement_version', 'v1.0');
  fd.append('scope', JSON.stringify(scopes));
  const rt = document.getElementById('pRefText').value.trim();
  if (rt) fd.append('reference_text', rt);

  const r = await fetch('/profiles', {method: 'POST', headers: authHeaders(), body: fd});
  const txt = await r.text();
  try {
    document.getElementById('regOut').textContent = JSON.stringify(JSON.parse(txt), null, 2);
  } catch (_) {
    document.getElementById('regOut').textContent = txt;
  }
  await loadProfiles();
}

async function loadProfiles() {
  const q = document.getElementById('pSearch').value.trim();
  const url = q ? ('/profiles?q=' + encodeURIComponent(q)) : '/profiles';
  const r = await fetch(url, {headers: authHeaders()});
  const data = await r.json();
  state.profiles = data.profiles || [];
  const sel = document.getElementById('pList');
  const prevPid = sel.value;
  sel.innerHTML = '';
  state.profiles.forEach(p => {
    const opt = document.createElement('option');
    opt.value = p.profile_id;
    const star = p.is_primary_active ? ' [ACTIVE]' : '';
    opt.textContent = p.name + ' (' + p.status + ')' + star + ' — ' + p.profile_id.slice(0, 12) + '...';
    sel.appendChild(opt);
  });
  if (prevPid && state.profiles.some(p => p.profile_id === prevPid)) {
    sel.value = prevPid;
  }
  onProfileSelected();
  document.getElementById('libOut').textContent = JSON.stringify(data, null, 2);
}

function clearProfileSearch() {
  document.getElementById('pSearch').value = '';
  loadProfiles();
}

function getSelectedProfile() {
  const pid = document.getElementById('pList').value;
  return state.profiles.find(p => p.profile_id === pid) || null;
}

function onProfileSelected() {
  const p = getSelectedProfile();
  const nameEl = document.getElementById('detailName');
  const badgeEl = document.getElementById('detailStatusBadge');
  const metaEl = document.getElementById('detailMeta');
  const renameInp = document.getElementById('pRename');
  const activeBtn = document.getElementById('pActiveBtn');

  if (!p) {
    nameEl.textContent = 'No profile selected';
    badgeEl.textContent = 'none';
    badgeEl.className = 'pill';
    metaEl.textContent = 'Register a profile or click Refresh Profiles.';
    return;
  }
  nameEl.textContent = p.name + (p.is_primary_active ? ' (Primary Active)' : '');
  badgeEl.textContent = p.status || 'unknown';
  badgeEl.className = 'pill ' + (p.status === 'active' ? 'ok' : 'danger');
  renameInp.value = p.name || '';
  activeBtn.textContent = p.is_primary_active ? 'Deactivate Primary' : 'Set Primary Active';
  metaEl.textContent =
    'ID: ' + p.profile_id +
    ' | Subject: ' + (p.subject_type || 'self') +
    ' | Duration: ' + (p.duration_seconds ?? '?') + 's @ ' + (p.sample_rate ?? '?') + ' Hz';
}

async function renameSelectedProfile() {
  const pid = document.getElementById('pList').value;
  const newName = document.getElementById('pRename').value.trim();
  if (!pid || !newName) return;
  const r = await fetch('/profiles/' + encodeURIComponent(pid), {
    method: 'PATCH',
    headers: {...authHeaders(), 'Content-Type': 'application/json'},
    body: JSON.stringify({name: newName})
  });
  document.getElementById('libOut').textContent = JSON.stringify(await r.json(), null, 2);
  await loadProfiles();
}

async function togglePrimaryActive() {
  const p = getSelectedProfile();
  if (!p) return;
  const r = await fetch('/profiles/' + encodeURIComponent(p.profile_id), {
    method: 'PATCH',
    headers: {...authHeaders(), 'Content-Type': 'application/json'},
    body: JSON.stringify({is_primary_active: !p.is_primary_active})
  });
  document.getElementById('libOut').textContent = JSON.stringify(await r.json(), null, 2);
  await loadProfiles();
}

async function exportProfile() {
  const pid = document.getElementById('pList').value;
  if (!pid) return;
  const r = await fetch('/profiles/' + encodeURIComponent(pid) + '/export', {headers: authHeaders()});
  document.getElementById('libOut').textContent = JSON.stringify(await r.json(), null, 2);
}

async function revokeProfile() {
  const pid = document.getElementById('pList').value;
  if (!pid) return;
  const r = await fetch('/profiles/' + encodeURIComponent(pid) + '/revoke', {method: 'POST', headers: authHeaders()});
  document.getElementById('libOut').textContent = JSON.stringify(await r.json(), null, 2);
  await loadProfiles();
}

async function deleteProfile() {
  const pid = document.getElementById('pList').value;
  if (!pid) return;
  const r = await fetch('/profiles/' + encodeURIComponent(pid), {method: 'DELETE', headers: authHeaders()});
  const data = await r.json();
  document.getElementById('libOut').textContent = JSON.stringify(data, null, 2);

  const card = document.getElementById('deletionReceiptCard');
  const receipt = data.deletion_receipt || {};
  if (receipt.receipt_sha256) {
    card.hidden = false;
    document.getElementById('receiptStatusPill').textContent = data.status || 'revoked';
    document.getElementById('deletionReceiptMeta').textContent =
      'Receipt ID: ' + (receipt.receipt_id || '-') +
      ' | Issued: ' + (receipt.issued_at || '-') +
      ' | Artifacts Removed: ' + String(receipt.artifacts_removed);
    document.getElementById('receiptSha256').textContent = receipt.receipt_sha256;
  }
  await loadProfiles();
}

async function copyReceiptHash() {
  const hash = document.getElementById('receiptSha256').textContent.trim();
  if (hash && navigator.clipboard) {
    await navigator.clipboard.writeText(hash);
  }
}

async function generateConsentChallengeUI() {
  const pid = document.getElementById('pList').value;
  const p = getSelectedProfile();
  const box = document.getElementById('consentPhraseBox');
  if (!pid) {
    box.textContent = 'Select or register an active voice profile before generating a challenge.';
    return;
  }
  const name = document.getElementById('consentSubjectName').value.trim() || (p && p.name) || document.getElementById('pName').value.trim() || 'speaker';
  const fd = new FormData();
  fd.append('subject_name', name);
  fd.append('profile_id', pid);
  const r = await fetch('/profiles/consent-challenge', {method: 'POST', headers: authHeaders(), body: fd});
  const data = await r.json();
  if (!r.ok) {
    box.textContent = 'Challenge error (' + r.status + '): ' + (data.detail || JSON.stringify(data));
    return;
  }
  state.activeChallenge = data;
  box.textContent = 'Challenge [' + (data.challenge_id || 'id') + ']: "' + (data.phrase || '') + '"';
}

async function verifySpokenConsentUI() {
  const pid = document.getElementById('pList').value;
  const out = document.getElementById('consentVerifyOut');
  const badge = document.getElementById('consentVerifyBadge');
  if (!pid) { out.textContent = 'Select a profile first.'; return; }
  if (!state.activeChallenge || !state.activeChallenge.phrase) {
    out.textContent = 'Generate a consent challenge first.';
    return;
  }
  const rec = state.recorders.consent;
  const fInp = document.getElementById('consentFile');
  const blob = (rec && rec.blob) || (fInp.files && fInp.files[0]);
  if (!blob) { out.textContent = 'Record spoken consent or choose a WAV file first.'; return; }

  const fd = new FormData();
  fd.append('file', blob, 'consent.wav');
  fd.append('profile_id', pid);
  fd.append('expected_phrase', state.activeChallenge.phrase);
  if (state.activeChallenge.challenge_id) fd.append('challenge_id', state.activeChallenge.challenge_id);
  fd.append('language', 'english');

  const r = await fetch('/profiles/verify-consent', {method: 'POST', headers: authHeaders(), body: fd});
  const txt = await r.text();
  try {
    const parsed = JSON.parse(txt);
    if (r.ok && parsed.passed === true) {
      badge.className = 'pill ok';
      badge.textContent = 'Consent Verified';
    } else {
      badge.className = 'pill danger';
      badge.textContent = r.ok ? 'Verification Failed' : ('Error ' + r.status);
    }
    out.textContent = JSON.stringify(parsed, null, 2);
  } catch (_) {
    badge.className = 'pill danger';
    badge.textContent = 'Error ' + r.status;
    out.textContent = txt;
  }
}

function syncSpeedLabel() {
  const val = parseFloat(document.getElementById('sSpeed').value || '1.0');
  document.getElementById('sSpeedVal').textContent = val.toFixed(2) + 'x';
}

async function loadLanguages() {
  try {
    const r = await fetch('/languages', {headers: authHeaders()});
    if (!r.ok) return;
    const data = await r.json();
    const langs = data.languages || [];
    if (!langs.length) return;
    const sel = document.getElementById('sLang');
    const prev = sel.value;
    sel.innerHTML = '';
    const tier1 = langs.filter(l => l.tier === 'tier1_focus');
    const exp = langs.filter(l => l.tier !== 'tier1_focus');
    if (tier1.length) {
      const grp1 = document.createElement('optgroup');
      grp1.label = 'Primary Focus Languages';
      tier1.forEach(l => {
        const opt = document.createElement('option');
        opt.value = l.code;
        opt.textContent = l.name + ' (' + l.code + ')';
        grp1.appendChild(opt);
      });
      sel.appendChild(grp1);
    }
    if (exp.length) {
      const grp2 = document.createElement('optgroup');
      grp2.label = 'Experimental (OmniVoice Base)';
      exp.forEach(l => {
        const opt = document.createElement('option');
        opt.value = l.code;
        opt.textContent = l.name + ' (' + l.code + ')';
        grp2.appendChild(opt);
      });
      sel.appendChild(grp2);
    }
    if (prev) sel.value = prev;
  } catch (_) {}
}

async function previewPreprocess() {
  const payload = {
    text: document.getElementById('sText').value,
    language: document.getElementById('sLang').value,
    normalize: document.getElementById('sNormalizeText').checked
  };
  const r = await fetch('/text/preprocess', {
    method: 'POST',
    headers: {...authHeaders(), 'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const data = await r.json();
  state.lastPreviewText = data.processed_text || '';
  document.getElementById('applyPreviewBtn').disabled = !state.lastPreviewText;
  document.getElementById('textPreviewOut').textContent = JSON.stringify(data, null, 2);
}

async function previewRewrite() {
  const payload = {
    text: document.getElementById('sText').value,
    target_language: document.getElementById('sLang').value,
    register: document.getElementById('sRegister').value
  };
  const r = await fetch('/text/rewrite', {
    method: 'POST',
    headers: {...authHeaders(), 'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const data = await r.json();
  state.lastPreviewText = data.rewritten_text || '';
  document.getElementById('applyPreviewBtn').disabled = !state.lastPreviewText;
  document.getElementById('textPreviewOut').textContent = JSON.stringify(data, null, 2);
}

function applyTextPreview() {
  if (state.lastPreviewText) {
    document.getElementById('sText').value = state.lastPreviewText;
  }
}

function buildStudioParams(longMode) {
  const fmt = document.getElementById('sFormat').value;
  const normLoud = document.getElementById('sNormalizeLoudness').checked;
  const watermark = document.getElementById('sWatermark').checked;
  if (!longMode) {
    // Legacy POST /synthesize strictly forbids 'speed' and 'emotion' keys
    return {format: fmt, normalize_loudness: normLoud, watermark: watermark};
  }
  const params = {
    language: document.getElementById('sLang').value,
    speed_ratio: parseFloat(document.getElementById('sSpeed').value),
    auto_sentiment: document.getElementById('sAutoSentiment').checked,
    normalize_text: document.getElementById('sNormalizeText').checked,
    normalize_loudness: normLoud,
    watermark: watermark,
    format: fmt
  };
  const emo = document.getElementById('sEmotion').value;
  if (emo) {
    params.emotion = emo;
    params.expressive_emotion = emo;
  }
  return params;
}

async function synthesizeText(longMode) {
  const pid = document.getElementById('pList').value;
  const statusEl = document.getElementById('synthStatus');
  if (!pid) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Select an active profile first.';
    return;
  }
  const endpoint = longMode ? '/synthesize/long' : '/synthesize';
  const payload = {
    text: document.getElementById('sText').value,
    voice_profile_id: pid,
    params: buildStudioParams(longMode)
  };
  statusEl.className = 'status-line';
  statusEl.textContent = 'Synthesizing via ' + endpoint + '...';
  const t0 = performance.now();
  const r = await fetch(endpoint, {
    method: 'POST',
    headers: {...authHeaders(), 'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  if (!r.ok) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Error ' + r.status + ': ' + (await r.text());
    return;
  }
  const blob = await r.blob();
  state.lastSynthesizedBlob = blob;
  document.getElementById('wmUseLastBtn').disabled = false;

  const provHeader = r.headers.get('X-Voxora-Provenance');
  const provEl = document.getElementById('synthProvenance');
  if (provHeader) {
    provEl.hidden = false;
    try { provEl.textContent = 'Provenance: ' + JSON.stringify(JSON.parse(provHeader), null, 2); }
    catch (_) { provEl.textContent = 'Provenance: ' + provHeader; }
  } else {
    provEl.hidden = true;
  }

  const player = document.getElementById('player');
  player.src = URL.createObjectURL(blob);
  player.play().catch(() => {});
  statusEl.className = 'status-line ok';
  statusEl.textContent = 'Done in ' + ((performance.now() - t0) / 1000).toFixed(2) + 's (' + blob.size + ' bytes, ' + (blob.type || 'audio') + ')';
}

function mergeWavArrayBuffers(buffers) {
  if (!buffers || !buffers.length) return null;
  if (buffers.length === 1) return new Blob([buffers[0]], {type: 'audio/wav'});
  const pcmChunks = [];
  let sampleRate = 24000;
  let numChannels = 1;
  let bitsPerSample = 16;
  for (let idx = 0; idx < buffers.length; idx++) {
    const view = new DataView(buffers[idx]);
    if (view.byteLength < 44 || view.getUint32(0, false) !== 0x52494646) {
      return new Blob(buffers, {type: 'application/octet-stream'});
    }
    if (idx === 0) {
      numChannels = view.getUint16(22, true);
      sampleRate = view.getUint32(24, true);
      bitsPerSample = view.getUint16(34, true);
    }
    let off = 12;
    let foundData = false;
    while (off + 8 <= view.byteLength) {
      const id = String.fromCharCode(view.getUint8(off), view.getUint8(off + 1), view.getUint8(off + 2), view.getUint8(off + 3));
      const sz = view.getUint32(off + 4, true);
      off += 8;
      if (id === 'data') {
        pcmChunks.push(new Uint8Array(buffers[idx], off, Math.min(sz, view.byteLength - off)));
        foundData = true;
        break;
      }
      off += sz + (sz % 2);
    }
    if (!foundData) return new Blob(buffers, {type: 'audio/wav'});
  }
  const totalData = pcmChunks.reduce((a, c) => a + c.byteLength, 0);
  const header = new ArrayBuffer(44);
  const hv = new DataView(header);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) hv.setUint8(o + i, s.charCodeAt(i)); };
  ws(0, 'RIFF'); hv.setUint32(4, 36 + totalData, true); ws(8, 'WAVE'); ws(12, 'fmt ');
  hv.setUint32(16, 16, true); hv.setUint16(20, 1, true); hv.setUint16(22, numChannels, true);
  hv.setUint32(24, sampleRate, true); hv.setUint32(28, sampleRate * numChannels * (bitsPerSample / 8), true);
  hv.setUint16(32, numChannels * (bitsPerSample / 8), true); hv.setUint16(34, bitsPerSample, true);
  ws(36, 'data'); hv.setUint32(40, totalData, true);
  return new Blob([header, ...pcmChunks], {type: 'audio/wav'});
}

function stopWsStream() {
  state.wsStopRequested = true;
  if (state.wsSocket) {
    try { state.wsSocket.close(); } catch (_) {}
    state.wsSocket = null;
  }
  state.wsActiveSources.forEach(s => { try { s.stop(); } catch (_) {} });
  state.wsActiveSources = [];
  if (state.wsAudioCtx) {
    try { state.wsAudioCtx.close(); } catch (_) {}
    state.wsAudioCtx = null;
  }
  document.getElementById('wsStreamBtn').disabled = false;
  document.getElementById('wsStopBtn').disabled = true;
  document.getElementById('wsChunkProgress').textContent = 'WS Stopped';
}

async function streamSynthesizeWS() {
  const pid = document.getElementById('pList').value;
  const statusEl = document.getElementById('synthStatus');
  if (!pid) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Select an active profile first.';
    return;
  }
  stopWsStream();
  state.wsStopRequested = false;

  const ttfaEl = document.getElementById('wsTtfa');
  const progEl = document.getElementById('wsChunkProgress');
  const clauseEl = document.getElementById('wsClause');

  ttfaEl.className = 'pill';
  ttfaEl.textContent = 'TTFA: waiting...';
  progEl.textContent = 'Requesting single-use WS ticket...';
  clauseEl.textContent = '';

  let tkData = null;
  try {
    const tkResp = await fetch('/ws/ticket', {
      method: 'POST',
      headers: {...authHeaders(), 'Content-Type': 'application/json'},
      body: JSON.stringify({operation: '/ws/synthesize'})
    });
    if (!tkResp.ok) {
      statusEl.className = 'status-line err';
      statusEl.textContent = 'WS Ticket Error ' + tkResp.status + ': ' + (await tkResp.text());
      progEl.textContent = 'Ticket denied';
      return;
    }
    tkData = await tkResp.json();
  } catch (err) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'WS Ticket Request Failed: ' + (err && err.message ? err.message : String(err));
    progEl.textContent = 'Ticket error';
    return;
  }

  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const wsUrl = proto + '//' + location.host + '/ws/synthesize?ticket=' + encodeURIComponent(tkData.ticket);
  progEl.textContent = 'Connecting WebSocket...';
  document.getElementById('wsStreamBtn').disabled = true;
  document.getElementById('wsStopBtn').disabled = false;

  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const audioCtx = new AudioCtx();
  state.wsAudioCtx = audioCtx;
  let nextStartTime = audioCtx.currentTime;
  const receivedChunks = [];

  const ws = new WebSocket(wsUrl);
  ws.binaryType = 'arraybuffer';
  state.wsSocket = ws;

  ws.onopen = () => {
    progEl.textContent = 'Connected — streaming request sent';
    const payload = {
      text: document.getElementById('sText').value,
      voice_profile_id: pid,
      params: buildStudioParams(true)
    };
    ws.send(JSON.stringify(payload));
  };

  ws.onmessage = async ev => {
    if (state.wsStopRequested) return;
    if (typeof ev.data === 'string') {
      const msg = JSON.parse(ev.data);
      if (msg.event === 'ttfa') {
        ttfaEl.className = 'pill ok';
        ttfaEl.textContent = 'TTFA: ' + msg.ttfa_s + 's (' + Math.round(msg.ttfa_s * 1000) + ' ms)';
        progEl.textContent = '0 / ' + msg.total_chunks + ' chunks';
      } else if (msg.event === 'chunk_meta') {
        progEl.textContent = 'Chunk ' + msg.chunk + ' / ' + msg.total + (msg.format ? (' [' + msg.format + ']') : '');
        clauseEl.textContent = msg.clause || '';
        if (msg.provenance) {
          const provEl = document.getElementById('synthProvenance');
          provEl.hidden = false;
          provEl.textContent = 'WS Provenance: ' + JSON.stringify(msg.provenance, null, 2);
        }
      } else if (msg.event === 'done') {
        progEl.textContent = 'Stream complete (' + receivedChunks.length + ' chunks)';
        document.getElementById('wsStreamBtn').disabled = false;
        document.getElementById('wsStopBtn').disabled = true;
        if (receivedChunks.length > 0) {
          const mergedBlob = mergeWavArrayBuffers(receivedChunks);
          if (mergedBlob) {
            state.lastSynthesizedBlob = mergedBlob;
            document.getElementById('wmUseLastBtn').disabled = false;
            document.getElementById('player').src = URL.createObjectURL(mergedBlob);
          }
        }
      } else if (msg.event === 'error') {
        statusEl.className = 'status-line err';
        statusEl.textContent = 'WS Error: ' + (msg.detail || 'unknown');
        stopWsStream();
      }
      return;
    }

    const buf = ev.data;
    receivedChunks.push(buf);
    try {
      const decoded = await audioCtx.decodeAudioData(buf.slice(0));
      const src = audioCtx.createBufferSource();
      src.buffer = decoded;
      src.connect(audioCtx.destination);
      const startAt = Math.max(audioCtx.currentTime + 0.02, nextStartTime);
      src.start(startAt);
      nextStartTime = startAt + decoded.duration;
      state.wsActiveSources.push(src);
    } catch (_) {}
  };

  ws.onerror = () => {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'WebSocket connection error.';
    stopWsStream();
  };
  ws.onclose = () => {
    document.getElementById('wsStreamBtn').disabled = false;
    document.getElementById('wsStopBtn').disabled = true;
  };
}

async function runWatermarkVerify(blob) {
  const badge = document.getElementById('wmBadge');
  const out = document.getElementById('wmOut');
  const fd = new FormData();
  fd.append('file', blob, 'inspect.wav');
  const r = await fetch('/watermark/verify', {method: 'POST', headers: authHeaders(), body: fd});
  const data = await r.json();
  if (data.detected && data.verified) {
    badge.className = 'pill ok';
    badge.textContent = 'Verified Authentic';
  } else if (data.detected) {
    badge.className = 'pill warn';
    badge.textContent = 'Detected (Signature Invalid)';
  } else {
    badge.className = 'pill danger';
    badge.textContent = 'Not Detected (' + (data.reason || 'none') + ')';
  }
  out.textContent = JSON.stringify(data, null, 2);
}

async function verifyWatermarkFile() {
  const f = document.getElementById('wmFile').files[0];
  if (!f) {
    document.getElementById('wmOut').textContent = 'Select a WAV file first.';
    return;
  }
  await runWatermarkVerify(f);
}

async function verifyLastSynthesized() {
  if (!state.lastSynthesizedBlob) return;
  await runWatermarkVerify(state.lastSynthesizedBlob);
}

function makeSessionId() {
  return 'sess_' + Math.random().toString(36).slice(2, 10);
}

function resetAgentSession() {
  bargeInStop();
  state.agentHistory = [];
  document.getElementById('agentSessionId').value = makeSessionId();
  renderAgentTranscript();
}

function renderAgentTranscript() {
  const log = document.getElementById('agentTranscript');
  log.innerHTML = '';
  if (!state.agentHistory.length) {
    const empty = document.createElement('div');
    empty.style.cssText = 'font-size:0.82rem;color:var(--muted);';
    empty.textContent = 'Start a conversation below by text or microphone.';
    log.appendChild(empty);
    return;
  }
  state.agentHistory.forEach(turn => {
    const box = document.createElement('div');
    box.className = 'chat-msg ' + turn.role;
    const meta = document.createElement('div');
    meta.className = 'chat-meta';
    meta.textContent = (turn.role === 'user' ? 'You' : 'VOXORA Agent') +
      ' · ' + turn.time +
      (turn.latency_s != null ? (' · ' + turn.latency_s + 's') : '');
    box.appendChild(meta);

    const body = document.createElement('div');
    body.textContent = turn.text;
    box.appendChild(body);

    if (turn.audioBase64) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sec sm';
      btn.style.marginTop = '6px';
      btn.textContent = 'Replay Audio';
      btn.onclick = () => {
        const el = document.getElementById('agentAudio');
        el.src = 'data:' + (turn.mediaType || 'audio/wav') + ';base64,' + turn.audioBase64;
        el.play().catch(() => {});
      };
      box.appendChild(btn);
    }
    log.appendChild(box);
  });
  log.scrollTop = log.scrollHeight;
}

function bargeInStop() {
  if (state.agentController) {
    state.agentController.abort();
    state.agentController = null;
  }
  stopWsStream();
  const el = document.getElementById('agentAudio');
  el.pause();
  try { el.currentTime = 0; } catch (_) {}
}

async function transcribeAndSendAgent(wavBlob) {
  const statusEl = document.getElementById('agentMicStatus');
  statusEl.className = 'status-line';
  statusEl.textContent = 'Transcribing microphone audio...';
  const fd = new FormData();
  fd.append('file', wavBlob, 'mic.wav');
  fd.append('language', document.getElementById('sLang').value);
  const tr = await fetch('/asr/transcribe', {method: 'POST', headers: authHeaders(), body: fd});
  if (!tr.ok) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'ASR Error ' + tr.status;
    return;
  }
  const asr = await tr.json();
  document.getElementById('agentInput').value = asr.text || '';
  statusEl.className = 'status-line ok';
  statusEl.textContent = asr.text ? ('Transcribed: ' + asr.text) : 'No speech detected.';
  if (asr.text) await sendAgentTurn();
}

async function sendAgentTurn() {
  bargeInStop();
  const pid = document.getElementById('pList').value;
  const msg = document.getElementById('agentInput').value.trim();
  const statusEl = document.getElementById('agentMicStatus');
  if (!pid || !msg) {
    statusEl.className = 'status-line err';
    statusEl.textContent = 'Select an active profile and enter a message.';
    return;
  }

  state.agentController = new AbortController();
  const nowStr = new Date().toLocaleTimeString();
  const historyPayload = state.agentHistory.map(t => ({role: t.role, content: t.text}));
  state.agentHistory.push({role: 'user', text: msg, time: nowStr});
  document.getElementById('agentInput').value = '';
  renderAgentTranscript();

  const body = {
    voice_profile_id: pid,
    user_text: msg,
    target_language: document.getElementById('sLang').value,
    register: document.getElementById('agentRegister').value,
    speed_ratio: parseFloat(document.getElementById('sSpeed').value),
    session_id: document.getElementById('agentSessionId').value.trim() || undefined,
    history: historyPayload
  };
  const sysPrompt = document.getElementById('agentSystemPrompt').value.trim();
  if (sysPrompt) body.system_prompt = sysPrompt;

  try {
    const r = await fetch('/agent/chat', {
      method: 'POST',
      signal: state.agentController.signal,
      headers: {...authHeaders(), 'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const data = await r.json();
    if (!r.ok) {
      statusEl.className = 'status-line err';
      statusEl.textContent = 'Agent error ' + r.status + ': ' + JSON.stringify(data);
      return;
    }
    if (data.session_id) {
      document.getElementById('agentSessionId').value = data.session_id;
    }
    const mediaType = data.media_type || 'audio/wav';
    state.agentHistory.push({
      role: 'assistant',
      text: data.reply_text || '',
      time: new Date().toLocaleTimeString(),
      latency_s: data.latency_s,
      audioBase64: data.audio_base64 || null,
      mediaType: mediaType
    });
    renderAgentTranscript();
    if (data.audio_base64) {
      const el = document.getElementById('agentAudio');
      el.src = 'data:' + mediaType + ';base64,' + data.audio_base64;
      el.play().catch(() => {});
    }
  } catch (err) {
    if (err && err.name === 'AbortError') {
      statusEl.className = 'status-line warn';
      statusEl.textContent = 'Agent turn interrupted (barge-in stop).';
    } else {
      statusEl.className = 'status-line err';
      statusEl.textContent = 'Agent error: ' + String(err);
    }
  }
}

async function loadMetrics() {
  const r = await fetch('/metrics', {headers: authHeaders()});
  const m = await r.json();
  document.getElementById('metricsOut').textContent = JSON.stringify(m, null, 2);
  document.getElementById('kpiReqs').textContent = (m.requests_success ?? 0) + ' / ' + (m.requests_total ?? 0);
  document.getElementById('kpiLat').textContent = m.last_latency_s != null ? (m.last_latency_s + 's') : '--';
  document.getElementById('kpiTtfa').textContent = m.last_ttfa_s != null ? (m.last_ttfa_s + 's') : '--';
  document.getElementById('kpiRtf').textContent = m.last_rtf != null ? String(m.last_rtf) : '--';
  document.getElementById('kpiCache').textContent = String(m.prompt_cache_entries ?? 0);

  if (m.gpu_free_vram_gb != null && m.gpu_total_vram_gb) {
    document.getElementById('kpiVram').textContent = m.gpu_free_vram_gb + ' / ' + m.gpu_total_vram_gb + ' GB';
    const usedPct = Math.max(0, Math.min(100, Math.round(((m.gpu_total_vram_gb - m.gpu_free_vram_gb) / m.gpu_total_vram_gb) * 100)));
    document.getElementById('vramBar').style.width = usedPct + '%';
    document.getElementById('vramMeter').setAttribute('aria-valuenow', String(usedPct));
  } else {
    document.getElementById('kpiVram').textContent = 'CPU / N/A';
  }
}

async function refreshObservability() {
  const healthOut = {};
  try {
    const rh = await fetch('/health', {headers: authHeaders()});
    const h = await rh.json();
    healthOut.health = h;
    const ok = rh.ok && h.status === 'healthy';
    document.getElementById('kpiHealth').textContent = h.status || (rh.ok ? 'ok' : 'down');
    const hp = document.getElementById('topHealthPill');
    hp.textContent = 'Health: ' + (h.status || 'ok');
    hp.className = 'pill ' + (ok ? 'ok' : 'warn');
  } catch (e) {
    healthOut.health_error = String(e);
    document.getElementById('kpiHealth').textContent = 'error';
  }

  try {
    const rr = await fetch('/ready', {headers: authHeaders()});
    let rdy;
    try {
      rdy = await rr.json();
    } catch (_) {
      rdy = {status: 'unavailable', ready: false, code: rr.status};
    }
    healthOut.ready = rdy;
    const readyLabel = rdy.status || (rdy.ready === true ? 'ready' : (rr.ok ? 'ready' : 'not_ready'));
    document.getElementById('kpiReady').textContent = String(readyLabel);
    const rp = document.getElementById('topReadyPill');
    rp.textContent = 'Ready: ' + readyLabel;
    rp.className = 'pill ' + (rr.ok && rdy.ready !== false ? 'ok' : 'warn');
  } catch (e) {
    healthOut.ready_error = String(e);
    document.getElementById('kpiReady').textContent = 'error';
  }

  document.getElementById('healthOut').textContent = JSON.stringify(healthOut, null, 2);
  try { await loadMetrics(); } catch (_) {}
}

function toggleObsPolling() {
  if (state.obsTimer) {
    clearInterval(state.obsTimer);
    state.obsTimer = null;
  }
  if (document.getElementById('obsAutoRefresh').checked) {
    state.obsTimer = setInterval(refreshObservability, 5000);
  }
}

window.addEventListener('DOMContentLoaded', () => {
  document.getElementById('agentSessionId').value = makeSessionId();
  syncSpeedLabel();
  loadLanguages();
  refreshObservability();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
});
</script>
</body>
</html>
"""

LISTENING_TEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#38bdf8" />
  <title>VOXORA — Blind Listening Evaluation (MOS &amp; SMOS)</title>
  <style>
    :root {
      --bg: #0b1120; --card: #1e293b; --card-alt: #0f172a; --border: #334155;
      --accent: #38bdf8; --accent-strong: #0284c7; --ok: #22c55e; --warn: #f59e0b; --danger: #ef4444;
      --txt: #f1f5f9; --muted: #94a3b8;
    }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    body { background: var(--bg); color: var(--txt); max-width: 860px; margin: 28px auto; padding: 0 18px; line-height: 1.5; }
    .skip-link {
      position: absolute; left: -9999px; top: 8px;
      background: var(--accent); color: #020617; padding: 8px 14px; border-radius: 6px; font-weight: 700;
    }
    .skip-link:focus { left: 16px; }
    :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 12px; margin-bottom: 18px; }
    nav a { color: var(--accent); text-decoration: none; margin-left: 14px; font-size: 0.9rem; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 18px; }
    h1 { margin: 0; font-size: 1.4rem; }
    h2 { margin: 0 0 8px; font-size: 1.05rem; color: var(--accent); }
    label { display: block; margin: 10px 0 4px; color: var(--muted); font-size: 0.86rem; font-weight: 500; }
    input, select, textarea, button {
      width: 100%; padding: 9px 10px; border-radius: 8px;
      background: var(--card-alt); color: var(--txt); border: 1px solid #475569; font-size: 0.92rem;
    }
    button { background: var(--accent-strong); border-color: var(--accent-strong); font-weight: 600; margin-top: 12px; cursor: pointer; }
    button.sec { background: #334155; border-color: #475569; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }
    .status { margin-top: 10px; font-size: 0.88rem; min-height: 1.3em; }
    .status.ok { color: var(--ok); }
    .status.err { color: var(--danger); }
    pre { background: #020617; padding: 10px; border-radius: 8px; font-size: 0.8rem; overflow: auto; border: 1px solid #1e293b; }
    audio { width: 100%; margin-top: 6px; }
    .pill { display: inline-block; font-size: 0.75rem; padding: 2px 9px; border-radius: 999px; background: #1e3a8a; color: #dbeafe; }
    table { width: 100%; border-collapse: collapse; font-size: 0.82rem; margin-top: 8px; }
    th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); }
  </style>
</head>
<body>
<a href="#main-eval" class="skip-link">Skip to evaluation form</a>
<header>
  <div>
    <h1>VOXORA Blind Listening Study (MOS / SMOS)</h1>
    <small style="color:var(--muted);">Tamil / Tanglish / English Naturalness &amp; Speaker Similarity Evaluation (1 = Bad / Different, 5 = Natural / Same Voice)</small>
  </div>
  <nav aria-label="Listening study navigation">
    <a href="/dashboard">Control Center</a>
    <a href="/listening-test/export">Download CSV</a>
  </nav>
</header>

<main id="main-eval">
  <section class="card" aria-labelledby="h-ab-player">
    <h2 id="h-ab-player">Blind A/B Audio Player (Optional Local Comparison)</h2>
    <div class="grid-2">
      <div>
        <label for="fileA">Load Sample A (.wav)</label>
        <input id="fileA" type="file" accept="audio/*" onchange="loadLocalSample('fileA','audioA')" />
        <audio id="audioA" controls></audio>
      </div>
      <div>
        <label for="fileB">Load Sample B (.wav)</label>
        <input id="fileB" type="file" accept="audio/*" onchange="loadLocalSample('fileB','audioB')" />
        <audio id="audioB" controls></audio>
      </div>
    </div>
  </section>

  <section class="card" aria-labelledby="h-rating-form">
    <h2 id="h-rating-form">Submit Evaluation Rating <span id="sessionCountPill" class="pill">0 rated this session</span></h2>
    <div class="grid-2">
      <div>
        <label for="lid">Listener ID / Initials</label>
        <input id="lid" placeholder="e.g. L01" required />
      </div>
      <div>
        <label for="sid">Sample / Pair ID (Randomized Order)</label>
        <input id="sid" value="PAIR-001" required />
      </div>
    </div>

    <label for="native">Native Tamil Speaker?</label>
    <select id="native">
      <option value="yes">Yes</option>
      <option value="no">No</option>
    </select>

    <div class="grid-2">
      <div>
        <label for="mos">Naturalness Score (MOS 1–5)</label>
        <select id="mos">
          <option value="5">5 - Excellent (Completely natural)</option>
          <option value="4">4 - Good (Minor artifacts)</option>
          <option value="3">3 - Fair (Noticeable synthesis)</option>
          <option value="2">2 - Poor (Degraded clarity)</option>
          <option value="1">1 - Bad (Unnatural / broken)</option>
        </select>
      </div>
      <div>
        <label for="smos">Speaker Similarity Score (SMOS 1–5)</label>
        <select id="smos">
          <option value="5">5 - Same Voice</option>
          <option value="4">4 - Very Close</option>
          <option value="3">3 - Somewhat Similar</option>
          <option value="2">2 - Different Speaker</option>
          <option value="1">1 - Completely Different</option>
        </select>
      </div>
    </div>

    <label for="pref">Preferred Option (A/B Blind)</label>
    <select id="pref">
      <option value="A">Sample A</option>
      <option value="B">Sample B</option>
      <option value="tie">Equal</option>
    </select>

    <label for="notes">Notes (Pronunciation, code-switching, or Tamil accent feedback)</label>
    <textarea id="notes" rows="2" placeholder="Optional observations..."></textarea>

    <button type="button" onclick="submitEval()">Submit Rating</button>
    <a href="/listening-test/export" style="display:inline-block;margin-top:12px;color:var(--accent);">Download Collected CSV Results</a>
    <div id="evalStatus" class="status" role="status" aria-live="polite"></div>
    <pre id="out" aria-live="polite">Ready to submit rating.</pre>
  </section>

  <section class="card" aria-labelledby="h-session-log">
    <h2 id="h-session-log">Session Submission Log</h2>
    <table>
      <thead>
        <tr><th>Listener</th><th>Sample</th><th>MOS</th><th>SMOS</th><th>Pref</th></tr>
      </thead>
      <tbody id="sessionLogBody">
        <tr><td colspan="5" style="color:var(--muted);">No ratings submitted in this browser session yet.</td></tr>
      </tbody>
    </table>
  </section>
</main>

<script>
const sessionRatings = [];

function loadLocalSample(inputId, audioId) {
  const f = document.getElementById(inputId).files[0];
  if (f) {
    document.getElementById(audioId).src = URL.createObjectURL(f);
  }
}

function renderSessionLog() {
  document.getElementById('sessionCountPill').textContent = sessionRatings.length + ' rated this session';
  const body = document.getElementById('sessionLogBody');
  body.innerHTML = '';
  if (!sessionRatings.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 5;
    td.style.color = 'var(--muted)';
    td.textContent = 'No ratings submitted in this browser session yet.';
    tr.appendChild(td);
    body.appendChild(tr);
    return;
  }
  sessionRatings.forEach(item => {
    const tr = document.createElement('tr');
    [item.listener_id, item.sample_id, item.mos, item.smos, item.ab_preference].forEach(val => {
      const td = document.createElement('td');
      td.textContent = String(val);
      tr.appendChild(td);
    });
    body.appendChild(tr);
  });
}

async function submitEval() {
  const statusEl = document.getElementById('evalStatus');
  const lid = document.getElementById('lid').value.trim();
  const sid = document.getElementById('sid').value.trim();
  if (!lid || !sid) {
    statusEl.className = 'status err';
    statusEl.textContent = 'Please enter both Listener ID and Sample / Pair ID.';
    return;
  }
  const payload = {
    listener_id: lid,
    sample_id: sid,
    native_tamil: document.getElementById('native').value === 'yes',
    mos: parseInt(document.getElementById('mos').value, 10),
    smos: parseInt(document.getElementById('smos').value, 10),
    ab_preference: document.getElementById('pref').value,
    notes: document.getElementById('notes').value.trim()
  };
  const r = await fetch('/listening-test/submit', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const txt = await r.text();
  document.getElementById('out').textContent = txt;
  if (r.ok) {
    statusEl.className = 'status ok';
    statusEl.textContent = 'Rating recorded for ' + sid + '.';
    sessionRatings.unshift(payload);
    renderSessionLog();
  } else {
    statusEl.className = 'status err';
    statusEl.textContent = 'Submission failed (' + r.status + ').';
  }
}
</script>
</body>
</html>
"""
