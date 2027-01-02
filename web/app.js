/* Shoot Clipper interface. Plain JavaScript, no build step, no network. */
"use strict";

// ── helpers ────────────────────────────────────────────────────────────────
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

function fmt(t, dec = 0) {
  t = Math.max(0, +t || 0);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const ss = dec ? s.toFixed(dec).padStart(3 + dec, "0") : String(Math.floor(s)).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}
function parseTime(text) {
  const parts = String(text).trim().split(":").map(Number);
  if (!parts.length || parts.some(isNaN)) return null;
  return parts.reduce((a, p) => a * 60 + p, 0);
}
const stars = n => `<span class="stars">${"★".repeat(n)}<i>${"★".repeat(5 - n)}</i></span>`;

const ICONS = {
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
  week: '<rect x="4" y="5.5" width="16" height="14.5" rx="1"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4M8 14l2 2 4-4"/>',
  send: '<path d="M12 16V4M7.5 8.5L12 4l4.5 4.5"/><path d="M4 15v3.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V15"/>',
  home: '<path d="M3.5 10.5 12 4l8.5 6.5V20h-5.5v-6h-6v6H3.5z"/>',
  cut: '<circle cx="6" cy="6.5" r="2.5"/><circle cx="6" cy="17.5" r="2.5"/><path d="M8.2 7.8 20 17M8.2 16.2 20 7"/>',
  grid: '<rect x="4" y="3.5" width="6.5" height="8"/><rect x="13.5" y="3.5" width="6.5" height="8"/><rect x="4" y="14" width="6.5" height="6.5"/><rect x="13.5" y="14" width="6.5" height="6.5"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  moon: '<path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4"/>',
  play: '<path d="M7 4.5v15l12-7.5z"/>',
  pause: '<path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
  pad: '<path d="M7.5 8h9a4.5 4.5 0 0 1 4.3 5.8l-1 3.4a2.4 2.4 0 0 1-4.2.8L14 16h-4l-1.6 2a2.4 2.4 0 0 1-4.2-.8l-1-3.4A4.5 4.5 0 0 1 7.5 8z"/><path d="M7.5 11v3M6 12.5h3"/><circle cx="15.5" cy="11.5" r=".6"/><circle cx="17.2" cy="13.3" r=".6"/>',
};
function paintIcons(root = document) {
  $$("[data-ico]", root).forEach(el => { el.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[el.dataset.ico] || ""}</svg>`; });
}

async function call(name, ...args) {
  let res;
  const bridge = window.pywebview && window.pywebview.api;
  if (bridge && typeof bridge[name] === "function") {
    res = await bridge[name](...args);
  } else {
    const r = await fetch("/api/" + name, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Token": window.__TOKEN__ },
      body: JSON.stringify(args),
    });
    res = await r.json();
  }
  if (res && res.error) throw new Error(res.error);
  return res ? res.data : null;
}
/** Run a call and show any failure as a toast instead of an unhandled rejection. */
async function attempt(fn, okMsg) {
  try { const v = await fn(); if (okMsg) toast(okMsg); return v; }
  catch (e) { toast(e.message || String(e), true); return undefined; }
}
function toast(msg, isErr = false) {
  const t = document.createElement("div");
  t.className = "toast" + (isErr ? " err" : "");
  t.textContent = msg;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), isErr ? 6500 : 2600);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { await call("copy_text", text); }
}
function askText(title, hint, okLabel) {
  return new Promise(resolve => {
    $("#modalTitle").textContent = title;
    $("#modalHint").textContent = hint;
    $("#modalOk").textContent = okLabel;
    $("#modalText").value = "";
    $("#modal").hidden = false;
    $("#modalText").focus();
    const done = v => { $("#modal").hidden = true; $("#modalOk").onclick = $("#modalCancel").onclick = null; resolve(v); };
    $("#modalOk").onclick = () => done($("#modalText").value);
    $("#modalCancel").onclick = () => done(null);
  });
}

// ── app state ──────────────────────────────────────────────────────────────
const S = { view: "home", st: null, rev: 0, logNext: 0, busy: false, steps: [], lib: "to_post" };
const R = { list: [], cid: null, d: null, start: 0, end: 0, mode: "source", saveTimer: null, playingSel: false, dirty: false };

// ── navigation and theme ───────────────────────────────────────────────────
function show(view) {
  S.view = view;
  $$(".view").forEach(v => { v.hidden = v.id !== "view-" + view; });
  $$(".rail-btn[data-view]").forEach(b => b.classList.toggle("on", b.dataset.view === view));
  if (view !== "review") $("#srcVideo").pause();
  if (view !== "post") { const v = $("#deskVideo"); if (v) v.pause(); }
  refreshView();
}
async function refreshView() {
  if (S.view === "home") await loadHome();
  else if (S.view === "search") await loadSearch();
  else if (S.view === "week") await loadWeek();
  else if (S.view === "review") await loadReview();
  else if (S.view === "library") await loadLibrary();
  else if (S.view === "bin") await loadBin();
  else if (S.view === "post") await loadDesk();
  else if (S.view === "settings") await loadSettings();
}
function effectiveTheme() {
  const t = document.documentElement.dataset.theme;
  if (t === "light" || t === "dark") return t;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  $("#themeBtn .ico").dataset.ico = effectiveTheme() === "dark" ? "sun" : "moon";
  paintIcons($("#themeBtn"));
  drawTimeline();
}

// ── status bar, stepper, log ───────────────────────────────────────────────
function renderSteps() {
  const names = ["screen", "download", "transcribe", "analyze", "render"];
  const labels = { screen: "Find stories", download: "Download", transcribe: "Transcribe", analyze: "Pick clips", render: "Render" };
  const by = Object.fromEntries(S.steps.map(s => [s.key, s]));
  $("#stepper").innerHTML = names.map(k => {
    const s = by[k];
    const state = s ? s.state : "pending";
    const pct = k === "transcribe" && state === "active" && S.progress > 0.01 ? ` <span class="pct">${Math.round(S.progress * 100)}%</span>` : "";
    return `<li class="${state}"><span class="node"></span>${labels[k]}${pct}</li>`;
  }).join("");
  const active = S.steps.find(s => s.state === "active");
  $("#sbSteps").textContent = S.busy && active ? active.label + (active.key === "transcribe" && S.progress > 0.01 ? ` ${Math.round(S.progress * 100)}%` : "") : "";
}
async function poll() {
  let p;
  try { p = await call("poll", S.logNext); } catch { return; }
  const wasBusy = S.busy;
  S.busy = p.busy; S.steps = p.steps; S.progress = p.progress;
  if (p.log.length) {
    const box = $("#logBox");
    const stick = $("#drawer").scrollTop + $("#drawer").clientHeight >= $("#drawer").scrollHeight - 30;
    box.append(p.log.join("\n") + "\n");
    if (stick) $("#drawer").scrollTop = $("#drawer").scrollHeight;
    $("#sbLast").textContent = p.log[p.log.length - 1].trim();
    S.logNext = p.next;
  }
  $("#sbDot").className = "dot" + (p.busy ? " busy" : p.error ? " err" : "");
  $("#sbLabel").textContent = p.busy ? p.label : p.error ? "Stopped with an error" : "Idle";
  setGoButton(p.busy, p.label);
  $("#stopBtn").hidden = !p.busy;
  $$('[data-make], [data-act="make"]').forEach(b => { b.disabled = p.busy; });
  const upd = $("#updBtn");
  upd.hidden = !p.update || p.busy;
  if (p.update) upd.textContent = `Update to ${p.update}`;
  renderSteps();
  setBadge("review", p.to_review || 0);
  setBadge("library", p.to_post || 0);
  setBadge("bin", p.bin || 0);
  showRecording(p.recording);
  showSession(p.session);
  if (p.rev !== S.rev) {
    const first = S.rev === 0;
    S.rev = p.rev;
    if (!first) {
      if (wasBusy && !p.busy && p.error) toast(p.error, true);
      if (S.view === "review" && R.cid) { await loadReview(true); }
      else await refreshView();
    }
  }
}

// ── HOME ───────────────────────────────────────────────────────────────────
function setGoButton(busy, label) {
  const b = $("#goBtn");
  const want = busy ? "stop" : "go";
  if (b.dataset.state === want) return;
  b.dataset.state = want;
  b.classList.toggle("primary", !busy);
  b.classList.toggle("stop", busy);
  b.innerHTML = busy ? `<span class="ico" data-ico="stop"></span>Stop` : `<span class="ico" data-ico="play"></span>Make clips`;
  b.title = busy ? `Stop ${(label || "the current job").toLowerCase()}. Anything that finished is kept.` : "";
  paintIcons(b);
}
async function stopJob() {
  await attempt(() => call("stop"));
}
function views(n) {
  if (!n) return "";
  return n >= 1e6 ? `${(n / 1e6).toFixed(1)}M views` : n >= 1e3 ? `${Math.round(n / 1e3)}K views` : `${n} views`;
}
async function loadHome() {
  const st = await attempt(() => call("get_state"));
  if (!st) return;
  S.st = st;
  const c = st.counts, cfg = st.cfg;
  const mode = cfg.analysis_mode !== "api" ? "Paste mode: queue a link, then copy the packet into your Claude Project."
    : cfg.pick_mode === "ask" ? "Finishes anything you've queued; otherwise finds interviews for you to choose from."
    : "Picks interviews and clips on its own.";
  const warn = !st.ffmpeg ? "ffmpeg is missing. Install it, then restart. " : (cfg.analysis_mode === "api" && !st.has_key ? "Add your API key in Settings to start. " : "");
  $("#heroHint").textContent = `${warn}${mode} Renders the best ${cfg.auto_clips} from the next interview. ${c.rendered} ready to post, ${c.scheduled} scheduled.`;
  const sel = $("#presetSel");
  if (sel.options.length !== st.presets.length) sel.innerHTML = st.presets.map(p => `<option>${esc(p)}</option>`).join("");

  $("#ivCount").textContent = st.interviews.length ? `${st.interviews.length} total` : "";
  $("#ivList").innerHTML = st.interviews.length ? st.interviews.map(i => {
    const chip = i.status === "error" ? "hot" : (i.status === "analyzed" || i.status === "done") ? "ok" : i.status === "needs_paste" ? "warn" : "";
    let actions = "";
    if (i.status === "needs_paste") actions = `<button class="btn sm" data-act="packet" data-id="${i.id}">Copy packet</button><button class="btn sm" data-act="paste" data-id="${i.id}">Paste reply</button>`;
    else if (i.status === "analyzed" || i.status === "done") actions = `<button class="btn sm" data-act="review" data-id="${i.id}">Review</button>`;
    else actions = `<button class="btn sm" data-act="make" data-id="${i.id}" title="Download, transcribe, pick clips and render the best ones">${i.status === "error" ? "Try again" : "Make clips"}</button>`;
    actions += `<button class="btn sm" data-act="folder" data-id="${i.id}" title="Open this interview's folder">Folder</button><button class="btn sm danger" data-act="remove" data-id="${i.id}" title="Delete this interview and its downloaded files">Delete</button>`;
    const meta = [`<span class="chip ${chip}">${esc(i.status_label)}</span>`];
    if (i.clips) meta.push(`<span>${i.clips} clip${i.clips === 1 ? "" : "s"}</span>`);
    if (i.duration) meta.push(`<span>${fmt(i.duration)}</span>`);
    if (i.topic) meta.push(`<span>For: ${esc(i.topic)}</span>`);
    if (i.status === "error" && i.error) meta.push(`<span class="iv-err" title="${esc(i.error)}">${esc(i.error)}</span>`);
    return `<div class="iv"><div class="iv-title" title="${esc(i.title)}">${esc(i.title)}</div><div class="iv-meta">${meta.join("")}</div><div class="iv-actions">${actions}</div></div>`;
  }).join("") : `<div class="empty">Nothing here yet. Pick one under Found interviews, or paste a link above.</div>`;

  $("#foundList").innerHTML = st.picks.length ? st.picks.map(p => {
    const sc = p.screen;
    const count = sc ? `${sc.story_count} ${sc.story_count === 1 ? "story" : "stories"}, about ${Math.max(1, Math.round(sc.story_minutes))} min` : "";
    const old = p.era === "old_school";
    const meta = [p.channel, views(p.views), p.topic && !old ? `For: ${p.topic}` : ""].filter(Boolean).join(", ");
    const era = old ? `<span class="chip era">Old school${/^(19|20)\d\d$/.test(p.year || "") ? `, ${p.year}` : ""}</span>` : "";
    const stories = sc && sc.top && sc.top.length
      ? `<p class="found-stories" title="${esc(sc.stories.filter(s => s.strength >= 3).map(s => s.title).join("\n"))}"><b>${esc(count)}:</b> ${esc(sc.top.join("; "))}</p>`
      : `<p class="found-why">${esc(p.why)}${sc === null ? " (Captions couldn't be read, so its stories aren't counted.)" : ""}</p>`;
    return `<div class="found">
      <button class="found-thumb" data-watch="${esc(p.url)}" title="Watch on YouTube">${p.thumb ? `<img src="${esc(p.thumb)}" alt="" loading="lazy" onerror="this.remove()">` : ""}<span class="len">${fmt(p.duration || 0)}</span></button>
      <div class="found-body"><div class="found-title" title="${esc(p.title)}">${esc(p.title)}</div><div class="found-meta">${era}${esc(meta)}</div>${stories}</div>
      <div class="found-actions"><button class="btn sm primary" data-make="${esc(p.url)}">Make clips</button><div class="row"><button class="btn sm" data-pick="${esc(p.url)}" title="Add to Your interviews for later">Queue</button><button class="btn sm" data-dismiss="${esc(p.url)}" title="Don't suggest this again">Not this</button></div></div>
    </div>`;
  }).join("") : `<div class="empty">${cfg.analysis_mode === "api" ? "Press Make clips or Find more and Shoot Clipper searches YouTube for interviews full of stories, tied to this week's news. You pick which one becomes clips." : "Finding interviews needs API mode (Settings). In Paste mode, paste a link above."}</div>`;

  const n = st.news;
  let html = "";
  if (n && n.topics && n.topics.length) {
    html += `<div class="sub-h">Checked ${esc((n.fetched_at || "").replace("T", " ").slice(0, 16))}</div>`;
    html += [...n.topics].sort((a, b) => b.urgency - a.urgency).map(t =>
      `<div class="topic"><div class="topic-head"><span class="heat" title="Urgency ${t.urgency} of 5">${[1, 2, 3, 4, 5].map(k => `<i class="${k <= t.urgency ? "on" : ""}"></i>`).join("")}</span><b>${esc(t.topic)}</b></div><p>${esc(t.why_now)}</p></div>`).join("");
  } else {
    html += `<div class="empty">No news yet. In API mode, Make clips checks what fans are talking about before it picks an interview. Refresh runs that check now.</div>`;
  }
  $("#newsList").innerHTML = html;
  $$('[data-make], [data-act="make"]').forEach(b => { b.disabled = S.busy; });
}
function setBadge(view, n) {
  const b = $(`.rail-btn[data-view="${view}"]`);
  let el = $(".badge", b);
  if (!n) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement("span"); el.className = "badge"; b.append(el); }
  el.textContent = n;
}
function wireHome() {
  $("#goBtn").onclick = () => S.busy ? stopJob() : attempt(() => call("make_clips"));
  $("#stopBtn").onclick = stopJob;
  const add = async () => {
    const v = $("#urlInput").value;
    if (await attempt(() => call("add_url", v, $("#presetSel").value), "Queued. Make clips will use it next.")) $("#urlInput").value = "";
  };
  $("#addUrlBtn").onclick = add;
  $("#urlInput").onkeydown = e => { if (e.key === "Enter") add(); };
  $("#addFilesBtn").onclick = () => attempt(() => call("add_files", $("#presetSel").value));
  $("#scoutBtn").onclick = () => attempt(() => call("scout_news"));
  $("#discoverBtn").onclick = () => attempt(() => call("discover"));
  $("#foundList").onclick = e => {
    const b = e.target.closest("[data-make],[data-pick],[data-dismiss],[data-watch]");
    if (!b) return;
    if (b.dataset.make) attempt(() => call("make_from_pick", b.dataset.make));
    else if (b.dataset.pick) attempt(() => call("queue_pick", b.dataset.pick), "Queued under Your interviews");
    else if (b.dataset.dismiss) { b.closest(".found").remove(); attempt(() => call("dismiss_pick", b.dataset.dismiss)); }
    else if (b.dataset.watch) attempt(() => call("open_url", b.dataset.watch));
  };
  $("#ivList").onclick = async e => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const id = +b.dataset.id, act = b.dataset.act;
    if (act === "make") attempt(() => call("make_interview", id));
    else if (act === "folder") attempt(() => call("open_folder", "interview", id));
    else if (act === "review") { R.cid = null; R.wantIv = id; show("review"); }
    else if (act === "remove") { if (confirm("Delete this interview and its downloaded video and transcript? Finished clips stay in Library.")) attempt(() => call("remove_interview", id)); }
    else if (act === "packet") {
      const p = await attempt(() => call("packet", id));
      if (p) { await copy(p.text); toast("Packet copied. Paste it into your Claude Project."); }
    } else if (act === "paste") {
      const text = await askText("Paste Claude's reply", "Paste the whole reply. The JSON block is pulled out automatically.", "Load clips");
      if (text) { if (await attempt(() => call("paste_reply", id, text), "Clips loaded")) { R.wantIv = id; show("review"); } }
    }
  };
}

// ── SEARCH ─────────────────────────────────────────────────────────────────
const Q = { term: "", run: 0, lib: null, yt: null, ytErr: "", counts: {}, added: {}, all: {}, counting: false };
const AT = { suggested: ["in Review", "warn"], approved: ["approved", "warn"], needs_2k: ["in 2K bin", "warn"], rendered: ["ready to post", "ok"], scheduled: ["scheduled", "ok"], posted: ["posted", ""] };
/** Coming back to the screen, or a job finishing: what you have may have changed. YouTube hasn't. */
async function loadSearch() {
  if (!Q.term) {
    renderSearch();
    if (document.activeElement === document.body || document.activeElement.matches(".rail-btn")) $("#searchInput").focus();
    return;
  }
  const run = Q.run, lib = await attempt(() => call("search_library", Q.term));
  if (lib && run === Q.run) { Q.lib = lib; renderSearch(); }
}
async function runSearch(term) {
  term = term.trim();
  if (!term) return;
  $("#searchInput").value = term;
  const run = ++Q.run;
  Object.assign(Q, { term, lib: null, yt: null, ytErr: "", counts: {}, added: {}, all: {}, counting: true, blocked: false });
  renderSearch();
  const mine = attempt(() => call("search_library", term)).then(lib => {
    if (run === Q.run) { Q.lib = lib || { clips: [], interviews: [] }; renderSearch(); }
  });
  try { const yt = await call("search_youtube", term); if (run === Q.run) Q.yt = yt; }
  catch (e) { if (run === Q.run) { Q.yt = []; Q.ytErr = e.message; } }
  await mine;
  if (run !== Q.run) return;
  renderSearch();
  // Read each video's captions to see how much of it is about them, two at a time.
  const todo = Q.yt.slice(0, 10);
  const worker = async () => {
    for (let v; (v = todo.shift()) && run === Q.run;) {
      const got = await call("search_mentions", v.url, term).catch(() => ({ available: false }));
      if (run !== Q.run) return;
      Q.counts[v.url] = got;
      if (got.blocked) { Q.blocked = true; todo.length = 0; }        // it will say the same for the rest
      renderSearch();
    }
  };
  await Promise.all([worker(), worker()]);
  if (run !== Q.run) return;
  Q.counting = false;
  if (!$("#searchOut .found:hover")) {          // don't move a row out from under the pointer
    const n = v => (Q.counts[v.url] && Q.counts[v.url].available ? Q.counts[v.url].count : 0.5);
    Q.yt.sort((a, b) => n(b) - n(a));
  }
  renderSearch();
}
function renderSearch() {
  const out = $("#searchOut"), t = esc(Q.term);
  if (!Q.term) {
    const people = [...new Set((((S.st || {}).news || {}).topics || []).flatMap(x => x.people || []))].slice(0, 10);
    out.innerHTML = `<div class="empty">Finds your clips, moments in interviews you've downloaded, and interviews on YouTube to make new clips from.
      ${people.length ? `<div class="search-names"><span>In the news:</span>${people.map(p => `<button class="btn sm" data-q="${esc(p)}">${esc(p)}</button>`).join("")}</div>` : ""}</div>`;
    return;
  }
  const times = n => n === 1 ? "once" : n === 2 ? "twice" : `${n} times`;
  // Your own clips and interviews stay short, so YouTube isn't buried under a name you clip a lot.
  const few = (key, list, n, row) => list.slice(0, Q.all[key] ? undefined : n).map(row).join("")
    + (list.length > n && !Q.all[key] ? `<div class="search-more"><button class="btn sm" data-all="${key}">Show all ${list.length}</button></div>` : "");
  const quote = (m, url) => `<li>${url ? `<button class="link" data-watch="${esc(url)}&t=${Math.max(0, Math.floor(m.t - 5))}s" title="Watch this moment on YouTube">${fmt(m.t)}</button>` : `<b>${fmt(m.t)}</b>`} <span>…${esc(m.text)}…</span></li>`;
  let html = "";
  const lib = Q.lib;
  html += `<h2 class="search-h">Your clips</h2>`;
  if (!lib) html += `<p class="search-none">Looking…</p>`;
  else if (!lib.clips.length) html += `<p class="search-none">No clips about ${t} yet.</p>`;
  else html += few("clips", lib.clips, 5, c => {
    const [label, tone] = AT[c.status] || [c.status, ""];
    const why = [c.by ? `${esc(c.speaker)} talking` : "", c.said ? `said ${times(c.said)}` : "", !c.by && !c.said && c.match ? "in the 2K match" : ""].filter(Boolean).join(", ");
    return `<div class="sr"><span class="desk-thumb" style="${c.thumb ? `background-image:url('${c.thumb}')` : ""}"></span>
      <div class="week-what"><b>${esc(c.title)}</b><span>${[esc(c.interview), fmt(c.end - c.start), why].filter(Boolean).join(", ")}</span></div>
      <span class="chip ${tone}">${label}</span><button class="btn sm" data-clip="${c.id}" data-st="${c.status}">Open</button></div>`;
  });
  if (lib && lib.interviews.length) {
    html += `<h2 class="search-h">In interviews you have, not in a clip yet</h2>`;
    html += few("ivs", lib.interviews, 4, i => `<div class="sr sr-iv"><div class="week-what"><b>${esc(i.title)}</b><span>${i.spots ? `Comes up in ${plural(i.spots, "more place")}` : "Not transcribed yet"}</span>
      ${i.moments.length ? `<ul class="said">${i.moments.map(m => quote(m)).join("")}</ul>` : ""}</div>
      ${i.transcribed ? `<button class="btn sm primary" data-about="${i.id}" ${S.busy ? "disabled" : ""} title="Claude reads this interview again, looking only for ${t}. New clips are added to Review.">Find clips</button>`
        : `<button class="btn sm" data-iv="${i.id}" ${S.busy ? "disabled" : ""}>Make clips</button>`}</div>`);
  }
  html += `<h2 class="search-h">On YouTube${Q.counting && Q.yt && Q.yt.length ? `<span>Counting how often ${t} comes up in each one…</span>` : Q.blocked ? "<span>YouTube wants a sign-in before it shares captions, so mentions aren't counted. You can set one up in Settings.</span>" : ""}</h2>`;
  if (!Q.yt) html += `<p class="search-none">Searching YouTube…</p>`;
  else if (Q.ytErr) html += `<p class="search-none">${esc(Q.ytErr)}</p>`;
  else if (!Q.yt.length) html += `<p class="search-none">No new interviews found for ${t}.</p>`;
  else html += Q.yt.map(v => {
    const n = Q.counts[v.url], done = Q.added[v.url];
    const said = Q.blocked && !(n && n.available) ? "" : !n ? (Q.counting && Q.yt.indexOf(v) < 10 ? "Reading captions…" : "") : !n.available ? "Captions couldn't be read" : n.count ? `${t} comes up ${times(n.count)}` : `${t} never comes up in the captions`;
    return `<div class="found ${n && n.available && !n.count ? "quiet" : ""}">
      <button class="found-thumb" data-watch="${esc(v.url)}" title="Watch on YouTube"><img src="${esc(v.thumb)}" alt="" loading="lazy" onerror="this.remove()"><span class="len">${fmt(v.duration || 0)}</span></button>
      <div class="found-body"><div class="found-title" title="${esc(v.title)}">${esc(v.title)}</div><div class="found-meta">${esc([v.channel, views(v.views)].filter(Boolean).join(", "))}</div>
        <p class="found-stories"><b>${said}</b></p>${n && n.moments && n.moments.length ? `<ul class="said">${n.moments.slice(0, 2).map(m => quote(m, v.url)).join("")}</ul>` : ""}</div>
      <div class="found-actions">${done ? `<span class="chip ok">${done}</span>` : `<button class="btn sm primary" data-take="${esc(v.url)}" data-now="1" ${S.busy ? "disabled" : ""} title="Makes clips about ${t} only">Make clips</button><button class="btn sm" data-take="${esc(v.url)}" title="Add to Your interviews for later">Queue</button>`}</div></div>`;
  }).join("");
  const keep = out.scrollTop;
  out.innerHTML = html;
  out.scrollTop = keep;
}
function wireSearch() {
  $("#searchForm").onsubmit = e => { e.preventDefault(); runSearch($("#searchInput").value); };
  document.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") { e.preventDefault(); show("search"); $("#searchInput").focus(); $("#searchInput").select(); }
  });
  $("#searchOut").onclick = async e => {
    const b = e.target.closest("button"); if (!b) return;
    const d = b.dataset;
    if (d.q) runSearch(d.q);
    else if (d.all) { Q.all[d.all] = true; renderSearch(); }
    else if (d.watch) attempt(() => call("open_url", d.watch));
    else if (d.about) { b.disabled = true; attempt(() => call("clips_about", +d.about, Q.term), `Looking for clips about ${Q.term}. They'll be in Review.`); }
    else if (d.iv) attempt(() => call("make_interview", +d.iv));
    else if (d.take) {
      const v = Q.yt.find(x => x.url === d.take);
      b.disabled = true;
      const ok = await attempt(() => call("search_make", v.url, v.title, Q.term, v.duration || 0, !!d.now), d.now ? `Making clips about ${Q.term}` : "Queued under Your interviews");
      if (ok) Q.added[v.url] = d.now ? "Making clips" : "Queued";
      renderSearch();
    } else if (d.clip) {
      if (d.st === "needs_2k") show("bin");
      else if (["rendered", "scheduled", "posted"].includes(d.st)) { const tab = $(`#libSeg [data-w="${d.st === "rendered" ? "to_post" : d.st}"]`); show("library"); if (tab) tab.click(); }
      else openInReview(+d.clip);
    }
  };
}

// ── WEEK ───────────────────────────────────────────────────────────────────
const W = { d: null };
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
/** What each state is called, and the button that moves it along. */
const WEEK = {
  late: ["missed its time", "hot", "Pick a time"], uploaded: ["on TikTok", "ok", ""], ready: ["ready to upload", "ok", "Upload"],
  finished: ["finished", "ok", "Open"], render: ["ready to render", "warn", "Open"],
  record: ["needs its match", "warn", "Open 2K bin"], review: ["needs a look", "warn", "Review"], empty: ["", "", ""],
};
async function loadWeek() {
  const d = await attempt(() => call("week"));
  if (!d) return;
  W.d = d;
  const t = d.todo, left = d.total - d.ready;
  $("#weekHead").textContent = !d.total ? "No posting days set" : left ? `${d.ready} of ${d.total} ready` : `All ${d.total} ready`;
  $("#weekBar").innerHTML = d.slots.filter(s => s.state !== "late").map(s => `<i class="is-${s.state}"></i>`).join("");
  $("#weekSub").textContent = !d.total ? "Pick your posting days in Settings > Posting and files." : "Posting slots over the next seven days.";
  const who = t.record.length > 3 ? `${t.record.slice(0, 3).join(", ")} and ${t.record.length - 3} more` : t.record.join(", ");
  const todo = [
    t.late && [`${plural(t.late, "clip")} missed ${t.late === 1 ? "its" : "their"} time`, "post", "Pick a new time"],
    t.record.length && [`Record ${plural(t.record.length, "match", "matches")} <em>${esc(who)}</em>`, "record", "Start recording"],
    t.render.length && [`Render ${plural(t.render.length, "clip")}`, "render", "Render"],
    t.review && [`Review ${plural(t.review, "clip")}`, "review", "Review"],
    t.empty && [`${plural(t.empty, "slot")} with nothing to fill ${t.empty === 1 ? "it" : "them"}`, "make", "Make clips"],
    t.fill && [`Give ${plural(t.fill, "finished clip")} ${t.fill === 1 ? "its" : "their"} time`, "fill", `Fill ${plural(t.fill, "slot")}`],
    t.upload && [`Upload ${plural(t.upload, "clip")} to TikTok`, "post", "Open Post"],
  ].filter(Boolean);
  $("#weekTodo").innerHTML = todo.map(([text, k, label], i) =>
    `<li><span>${text}</span><button class="btn ${i ? "" : "primary"}" data-w="${k}" ${S.busy && (k === "render" || k === "make") ? "disabled" : ""}>${label}</button></li>`).join("")
    || `<li><span>${d.total ? "Every slot this week is on TikTok already. Nothing left to do." : ""}</span></li>`;
  $("#weekList").innerHTML = d.slots.map(s => {
    const c = s.clip, [label, tone, act] = WEEK[s.state];
    const sub = s.state === "record" ? s.matchup : c ? c.interview : "";
    return `<div class="week-row is-${s.state}"><div class="week-when"><b>${esc(s.day)}</b><span>${esc(s.time)}</span></div>
      <span class="desk-thumb" style="${c && c.thumb ? `background-image:url('${c.thumb}')` : ""}"></span>
      <div class="week-what"><b>${c ? esc(c.title) : "Nothing lined up"}</b><span>${esc(sub)}</span></div>
      ${label ? `<span class="chip ${tone}">${label}</span>` : "<span></span>"}
      ${act ? `<button class="btn sm" data-go="${s.state}" data-id="${c.id}">${act}</button>` : "<span></span>"}</div>`;
  }).join("");
}
async function startSession() {
  if (await attempt(() => call("session_start"))) { show("bin"); poll(); return true; }
}
function wireWeek() {
  $("#weekTodo").onclick = async e => {
    const b = e.target.closest("[data-w]"); if (!b) return;
    const k = b.dataset.w;
    if (k === "post") show("post");
    else if (k === "record") { b.disabled = true; if (!await startSession()) b.disabled = false; }
    else if (k === "render") attempt(() => call("week_render"));
    else if (k === "review") { const s = W.d.slots.find(x => x.state === "review"); openInReview(s.clip.id); }
    else if (k === "make") { show("home"); $("#goBtn").focus(); }
    else if (k === "fill") { const n = await attempt(() => call("desk_fill")); if (n) toast(`${plural(n, "clip")} ${n === 1 ? "has" : "have"} a time this week`); loadWeek(); }
  };
  $("#weekList").onclick = e => {
    const b = e.target.closest("[data-go]"); if (!b) return;
    const id = +b.dataset.id, go = b.dataset.go;
    if (go === "ready" || go === "late") { D.id = id; show("post"); }
    else if (go === "record") show("bin");
    else openInReview(id);
  };
}
async function openInReview(id) { R.cid = id; R.d = null; show("review"); await selectClip(id); }

// ── REVIEW ─────────────────────────────────────────────────────────────────
async function loadReview(keep = false) {
  const list = await attempt(() => call("review_list", R.wantIv || null, R.cid || null));
  if (!list) return;
  R.list = list;
  const all = list.flatMap(i => i.clips);
  if (R.cid && !all.some(c => c.id === R.cid)) R.cid = null;
  if (!R.cid && all.length) {
    const iv = list.find(i => i.id === R.wantIv) || list.find(i => i.clips.length);
    const first = iv.clips.find(c => c.status === "suggested") || iv.clips[0];
    R.wantIv = null;
    renderClipList();
    if (first) return selectClip(first.id);
  }
  renderClipList();
  if (R.cid && keep) {
    // A render may have finished: refresh the output without disturbing edits in progress.
    const d = await attempt(() => call("clip_detail", R.cid));
    if (d) {
      const had = R.d && R.d.output_url;
      R.d.output_url = d.output_url; R.d.clip.status = d.clip.status; R.d.gameplay_name = d.gameplay_name;
      if (d.source_url !== R.d.source_url) { R.d.source_url = d.source_url; loadSource(); }
      const hadPreview = R.d.preview_url; R.d.preview_url = d.preview_url;
      renderFinished();
      if ((d.output_url && d.output_url !== had) || (d.preview_url && d.preview_url !== hadPreview)) setMode("finished");
    }
  }
  if (!all.length) showEditor(false);
}
async function clearInterview(id) {
  const iv = R.list.find(i => i.id === id); if (!iv) return;
  const count = (...st) => iv.clips.filter(c => st.includes(c.status)).length;
  const n = count("suggested", "approved", "needs_2k"), bin = count("needs_2k"), done = count("rendered", "scheduled", "posted");
  const many = (k, one, more) => `${k} ${k === 1 ? one : more}`;
  const lines = [n ? `Remove ${many(n, "clip", "clips")} from “${iv.title}”?` : `Remove “${iv.title}” from Review?`];
  if (bin) lines.push(`That includes ${many(bin, "clip", "clips")} in the 2K bin.`);
  if (done) lines.push(`${many(done, "finished clip stays", "finished clips stay")} in Library.`);
  if (!confirm(lines.join(" "))) return;
  if (iv.clips.some(c => c.id === R.cid)) { await flushSave(); $("#srcVideo").pause(); R.cid = null; R.d = null; }
  if (await attempt(() => call("clear_review", id)) === undefined) return;
  toast(n ? `Removed ${many(n, "clip", "clips")}` : "Removed from Review");
  loadReview();
}
function renderClipList() {
  $("#clipList").innerHTML = R.list.length ? R.list.map(i =>
    `<div class="iv-group"><span title="${esc(i.title)}">${esc(i.title)}</span><button class="iv-x" data-clear="${i.id}" title="Remove all of this interview's clips from Review" aria-label="Remove all clips from ${esc(i.title)}">✕</button></div>` + i.clips.map(c => {
      const chip = { approved: "ok", rendered: "ok", scheduled: "ok", posted: "", rejected: "", needs_2k: "warn" }[c.status];
      const st = c.status === "suggested" ? "" : `<span class="chip ${chip || ""}">${c.status === "needs_2k" ? "in 2K bin" : c.status}</span>`;
      return `<button class="clip ${c.id === R.cid ? "on" : ""} ${c.status}" data-cid="${c.id}"><div class="clip-title">${esc(c.title)}</div><div class="clip-meta">${stars(c.rating)}${c.part ? `<span class="chip">Part ${c.part}</span>` : ""}<span class="clip-len ${c.short ? "short" : ""}" ${c.short ? 'title="Under a minute: TikTok won\'t pay for it"' : ""}>${fmt(c.end - c.start)}</span>${c.timely ? '<span class="chip hot">timely</span>' : ""}${c.short ? '<span class="chip warn short-chip" title="TikTok only pays for videos over a minute">under 1:00</span>' : ""}${c.repeat ? '<span class="chip" title="Retells a story you already have">repeat</span>' : ""}${st}</div></button>`;
    }).join("")).join("") : `<div class="empty">Nothing to review yet. Clips appear here after an interview has been analyzed.</div>`;
}
function showEditor(on) {
  $("#inspBody").hidden = !on; $("#inspFoot").hidden = !on; $("#inspEmpty").hidden = on;
  $("#hIn").hidden = !on; $("#hOut").hidden = !on;
  if (!on) { $("#stageTitle").textContent = "Pick a clip"; $("#transcript").innerHTML = "";
    const v = $("#srcVideo"), c = $("#tl");
    v.pause(); v.removeAttribute("src"); delete v.dataset.url; v.load();
    c.getContext("2d").clearRect(0, 0, c.width, c.height);
    $("#tcLen").textContent = ""; $("#tcNow").textContent = fmt(0, 1);
  }
}
async function selectClip(cid) {
  await flushSave();
  const seq = R.seq = (R.seq || 0) + 1;
  const d = await attempt(() => call("clip_detail", cid));
  if (!d || seq !== R.seq) return;   // a newer click won
  R.dirty = false;
  R.cid = cid; R.d = d; R.start = d.clip.start; R.end = d.clip.end;
  $("#toBinBtn").hidden = d.clip.status === "needs_2k";
  const c = d.clip;
  showEditor(true);
  renderClipList();
  $("#stageTitle").textContent = c.title;
  $("#iStars").innerHTML = stars(c.rating);
  $("#iWhy").textContent = c.why + (c.series ? ` Series: ${c.series}.` : "");
  $("#iGame").hidden = !d.game_off;
  $("#iGame").textContent = d.game_off ? `This clip's 2K (${d.gameplay_name}) doesn't match its story, which calls for ${d.game_off}. Pick another capture or switch to Face only, then Render clip.` : "";
  const rep = d.repeat;
  $("#iRepeat").hidden = !rep;
  $("#iRepeat").textContent = rep ? `Same story as “${rep.title}” (${rep.status === "posted" ? "already posted" : rep.status === "scheduled" ? "already scheduled" : "already made"}${rep.interview && rep.interview_id !== d.interview.id ? `, from ${rep.interview}` : ""}). Make clips won't render it on its own.` : "";
  $("#iFlags").hidden = !d.flags.length;
  $("#iFlags").textContent = d.flags.length ? "Handle with care: " + d.flags.join("; ") : "";
  $("#iSpeaker").value = c.speaker || "";
  $("#iCaption").value = c.caption || "";
  $("#iTags").value = c.hashtags || "";
  $("#iHook").value = c.hook || "";
  $("#iHookOn").checked = !!d.hook_shown;
  $("#hookOpts").hidden = true;
  $("#joinBtn").hidden = !d.part || ["scheduled", "posted"].includes(c.status);
  $("#splitBtn").hidden = !!d.part || ["scheduled", "posted"].includes(c.status);
  $("#iCard").value = c.context_card || "";
  setFraming(c.framing || "face", false);
  $("#saveNote").textContent = "";
  $("#transcript").innerHTML = d.words.length
    ? d.words.map((w, i) => `<span data-i="${i}">${esc(w.w)}</span> `).join("")
      + `<b class="txh in" data-h="in" tabindex="0" title="Drag to change where the clip starts (arrow keys move a word)"></b><b class="txh out" data-h="out" tabindex="0" title="Drag to change where the clip ends (arrow keys move a word)"></b>`
    : `<span class="hint">No transcript for this stretch.</span>`;
  const partial = d.gaps && d.gaps.length > 0;
  $("#moreTranscript").hidden = !partial;
  $("#transcriptNote").textContent = partial ? "Only the story sections are transcribed. Drag the red handles to trim." : "Drag the red handles to trim. Click a word to play from there.";
  $("#transcript").scrollTop = 0;
  loadSource();
  renderFinished();
  setMode("source");
  syncTimes(true);
}
function loadSource() {
  const v = $("#srcVideo"), d = R.d;
  $("#playerMsg").hidden = true;
  if (!d.source_url) { playerMessage("The source file for this interview is missing.", false); v.removeAttribute("src"); return; }
  if (v.dataset.url !== d.source_url) { v.dataset.url = d.source_url; v.src = d.source_url; }
  const seek = () => { v.currentTime = R.start; };
  if (v.readyState >= 1) seek(); else v.addEventListener("loadedmetadata", seek, { once: true });
}
function playerMessage(text, offerProxy) {
  const m = $("#playerMsg");
  m.hidden = false;
  m.innerHTML = `<span>${esc(text)}</span>` + (offerProxy ? `<button class="btn sm" id="proxyBtn">Make a preview copy</button>` : "");
  if (offerProxy) $("#proxyBtn").onclick = () => attempt(() => call("make_proxy", R.d.interview.id), "Making a preview copy. The player reloads when it's ready.");
}
function renderFinished() {
  const d = R.d; if (!d) return;
  const v = $("#outVideo");
  const url = d.preview_url || d.output_url;
  const seg = $$("#modeSeg button")[1];
  seg.disabled = !url;
  seg.textContent = d.preview_url ? "Preview" : "Finished";
  $("#coverBtn").hidden = $("#openOutBtn").hidden = !!d.preview_url;
  if (url) {
    if (v.dataset.url !== url) { v.dataset.url = url; v.src = url; }
    $("#coverNote").textContent = "";
    $("#finishedNote").textContent = d.preview_url ? "Quick preview: the first 10 seconds, at low quality. Render clip makes the real one." : `Rendered. This is the file in Ready to post.${d.gameplay_name ? ` 2K capture: ${d.gameplay_name} at ${d.speed}x.` : ""}`;
  } else { v.removeAttribute("src"); delete v.dataset.url; }
}
function setMode(mode) {
  if (mode === "finished" && !(R.d && (R.d.preview_url || R.d.output_url))) mode = "source";
  R.mode = mode;
  $$("#modeSeg button").forEach(b => b.classList.toggle("on", b.dataset.mode === mode));
  $("#sourcePane").hidden = mode !== "source";
  $("#finishedPane").hidden = mode !== "finished";
  if (mode === "source") $("#outVideo").pause(); else $("#srcVideo").pause();
}
/** Two-part clips: one 2K match across both, or a match each. */
function showPartMatch() {
  const d = R.d, on = !!(d && d.part && d.partner && R.framing === "split");
  $("#partRow").hidden = !on;
  if (!on) return;
  $$("#partSeg button").forEach(b => b.classList.toggle("on", !!b.dataset.each === d.own_match));
  $("#partHint").innerHTML = d.own_match
    ? `Part ${d.part} shows ${esc(d.matchup)}, with its own finish. <button class="link" id="partChange">Change match</button>`
    : "The match runs through both parts and finishes at the end of Part 2.";
}
function setFraming(f, save = true) {
  $$("#framingSeg button").forEach(b => b.classList.toggle("on", b.dataset.f === f));
  R.framing = f;
  $("#gpRow").hidden = f !== "split";
  showPartMatch();
  $("#gpName").textContent = R.d && R.d.gameplay_name ? R.d.gameplay_name
    : R.d && R.d.own_match && R.d.partner ? (R.d.own_next ? `Auto: ${R.d.own_next}` : "No capture yet") : (R.d && R.d.clip.gameplay_hint ? `Auto: ${R.d.clip.gameplay_hint}` : "Matched by name at render");
  if (save) queueSave();
}

/** Push R.start / R.end into the inputs, transcript and timeline. */
function syncTimes(resetInputs = false) {
  if (!R.d) return;
  if (resetInputs || document.activeElement !== $("#iStart")) $("#iStart").value = fmt(R.start, 1);
  if (resetInputs || document.activeElement !== $("#iEnd")) $("#iEnd").value = fmt(R.end, 1);
  const final = R.end - R.start + (R.d.extra || 0);
  const short = R.d.minute_rule && final < 61 && ["suggested", "approved", "needs_2k"].includes(R.d.clip.status);
  $("#tcLen").textContent = R.d.extra ? `${final.toFixed(1)}s with extras` : `${(R.end - R.start).toFixed(1)}s selected`;
  $("#tcLen").classList.toggle("short", short);
  $("#iShort").hidden = !short;
  $("#iShort").textContent = short ? `The finished video runs ${fmt(final)}. TikTok only pays for videos over a minute, so drag the end handle out about ${Math.ceil(61 - final)} seconds or start earlier.` : "";
  const item = R.list.flatMap(i => i.clips).find(c => c.id === R.cid);
  if (item) {
    item.start = R.start; item.end = R.end; item.short = short;
    const len = document.querySelector(`.clip[data-cid="${R.cid}"] .clip-len`);
    if (len) {
      len.textContent = fmt(R.end - R.start); len.classList.toggle("short", short);
      const chip = len.parentElement.querySelector(".short-chip");
      if (short && !chip) len.insertAdjacentHTML("afterend", '<span class="chip warn short-chip" title="TikTok only pays for videos over a minute">under 1:00</span>');
      if (!short && chip) chip.remove();
    }
  }
  const words = R.d.words;
  let firstIn = -1, lastIn = -1;
  $$("#transcript span[data-i]").forEach((el, i) => {
    const w = words[i], inside = w.s >= R.start - 0.06 && w.e <= R.end + 0.06;
    el.classList.toggle("in", inside);
    el.classList.remove("edge-in", "edge-out");
    if (inside) { if (firstIn < 0) firstIn = i; lastIn = i; }
  });
  const spans = $$("#transcript span[data-i]");
  TX.first = firstIn; TX.last = lastIn;
  placeHandles();
  if (resetInputs && firstIn >= 0) spans[firstIn].scrollIntoView({ block: "center" });
  drawTimeline();
}
/* Transcript trim handles: red bars at the first and last word of the clip. */
const TX = { first: -1, last: -1, drag: null, x: 0, y: 0, raf: 0 };
function placeHandles() {
  const box = $("#transcript"), hIn = box.querySelector(".txh.in"), hOut = box.querySelector(".txh.out");
  if (!hIn) return;
  const spans = box.querySelectorAll("span[data-i]");
  const a = spans[TX.first], b = spans[TX.last];
  hIn.hidden = hOut.hidden = !a;
  if (!a) return;
  hIn.style.left = `${a.offsetLeft - 1}px`; hIn.style.top = `${a.offsetTop}px`; hIn.style.height = `${a.offsetHeight}px`;
  hOut.style.left = `${b.offsetLeft + b.offsetWidth + 1}px`; hOut.style.top = `${b.offsetTop}px`; hOut.style.height = `${b.offsetHeight}px`;
}
/** The word nearest the pointer: same line first, then the closest edge on that line. */
function wordAt(clientX, clientY, edge) {
  const box = $("#transcript"), r = box.getBoundingClientRect();
  const x = clientX - r.left + box.scrollLeft, y = clientY - r.top + box.scrollTop;
  const spans = box.querySelectorAll("span[data-i]");
  let best = -1, bestDy = Infinity, bestDx = Infinity;
  spans.forEach((el, i) => {
    const top = el.offsetTop, h = el.offsetHeight;
    const dy = y < top ? top - y : y > top + h ? y - top - h : 0;
    if (dy > bestDy + 0.5) return;
    const ex = edge === "in" ? el.offsetLeft : el.offsetLeft + el.offsetWidth;
    const dx = Math.abs(x - ex);
    if (dy < bestDy - 0.5 || dx < bestDx) { best = i; bestDy = dy; bestDx = dx; }
  });
  return best;
}
function moveEdgeTo(which, i) {
  const words = R.d.words;
  if (which === "in") {
    i = Math.min(i, TX.last >= 0 ? TX.last : i);
    setRange(Math.min(Math.max(0, words[i].s - 0.1), R.end - 1), R.end, false);
    seekTo(R.start, false);
  } else {
    i = Math.max(i, TX.first >= 0 ? TX.first : i);
    setRange(R.start, Math.max(words[i].e + 0.2, R.start + 1), false);
    seekTo(R.end, false);
  }
  $("#tcNow").textContent = fmt(which === "in" ? R.start : R.end, 1);
}
function wireTranscriptHandles() {
  const box = $("#transcript");
  const step = () => {                       // keep the drag going while the list scrolls under it
    if (!TX.drag) return;
    const r = box.getBoundingClientRect(), zone = 36;
    const dy = TX.y < r.top + zone ? -(r.top + zone - TX.y) : TX.y > r.bottom - zone ? TX.y - (r.bottom - zone) : 0;
    if (dy) box.scrollTop += Math.max(-18, Math.min(18, dy / 2));
    const i = wordAt(TX.x, Math.max(r.top + 2, Math.min(r.bottom - 2, TX.y)), TX.drag);
    if (i >= 0) moveEdgeTo(TX.drag, i);
    TX.raf = requestAnimationFrame(step);
  };
  box.addEventListener("pointerdown", e => {
    const h = e.target.closest(".txh"); if (!h || !R.d) return;
    e.preventDefault();
    $("#srcVideo").pause();
    TX.drag = h.dataset.h; TX.x = e.clientX; TX.y = e.clientY;
    h.setPointerCapture(e.pointerId);
    box.classList.add("dragging");
    TX.raf = requestAnimationFrame(step);
  });
  box.addEventListener("pointermove", e => { if (TX.drag) { TX.x = e.clientX; TX.y = e.clientY; } });
  const end = () => {
    if (!TX.drag) return;
    cancelAnimationFrame(TX.raf);
    const which = TX.drag; TX.drag = null;
    box.classList.remove("dragging");
    queueSave(); syncTimes(true);
    seekTo(which === "in" ? R.start : R.end);
  };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  box.addEventListener("keydown", e => {
    const h = e.target.closest(".txh"); if (!h || !R.d) return;
    const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]; if (!d) return;
    e.preventDefault(); e.stopPropagation();
    const at = h.dataset.h === "in" ? TX.first : TX.last;
    if (at < 0) return;
    moveEdgeTo(h.dataset.h, clamp(at + d, 0, R.d.words.length - 1));
    queueSave(); syncTimes(true);
  });
  if (window.ResizeObserver) new ResizeObserver(() => placeHandles()).observe(box);
}
function setRange(start, end, save = true) {
  const [w0, w1] = R.d.window;
  start = clamp(start, w0, w1 - 1); end = clamp(end, start + 1, w1);
  R.start = Math.round(start * 100) / 100; R.end = Math.round(end * 100) / 100;
  syncTimes();
  if (save) queueSave();
}
function queueSave() {
  R.dirty = true;
  $("#saveNote").textContent = "Saving";
  clearTimeout(R.saveTimer);
  R.saveTimer = setTimeout(flushSave, 500);
}
async function flushSave() {
  clearTimeout(R.saveTimer);
  if (!R.dirty || !R.cid) return;
  R.dirty = false;
  const fields = {
    start: R.start, end: R.end, framing: R.framing, speaker: $("#iSpeaker").value.trim(),
    caption: $("#iCaption").value.trim(), hashtags: $("#iTags").value.trim(),
    hook: $("#iHook").value.trim(), context_card: $("#iCard").value.trim(),
  };
  const ok = await attempt(() => call("update_clip", R.cid, fields));
  if (!ok) R.dirty = true;                      // keep the edit: the next change or click tries again
  $("#saveNote").textContent = ok ? "Saved" : "Not saved";
  const item = R.list.flatMap(i => i.clips).find(c => c.id === R.cid);
  if (item) { item.start = R.start; item.end = R.end; item.framing = R.framing; }
}

// timeline
const TL = { drag: null };
function tx(t) { const [w0, w1] = R.d.window; return (t - w0) / (w1 - w0) * $("#tl").clientWidth; }
function tAt(x) { const [w0, w1] = R.d.window; return w0 + clamp(x / $("#tl").clientWidth, 0, 1) * (w1 - w0); }
function drawTimeline() {
  const c = $("#tl");
  if (!R.d || !c.clientWidth) return;
  const css = getComputedStyle(document.documentElement);
  const col = n => css.getPropertyValue(n).trim();
  const dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
  if (c.width !== Math.round(W * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const [w0, w1] = R.d.window, span = w1 - w0;
  const x0 = tx(R.start), x1 = tx(R.end), rulerH = 18, mid = rulerH + (H - rulerH) / 2, amp = (H - rulerH) / 2 - 5;
  g.fillStyle = col("--accent-wash"); g.fillRect(x0, 0, x1 - x0, H);
  // ruler
  const stepOpts = [1, 2, 5, 10, 15, 30, 60, 120];
  const step = stepOpts.find(s => span / s <= 10) || 300;
  g.font = "10.5px Inter, Segoe UI, sans-serif"; g.textBaseline = "top";
  for (let t = Math.ceil(w0 / step) * step; t < w1; t += step) {
    const x = Math.round(tx(t)) + 0.5;
    g.strokeStyle = col("--line"); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, 6); g.stroke();
    g.fillStyle = col("--faint"); g.fillText(fmt(t), x + 4, 3);
  }
  g.strokeStyle = col("--line"); g.beginPath(); g.moveTo(0, rulerH + 0.5); g.lineTo(W, rulerH + 0.5); g.stroke();
  // waveform
  const pk = R.d.peaks, per = pk.length / W, bar = 2, gap = 1;
  for (let x = 0; x < W; x += bar + gap) {
    let m = 0;
    const a = Math.floor(x * per), b = Math.max(a + 1, Math.floor((x + bar + gap) * per));
    for (let i = a; i < b && i < pk.length; i++) if (pk[i] > m) m = pk[i];
    const h = Math.max(1, m / 100 * amp);
    g.fillStyle = x >= x0 && x <= x1 ? col("--accent") : col("--wave");
    g.fillRect(x, mid - h, bar, h * 2);
  }
  // playhead
  const v = $("#srcVideo");
  if (v.currentTime >= w0 && v.currentTime <= w1) {
    const px = Math.round(tx(v.currentTime)) + 0.5;
    g.strokeStyle = col("--text"); g.lineWidth = 1.5; g.beginPath(); g.moveTo(px, 0); g.lineTo(px, H); g.stroke(); g.lineWidth = 1;
  }
  $("#hIn").style.left = x0 + "px"; $("#hOut").style.left = x1 + "px";
}
function wireTimeline() {
  const wrap = $("#tlWrap");
  const startDrag = (which, e) => { TL.drag = which; e.target.setPointerCapture?.(e.pointerId); e.preventDefault(); e.stopPropagation(); };
  $("#hIn").onpointerdown = e => startDrag("in", e);
  $("#hOut").onpointerdown = e => startDrag("out", e);
  wrap.onpointerdown = e => { if (!R.d || e.target.closest(".handle")) return; TL.drag = "seek"; wrap.setPointerCapture(e.pointerId); seekTo(tAt(e.clientX - wrap.getBoundingClientRect().left)); };
  wrap.onpointermove = e => {
    if (!TL.drag || !R.d) return;
    const t = tAt(e.clientX - wrap.getBoundingClientRect().left);
    if (TL.drag === "in") { setRange(Math.min(t, R.end - 1), R.end, false); seekTo(R.start, false); }
    else if (TL.drag === "out") { setRange(R.start, Math.max(t, R.start + 1), false); seekTo(R.end, false); }
    else seekTo(t);
  };
  const end = () => { if (TL.drag === "in" || TL.drag === "out") queueSave(); TL.drag = null; };
  wrap.onpointerup = end; wrap.onpointercancel = end;
  new ResizeObserver(drawTimeline).observe(wrap);
}
function seekTo(t, redraw = true) {
  const v = $("#srcVideo");
  if (v.readyState >= 1) v.currentTime = clamp(t, 0, v.duration || t);
  if (redraw) { $("#tcNow").textContent = fmt(t, 1); drawTimeline(); }
}
function togglePlay(fromStart = false) {
  if (R.mode !== "source") { const o = $("#outVideo"); o.paused ? o.play() : o.pause(); return; }
  const v = $("#srcVideo");
  if (!R.d || !v.src) return;
  if (!v.paused) { v.pause(); return; }
  if (fromStart || v.currentTime < R.start - 0.05 || v.currentTime >= R.end - 0.05) v.currentTime = R.start;
  R.playingSel = true;
  v.play().catch(() => {});
}
let lastWord = -1;
function tick() {
  const v = $("#srcVideo");
  if (R.d && S.view === "review" && R.mode === "source") {
    const t = v.currentTime;
    if (!v.paused) {
      if (R.playingSel && t >= R.end) { v.pause(); v.currentTime = R.end; }
      $("#tcNow").textContent = fmt(t, 1);
      drawTimeline();
    }
    const words = R.d.words;
    let idx = -1;
    if (!v.paused || TL.drag === "seek") {
      let lo = 0, hi = words.length - 1;
      while (lo <= hi) { const m = (lo + hi) >> 1; if (words[m].e < t) lo = m + 1; else if (words[m].s > t) hi = m - 1; else { idx = m; break; } }
    }
    if (idx !== lastWord) {
      const spans = $("#transcript").children;
      const old = $("#transcript span.now"); if (old) old.classList.remove("now");
      if (idx >= 0 && spans[idx]) {
        spans[idx].classList.add("now");
        const box = $("#transcript"), el = spans[idx];
        if (el.offsetTop < box.scrollTop + 20 || el.offsetTop > box.scrollTop + box.clientHeight - 50) box.scrollTop = el.offsetTop - box.clientHeight / 2;
      }
      lastWord = idx;
    }
  }
  requestAnimationFrame(tick);
}
function wireReview() {
  $("#clipList").onclick = e => {
    const x = e.target.closest("[data-clear]");
    if (x) return clearInterview(+x.dataset.clear);
    const b = e.target.closest("[data-cid]"); if (b) selectClip(+b.dataset.cid);
  };
  $("#modeSeg").onclick = e => { const b = e.target.closest("button"); if (b && !b.disabled) setMode(b.dataset.mode); };
  $("#framingSeg").onclick = e => { const b = e.target.closest("button"); if (b) setFraming(b.dataset.f); };
  ["iSpeaker", "iCaption", "iTags", "iHook", "iCard"].forEach(id => { $("#" + id).oninput = queueSave; });
  $("#iHookOn").onchange = async () => { await flushSave(); attempt(() => call("update_clip", R.cid, { show_hook: $("#iHookOn").checked ? 1 : -1 })); };
  $("#hookBtn").onclick = async () => {
    const b = $("#hookBtn"), id = R.cid; b.disabled = true; b.textContent = "Writing…";
    const h = await attempt(() => call("hook_options", id));
    b.disabled = false; b.textContent = "Suggest three";
    if (!h || R.cid !== id) return;
    $("#hookOpts").innerHTML = h.map(t => `<button class="hook-opt">${esc(t)}</button>`).join("");
    $("#hookOpts").hidden = false;
  };
  $("#hookOpts").onclick = async e => {
    const o = e.target.closest(".hook-opt"); if (!o) return;
    $("#iHook").value = o.textContent; $("#iHookOn").checked = true;
    $$("#hookOpts .hook-opt").forEach(x => x.classList.toggle("on", x === o));
    queueSave(); await flushSave();
    attempt(() => call("update_clip", R.cid, { show_hook: 1 }), "Opening text set");
  };
  $("#joinBtn").onclick = async () => {
    await flushSave();
    if (!confirm("Put Part 1 and Part 2 back together as one clip? If either part is already rendered, its video is deleted and you render the whole story again.")) return;
    const id = await attempt(() => call("unsplit_clip", R.cid), "Back to one clip");
    if (id) { R.d = null; await loadReview(); await selectClip(id); }
  };
  $("#splitBtn").onclick = async () => {
    await flushSave();
    const ids = await attempt(() => call("split_clip", R.cid));
    if (ids) { toast("Split into Part 1 and Part 2. Check where Part 1 stops."); R.d = null; await loadReview(); await selectClip(ids[0]); }
  };
  const dropPlayer = () => {      // let go of the file so Windows can replace it
    const o = $("#outVideo"); o.pause(); o.removeAttribute("src"); o.load(); delete o.dataset.url;
  };
  $("#previewBtn").onclick = async () => { await flushSave(); dropPlayer(); if (await attempt(() => call("preview_clip", R.cid))) toast("Making a 10-second preview. It opens here."); else renderFinished(); };
  const commitTime = which => {
    const t = parseTime($(which === "start" ? "#iStart" : "#iEnd").value);
    if (t === null) return syncTimes(true);
    which === "start" ? setRange(t, Math.max(R.end, t + 1)) : setRange(Math.min(R.start, t - 1), t);
    syncTimes(true);
  };
  $("#iStart").onchange = () => commitTime("start");
  $("#iEnd").onchange = () => commitTime("end");
  $$(".nudge button").forEach(b => b.onclick = e => {
    const [which, d] = b.dataset.n.split(",");
    const step = (e.shiftKey ? 0.1 : 0.5) * Math.sign(+d);
    which === "start" ? setRange(R.start + step, R.end) : setRange(R.start, R.end + step);
    syncTimes(true);
    seekTo(which === "start" ? R.start : R.end);
  });
  $("#snapBtn").onclick = async () => {
    const r = await attempt(() => call("snap", R.cid, R.start, R.end));
    if (r) { setRange(r[0], r[1]); syncTimes(true); }
  };
  $("#playSelBtn").onclick = () => { setMode("source"); $("#srcVideo").pause(); togglePlay(true); };
  $("#playBtn").onclick = () => togglePlay();
  $("#moreTranscript").onclick = () => R.cid && attempt(() => call("extend_transcript", R.cid));
  $("#transcript").onclick = e => {      // a click plays from that word; only the handles trim
    const el = e.target.closest("span[data-i]"); if (!el || !R.d) return;
    if (String(window.getSelection() || "").trim()) return;      // selecting text to copy
    setMode("source");
    seekTo(R.d.words[+el.dataset.i].s);
  };
  wireTranscriptHandles();
  const v = $("#srcVideo");
  v.onplay = v.onpause = () => { $("#playBtn .ico").dataset.ico = v.paused ? "play" : "pause"; paintIcons($("#playBtn")); if (v.paused) R.playingSel = false; };
  v.onerror = () => { if (R.d && R.d.source_url && !R.d.is_proxy) playerMessage("This file's format won't play in the built-in player. Rendering still works.", true); };
  v.onseeked = () => { $("#tcNow").textContent = fmt(v.currentTime, 1); drawTimeline(); };
  $("#toBinBtn").onclick = async () => { await flushSave(); const m = await attempt(() => call("bin_add", R.cid)); if (m) { toast(`In the 2K bin: record ${m}`); $("#toBinBtn").hidden = true; loadReview(true); } };
  $("#partSeg").onclick = async e => {
    const b = e.target.closest("button"); if (!b || !!b.dataset.each === R.d.own_match) return;
    await flushSave();
    const cid = R.cid, stale = await attempt(() => call("part_matches", cid, !!b.dataset.each));
    if (!stale) return;
    if (stale.length) toast(`Render Part ${stale.join(" and Part ")} again to use this.`);
    await selectClip(cid);
  };
  $("#partHint").onclick = async e => {
    if (!e.target.closest("#partChange")) return;
    const cid = R.cid, now = R.d.matchup;
    const next = prompt(`Who should Part ${R.d.part}'s 2K match be between?`, now.replace(/ vs anyone$/, ""));
    if (!next || !next.trim() || next.trim() === now) return;
    await flushSave();
    if (await attempt(() => call("bin_matchup", [cid], next.trim()))) await selectClip(cid);
  };
  $("#gpAuto").onclick = async () => { await flushSave(); const n = await attempt(() => call("auto_match", R.cid)); if (n) { R.d.gameplay_name = n; setFraming("split", false); R.framing = "split"; toast("Matched " + n); } };
  $("#gpChoose").onclick = async () => { await flushSave(); const n = await attempt(() => call("choose_gameplay", R.cid)); if (n) { R.d.gameplay_name = n; setFraming("split", false); } };
  $("#renderBtn").onclick = async () => {
    await flushSave();
    // Let go of the old render so Windows lets the new one replace it.
    const o = $("#outVideo"); o.pause(); o.removeAttribute("src"); o.load(); delete o.dataset.url;
    if (await attempt(() => call("render_clip", R.cid))) toast("Rendering. The finished clip opens here when it's done.");
    else renderFinished();
  };
  $("#approveBtn").onclick = async () => { await flushSave(); await attempt(() => call("set_clip_status", R.cid, "approved"), "Approved"); };
  $("#rejectBtn").onclick = async () => { await flushSave(); await attempt(() => call("set_clip_status", R.cid, "rejected")); };
  $("#renderApprovedBtn").onclick = () => attempt(() => call("render_approved"));
  $("#openOutBtn").onclick = () => attempt(() => call("open_clip_file", R.cid));
  $("#coverBtn").onclick = async () => {
    const c = await attempt(() => call("save_cover", R.cid, $("#outVideo").currentTime));
    if (c) { $("#coverNote").textContent = `Cover saved from ${fmt(c.t, 1)}: ${c.name}, next to the video.`; toast("Cover saved"); }
  };
  $("#copyCapBtn2").onclick = async () => { const t = await attempt(() => call("post_text", R.cid)); if (t) { await copy(t); toast("Caption copied"); } };
  wireTimeline();
  document.addEventListener("keydown", e => {
    if (S.view !== "review" || !R.d || !$("#modal").hidden) return;
    if (e.target.matches("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey) return;
    const v = $("#srcVideo"), k = e.key.toLowerCase();
    if (k === " ") { e.preventDefault(); togglePlay(); }
    else if (k === "i") { setRange(Math.min(v.currentTime, R.end - 1), R.end); syncTimes(true); }
    else if (k === "o") { setRange(R.start, Math.max(v.currentTime, R.start + 1)); syncTimes(true); }
    else if (k === "j" || k === "l") { v.pause(); seekTo(v.currentTime + (k === "j" ? -1 : 1) * (e.shiftKey ? 0.1 : 0.5)); }
  });
}

// ── LIBRARY ────────────────────────────────────────────────────────────────
async function loadLibrary() {
  const L = await attempt(() => call("library", S.lib));
  if (!L) return;
  const ab = L.ab;
  let stats = `<span><b>${L.banked}</b> banked</span><span><b>${L.runway_weeks}</b> weeks of runway at ${L.per_week} a week</span>`;
  if (ab.split.n && ab.plain.n) stats += `<span>Average views: <b>${ab.split.avg.toLocaleString()}</b> with 2K (${ab.split.n}), <b>${ab.plain.avg.toLocaleString()}</b> without (${ab.plain.n})</span>`;
  else stats += `<span>Import your TikTok stats to compare 2K against face-only</span>`;
  $("#libStats").innerHTML = stats;
  const empty = { to_post: "Nothing waiting. Rendered clips land here, ready to upload.", scheduled: "Nothing scheduled. Use Schedule on a rendered clip to give it the next posting slot.", posted: "Nothing posted yet. Mark clips as posted to keep a history and log their views.", all: "No rendered clips yet." }[S.lib];
  $("#libGrid").innerHTML = L.items.length ? L.items.map(c => {
    const sub = c.status === "scheduled" ? `${c.uploaded ? "On TikTok for" : "Slot:"} ${esc(c.scheduled_for)}` : c.status === "posted" ? `Posted ${esc((c.posted_at || "").slice(0, 10))}` : esc(c.interview);
    let actions = `<button class="btn sm" data-a="copy" data-id="${c.id}">Copy caption</button>`;
    if (c.status === "rendered") actions += `<button class="btn sm" data-a="schedule" data-id="${c.id}">Schedule</button>`;
    if (c.status === "scheduled" && !c.uploaded) actions += `<button class="btn sm" data-a="desk" data-id="${c.id}">Upload</button>`;
    if (c.status !== "posted") actions += `<button class="btn sm" data-a="posted" data-id="${c.id}">Mark posted</button>`;
    if (c.status !== "posted") actions += `<button class="btn sm danger" data-a="delete" data-id="${c.id}" title="Delete this clip's video and take it out of the Library">Delete</button>`;
    const views = c.status === "posted" ? `<div class="views-in"><input data-views="${c.id}" inputmode="numeric" placeholder="Views" value="${c.views || ""}"><span>views</span><button class="btn sm" data-a="unpost" data-id="${c.id}" title="Move back to To post">Undo</button></div>` : "";
    return `<article class="card"><div class="thumb" data-video="${esc(c.video)}" data-id="${c.id}" data-iv="${c.interview_id}"${c.source_gone ? ' data-gone="1"' : ""} style="${c.thumb ? `background-image:url('${c.thumb}')` : ""}" title="${c.source_gone ? "Hover to play. Click to open the video (its interview has been cleaned up, so it can't be re-cut in Review)." : "Hover to play. Click to open in Review."}">${c.missing ? '<div class="gone">The video file was moved or deleted</div>' : ""}<span class="lay">${c.framing === "split" ? "2K" : c.framing === "wide" ? "Wide" : "Face"}</span><span class="len">${fmt(c.length)}</span></div><div class="card-body"><div class="card-title" title="${esc(c.title)}">${esc(c.title)}</div><div class="card-sub">${sub}</div>${c.game_off ? `<div class="card-warn" title="Rendered before 2K matching got stricter. Open it in Review, pick another capture or switch to Face only, then Render clip. A scheduled clip keeps its slot.">2K doesn't match. Should be ${esc(c.game_off)}</div>` : ""}<div class="card-actions">${actions}</div>${views}</div></article>`;
  }).join("") : `<div class="empty">${empty}</div>`;
}
/** View counts out of a TikTok Studio export: shows what it found before saving any of it. */
async function importStats() {
  const d = await attempt(() => call("stats_open"));
  if (!d) return;
  const m = d.matches, box = $("#statsModal"), rest = (name, list) => list.length ? `<details><summary>${name}</summary><ul>${list.map(t => `<li>${esc(t || "(no caption)")}</li>`).join("")}</ul></details>` : "";
  $("#statsTitle").textContent = m.length ? `${plural(m.length, "clip")} found in ${d.file}` : "None of your clips are in this file";
  $("#statsHint").textContent = m.length ? "Untick anything that's matched to the wrong clip. Saved views never go down, so a file that only covers a few days is fine."
    : `It lists ${plural(d.rows, "video")}, but none match a clip marked as posted in Library.`;
  $("#statsList").innerHTML = m.map((x, i) => `<label class="stats-row"><input type="checkbox" data-i="${i}" ${x.sure ? "checked" : ""}><div><b>${esc(x.title)}</b><span>${x.sure ? "" : "Not sure about this one. "}On TikTok: ${esc(x.row_title || x.link)}</span></div><div class="stats-n"><b>${x.views.toLocaleString()} views</b><span>${x.was ? `was ${x.was.toLocaleString()}` : ""}${x.was && x.avg_watch ? ", " : ""}${x.avg_watch ? `watched ${Math.round(x.avg_watch)}s` : ""}</span></div></label>`).join("")
    + rest(`${plural(d.others.length, "video")} in the file that ${d.others.length === 1 ? "isn't" : "aren't"} a ShootClipper clip`, d.others)
    + rest(`${plural(d.missing.length, "posted clip")} not in the file`, d.missing);
  const picked = () => $$("#statsList input:checked").map(i => m[+i.dataset.i]);
  const count = () => { const n = picked().length; $("#statsOk").textContent = `Save ${plural(n, "view count")}`; $("#statsOk").disabled = !n; };
  $("#statsOk").hidden = !m.length;
  $("#statsCancel").textContent = m.length ? "Cancel" : "Close";
  $("#statsList").onchange = count;
  $("#statsCancel").onclick = () => { box.hidden = true; };
  $("#statsOk").onclick = async () => {
    const n = await attempt(() => call("stats_save", picked()));
    if (n) { box.hidden = true; toast(`Saved views for ${plural(n, "clip")}`); loadLibrary(); }
  };
  count();
  box.hidden = false;
}
function wireLibrary() {
  $("#statsBtn").onclick = importStats;
  document.addEventListener("keydown", e => { if (e.key === "Escape") { $("#statsModal").hidden = true; $("#wrongModal").hidden = true; } });
  $("#libSeg").onclick = e => { const b = e.target.closest("button"); if (!b) return; S.lib = b.dataset.w; $$("#libSeg button").forEach(x => x.classList.toggle("on", x === b)); loadLibrary(); };
  $("#openReadyBtn").onclick = () => attempt(() => call("open_folder", "ready"));
  const grid = $("#libGrid");
  grid.addEventListener("mouseover", e => {
    const t = e.target.closest(".thumb");
    if (!t || !t.dataset.video || $("video", t)) return;
    const v = document.createElement("video");
    v.src = t.dataset.video; v.muted = true; v.loop = true; v.playsInline = true; v.autoplay = true;
    t.prepend(v);
  });
  grid.addEventListener("mouseout", e => {
    const t = e.target.closest(".thumb");
    if (t && !t.contains(e.relatedTarget)) { const v = $("video", t); if (v) { v.pause(); v.remove(); } }
  });
  grid.onclick = async e => {
    const t = e.target.closest(".thumb");
    if (t && t.dataset.gone) { attempt(() => call("open_clip_file", +t.dataset.id)); return; }
    if (t) { R.cid = +t.dataset.id; R.d = null; show("review"); await selectClip(+t.dataset.id); if (R.d && R.d.output_url) setMode("finished"); return; }
    const b = e.target.closest("[data-a]"); if (!b) return;
    const id = +b.dataset.id, a = b.dataset.a;
    if (a === "copy") { const txt = await attempt(() => call("post_text", id)); if (txt) { await copy(txt); toast("Caption and hashtags copied"); } }
    else if (a === "schedule") { const slot = await attempt(() => call("schedule", id)); if (slot) { toast("Slotted for " + slot); loadLibrary(); } }
    else if (a === "desk") { D.id = id; show("post"); }
    else if (a === "posted") { await attempt(() => call("mark_posted", id), "Marked as posted"); loadLibrary(); }
    else if (a === "unpost") { await attempt(() => call("unpost", id)); loadLibrary(); }
    else if (a === "delete") {
      const title = b.closest(".card").querySelector(".card-title").textContent;
      if (!confirm(`Delete “${title}”? This removes its video for good.`)) return;
      const card = b.closest(".card");
      if (await attempt(() => call("delete_clip", id))) { card.remove(); toast("Clip deleted"); loadLibrary(); }
    }
  };
  grid.addEventListener("change", e => { const i = e.target.closest("[data-views]"); if (i) attempt(() => call("set_views", +i.dataset.views, i.value), "Views saved"); });
}

// ── 2K BIN ─────────────────────────────────────────────────────────────────
const B = { groups: [] };
async function loadBin() {
  const d = await attempt(() => call("bin_list"));
  if (!d) return;
  B.groups = d.groups;
  const n = d.groups.reduce((a, g) => a + g.clips.length, 0);
  $("#binIntro").textContent = n
    ? `${n} ${n === 1 ? "clip needs" : "clips need"} a 2K match before ${n === 1 ? "it renders" : "they render"}. Open OBS and the game, then record them one after another. Each recording is named and attached for you.`
    : "Clips that need a 2K match wait here, grouped by matchup.";
  $("#openGameBtn").hidden = !d.folder;
  const ready = d.groups.filter(g => g.capture_name).reduce((a, g) => a + g.clips.length, 0);
  B.toRecord = d.groups.filter(g => !g.capture_name).length;
  $("#sessionBtn").textContent = B.toRecord > 1 ? `Record all ${B.toRecord} matches` : "Record this match";
  $("#sessionBtn").hidden = !B.toRecord || !!B.session;
  $("#binReadyBtn").hidden = !ready || !!B.session;
  $("#binReadyBtn").classList.toggle("primary", !B.toRecord);
  $("#binReadyBtn").disabled = S.busy;
  $("#binReadyBtn").textContent = `Render ${ready} ready ${ready === 1 ? "clip" : "clips"}`;
  $("#binList").innerHTML = d.groups.length ? d.groups.map((g, gi) => {
    const ids = g.clips.map(c => c.id).join(",");
    const many = g.clips.length > 1;
    const cap = g.capture_name
      ? `<div class="bin-cap ok"><span class="dot"></span>Using <b>${esc(g.capture_name)}</b><button class="link" data-b="wrong" title="Take this recording off, or move it to the matchup it really is">Wrong one?</button></div>`
      : `<div class="bin-cap"><span class="dot"></span>No capture yet</div>`;
    const clips = g.clips.map(c => `<li><span class="bin-clip-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="bin-clip-meta">${esc(c.interview)}, ${fmt(c.length)}</span><button class="link" data-b="open" data-id="${c.id}">Review</button><button class="link" data-b="out" data-ids="${c.id}" title="Back to Review, out of the bin">Remove</button></li>`).join("");
    return `<article class="bin-card" data-g="${gi}">
      <header class="bin-head">
        <h3 class="bin-matchup" data-b="rename" data-ids="${ids}" title="Click to change who the match is between">${esc(g.matchup)}</h3>
        <span class="bin-count">${g.clips.length} ${many ? "clips" : "clip"}</span>
      </header>
      ${g.note ? `<p class="bin-need">${esc(g.note)}</p>` : ""}
      <p class="bin-need">Record at least <b>${fmt(g.need_seconds)}</b> of the match, ending on the winner screen. It plays at ${g.speed}x, so that covers the longest clip. Recording it yourself? Save it as <code>${esc(g.file_name)}</code> <button class="link" data-b="copyname" data-name="${esc(g.file_name)}">Copy name</button></p>
      ${cap}
      <div class="bin-rec" data-rec="${ids}" hidden></div>
      <ul class="bin-clips">${clips}</ul>
      <div class="bin-actions">
        <button class="btn rec" data-b="record" data-ids="${ids}" title="Start recording in OBS">${g.capture_name ? "Record again" : "Record in OBS"}</button>
        <button class="btn" data-b="attach" data-ids="${ids}">${g.capture_name ? "Attach a different file…" : "Attach a file…"}</button>
        <button class="btn primary" data-b="render" data-ids="${ids}" ${g.capture_name ? "" : "disabled"}>${many ? `Render ${g.clips.length} clips` : "Render clip"}</button>
        <button class="btn" data-b="plain" data-ids="${ids}" title="Skip the 2K footage and render the interview full screen">Render without 2K</button>
      </div>
    </article>`;
  }).join("") : `<div class="empty">Nothing waiting. When Make clips picks a clip and none of your captures match it, the clip waits here with the matchup to record. You can also send a clip here from Review.</div>`;
  $$("#binList [data-b=render], #binList [data-b=plain], #binList [data-b=attach]").forEach(b => { if (S.busy) b.disabled = true; });
  showRecording(B.rec);
}
/** A recording on the wrong matchup: move it to the right one, say who's in it, or just take it off. */
function wrongRecording(g) {
  const ids = g.clips.map(c => c.id), box = $("#wrongModal"), close = () => { box.hidden = true; };
  const others = B.groups.filter(x => x !== g && !x.capture_name);
  $("#wrongHint").innerHTML = `<b>${esc(g.capture_name)}</b> comes off ${esc(g.matchup)} and won't be matched to ${ids.length === 1 ? "that clip" : "those clips"} again. ${others.length ? "If it's really one of these, pick it and the file is renamed to match:" : "If you say who it really is, the file is renamed to match."}`;
  $("#wrongList").innerHTML = others.map((x, i) => `<button class="btn" data-i="${i}">${esc(x.matchup)}</button>`).join("");
  $("#wrongNames").value = "";
  const go = async (to, names, said) => {
    const name = await attempt(() => call("bin_unmatch", ids, to, names), said);
    if (name) { close(); loadBin(); }
  };
  $("#wrongList").onclick = e => { const b = e.target.closest("[data-i]"); if (b) { const x = others[+b.dataset.i]; go(x.clips.map(c => c.id), "", `Moved to ${x.matchup}`); } };
  $("#wrongForm").onsubmit = e => { e.preventDefault(); const t = $("#wrongNames").value.trim(); if (t) go(null, t, "Removed and renamed"); else $("#wrongNames").focus(); };
  $("#wrongOff").onclick = () => go(null, "", "Removed. The file is still in your 2K folder.");
  $("#wrongCancel").onclick = close;
  box.hidden = false;
}
/** The running OBS recording: a counter on its matchup, and in the bottom bar on every screen. */
function showRecording(rec) {
  B.rec = rec || null;
  $("#sbRec").hidden = !rec;
  const need = rec ? (rec.seconds >= rec.need ? "long enough, finish the match" : `${fmt(rec.need)} needed`) : "";
  if (rec) $("#sbRec").textContent = `● Recording ${rec.matchup}, ${fmt(rec.seconds)}. Stop`;
  $$("#binList [data-rec]").forEach(el => {
    const mine = !!rec && el.dataset.rec.split(",").some(i => rec.ids.includes(+i));
    el.hidden = !mine;
    if (mine) {
      if (!el.firstChild) el.innerHTML = `<span class="rec-dot"></span><b></b><span class="rec-need"></span><button class="btn sm" data-b="stoprec">Stop recording</button>`;
      el.querySelector("b").textContent = fmt(rec.seconds);
      el.querySelector(".rec-need").textContent = need;
      el.querySelector(".rec-need").classList.toggle("ok", rec.seconds >= rec.need);
    }
  });
  $$("#binList [data-b=record]").forEach(b => { b.disabled = !!rec || !!(B.session && B.session.on); });
}
/** The recording session. It's rebuilt only when something changes, so its buttons hold still
    while the clock runs. */
function showSession(s) {
  const was = B.session;
  B.session = s || null;
  if (!!was !== !!s && S.view === "bin") loadBin();
  const box = $("#sessionPanel");
  box.hidden = !s;
  if (!s) { B.sessionLook = ""; return; }
  const live = s.recording !== null, cur = s.current;
  const look = JSON.stringify({ ...s, recording: live });
  if (look !== B.sessionLook) {
    B.sessionLook = look;
    const done = s.done.length ? `<ul class="session-done">${s.done.map(d => `<li class="${d.error || d.short ? "bad" : ""}"><span>${esc(d.matchup)}</span><span>${d.error ? "not attached" : fmt(d.seconds) + (d.short ? ", too short" : "")}</span></li>`).join("")}</ul>` : "";
    const note = s.note ? `<p class="session-note ${s.wrong ? "wrong" : ""}">${esc(s.note)}</p>` : "";
    const btn = (k, label, kind = "", off = false) => `<button class="btn ${kind}" data-s="${k}" ${off ? "disabled" : ""}>${label}</button>`;
    const good = s.done.filter(d => !d.error).length;
    if (s.over || !cur) {
      box.innerHTML = `<h3>${good ? `${plural(good, "match", "matches")} recorded` : "Recording session ended"}</h3>${note}${done}
        <div class="session-foot">${good ? btn("render", "Render the clips that are ready", "primary", S.busy || s.saving) : ""}${s.on && s.done.length ? btn("redo", "Redo last") : ""}${btn(s.on ? "finish" : "close", s.on ? "Finish" : "Close")}</div>`;
    } else {
      const clips = cur.clips.length === 1 ? `For “${esc(cur.clips[0])}”.` : `For ${cur.clips.length} clips.`;
      box.innerHTML = `<div class="session-now"><div><h3>${esc(cur.matchup)}</h3><p>${clips} Finish on the winner screen. ${esc(cur.note)}</p>${note}</div>
        <div class="session-clock ${live ? "live" : ""}"><b></b><span></span></div></div>
        <div class="session-meter"><i></i></div>
        <p>${s.next ? `Then ${esc(s.next.matchup)}${s.left > 1 ? ` and ${s.left - 1} more` : ""}. ` : "This is the last one. "}A start/stop recording hotkey in OBS works here too, so you can stay in the game.</p>
        <div class="session-foot">${live ? btn("stop", "Stop, save and go on", "primary") : btn("record", "Record", "primary")}${btn("skip", "Skip this one", "", live)}${s.done.length ? btn("redo", "Redo last", "", live) : ""}${btn("end", live ? "Save and end session" : "End session")}</div>${done}`;
    }
  }
  if (cur && !s.over) {
    const n = live ? s.recording : 0, enough = n >= cur.need, clock = $(".session-clock", box), bar = $(".session-meter i", box);
    $("b", clock).textContent = fmt(n);
    $("span", clock).textContent = enough ? "long enough, finish the match" : `of at least ${fmt(cur.need)}`;
    clock.classList.toggle("ok", enough); bar.classList.toggle("ok", enough);
    bar.style.width = `${Math.min(100, n / cur.need * 100)}%`;
  }
}
async function stopRecording() {
  if (await attempt(() => call("obs_stop"))) toast("Stopping. The recording is attached in a moment.");
}
function wireBin() {
  $("#binReadyBtn").onclick = () => attempt(() => call("bin_render_ready"));
  $("#sbRec").onclick = stopRecording;
  $("#sessionBtn").onclick = async e => { const b = e.currentTarget; b.disabled = true; await startSession(); b.disabled = false; };
  $("#sessionPanel").onclick = async e => {
    const b = e.target.closest("[data-s]"); if (!b) return;
    const k = b.dataset.s;
    b.disabled = true;
    if (k === "render") { if (await attempt(() => call("bin_render_ready")) && B.session && B.session.on) await attempt(() => call("session_press", "end")); }
    else if (k === "finish") { await attempt(() => call("session_press", "end")); }
    else await attempt(() => call("session_press", k));
    B.sessionLook = "";
    poll();
  };
  $("#openGameBtn").onclick = () => attempt(() => call("open_folder", "game"));
  $("#binList").onclick = async e => {
    const b = e.target.closest("[data-b]");
    if (!b) return;
    const ids = (b.dataset.ids || "").split(",").filter(Boolean).map(Number);
    const a = b.dataset.b;
    if (a === "record") {
      b.disabled = true;
      const m = await attempt(() => call("obs_record", ids));
      if (m) { toast(`OBS is recording ${m}`); poll(); } else b.disabled = false;
    }
    else if (a === "stoprec") stopRecording();
    else if (a === "attach") { const n = await attempt(() => call("bin_attach", ids)); if (n) toast(`Attaching ${n}…`); }
    else if (a === "render") attempt(() => call("bin_render", ids, true));
    else if (a === "plain") { if (confirm("Render without 2K footage? The interview fills the whole frame.")) attempt(() => call("bin_render", ids, false)); }
    else if (a === "wrong") wrongRecording(B.groups[+b.closest("[data-g]").dataset.g]);
    else if (a === "out") { await attempt(() => call("bin_remove", ids), "Back in Review"); loadBin(); }
    else if (a === "copyname") { await copy(b.dataset.name); toast("File name copied"); }
    else if (a === "open") { R.cid = +b.dataset.id; R.d = null; show("review"); await selectClip(+b.dataset.id); }
    else if (a === "rename") {
      const now = b.textContent;
      const next = prompt("Who should the 2K match be between?", now.replace(/ vs anyone$/, ""));
      if (next && next.trim() && next.trim() !== now) { const label = await attempt(() => call("bin_matchup", ids, next.trim())); if (label) loadBin(); }
    }
  };
}

// ── POSTING DESK ───────────────────────────────────────────────────────────
const D = { d: null, id: null, checks: {}, running: {} };
const allDesk = () => (D.d ? [...D.d.scheduled, ...D.d.waiting] : []);
async function loadDesk() {
  const d = await attempt(() => call("desk"));
  if (!d) return;
  D.d = d;
  const todo = d.scheduled.filter(c => !c.uploaded);
  if (!allDesk().some(c => c.id === D.id)) D.id = (todo[0] || d.waiting[0] || d.scheduled[0] || {}).id || null;
  renderDeskList();
  // A background job finishing refreshes this screen; don't take a caption away mid-sentence.
  const typing = $("#deskMain").contains(document.activeElement) && document.activeElement.matches("textarea, input");
  if (!(typing && D.shown === D.id)) renderDeskMain();
  (async () => { for (const c of todo) { if (S.view !== "post") return; await deskCheck(c.id); } })();   // one at a time
}
function deskCheckChip(id) {
  const c = D.checks[id];
  if (!c) return D.running[id] ? '<span class="chip">checking</span>' : "";
  const real = c.filter(x => x.level !== "note");
  if (!real.length) return '<span class="chip ok">ready</span>';
  return `<span class="chip ${real.some(x => x.level === "bad") ? "hot" : "warn"}">${real.length} to check</span>`;
}
function renderDeskList() {
  const d = D.d, todo = d.scheduled.filter(c => !c.uploaded), done = d.scheduled.filter(c => c.uploaded);
  const row = c => `<button class="desk-row ${c.id === D.id ? "on" : ""}" data-id="${c.id}"><span class="desk-thumb" style="${c.thumb ? `background-image:url('${c.thumb}')` : ""}"></span><span class="desk-info"><span class="desk-title">${esc(c.title)}</span><span class="desk-sub">${c.uploaded ? "On TikTok for " : ""}${esc(c.slot || c.interview)}</span></span>${c.uploaded ? '<span class="chip ok">uploaded</span>' : deskCheckChip(c.id)}</button>`;
  const part = (name, list) => list.length ? `<h3 class="desk-h">${name}</h3>${list.map(row).join("")}` : "";
  $("#deskList").innerHTML = part("To upload", todo) + part("Already on TikTok", done) + part("Finished, no time yet", d.waiting)
    || '<div class="empty">No finished clips. Rendered clips show up here, ready to upload.</div>';
  const n = Math.min(d.open_slots, d.waiting.length);
  $("#deskFill").hidden = !n;
  $("#deskFill").textContent = `Fill ${n} open ${n === 1 ? "slot" : "slots"}`;
}
function deskFindings(c) {
  const f = D.checks[c.id];
  if (!f) return `<p class="desk-ok muted">${D.running[c.id] ? "Checking the video…" : ""}</p>`;
  if (!f.length) return '<p class="desk-ok">Checked: picture, sound, length, 2K match and spelling all look fine.</p>';
  return `<ul class="desk-find">${f.map((x, i) => `<li class="${x.level}"><span>${esc(x.text)}</span>${x.where === "post caption" ? `<button class="btn sm" data-k="fix" data-i="${i}">Fix</button>` : x.where ? '<button class="btn sm" data-k="review">Open in Review</button>' : ""}</li>`).join("")}</ul>`;
}
function renderDeskMain() {
  const c = allDesk().find(x => x.id === D.id);
  if (!c) { $("#deskMain").innerHTML = '<div class="empty">Pick a clip on the left to upload it.</div>'; return; }
  const sched = c.status === "scheduled";
  const notes = [];
  if (sched && !c.uploaded && c.late) notes.push("This time has passed. Pick a new one, or post it now.");
  if (sched && !c.uploaded && c.far) notes.push("This is more than 10 days out, which TikTok's scheduler may not allow yet.");
  const left = D.d.scheduled.filter(x => !x.uploaded).length;
  D.shown = c.id;
  $("#deskMain").innerHTML = `
    <video id="deskVideo" src="${esc(c.video)}" controls preload="metadata" playsinline></video>
    <div class="desk-steps">
      <h2 class="desk-name">${esc(c.title)}</h2>
      ${deskFindings(c)}
      ${notes.map(n => `<p class="desk-note">${esc(n)}</p>`).join("")}
      <ol class="desk-do">
        <li><span class="lbl">Open TikTok's upload page</span><span class="ctl"><button class="btn" data-k="open">Open TikTok</button></span></li>
        <li><span class="lbl">Choose the video</span><span class="ctl"><button class="btn" data-k="path">Copy file path</button><button class="btn" data-k="show">Show file</button></span><span class="hint">Click Select video on TikTok, paste the path into File name and press Enter. Or drag the file in.</span></li>
        <li><span class="lbl">Caption</span><span class="ctl"><button class="btn" data-k="copy">Copy caption</button></span><textarea id="deskCap" rows="4" aria-label="Post caption">${esc(c.caption)}</textarea><input id="deskTags" aria-label="Hashtags" value="${esc(c.hashtags)}"></li>
        ${sched ? `<li><span class="lbl">Schedule it for</span><span class="ctl"><b class="desk-when">${esc(c.slot)}</b></span><span class="ctl"><input type="datetime-local" id="deskWhen" value="${esc(c.at)}"><button class="btn" data-k="move">Change time</button></span></li>` : ""}
      </ol>
      <div class="desk-foot">
        ${!sched ? '<button class="btn primary" data-k="now">Posted it now</button><button class="btn" data-k="slot">Give it the next slot</button>'
          : c.uploaded ? '<button class="btn" data-k="undo">Not uploaded after all</button>'
          : `<button class="btn primary" data-k="done">${left > 1 ? "Scheduled on TikTok, next clip" : "Scheduled on TikTok"}</button><button class="btn" data-k="now">Posted it now instead</button><button class="btn" data-k="unslot">Take off the schedule</button>`}
      </div>
    </div>`;
  deskCheck(c.id);
}
async function deskCheck(id, force) {
  if (D.running[id] || (D.checks[id] && !force)) return;
  D.running[id] = true;
  let found = null;
  try { found = await call("final_check", id, !!force); } catch (e) { found = [{ level: "note", text: `Couldn't check this one: ${e.message || e}` }]; }
  D.running[id] = false;
  D.checks[id] = found;
  if (S.view !== "post" || !D.d) return;
  renderDeskList();
  if (id === D.id) {
    const box = $("#deskMain .desk-ok, #deskMain .desk-find"), c = allDesk().find(x => x.id === id);
    if (box && c) box.outerHTML = deskFindings(c);
  }
}
async function saveDeskCaption() {
  const c = allDesk().find(x => x.id === D.id);
  if (!c || !$("#deskCap")) return;
  const caption = $("#deskCap").value, hashtags = $("#deskTags").value;
  if (caption === c.caption && hashtags === c.hashtags) return;
  if (await attempt(() => call("update_clip", c.id, { caption, hashtags }))) {
    c.caption = caption; c.hashtags = hashtags;
    delete D.checks[c.id];
    deskCheck(c.id);
  }
}
function wireDesk() {
  $("#deskFill").onclick = async () => { const n = await attempt(() => call("desk_fill")); if (n) { toast(`${n} ${n === 1 ? "clip has" : "clips have"} a time this week`); D.id = null; loadDesk(); } };
  $("#deskList").onclick = async e => { const b = e.target.closest("[data-id]"); if (!b) return; await saveDeskCaption(); D.id = +b.dataset.id; renderDeskList(); renderDeskMain(); };
  $("#deskMain").addEventListener("change", e => { if (e.target.id === "deskCap" || e.target.id === "deskTags") saveDeskCaption(); });
  $("#deskMain").onclick = async e => {
    const b = e.target.closest("[data-k]"); if (!b) return;
    const k = b.dataset.k, id = D.id, c = allDesk().find(x => x.id === id);
    const next = async () => { D.id = null; await loadDesk(); };
    if (k === "open") attempt(() => call("open_url", "https://www.tiktok.com/tiktokstudio/upload"));
    else if (k === "path") { await copy(c.path); toast("File path copied"); }
    else if (k === "show") attempt(() => call("show_file", id));
    else if (k === "copy") { await saveDeskCaption(); const t = await attempt(() => call("post_text", id)); if (t) { await copy(t); toast("Caption and hashtags copied"); } }
    else if (k === "move") { const s = await attempt(() => call("desk_move", id, $("#deskWhen").value)); if (s) { toast("Moved to " + s); loadDesk(); } }
    else if (k === "slot") { const s = await attempt(() => call("schedule", id)); if (s) { toast("Slotted for " + s); loadDesk(); } }
    else if (k === "done") { if (await attempt(() => call("desk_uploaded", id, true))) { toast(`Marked as uploaded. It counts as posted after ${c.slot}.`); next(); } }
    else if (k === "undo") { if (await attempt(() => call("desk_uploaded", id, false))) loadDesk(); }
    else if (k === "unslot") { if (await attempt(() => call("desk_unschedule", id))) next(); }
    else if (k === "now") { if (await attempt(() => call("mark_posted", id), "Marked as posted")) next(); }
    else if (k === "review") { R.cid = id; R.d = null; show("review"); await selectClip(id); }
    else if (k === "fix") {
      const f = D.checks[id][+b.dataset.i];
      if (await attempt(() => call("fix_caption", id, f.wrong, f.right), "Caption fixed")) { delete D.checks[id]; loadDesk(); }
    }
  };
}

// ── SETTINGS ───────────────────────────────────────────────────────────────
const SETTINGS = [
  ["Claude", [
    { custom: "key" },
    { key: "analysis_mode", label: "Analysis", type: "select", options: [["api", "API (automatic)"], ["paste", "Paste into my Project (free)"]], hint: "API costs a few dollars a month at most. Paste mode is free but you queue links yourself." },
    { key: "model", label: "Model", type: "select", options: "models", hint: "Sonnet is the best value. Opus picks slightly better clips at about twice the cost. “Newest” moves to a new version when Anthropic releases one at the same level; a bigger jump (6.0, say) waits for an app update." },
    { key: "news_refresh_days", label: "Check the news every", type: "number", unit: "days" },
    { custom: "paste_news" },
    { custom: "spend" },
    { key: "learn_from_views", label: "Learn from my views", type: "bool", hint: "Once about eight posted clips have view counts, Claude sees which did well and badly when it picks new clips." },
  ]],
  ["Make clips", [
    { key: "pick_mode", label: "Choosing interviews", type: "select", options: [["ask", "Show me what it found, I pick"], ["auto", "Pick the best one automatically"]], hint: "Queued interviews always go first. The daily run always picks automatically." },
    { key: "minute_rule", label: "Keep clips over a minute", type: "bool", hint: "TikTok's Creator Rewards only pays on videos over a minute. Claude aims for 62 seconds or more, Review flags anything shorter, and Make clips won't render a short one on its own. The context card and cold open count toward the length." },
    { key: "old_school_share", label: "Old-school interviews", type: "select", options: [["third", "About a third of finds"], ["half", "About half of finds"], ["most", "About two thirds of finds"]], hint: "Shoots and sit-downs from 10 to 20 years ago, searched by name from the Old-school names list. The rest are recent podcasts tied to the news. No show gets more than two spots in a batch." },
    { key: "auto_clips", label: "Clips per interview", type: "number", hint: "How many Make clips renders from each interview." },
    { key: "auto_min_rating", label: "Lowest rating to render", type: "number", unit: "of 5", hint: "If nothing rates this high, the single best clip is rendered." },
    { key: "proofread_captions", label: "Proofread captions", type: "bool", hint: "Before rendering, Claude checks the clip's captions for misheard names and fixes them. Well under a cent per clip." },
    { key: "cold_open", label: "Cold open", type: "bool", hint: "Starts each clip with a two-second flash of its best moment, then plays the story from the top. Applies to clips picked from now on." },
    { key: "open_folder_when_done", label: "Open the folder when done", type: "bool" },
    { custom: "autopilot" },
  ]],
  ["2K footage", [
    { key: "gameplay_dir", label: "2K captures folder", type: "folder", hint: "Name captures after the matchup, like “Ventura vs Hogan.mp4”, or keep a folder per wrestler." },
    { key: "part_matches", label: "2K for two-part clips", type: "select", options: [["one", "One match across both parts"], ["each", "A match for each part"]], hint: "How new two-part clips start out. You can switch any story in Review." },
    { key: "no_2k_match", label: "When no capture matches", type: "select", options: [["bin", "Wait in the 2K bin for me to record it"], ["face", "Render without 2K"]], hint: "Applies to clips Make clips picks when the layout calls for 2K." },
    { key: "gameplay_speed", label: "2K speed", type: "number", unit: "x", step: "0.05", hint: "Every capture plays at this speed. The match is timed so the finish lands as the clip ends." },
    { key: "framing_mode", label: "Layout for Make clips", type: "select", options: [["split when matched", "2K on top when a capture matches"], ["alternate", "Alternate, to compare views"], ["face only", "Face only"]] },
    { key: "find_match_end", label: "Find the finish", type: "bool", hint: "Claude looks at the end of each capture once and finds the winner screen, so captures don't need trimming." },
    { key: "speaker_tracking", label: "Follow the speaker", type: "bool", hint: "On shots with two or more people, the interview crop cuts to whoever is talking." },
    { key: "interview_zoom", label: "Interview zoom", type: "number", step: "0.05", unit: "x", hint: "How tight the interview panel is under the 2K. 1.35 matches your edits." },
    { custom: "obs" },
  ]],
  ["Captions and look", [
    { key: "caption_style", label: "Caption style", type: "select", options: [["seam", "Three words, current one yellow"], ["single", "One big word at a time"]] },
    { key: "caption_size", label: "Caption size", type: "number", hint: "116 matches the caption size in your CapCut exports." },
    { key: "font", label: "Caption font", type: "text", hint: "Poppins Black ships with the app. Any installed font works, such as Komika Axis." },
    { key: "font_italic", label: "Italic captions", type: "bool" },
    { key: "name_plate", label: "Name plate", type: "bool", hint: "Speaker and source slide in for the first few seconds." },
    { key: "hook_text", label: "Hook text", type: "bool", hint: "A headline over the top panel." },
    { key: "context_cards", label: "Context card", type: "bool", hint: "A short setup card before the clip starts." },
    { key: "mask_swears", label: "Mask swears in captions", type: "bool", hint: "Shown as F*CK. Audio is untouched." },
    { key: "handle", label: "Channel handle", type: "text", hint: "Printed in the bar that covers source watermarks in face-only clips." },
  ]],
  ["Rendering and transcription", [
    { key: "video_encoder", label: "Video encoding", type: "select", options: [["auto", "Graphics card when it works"], ["cpu", "Processor only"]], hint: "Checking your graphics card…" },
    { key: "transcribe_mode", label: "Transcribe", type: "select", options: [["stories", "Only the story sections (much faster)"], ["full", "The whole interview"]], hint: "Story sections come from a quick read of YouTube's captions before the download. Files you add yourself, and videos without captions, are always transcribed in full." },
    { key: "whisper_model", label: "Whisper model", type: "select", options: [["auto", "Automatic"], ["small", "small"], ["medium", "medium"], ["large-v3-turbo", "large-v3-turbo"], ["base", "base"]], hint: "Automatic uses large-v3-turbo with an NVIDIA GPU, and small on CPU." },
    { key: "device", label: "Run on", type: "select", options: [["auto", "Automatic"], ["cuda", "NVIDIA GPU"], ["cpu", "CPU"]] },
    { custom: "wordlists" },
  ]],
  ["Posting and files", [
    { key: "post_days", label: "Posting days", type: "days" },
    { key: "post_time", label: "Posting time", type: "text", hint: "24-hour, like 19:30. Used for the slots in Library and Post." },
    { key: "posting_reminders", label: "Posting reminders", type: "bool", hint: "A Windows notification when a scheduled clip's time arrives, whether or not Shoot Clipper is open. The PC has to be on." },
    { key: "workspace", label: "Workspace folder", type: "folder", hint: "Downloads, transcripts and finished clips live here." },
    { key: "youtube_signin", label: "YouTube sign-in", type: "select", options: [["", "Off"], ["file", "A cookies.txt file (most reliable)"], ["firefox", "Firefox"], ["chrome", "Chrome"], ["edge", "Edge"], ["brave", "Brave"]], hint: "Only used when YouTube says “Sign in to confirm you're not a bot”. Chrome, Edge and Brave lock their cookies on Windows, so they usually can't be read; Firefox or a cookies.txt file work. YouTube can flag accounts used for downloading, so a spare Google account is safest." },
    { custom: "cookies" },
    { custom: "files" },
    { custom: "backup" },
  ]],
  ["Storage", [
    { custom: "storage" },
    { key: "cleanup_downloads_days", label: "Delete interview videos", type: "select", options: [["0", "Never"], ["3", "3 days after clips are made"], ["7", "A week after clips are made"], ["14", "2 weeks after clips are made"], ["30", "A month after clips are made"]], hint: "Checked when the app opens and after each Make clips. Transcripts stay, and a video downloads again by itself if you re-render one of its clips." },
    { key: "cleanup_clips_days", label: "Delete finished clips", type: "select", options: [["0", "Never"], ["14", "2 weeks after posting"], ["30", "A month after posting"], ["60", "2 months after posting"], ["90", "3 months after posting"]], hint: "Clips you haven't posted are never deleted. Posted clips keep their view counts in History." },
  ]],
  ["Updates", [
    { custom: "update" },
  ]],
  ["Appearance", [
    { key: "theme", label: "Theme", type: "select", options: [["system", "Match Windows"], ["light", "Light"], ["dark", "Dark"]] },
  ]],
];
function gb(b) { return b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`; }
async function loadStorage() {
  const u = await attempt(() => call("storage"));
  const el = $("#storageUse");
  if (!u || !el) return;
  el.textContent = `Interview videos ${gb(u.downloads)} (${u.n_downloads}), finished clips ${gb(u.clips)} (${u.n_clips})`;
}
async function loadSpend() {
  const u = await attempt(() => call("spend"));
  const el = $("#spendUse");
  if (!u || !el) return;
  el.textContent = `$${u.total.toFixed(2)} in ${u.month} (${u.calls} ${u.calls === 1 ? "request" : "requests"}); $${u.last_total.toFixed(2)} in ${u.last_month}`;
  if (u.by_kind.length) $("#spendHint").textContent = `${u.month}: ` + u.by_kind.map(k => `${k.kind} $${k.cost.toFixed(2)}`).join(", ") + ". Billing at platform.claude.com is the final word.";
}
async function loadEncoder() {
  const sel = document.querySelector('select[data-key="video_encoder"]');
  const hint = sel && sel.closest(".set-row").querySelector(".hint");
  if (!hint) return;
  const info = await attempt(() => call("encoder_info"));
  if (info) hint.textContent = info + " The graphics card renders several times faster; if it ever fails, that render is redone on the processor.";
}
async function loadSettings() {
  const st = await attempt(() => call("get_state"));
  if (!st) return;
  S.st = st;
  const cfg = st.cfg;
  const row = f => {
    if (f.custom === "obs") return `<div class="set-row"><span class="lbl">OBS password</span><span class="ctl"><input id="obsInput" type="password" placeholder="Read from OBS by itself" autocomplete="off"><button class="btn" id="obsSave">Save</button></span><span class="hint">Only needed if Record in OBS says the password was wrong. Find it in OBS under Tools > WebSocket Server Settings > Show Connect Info. Saved in Windows, not in the app's files.</span></div>`;
    if (f.custom === "key") return `<div class="set-row"><span class="lbl">API key</span><span class="ctl"><input id="keyInput" type="password" placeholder="${st.has_key ? "A key is saved. Paste to replace it" : "sk-ant-…"}" autocomplete="off"><button class="btn" id="keySave">Save</button></span><span class="hint">${st.has_key ? "Saved in Windows Credential Manager." : "Create one at platform.claude.com and add a few dollars of credit."}</span></div>`;
    if (f.custom === "paste_news") return `<div class="set-row span"><span class="lbl">Paste mode news</span><span class="ctl"><button class="btn" id="newsCopy">Copy news request</button><button class="btn" id="newsPaste">Paste news reply</button></span></div>`;
    if (f.custom === "autopilot") return `<div class="set-row"><span class="lbl">Daily run</span><span class="ctl"><input id="autoTime" value="16:00" style="width:70px"><button class="btn" id="autoOn">Turn on</button><button class="btn" id="autoOff">Turn off</button></span><span class="hint">Runs Make clips at this time every day, so clips are waiting when you get home. The PC has to be on.</span></div>`;
    if (f.custom === "wordlists") return `<div class="set-row span"><span class="lbl">Name spelling</span><span class="ctl"><button class="btn" data-file="names">Edit names and nicknames</button><button class="btn" data-file="fixes">Edit auto-corrections</button></span></div>`;
    if (f.custom === "update") return st.installed
      ? `<div class="set-row"><span class="lbl">Version</span><span class="ctl"><span>${esc(st.version || "unknown")}</span><button class="btn" id="checkUpdate">Check for updates</button></span><span class="hint">Shoot Clipper checks when it opens and shows Update in the bottom bar when there's a new version. Settings, your library and your lists carry over.</span></div>`
      : `<div class="set-row"><span class="lbl">Version</span><span class="ctl"><span>${esc(st.version || "unknown")}</span><button class="btn" id="installUpdate">Install update…</button></span><span class="hint">Pick the ShootClipper.zip you downloaded. Settings, your library and your lists stay as they are; the app restarts when it's done.</span></div>`;
    if (f.custom === "spend") return `<div class="set-row"><span class="lbl">Spent on Claude</span><span class="ctl"><span id="spendUse">Adding it up…</span></span><span class="hint" id="spendHint">Counted from this version on. Billing at platform.claude.com is the final word.</span></div>`;
    if (f.custom === "storage") return `<div class="set-row span"><span class="lbl">Space used</span><span class="ctl"><span id="storageUse" class="nowrap">Measuring…</span><button class="btn" id="cleanNow" title="Apply the rules below now. Old files are also cleaned when the app opens and after each Make clips.">Clean up now</button><button class="btn" id="openWs">Open folder</button></span></div>`;
    if (f.custom === "cookies") {
      const file = cfg.youtube_cookies_file || "";
      return `<div class="set-row span"><span class="lbl">Cookies file</span><span class="ctl"><span class="cookie-file" title="${esc(file)}">${file ? esc(file.split(/[\\/]/).pop()) : "None chosen"}</span><button class="btn" id="chooseCookies">Choose cookies.txt…</button></span><span class="hint">In a browser signed in to YouTube, install the “Get cookies.txt LOCALLY” extension, open youtube.com, export, and pick the file here. Export again if downloads start failing; the sign-in in it expires.</span></div>`;
    }
    if (f.custom === "backup") return `<div class="set-row span"><span class="lbl">Backup</span><span class="ctl"><button class="btn" id="backupNow">Back up now…</button><button class="btn" id="restoreBackup">Restore from a backup…</button><button class="btn" id="openBackups">Open backups folder</button></span><span class="hint">Saves your settings, lists and clip history in one file (videos aren't included, and the API key stays in Windows). A copy is also made every week in the backups folder. Restoring keeps a copy of what you had first.</span></div>`;
    if (f.custom === "files") return `<div class="set-row span"><span class="lbl">Lists and logs</span><span class="ctl"><button class="btn" data-file="sources">Source presets</button><button class="btn" data-file="channels">Preferred channels</button><button class="btn" data-file="old_school">Old-school names</button><button class="btn" data-file="blocked">Blocked channels</button><button class="btn" data-file="log">Open app log</button><button class="btn" id="copyLog" title="Copies the recent log and version details, ready to paste when something goes wrong">Copy log for support</button><button class="btn" id="openData">Open data folder</button></span></div>`;
    const v = cfg[f.key];
    let ctl = "";
    if (f.type === "bool") ctl = `<input type="checkbox" class="switch" data-key="${f.key}" ${v ? "checked" : ""}>`;
    else if (f.type === "select") {
      const opts = f.options === "models" ? st.models : f.options;
      ctl = `<select data-key="${f.key}">${opts.map(([val, lab]) => `<option value="${esc(val)}" ${String(v) === val ? "selected" : ""}>${esc(lab)}</option>`).join("")}</select>`;
    } else if (f.type === "number") ctl = `<input type="number" step="${f.step || 1}" data-key="${f.key}" value="${esc(v)}" style="width:90px">${f.unit ? `<span class="hint">${f.unit}</span>` : ""}`;
    else if (f.type === "folder") ctl = `<input data-key="${f.key}" value="${esc(v)}" placeholder="Not set"><button class="btn" data-browse="${f.key}">Browse</button>`;
    else if (f.type === "days") ctl = `<span class="days" data-days>${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d, i) => `<button data-d="${i}" class="${(v || []).includes(i) ? "on" : ""}">${d[0]}</button>`).join("")}</span>`;
    else ctl = `<input data-key="${f.key}" value="${esc(v)}">`;
    return `<div class="set-row"><span class="lbl">${f.label}</span><span class="ctl">${ctl}</span><span class="hint">${f.hint || ""}</span></div>`;
  };
  $("#settingsBody").innerHTML = SETTINGS.map(([title, fields]) => `<section class="panel set-group"><header class="ph"><h2>${title}</h2></header><div class="set-rows">${fields.map(row).join("")}</div></section>`).join("");
  loadStorage();
  loadSpend();
  loadEncoder();
}
async function saveSetting(key, value) {
  const cfg = await attempt(() => call("save_settings", { [key]: value }), "Saved");
  if (!cfg) return loadSettings();
  S.st.cfg = cfg;
  if (key === "theme") applyTheme(value);
}
function wireSettings() {
  const body = $("#settingsBody");
  body.addEventListener("change", e => {
    const el = e.target.closest("[data-key]"); if (!el) return;
    if (el.dataset.key === "posting_reminders") {
      return call("reminders", el.checked).then(toast).catch(err => { el.checked = !el.checked; toast(err.message || String(err)); });
    }
    saveSetting(el.dataset.key, el.type === "checkbox" ? el.checked : el.value);
  });
  body.addEventListener("click", async e => {
    const t = e.target;
    const day = t.closest("[data-d]");
    if (day) { day.classList.toggle("on"); return saveSetting("post_days", $$("[data-days] .on", body).map(b => +b.dataset.d)); }
    const br = t.closest("[data-browse]");
    if (br) { const p = await attempt(() => call("choose_folder", br.dataset.browse)); if (p) { $(`[data-key="${br.dataset.browse}"]`, body).value = p; saveSetting(br.dataset.browse, p); } return; }
    const f = t.closest("[data-file]");
    if (f) return attempt(() => call("edit_data_file", f.dataset.file));
    if (t.id === "cleanNow") { await attempt(() => call("cleanup_now")); setTimeout(loadStorage, 1500); return; }
    if (t.id === "openWs") return attempt(() => call("open_folder", "workspace"));
    if (t.id === "checkUpdate") {
      const info = await attempt(() => call("check_update"));
      if (!info) return;
      if (!info.available) return toast(`You're on the newest version (${info.current}).`);
      toast(`Version ${info.latest} is out. Press Update in the bottom bar.`);
      return poll();
    }
    if (t.id === "installUpdate") { const m = await attempt(() => call("install_update")); if (m) toast(m); return; }
    if (t.id === "copyLog") { const txt = await attempt(() => call("support_log")); if (txt) { await copy(txt); toast("Log copied. Paste it into the chat."); } return; }
    if (t.id === "openData") return attempt(() => call("open_folder", "data"));
    if (t.id === "chooseCookies") { const f = await attempt(() => call("choose_cookies_file")); if (f) { toast("YouTube sign-in set to the cookies file"); loadSettings(); } return; }
    if (t.id === "obsSave") { const m = await attempt(() => call("save_obs_password", $("#obsInput").value)); if (m) { toast(m); $("#obsInput").value = ""; } return; }
    if (t.id === "openBackups") return attempt(() => call("open_folder", "backups"));
    if (t.id === "backupNow") { const path = await attempt(() => call("backup_now")); if (path) toast("Backup saved"); return; }
    if (t.id === "restoreBackup") {
      if (!confirm("Replace your settings, lists and clip history with the ones in a backup? Videos aren't touched, and what you have now is saved to the backups folder first.")) return;
      const r = await attempt(() => call("restore_backup"));
      if (r) { toast(`Restored ${r.clips} clips from ${r.interviews} interviews`); loadSettings(); poll(); }
      return;
    }
    if (t.id === "keySave") { const msg = await attempt(() => call("save_key", $("#keyInput").value)); if (msg) { toast(msg); loadSettings(); } return; }
    if (t.id === "autoOn") { const m = await attempt(() => call("autopilot", true, $("#autoTime").value)); if (m) toast(m); return; }
    if (t.id === "autoOff") { const m = await attempt(() => call("autopilot", false)); if (m) toast(m); return; }
    if (t.id === "newsCopy") { const p = await attempt(() => call("news_packet")); if (p) { await copy(p); toast("Copied. Paste it into your Project with web search on."); } return; }
    if (t.id === "newsPaste") { const text = await askText("Paste the news reply", "Paste Claude's whole reply.", "Load topics"); if (text) attempt(() => call("paste_news", text), "Topics loaded"); }
  });
}

// ── title bar ──────────────────────────────────────────────────────────────
function wireTitlebar() {
  const root = document.documentElement, frame = root.dataset.frame;
  if (!frame) return;                       // in a browser, or Windows kept its own bar
  const act = what => attempt(() => call("window_action", what));
  $$("[data-win]").forEach(b => b.onclick = () => act(b.dataset.win));
  $("#tbEdge").onmousedown = e => {
    if (e.button) return;
    act(e.clientX < 12 ? "topleft" : e.clientX > innerWidth - 12 ? "topright" : "top");
  };
  if (frame === "page") {                   // no native drag regions: ask Windows to move us
    const empty = e => !e.button && !e.target.closest("button, .tb-edge");
    $("#titlebar").addEventListener("mousedown", e => { if (empty(e) && e.detail === 1) act("move"); });
    $("#titlebar").addEventListener("dblclick", e => { if (empty(e)) act("maximize"); });
  }
  const look = async () => {
    const st = await call("window_state").catch(() => null);
    if (!st) return;
    root.classList.toggle("maximized", st.maximized);
    const b = $("[data-win=maximize]");
    b.title = st.maximized ? "Restore" : "Maximize"; b.setAttribute("aria-label", b.title);
  };
  let timer;
  window.addEventListener("resize", () => { clearTimeout(timer); timer = setTimeout(look, 60); });
  window.addEventListener("focus", () => root.classList.remove("inactive"));
  window.addEventListener("blur", () => root.classList.add("inactive"));
  look();
}

// ── boot ───────────────────────────────────────────────────────────────────
function boot() {
  paintIcons();
  $$(".rail-btn[data-view]").forEach(b => b.onclick = async () => { await flushSave(); show(b.dataset.view); });
  $("#themeBtn").onclick = () => { const t = effectiveTheme() === "dark" ? "light" : "dark"; applyTheme(t); attempt(() => call("set_theme", t)); };
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => applyTheme(document.documentElement.dataset.theme));
  $("#logBtn").onclick = () => { const d = $("#drawer"); d.hidden = !d.hidden; $("#logBtn").setAttribute("aria-expanded", String(!d.hidden)); if (!d.hidden) d.scrollTop = d.scrollHeight; drawTimeline(); };
  $("#updBtn").onclick = async () => { const m = await attempt(() => call("install_update")); if (m) toast(m); poll(); };
  wireHome(); wireReview(); wireLibrary(); wireBin(); wireDesk(); wireSettings();
  wireTitlebar();
  wireWeek();
  wireSearch();
  showEditor(false);
  applyTheme(document.documentElement.dataset.theme || "system");
  const hash = location.hash.slice(1);
  show(["home", "review", "library", "settings"].includes(hash) ? hash : "home");
  poll(); setInterval(poll, 500);
  requestAnimationFrame(tick);
  window.addEventListener("beforeunload", flushSave);
}
// With pywebview the native bridge arrives slightly after load; calls fall back to HTTP until then.
document.addEventListener("DOMContentLoaded", boot);
