"""One page that shows a run happening: steps, tool calls, latencies, the brief."""

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Relay - autonomous research ops</title>
<style>
:root { --bg:#0b0f14; --panel:#121821; --line:#1e2733; --text:#e6edf3; --dim:#8b98a5;
        --accent:#4ade80; --warn:#fbbf24; --bad:#f87171; --blue:#60a5fa; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace; }
header { padding:18px 24px; border-bottom:1px solid var(--line); display:flex; align-items:baseline; gap:14px; }
header h1 { font-size:16px; margin:0; letter-spacing:.08em; text-transform:uppercase; }
header span { color:var(--dim); font-size:12px; }
main { display:grid; grid-template-columns: 380px 1fr; gap:0; height:calc(100vh - 62px); }
aside { border-right:1px solid var(--line); padding:16px; overflow:auto; }
section { padding:16px 22px; overflow:auto; }
textarea, input { width:100%; background:#0d131a; color:var(--text); border:1px solid var(--line);
                   border-radius:8px; padding:10px; font:inherit; }
textarea { min-height:78px; resize:vertical; }
button { background:var(--accent); color:#06210f; border:0; border-radius:8px; padding:9px 14px;
         font:inherit; font-weight:700; cursor:pointer; }
button.ghost { background:transparent; color:var(--dim); border:1px solid var(--line); font-weight:400; }
.run { padding:9px 10px; border:1px solid var(--line); border-radius:8px; margin-bottom:8px; cursor:pointer; }
.run:hover { border-color:#2b3a4d; }
.run.active { border-color:var(--accent); }
.run small { color:var(--dim); display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.step { border-left:2px solid var(--line); padding:8px 0 8px 12px; margin-left:4px; }
.step .meta { color:var(--dim); font-size:12px; }
.badge { display:inline-block; padding:1px 7px; border-radius:999px; font-size:11px; margin-right:6px; }
.badge.planner{background:#1e3a8a33;color:var(--blue)} .badge.researcher{background:#14532d33;color:var(--accent)}
.badge.validator{background:#78350f33;color:var(--warn)} .badge.runtime{background:#33415533;color:var(--dim)}
.badge.publisher{background:#4c1d9533;color:#c4b5fd}
pre { white-space:pre-wrap; word-break:break-word; margin:6px 0 0; color:#c7d2de; font-size:12.5px; }
h2 { font-size:13px; text-transform:uppercase; letter-spacing:.08em; color:var(--dim); margin:18px 0 8px; }
.brief { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:16px; }
.brief h3 { margin:0 0 8px; font-size:15px; }
.finding { border-top:1px solid var(--line); padding:8px 0; }
.finding a { color:var(--blue); text-decoration:none; font-size:12px; }
.status { font-size:12px; padding:2px 8px; border-radius:999px; border:1px solid var(--line); color:var(--dim); }
.status.completed { color:var(--accent); border-color:#14532d; }
.status.awaiting_approval { color:var(--warn); border-color:#78350f; }
.status.failed,.status.rejected { color:var(--bad); border-color:#7f1d1d; }
</style>
</head>
<body>
<header><h1>Relay</h1><span>autonomous research ops &middot; plan, act through tools, validate, brief</span></header>
<main>
  <aside>
    <h2>New run</h2>
    <textarea id="goal" placeholder="What should Relay find out? e.g. Track the live payout terms for the Open Agentic Web challenge and flag anything that needs a signature."></textarea>
    <input id="seeds" placeholder="seed urls, comma separated (optional)" style="margin-top:8px"/>
    <div style="margin-top:10px;display:flex;gap:8px">
      <button onclick="startRun()">Run</button>
      <button class="ghost" onclick="loadRuns()">Refresh</button>
    </div>
    <h2>Shared memory <span id="meko-state" style="color:var(--dim);font-weight:400">(meko)</span></h2>
    <div id="meko-form">
      <textarea id="meko-text" placeholder="A decision any agent should follow, e.g. Every outbound fetch resolves the host and rejects non-public addresses."></textarea>
      <div style="margin-top:8px;display:flex;gap:8px">
        <select id="meko-agent" style="flex:1;background:#0d131a;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:9px">
          <option>claude-code:relay</option>
          <option>codex:relay</option>
          <option>cursor:relay</option>
        </select>
        <button onclick="remember()">Remember</button>
      </div>
    </div>
    <div id="meko-list" style="margin-top:10px"></div>
    <h2>Runs</h2>
    <div id="runs"></div>
  </aside>
  <section id="detail"><p style="color:var(--dim)">Pick a run, or start one.</p></section>
</main>
<script>
let current = null;
async function startRun() {
  const goal = document.getElementById('goal').value.trim();
  if (goal.length < 8) { alert('Give Relay a goal of at least 8 characters.'); return; }
  const seeds = document.getElementById('seeds').value.split(',').map(s => s.trim()).filter(Boolean);
  const r = await fetch('/api/runs', {method:'POST', headers:{'content-type':'application/json'},
                                       body: JSON.stringify({goal, seed_urls: seeds})});
  const data = await r.json();
  current = data.run_id;
  loadRuns();
  watch(data.run_id);
}
async function loadRuns() {
  const r = await fetch('/api/runs');
  const data = await r.json();
  const box = document.getElementById('runs');
  box.innerHTML = data.runs.map(run => `
    <div class="run ${run.id === current ? 'active' : ''}" onclick="watch('${run.id}')">
      <div>${escapeHtml(run.goal.slice(0, 60))}</div>
      <small>${run.id} &middot; ${run.status}</small>
    </div>`).join('') || '<p style="color:var(--dim)">no runs yet</p>';
}
async function watch(id) {
  current = id;
  const r = await fetch('/api/runs/' + id);
  if (!r.ok) return;
  const data = await r.json();
  render(data);
  loadRuns();
  if (['queued','running','awaiting_approval'].includes(data.run.status)) setTimeout(() => watch(id), 1200);
}
function render(data) {
  const {run, steps, approvals} = data;
  const brief = run.result && run.result.brief ? run.result.brief : null;
  const stats = run.result && run.result.stats ? run.result.stats : null;
  const stepsHtml = steps.map(s => {
    const payload = JSON.stringify(s.payload, null, 0);
    return `<div class="step"><div class="meta"><span class="badge ${s.agent}">${s.agent}</span>${s.kind}</div>
            <pre>${escapeHtml(payload.length > 700 ? payload.slice(0, 700) + ' ...' : payload)}</pre></div>`;
  }).join('');
  const briefHtml = brief ? `
    <div class="brief"><h3>${escapeHtml(brief.title)}</h3><p>${escapeHtml(brief.summary)}</p>
      ${brief.findings.map(f => `<div class="finding"><div>${escapeHtml(f.claim)}</div>
        ${f.source_url ? `<a href="${f.source_url}" target="_blank" rel="noreferrer">${escapeHtml(f.source_url)}</a>` : ''}
        <span style="color:var(--dim)"> &middot; confidence ${(f.confidence * 100).toFixed(0)}%</span></div>`).join('')}
      ${brief.open_questions.length ? `<p style="color:var(--dim)">Open: ${brief.open_questions.map(escapeHtml).join('; ')}</p>` : ''}
    </div>` : '';
  const approvalHtml = approvals.filter(a => a.status === 'pending').map(a => `
    <div class="brief" style="border-color:#78350f">
      <h3 style="color:var(--warn)">Approval needed: ${escapeHtml(a.tool)}</h3>
      <pre>${escapeHtml(JSON.stringify(a.args, null, 2))}</pre>
      <div style="margin-top:10px;display:flex;gap:8px">
        <button onclick="decide('${run.id}','${a.id}',true)">Approve</button>
        <button class="ghost" onclick="decide('${run.id}','${a.id}',false)">Reject</button>
      </div>
    </div>`).join('');
  document.getElementById('detail').innerHTML = `
    <div style="display:flex;align-items:center;gap:10px">
      <strong>${escapeHtml(run.goal)}</strong>
      <span class="status ${run.status}">${run.status}</span>
    </div>
    ${stats ? `<p style="color:var(--dim)">${stats.fetches ?? 0} fetches &middot; ${stats.observations ?? 0} observations &middot;
      ${stats.duration_ms ?? 0} ms &middot; ${escapeHtml(String(stats.model || ''))}</p>` : ''}
    ${run.error ? `<p style="color:var(--bad)">${escapeHtml(run.error)}</p>` : ''}
    ${approvalHtml}
    ${briefHtml}
    <h2>Trace</h2>${stepsHtml || '<p style="color:var(--dim)">nothing yet</p>'}`;
}
async function decide(runId, approvalId, approved) {
  await fetch(`/api/runs/${runId}/approve`, {method:'POST', headers:{'content-type':'application/json'},
    body: JSON.stringify({approval_id: approvalId, approved})});
  watch(runId);
}
function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
async function loadMemory() {
  const r = await fetch('/api/meko/recent');
  const data = await r.json();
  const state = document.getElementById('meko-state');
  const box = document.getElementById('meko-list');
  if (!data.configured) {
    state.textContent = '(not configured)';
    box.innerHTML = '<p style="color:var(--dim)">Set MEKO_API_KEY and MEKO_DATAPACK_ID to share decisions between agents.</p>';
    return;
  }
  state.textContent = '(' + data.count + ' recent)';
  box.innerHTML = (data.items || []).map(item => `
    <div class="run" style="cursor:default">
      <div>${escapeHtml((item.text || '').slice(0, 140))}</div>
      <small>${escapeHtml(item.agent || 'unknown agent')}</small>
    </div>`).join('') || '<p style="color:var(--dim)">no decisions yet</p>';
}
async function remember() {
  const text = document.getElementById('meko-text').value.trim();
  const agent = document.getElementById('meko-agent').value;
  if (text.length < 8) { alert('Write the decision in a full sentence.'); return; }
  const r = await fetch('/api/meko/remember', {method:'POST', headers:{'content-type':'application/json'},
                                               body: JSON.stringify({text, agent})});
  if (!r.ok) { alert('Meko rejected that: ' + (await r.text()).slice(0, 200)); return; }
  document.getElementById('meko-text').value = '';
  loadMemory();
}
loadRuns();
loadMemory();
</script>
</body>
</html>
"""
