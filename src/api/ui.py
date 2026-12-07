"""Static HTML/JS views for VOXORA Web Dashboard (T8.4, T8.3) and Blind Listening Test (T7.1)."""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="manifest" href="/manifest.webmanifest" />
  <title>VOXORA — Local Voice Cloning Dashboard</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --txt: #e2e8f0; --muted: #94a3b8; }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--txt); padding: 24px; }
    .wrap { max-width: 1100px; margin: 0 auto; display: grid; gap: 20px; }
    header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; padding-bottom: 12px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 18px; }
    .card { background: var(--card); border-radius: 12px; padding: 18px; border: 1px solid #334155; }
    h2 { margin-top: 0; font-size: 1.05rem; color: var(--accent); }
    label { display: block; font-size: 0.85rem; color: var(--muted); margin: 8px 0 4px; }
    input, select, textarea, button { width: 100%; padding: 9px 10px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: var(--txt); }
    button { background: #0284c7; border-color: #0284c7; font-weight: 600; cursor: pointer; margin-top: 10px; }
    button.danger { background: #dc2626; border-color: #dc2626; }
    button.sec { background: #334155; border-color: #475569; }
    pre { background: #020617; padding: 10px; border-radius: 8px; font-size: 0.78rem; overflow: auto; max-height: 180px; }
    .pill { font-size: 0.75rem; padding: 3px 8px; border-radius: 999px; background: #1e3a8a; }
    audio { width: 100%; margin-top: 10px; }
  </style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 style="margin:0;font-size:1.4rem;">VOXORA Control Center</h1>
      <small style="color:var(--muted)">Consent-Enforced Local Voice Cloning (OmniVoice v0.2.1 · 6 GB VRAM Safe)</small>
    </div>
    <div>
      <a href="/listening-test" style="color:var(--accent);margin-right:16px;">Listening Test UI</a>
      <a href="/docs" style="color:var(--accent);">OpenAPI Docs</a>
    </div>
  </header>

  <div class="card">
    <label>Optional API Key (leave empty in local dev mode)</label>
    <input id="apiKey" type="password" placeholder="X-API-Key if VOXORA_API_KEYS is configured" />
  </div>

  <div class="grid">
    <div class="card">
      <h2>1. Register Voice Profile (Record or Upload WAV)</h2>
      <label>Profile Name</label>
      <input id="pName" value="My Voice" />
      <label>Subject Type</label>
      <select id="pSubject"><option value="self">self</option><option value="third_party">third_party</option></select>
      <label>Reference Transcript (Recommended to avoid loading Whisper ASR)</label>
      <input id="pRefText" placeholder="Exact spoken text in the recording" />
      <label>Select WAV File (5-60s, >= 16kHz)</label>
      <input id="pFile" type="file" accept=".wav,audio/wav" />
      <button class="sec" onclick="toggleMic()">Record 6s Mic Sample (WAV)</button>
      <div id="micStatus" style="font-size:0.8rem;color:var(--warn);margin-top:6px;"></div>
      <button onclick="registerProfile()">Register Encrypted Profile</button>
      <pre id="regOut">Ready.</pre>
    </div>

    <div class="card">
      <h2>2. Voice Library & Consent Control</h2>
      <button class="sec" onclick="loadProfiles()">Refresh Profiles</button>
      <label>Select Active Profile</label>
      <select id="pList"></select>
      <div style="display:flex;gap:8px;">
        <button class="sec" onclick="exportProfile()">Export Data</button>
        <button class="danger" onclick="revokeProfile()">Revoke & Delete</button>
      </div>
      <pre id="libOut">Click Refresh Profiles.</pre>
    </div>

    <div class="card">
      <h2>3. Synthesize & Multilingual Text</h2>
      <label>Language / Mode</label>
      <select id="sLang">
        <option value="en">English (en)</option>
        <option value="ta">Tamil (ta)</option>
        <option value="ta-en">Tanglish (ta-en)</option>
      </select>
      <label>Speaking Speed (0.75 - 1.50)</label>
      <input id="sSpeed" type="number" step="0.05" min="0.5" max="2.0" value="1.0" />
      <label>Text to Speak (supports up to 2,000 chars on long/stream)</label>
      <textarea id="sText" rows="4">Hello! Vanakkam, intha VOXORA voice engine nalla work aaguthu.</textarea>
      <div style="display:flex;gap:8px;">
        <button onclick="synthesizeText(false)">Generate Speech</button>
        <button class="sec" onclick="synthesizeText(true)">Long / Normalized</button>
      </div>
      <audio id="player" controls></audio>
      <div id="synthStatus" style="font-size:0.8rem;color:var(--ok);margin-top:6px;"></div>
    </div>

    <div class="card">
      <h2>4. Live Voice Agent & System Metrics</h2>
      <label>Talk to AI Agent (Mic -> ASR -> LLM -> VOXORA Voice)</label>
      <input id="agentInput" placeholder="Ask something in Tamil, Tanglish, or English..." />
      <div style="display:flex;gap:8px;">
        <button onclick="sendAgentTurn()">Send Agent Turn</button>
        <button class="sec" onclick="sendMicAgentTurn()">Mic 4s -> Speak</button>
        <button class="danger" onclick="bargeInStop()">Barge-In Stop</button>
      </div>
      <audio id="agentAudio" controls></audio>
      <button class="sec" onclick="loadMetrics()">Check /metrics VRAM & RTF</button>
      <pre id="metricsOut">Metrics not loaded yet.</pre>
    </div>
  </div>
</div>

<script>
function authHeaders() {
  const k = document.getElementById('apiKey').value.trim();
  return k ? {'X-API-Key': k} : {};
}
let recordedBlob = null;
async function toggleMic() {
  const status = document.getElementById('micStatus');
  if (!navigator.mediaDevices) { status.textContent = 'Mic unavailable in browser context.'; return; }
  status.textContent = 'Recording 6 seconds... speak clearly now.';
  const stream = await navigator.mediaDevices.getUserMedia({audio: true});
  const ctx = new (window.AudioContext || window.webkitAudioContext)({sampleRate: 16000});
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = e => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(proc); proc.connect(ctx.destination);
  await new Promise(r => setTimeout(r, 6000));
  proc.disconnect(); src.disconnect(); stream.getTracks().forEach(t => t.stop());
  recordedBlob = encodeWav(chunks, ctx.sampleRate);
  status.textContent = 'Captured 6s WAV (' + recordedBlob.size + ' bytes). Click Register!';
}
function encodeWav(chunks, sr) {
  let len = chunks.reduce((a, c) => a + c.length, 0), buf = new ArrayBuffer(44 + len * 2), v = new DataView(buf);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  ws(0,'RIFF'); v.setUint32(4,36+len*2,true); ws(8,'WAVE'); ws(12,'fmt '); v.setUint32(16,16,true);
  v.setUint16(20,1,true); v.setUint16(22,1,true); v.setUint32(24,sr,true); v.setUint32(28,sr*2,true);
  v.setUint16(32,2,true); v.setUint16(34,16,true); ws(36,'data'); v.setUint32(40,len*2,true);
  let off = 44;
  for (const c of chunks) for (let i = 0; i < c.length; i++) {
    let s = Math.max(-1, Math.min(1, c[i]));
    v.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7FFF, true); off += 2;
  }
  return new Blob([buf], {type: 'audio/wav'});
}
async function registerProfile() {
  const fInput = document.getElementById('pFile');
  const blob = recordedBlob || (fInput.files && fInput.files[0]);
  if (!blob) { alert('Choose a WAV file or record 6s mic audio first.'); return; }
  const fd = new FormData();
  fd.append('file', blob, 'reference.wav');
  fd.append('name', document.getElementById('pName').value);
  fd.append('subject_type', document.getElementById('pSubject').value);
  fd.append('statement_version', 'v1.0');
  fd.append('scope', '["tts_synthesis","voice_agent"]');
  const rt = document.getElementById('pRefText').value.trim();
  if (rt) fd.append('reference_text', rt);
  const r = await fetch('/profiles', {method: 'POST', headers: authHeaders(), body: fd});
  document.getElementById('regOut').textContent = await r.text();
  await loadProfiles();
}
async function loadProfiles() {
  const r = await fetch('/profiles', {headers: authHeaders()});
  const data = await r.json();
  const sel = document.getElementById('pList'); sel.innerHTML = '';
  (data.profiles || []).forEach(p => {
    const opt = document.createElement('option');
    opt.value = p.profile_id;
    opt.textContent = `${p.name} (${p.status}) — ${p.profile_id.slice(0,12)}...`;
    sel.appendChild(opt);
  });
  document.getElementById('libOut').textContent = JSON.stringify(data, null, 2);
}
async function revokeProfile() {
  const pid = document.getElementById('pList').value; if (!pid) return;
  const r = await fetch(`/profiles/${pid}/revoke`, {method: 'POST', headers: authHeaders()});
  document.getElementById('libOut').textContent = await r.text();
  await loadProfiles();
}
async function exportProfile() {
  const pid = document.getElementById('pList').value; if (!pid) return;
  const r = await fetch(`/profiles/${pid}/export`, {headers: authHeaders()});
  document.getElementById('libOut').textContent = await r.text();
}
async function synthesizeText(longMode) {
  const pid = document.getElementById('pList').value; if (!pid) { alert('Select an active profile first'); return; }
  const endpoint = longMode ? '/synthesize/long' : '/synthesize';
  const payload = {
    text: document.getElementById('sText').value,
    voice_profile_id: pid,
    params: longMode ? {language: document.getElementById('sLang').value, speed_ratio: parseFloat(document.getElementById('sSpeed').value), normalize_text: true, normalize_loudness: true} : {}
  };
  document.getElementById('synthStatus').textContent = 'Synthesizing on GPU...';
  const t0 = performance.now();
  const r = await fetch(endpoint, {method:'POST', headers: {...authHeaders(), 'Content-Type':'application/json'}, body: JSON.stringify(payload)});
  if (!r.ok) { document.getElementById('synthStatus').textContent = 'Error ' + r.status + ': ' + await r.text(); return; }
  const blob = await r.blob();
  document.getElementById('player').src = URL.createObjectURL(blob);
  document.getElementById('player').play();
  document.getElementById('synthStatus').textContent = `Done in ${((performance.now()-t0)/1000).toFixed(2)}s (${blob.size} bytes)`;
}
let agentController = null;
function bargeInStop() {
  if (agentController) agentController.abort();
  const el = document.getElementById('agentAudio');
  el.pause(); el.currentTime = 0;
}
async function sendMicAgentTurn() {
  if (!navigator.mediaDevices) { alert('Mic unavailable'); return; }
  bargeInStop();
  const stream = await navigator.mediaDevices.getUserMedia({audio: true});
  const ctx = new (window.AudioContext || window.webkitAudioContext)({sampleRate: 16000});
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = e => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(proc); proc.connect(ctx.destination);
  await new Promise(r => setTimeout(r, 4000));
  proc.disconnect(); src.disconnect(); stream.getTracks().forEach(t => t.stop());
  const fd = new FormData();
  fd.append('file', encodeWav(chunks, ctx.sampleRate), 'mic.wav');
  fd.append('language', document.getElementById('sLang').value);
  const tr = await fetch('/asr/transcribe', {method: 'POST', headers: authHeaders(), body: fd});
  const asr = await tr.json();
  document.getElementById('agentInput').value = asr.text || '';
  if (asr.text) await sendAgentTurn();
}
async function sendAgentTurn() {
  bargeInStop();
  agentController = new AbortController();
  const pid = document.getElementById('pList').value;
  const msg = document.getElementById('agentInput').value.trim();
  if (!pid || !msg) { alert('Select a profile and enter message'); return; }
  const r = await fetch('/agent/chat', {
    method: 'POST',
    signal: agentController.signal,
    headers: {...authHeaders(), 'Content-Type':'application/json'},
    body: JSON.stringify({voice_profile_id: pid, user_text: msg, target_language: document.getElementById('sLang').value, register: 'casual'})
  });
  const data = await r.json();
  document.getElementById('metricsOut').textContent = JSON.stringify({reply: data.reply_text, latency_s: data.latency_s}, null, 2);
  if (data.audio_base64) {
    document.getElementById('agentAudio').src = 'data:audio/wav;base64,' + data.audio_base64;
    document.getElementById('agentAudio').play();
  }
}
async function loadMetrics() {
  const r = await fetch('/metrics', {headers: authHeaders()});
  document.getElementById('metricsOut').textContent = JSON.stringify(await r.json(), null, 2);
}
</script>
</body>
</html>
"""

LISTENING_TEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>VOXORA — Listening Evaluation (MOS & SMOS)</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0; max-width: 780px; margin: 32px auto; padding: 0 18px; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 20px; margin-bottom: 18px; }
    label { display: block; margin: 10px 0 4px; color: #94a3b8; font-size: 0.9rem; }
    input, select, textarea, button { width: 100%; padding: 9px; border-radius: 8px; background: #0f172a; color: #e2e8f0; border: 1px solid #475569; }
    button { background: #0284c7; border-color: #0284c7; font-weight: 600; margin-top: 12px; cursor: pointer; }
  </style>
</head>
<body>
  <h1>VOXORA Blind Listening Study (MOS / SMOS)</h1>
  <p>Tamil / Tanglish / English Voice Naturalness & Speaker Similarity Evaluation (1 = Bad/Different Speaker, 5 = Natural/Exact Same Voice).</p>
  <div class="card">
    <label>Listener ID / Initials</label>
    <input id="lid" placeholder="e.g. L01" />
    <label>Sample / Pair ID (Randomized Order)</label>
    <input id="sid" value="PAIR-001" />
    <label>Native Tamil Speaker?</label>
    <select id="native"><option value="yes">Yes</option><option value="no">No</option></select>
    <label>Naturalness Score (MOS 1-5)</label>
    <select id="mos"><option value="5">5 - Excellent</option><option value="4">4 - Good</option><option value="3">3 - Fair</option><option value="2">2 - Poor</option><option value="1">1 - Bad</option></select>
    <label>Speaker Similarity Score (SMOS 1-5)</label>
    <select id="smos"><option value="5">5 - Same Voice</option><option value="4">4 - Very Close</option><option value="3">3 - Somewhat Similar</option><option value="2">2 - Different</option><option value="1">1 - Completely Different</option></select>
    <label>Preferred Option (A/B Blind)</label>
    <select id="pref"><option value="A">Sample A</option><option value="B">Sample B</option><option value="tie">Equal</option></select>
    <label>Notes (Pronunciation / Tamil accent issues)</label>
    <textarea id="notes" rows="2"></textarea>
    <button onclick="submitEval()">Submit Rating</button>
    <a href="/listening-test/export" style="display:inline-block;margin-top:10px;color:#38bdf8;">Download Collected CSV Results</a>
    <pre id="out"></pre>
  </div>
<script>
async function submitEval() {
  const payload = {
    listener_id: document.getElementById('lid').value.trim(),
    sample_id: document.getElementById('sid').value.trim(),
    native_tamil: document.getElementById('native').value === 'yes',
    mos: parseInt(document.getElementById('mos').value, 10),
    smos: parseInt(document.getElementById('smos').value, 10),
    ab_preference: document.getElementById('pref').value,
    notes: document.getElementById('notes').value.trim()
  };
  const r = await fetch('/listening-test/submit', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)});
  document.getElementById('out').textContent = await r.text();
}
</script>
</body>
</html>
"""
