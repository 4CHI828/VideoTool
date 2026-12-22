// 奇奇828 影片工具 NAS 網頁版
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
let INFO = null, mergeFiles = [];
const JOBS = new Map();
const KIND_EXT = {video: "video", audio: "audio", image: "image", images: "image", subtitle: "subtitle"};

function toast(msg, ms = 2600) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("on");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), ms);
}

async function api(url, body) {
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const r = await fetch(url, opt);
  let js = {};
  try { js = await r.json(); } catch (e) {}
  if (r.status === 401) { showLogin(); throw new Error("請先登入"); }
  if (!js.ok) { const m = js.error || `HTTP ${r.status}`; toast("✘ " + m, 5000); throw new Error(m); }
  return js;
}

function human(n) {
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; n = +n || 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i ? n.toFixed(1) : n) + " " + u[i];
}
const base = p => String(p || "").split("/").pop();

// ───────── 分頁 ─────────
function showTab(name) {
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach(s => s.classList.toggle("on", s.id === "tab-" + name));
  localStorage.setItem("tab", name);
  if (name === "upload" && typeof loadUploadAccounts === "function") loadUploadAccounts();   // 重新整理後直接停在「上傳」分頁時，帳號區也要載入
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => showTab(b.dataset.tab));


// ───────── 對話框 ─────────
function openModal(title, html) { $("#mTitle").textContent = title; $("#mBody").innerHTML = html; $("#modal").classList.remove("hidden"); }
let MODAL_ONCLOSE = null;          // 視窗被關掉（取消、點外面）時要做的事，例如選檔視窗回傳「沒選」
function closeModal() {
  const f = MODAL_ONCLOSE; MODAL_ONCLOSE = null;
  $("#modal").classList.add("hidden"); $("#mBody").innerHTML = "";
  if (f) f();
}
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

// ───────── NAS 檔案瀏覽 ─────────
// mode: file（單選）、files（多選）、folder（選資料夾）、save（選資料夾＋檔名）
function browse({mode = "file", kind = "", title = "選擇檔案", start = "", name = ""} = {}) {
  return new Promise(resolve => {
    const finish = v => { MODAL_ONCLOSE = null; closeModal(); resolve(v); };
    let cur = start || localStorage.getItem("lastDir") || "";
    let sel = new Set();
    let all = {dirs: [], files: []};
    const sortKey = localStorage.getItem("fsSort") || "time";
    const recentKey = "recent_" + (kind || mode);
    const recents = () => { try { return JSON.parse(localStorage.getItem(recentKey) || "[]"); } catch (e) { return []; } };
    openModal(title, `<div class="fs"><div class="row"><button id="fsUp">⬆ 上一層</button>
      <button id="fsMk">＋ 新資料夾</button><label class="chk" style="margin-left:auto"><button id="fsUpBtn">⬆ 上傳到這裡</button></label>
      <input type="file" id="fsFile" multiple class="hidden"></div>
      <div class="crumbs" id="fsPath"></div>
      <div class="row fs-tools"><input id="fsQ" placeholder="搜尋檔名…">
        <select id="fsSort"><option value="time">時間（新→舊）</option><option value="time_asc">時間（舊→新）</option><option value="name">名稱</option><option value="size">大小（大→小）</option></select>
        ${mode.startsWith("file") ? `<button id="fsAll">全選</button>` : ""}</div>
      <div class="recents" id="fsRecent"></div>
      <div class="items" id="fsItems"></div>
      ${mode === "save" ? `<label style="margin-top:8px">檔名<input id="fsName" value="${esc(name)}"></label>` : ""}
      <div class="row" style="justify-content:flex-end"><span class="hint" id="fsSel"></span>
      <button id="fsCancel">取消</button><button class="accent" id="fsOk">${mode === "folder" ? "選這個資料夾" : "確定"}</button></div></div>`);
    MODAL_ONCLOSE = () => resolve(null);
    $("#fsCancel").onclick = () => closeModal();
    $("#fsSort").value = sortKey;
    $("#fsSort").onchange = () => { localStorage.setItem("fsSort", $("#fsSort").value); render(); };
    $("#fsQ").oninput = () => render();
    const isFile = mode.startsWith("file");
    const sizeTxt = () => { $("#fsSel").textContent = sel.size ? `已選 ${sel.size} 個` : ""; };
    let ROOT = "/data";
    function crumbs(path) {
      const root = ROOT;
      const rel = path.startsWith(root) ? path.slice(root.length) : path;
      const parts = rel.split("/").filter(Boolean);
      let acc = root, html = `<a data-p="${esc(root)}">NAS 分享資料夾</a>`;
      for (const p of parts) { acc += "/" + p; html += ` ／ <a data-p="${esc(acc)}">${esc(p)}</a>`; }
      $("#fsPath").innerHTML = html;
      $("#fsPath").querySelectorAll("a[data-p]").forEach(a => a.onclick = () => load(a.dataset.p));
    }
    function fmtDate(t) { return t ? new Date(t * 1000).toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"}) : ""; }
    function render() {
      const q = ($("#fsQ").value || "").trim().toLowerCase();
      const key = $("#fsSort").value;
      let files = all.files.filter(f => !q || f.name.toLowerCase().includes(q));
      let dirs = all.dirs.filter(d => !q || d.name.toLowerCase().includes(q));
      if (key === "time") files.sort((a, b) => b.mtime - a.mtime);
      else if (key === "time_asc") files.sort((a, b) => a.mtime - b.mtime);
      else if (key === "size") files.sort((a, b) => b.size - a.size);
      else files.sort((a, b) => a.name.localeCompare(b.name, "zh-TW", {numeric: true}));
      const items = $("#fsItems"); items.innerHTML = "";
      if (!dirs.length && !files.length) items.innerHTML = `<div class="empty">${q ? "沒有符合搜尋的項目" : `（這個資料夾沒有${isFile ? "符合的檔案" : "子資料夾"}）`}</div>`;
      for (const d of dirs) {
        const el = document.createElement("div"); el.className = "it";
        el.innerHTML = `<span>📁</span><span class="n">${esc(d.name)}</span>`;
        el.onclick = () => load(d.path); items.appendChild(el);
      }
      if (mode !== "folder") for (const f of files) {
        const el = document.createElement("div"); el.className = "it" + (sel.has(f.path) ? " sel" : "");
        el.innerHTML = `<span>${mode === "files" ? (sel.has(f.path) ? "☑" : "☐") : "📄"}</span><span class="n">${esc(f.name)}</span><span class="z">${fmtDate(f.mtime)}</span><span class="z">${human(f.size)}</span>`;
        el.onclick = () => {
          if (mode === "save") { $("#fsName").value = f.name; return; }
          if (mode === "file") { remember(f.path); finish(f.path); return; }
          if (sel.has(f.path)) sel.delete(f.path); else sel.add(f.path);
          el.classList.toggle("sel", sel.has(f.path)); el.firstChild.textContent = sel.has(f.path) ? "☑" : "☐";
          sizeTxt();
        };
        items.appendChild(el);
      }
    }
    function remember(p) {
      if (!isFile) return;
      const r = [p, ...recents().filter(x => x !== p)].slice(0, 6);
      localStorage.setItem(recentKey, JSON.stringify(r));
    }
    function showRecents() {
      const box = $("#fsRecent"); const r = recents().filter(p => !isFile || true);
      box.innerHTML = r.length && isFile ? `<span class="hint">最近選過：</span>` + r.map(p =>
        `<button class="chip" data-p="${esc(p)}">${esc(p.split("/").pop())}</button>`).join("") : "";
      box.querySelectorAll("button.chip").forEach(b => b.onclick = () => {
        if (mode === "file") { remember(b.dataset.p); finish(b.dataset.p); }
        else { if (sel.has(b.dataset.p)) sel.delete(b.dataset.p); else sel.add(b.dataset.p); sizeTxt(); }
      });
    }
    async function load(path) {
      let js;
      try { js = await api("/api/fs?" + new URLSearchParams({path, kind: isFile ? kind : ""})); }
      catch (e) { if (path) return load(""); return; }
      cur = js.path; sel.clear(); localStorage.setItem("lastDir", cur); sizeTxt();
      if (js.root) ROOT = js.root;
      crumbs(cur);
      $("#fsUp").disabled = !js.parent;
      $("#fsUp").onclick = () => load(js.parent);
      all = {dirs: js.dirs, files: js.files};
      if ($("#fsAll")) $("#fsAll").onclick = () => { all.files.forEach(f => sel.add(f.path)); render(); sizeTxt(); };
      showRecents(); render();
    }
    $("#fsOk").onclick = () => {
      if (mode === "folder") { finish(cur); }
      else if (mode === "save") { const n = $("#fsName").value.trim(); finish(n ? cur + "/" + n : ""); }
      else if (mode === "files") { finish([...sel]); }
      else toast("請點一個檔案");
    };
    $("#fsMk").onclick = async () => {
      const n = prompt("新資料夾名稱"); if (!n) return;
      await api("/api/mkdir", {path: cur + "/" + n}); load(cur + "/" + n);
    };
    $("#fsUpBtn").onclick = () => $("#fsFile").click();
    $("#fsFile").onchange = async e => {
      for (const f of e.target.files) {
        toast(`上傳 ${f.name}…`, 60000);
        const r = await fetch("/api/upload?" + new URLSearchParams({dir: cur, name: f.name}), {method: "POST", body: f});
        const js = await r.json().catch(() => ({}));
        toast(js.ok ? `✔ 已上傳 ${f.name}` : `✘ ${js.error || "上傳失敗"}`);
      }
      load(cur);
    };
    load(cur);
  });
}
async function pickInto(id, kind) { const p = await browse({kind, title: "選擇檔案"}); if (p) { $("#" + id).value = p; if (id === "sFile") previewSplit(); } }
async function pickFolder(id) { const p = await browse({mode: "folder", title: "選擇資料夾"}); if (p) $("#" + id).value = p; }
async function pickSave(id) { const p = await browse({mode: "save", title: "輸出檔案存到", name: base($("#" + id).value)}); if (p) $("#" + id).value = p; }

// ───────── 合併 ─────────
let MINFO = {};
async function pickMerge() {
  const ps = await browse({mode: "files", kind: "video", title: "選擇要合併的影片（可以多選）"});
  if (ps && ps.length) { mergeFiles.push(...ps); renderMerge(); probeMerge(); }
}
async function probeMerge() {
  const need = mergeFiles.filter(f => !MINFO[f]);
  if (!need.length) return;
  const r = await api("/api/probe", {files: need}).catch(() => null);
  if (r) for (const d of r.files) MINFO[d.path] = d;
  renderMerge();
}
const durTxt = s => { s = Math.round(s || 0); return s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const mtimeTxt = t => { const d = new Date(t * 1000), z = n => String(n).padStart(2, "0"); return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}`; };
function sortMerge(how) {
  const nat = (a, b) => base(a).localeCompare(base(b), "zh-Hant", {numeric: true, sensitivity: "base"});
  if (how === "name") mergeFiles.sort(nat);
  else if (how === "time") mergeFiles.sort((a, b) => ((MINFO[a] || {}).mtime || 0) - ((MINFO[b] || {}).mtime || 0) || nat(a, b));
  else if (how === "rev") mergeFiles.reverse();
  renderMerge();
}
function mergeWarnings() {
  const w = [], infos = mergeFiles.map(f => MINFO[f]).filter(d => d && !d.err);
  const bad = mergeFiles.filter(f => MINFO[f] && MINFO[f].err);
  if (bad.length) w.push(`有 ${bad.length} 個檔案讀不到影片資訊：${bad.map(base).join("、")}`);
  const dup = mergeFiles.filter((f, i) => mergeFiles.indexOf(f) !== i);
  if (dup.length) w.push(`有重複加入的檔案：${[...new Set(dup)].map(base).join("、")}`);
  if (new Set(infos.map(d => d.w + "x" + d.h)).size > 1) w.push("解析度不一樣，需要用「重新編碼」才能合併");
  else if (new Set(infos.map(d => d.vcodec + "/" + d.acodec + "/" + d.fps)).size > 1) w.push("編碼或幀率不一樣，「快速」模式可能失敗，建議「自動」或「重新編碼」");
  return w;
}
function renderMerge() {
  const ol = $("#mergeList"); ol.innerHTML = "";
  if (!mergeFiles.length) { ol.innerHTML = `<div class="empty">按「＋ 加入影片…」選擇 NAS 上的影片</div>`; $("#mergeSum").innerHTML = ""; return; }
  let total = 0;
  mergeFiles.forEach((f, i) => {
    const d = MINFO[f], li = document.createElement("li");
    if (d && d.dur) total += d.dur;
    const meta = !d ? "讀取中…" : d.err ? `<b class="bad">${esc(d.err)}</b>` :
      `${durTxt(d.dur)}｜${d.w}×${d.h}｜${human(d.size)}｜修改 ${mtimeTxt(d.mtime)}`;
    li.innerHTML = `<span><b class="seq">${i + 1}.</b> ${esc(base(f))}<br><small class="mmeta">${meta}</small></span><button ${i ? "" : "disabled"}>↑</button><button ${i < mergeFiles.length - 1 ? "" : "disabled"}>↓</button><button>✕</button>`;
    const [up, dn, rm] = li.querySelectorAll("button");
    up.onclick = () => { [mergeFiles[i - 1], mergeFiles[i]] = [mergeFiles[i], mergeFiles[i - 1]]; renderMerge(); };
    dn.onclick = () => { [mergeFiles[i + 1], mergeFiles[i]] = [mergeFiles[i], mergeFiles[i + 1]]; renderMerge(); };
    rm.onclick = () => { mergeFiles.splice(i, 1); renderMerge(); };
    ol.appendChild(li);
  });
  const w = mergeWarnings();
  $("#mergeSum").innerHTML = `共 ${mergeFiles.length} 個影片，合併後約 ${durTxt(total)}` +
    w.map(x => `<div class="mwarn">⚠ ${esc(x)}</div>`).join("");
}
async function startMerge() {
  if (mergeFiles.length < 2) return toast("至少要選兩個影片");
  await probeMerge();
  const w = mergeWarnings();
  const list = mergeFiles.map((f, i) => `${i + 1}. ${base(f)}${MINFO[f] && MINFO[f].dur ? "（" + durTxt(MINFO[f].dur) + "）" : ""}`).join("\n");
  if (!confirm(`請確認合併順序（由上到下）：\n\n${list}\n${w.length ? "\n⚠ " + w.join("\n⚠ ") + "\n" : ""}\n要開始合併嗎？`)) return;
  await api("/api/jobs", {type: "merge", files: mergeFiles, mode: $("#mMode").value, transition: $("#mTrans").value,
    tdur: $("#mTdur").value, output: $("#mOut").value.trim()});
  toast("已加入工作：合併（順序已記錄在工作記錄裡）"); jobsIntoView();
}

// ───────── 分割 ─────────
const SPLIT_HINT = {
  every: ["每段長度", "例如 10:00（每 10 分鐘一段）或 60（每 60 秒）"],
  parts: ["段數", "例如 3（平均切成 3 段）"],
  at: ["切開的時間點", "例如 1:30 5:00 12:45（用空格或逗號分開）"],
  clip: ["要擷取的片段", "例如 0:10-0:45 2:00-2:30（開始-結束，用空格分開）"],
  delete: ["要刪除的片段", "例如 0:00-0:05 1:00-1:30"],
  lengths: ["每段長度", "例如 30 1:00 45（剩下的自成最後一段）"]};
const TL = {marks: [], pending: null, dur: 0};
function tlSyncInput() {
  const how = $("#sHow").value;
  if (how === "at") $("#sVal").value = TL.marks.map(x => +x.toFixed(2)).join(" ");
  else if (how === "clip" || how === "delete") $("#sVal").value = TL.marks.map(([a, b]) => `${+a.toFixed(2)}-${+b.toFixed(2)}`).join(" ");
}
function tlRender() {
  const v = $("#sPreview"), dur = TL.dur || v.duration || 0;
  const pct = t => (dur ? t / dur * 100 : 0) + "%";
  let html = "";
  if (["clip", "delete"].includes($("#sHow").value)) TL.marks.forEach(([a, b]) => html += `<span class="tl-range" style="left:${pct(a)};width:${(b - a) / dur * 100}%"></span>`);
  TL.marks.forEach(x => { const t = Array.isArray(x) ? x[0] : x; html += `<i class="tl-mark" style="left:${pct(t)}"></i>`; });
  if (TL.pending !== null) html += `<i class="tl-mark pend" style="left:${pct(TL.pending)}"></i>`;
  $("#sTlMarks").innerHTML = html;
}
function tlClick(e) {
  const v = $("#sPreview"), r = $("#sTl").getBoundingClientRect();
  const dur = TL.dur || v.duration || 0; if (!dur) return;
  v.currentTime = Math.min(dur, Math.max(0, (e.clientX - r.left) / r.width * dur));
}
function tlMark() {
  const v = $("#sPreview"), how = $("#sHow").value, t = v.currentTime;
  if (how === "at") TL.marks = [...TL.marks, t].sort((a, b) => a - b);
  else if (how === "clip" || how === "delete") {
    if (TL.pending === null) { TL.pending = t; $("#sTlBtn").textContent = "標記終點"; return tlRender(); }
    const a = Math.min(TL.pending, t), b = Math.max(TL.pending, t);
    TL.marks = [...TL.marks, [a, b]].sort((x, y) => (Array.isArray(x) ? x[0] : x) - (Array.isArray(y) ? y[0] : y));
    TL.pending = null; $("#sTlBtn").textContent = "標記起點";
  } else return toast("這個分割方式請用上面的欄位輸入");
  tlSyncInput(); tlRender();
}
function tlClear() { TL.marks = []; TL.pending = null; $("#sTlBtn").textContent = "在這裡加切點"; tlSyncInput(); tlRender(); }
function tlUpdateBar() {
  const how = $("#sHow").value, on = ["at", "clip", "delete"].includes(how);
  $("#sTlBar").classList.toggle("hidden", !on); $("#sTl").classList.toggle("hidden", !$("#sPreview").src);
  $("#sTlBtn").textContent = TL.pending !== null ? "標記終點" : "在這裡加切點";
  if (how === "clip" || how === "delete") $("#sTlBtn").textContent = TL.pending !== null ? "標記終點" : "標記起點";
}
function splitHint() {
  tlClear(); tlUpdateBar();
  const h = SPLIT_HINT[$("#sHow").value];
  $("#sValLabel").textContent = h[0]; $("#sVal").placeholder = h[1];
  $("#sHint").textContent = "時間格式：秒數、分:秒 或 時:分:秒。快速模式（不勾精準）很快、畫質不變，但切點可能早一兩秒。";
  $("#sMerge").parentElement.classList.toggle("hidden", $("#sHow").value !== "clip");
}
function previewSplit() {
  const v = $("#sPreview"), f = $("#sFile").value;
  if (!f) return v.classList.add("hidden");
  v.src = "/api/file?" + new URLSearchParams({path: f}); v.classList.remove("hidden");
  if (!v.dataset.tl) {
    v.dataset.tl = "1";
    v.addEventListener("loadedmetadata", () => { TL.dur = v.duration; tlRender(); });
    v.addEventListener("timeupdate", () => {
      const d = TL.dur || v.duration || 0;
      $("#sTlPos").style.left = d ? (v.currentTime / d * 100) + "%" : "0";
      $("#sTlTime").textContent = `${fmtT(v.currentTime)} ／ ${fmtT(d)}`;
    });
    $("#sTl").addEventListener("click", tlClick);
  }
  TL.dur = 0; tlClear(); tlUpdateBar();
  $("#sTl").classList.remove("hidden");
}
async function startSplit() {
  if (!$("#sFile").value) return toast("請先選擇影片");
  await api("/api/jobs", {type: "split", file: $("#sFile").value, how: $("#sHow").value, value: $("#sVal").value,
    merge: $("#sMerge").checked, accurate: $("#sAcc").checked, output: $("#sOut").value.trim()});
  toast("已加入工作：分割"); jobsIntoView();
}

// ───────── 通用功能表單（直接用電腦版的功能定義） ─────────
function opList(boxId, formId, filter, first) {
  const box = $(boxId); box.innerHTML = "";
  let lastCat = "";
  const ops = INFO.ops.filter(filter);
  for (const op of ops) {
    if (op.cat !== lastCat && boxId === "#toolsList") { box.insertAdjacentHTML("beforeend", `<div class="cat">${esc(op.cat)}</div>`); lastCat = op.cat; }
    const b = document.createElement("button"); b.textContent = op.name; b.dataset.key = op.key;
    b.onclick = () => { box.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderForm(formId, op); localStorage.setItem("op" + boxId, op.key); };
    box.appendChild(b);
  }
  const want = localStorage.getItem("op" + boxId) || first;
  const btn = [...box.querySelectorAll("button")].find(x => x.dataset.key === want) || box.querySelector("button");
  if (btn) btn.click();
}

function renderForm(formId, op) {
  const el = $(formId);
  const saved = JSON.parse(localStorage.getItem("form_" + op.key) || "{}");
  let h = `<div class="form"><h3>${esc(op.name)}</h3><div class="desc">${esc(op.desc)}</div><div class="grid">`;
  for (const f of op.fields) {
    const id = `f_${op.key}_${f.key}`;
    const val = saved[f.key] ?? f.default ?? "";
    const hint = f.hint ? `<span class="fhint">${esc(f.hint)}</span>` : "";
    let inp;
    switch (f.kind) {
      case "check": h += `<label class="chk" data-f="${f.key}"><input type="checkbox" id="${id}" ${val ? "checked" : ""}> ${esc(f.label)}</label>`; continue;
      case "choice": inp = `<select id="${id}">${f.options.map(o => `<option ${String(o) === String(val) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`; break;
      case "model":
        inp = `<span class="pathpick"><select id="${id}">${f.options.map(o => `<option ${String(o) === String(val) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>
          <button type="button" data-mdl="dl" data-id="${id}">下載</button><button type="button" data-mdl="del" data-id="${id}">刪除</button></span>
          <span class="mstat" id="${id}_st"></span>`; break;
      case "int": case "float": inp = `<input type="number" id="${id}" value="${esc(val)}" ${f.lo != null ? `min="${f.lo}"` : ""} ${f.hi != null ? `max="${f.hi}"` : ""} step="${f.step || (f.kind === "int" ? 1 : "any")}">`; break;
      case "video": case "audio": case "image": case "subtitle":
        inp = `<span class="pathpick"><input id="${id}" value="" placeholder="按右邊選擇"><button type="button" data-pick="${f.kind}" data-id="${id}">選擇…</button></span>`; break;
      case "images":
        inp = `<span class="pathpick"><input id="${id}" readonly placeholder="可以選很多張" data-list="[]"><button type="button" data-pickm="image" data-id="${id}">選擇…</button></span>`; break;
      case "output": inp = `<span class="pathpick"><input id="${id}" value="" placeholder="留空＝自動命名，存在原檔旁邊"><button type="button" data-save="${id}">…</button></span>`; break;
      case "outdir": inp = `<span class="pathpick"><input id="${id}" value="" placeholder="留空＝自動"><button type="button" data-dir="${id}">…</button></span>`; break;
      default: inp = `<input id="${id}" value="${esc(val)}">`;
    }
    h += `<label data-f="${f.key}"${f.kind === "model" ? ' class="wide"' : ""}>${esc(f.label)}${inp}${hint}</label>`;
  }
  h += `</div><div class="row"><button class="accent big" id="go_${op.key}">▶ 開始</button></div></div>`;
  el.innerHTML = h;
  el.querySelectorAll("[data-pick]").forEach(b => b.onclick = async () => { const p = await browse({kind: KIND_EXT[b.dataset.pick]}); if (p) $("#" + b.dataset.id).value = p; });
  el.querySelectorAll("[data-pickm]").forEach(b => b.onclick = async () => { const ps = await browse({mode: "files", kind: "image", title: "選擇圖片（可以多選）"}); if (ps && ps.length) { const i = $("#" + b.dataset.id); i.dataset.list = JSON.stringify(ps); i.value = `${ps.length} 張：${ps.map(base).join("、")}`; } });
  el.querySelectorAll("[data-save]").forEach(b => b.onclick = () => pickSave(b.dataset.save));
  el.querySelectorAll("select").forEach(s => { if ($("#" + s.id + "_st")) { s.addEventListener("change", () => modelStatus(s.id)); modelStatus(s.id); } });
  el.querySelectorAll("[data-mdl]").forEach(b => b.onclick = async () => {
    const name = $("#" + b.dataset.id).value;
    if (b.dataset.mdl === "dl") {
      if ([...JOBS.values()].some(j => ["run", "wait"].includes(j.state) && DL_JOBS.get(j.id) === name)) return toast("這個模型已經在下載了");
      const ids = await api("/api/jobs", {type: "op", op: "model_download", params: {model: name}}).catch(e => toast(e.message));
      if (ids && ids.ids) { ids.ids.forEach(i => DL_JOBS.set(i, name)); toast("已加入工作：下載模型（中斷了再按一次「下載」會從中斷處繼續）"); jobsIntoView(); }
    } else {
      if (!confirm(`刪除模型「${name}」？之後要用時需要重新下載。`)) return;
      const r = await api("/api/models/delete", {name}).catch(e => toast(e.message));
      if (r) toast(`已刪除，釋放 ${human(r.freed || 0)}`);
    }
    modelStatus(b.dataset.id);
  });
  el.querySelectorAll("[data-dir]").forEach(b => b.onclick = () => pickFolder(b.dataset.dir));
  const values = () => {
    const p = {};
    for (const f of op.fields) {
      const i = $(`#f_${op.key}_${f.key}`); if (!i) continue;
      if (f.kind === "check") p[f.key] = i.checked;
      else if (f.kind === "images") p[f.key] = JSON.parse(i.dataset.list || "[]");
      else if (f.kind === "int") p[f.key] = i.value === "" ? null : parseInt(i.value);
      else if (f.kind === "float") p[f.key] = i.value === "" ? null : parseFloat(i.value);
      else p[f.key] = i.value;
    }
    return p;
  };
  const applyShow = () => {
    const p = values();
    for (const f of op.fields) {
      if (!f.show) continue;
      const lab = el.querySelector(`[data-f="${f.key}"]`);
      if (lab) lab.classList.toggle("hidden", !f.show[1].map(String).includes(String(p[f.show[0]])));
    }
  };
  el.querySelectorAll("input,select").forEach(i => i.addEventListener("change", applyShow));
  applyShow();
  $(`#go_${op.key}`).onclick = async () => {
    const p = values();
    const keep = {};
    for (const f of op.fields) if (!["video", "audio", "image", "images", "subtitle", "output", "outdir"].includes(f.kind)) keep[f.key] = p[f.key];
    localStorage.setItem("form_" + op.key, JSON.stringify(keep));
    for (const f of op.fields) if (["video", "audio", "image"].includes(f.kind) && f.key === "input" && !p[f.key]) return toast("請先選擇來源檔案");
    await api("/api/jobs", {type: "op", op: op.key, params: p});
    toast("已加入工作：" + op.name); jobsIntoView();
  };
}

// ───────── 下載 ─────────
// 下載類型：一般貼文，或 Instagram 限時動態／精選／頭像（這三種輸入帳號名稱）
const DMODES = {
  post: {label: "影片網址（可以一次貼很多個，一行一個）", ph: "https://www.youtube.com/watch?v=…",
    hint: "貼上影片、照片、Reels 或貼文的網址。一篇有很多張照片時，可以按「🔍 預覽挑選」只下載想要的幾張。"},
  stories: {label: "Instagram 帳號（一行一個，可以貼帳號名稱或個人頁網址）", ph: "例如：natgeo 或 https://www.instagram.com/natgeo/",
    hint: "下載這個帳號目前的限時動態（24 小時內）。Instagram 要登入才能看限時動態，請先在「⚙ 設定」上傳 cookies.txt。"},
  highlights: {label: "Instagram 帳號（一行一個，可以貼帳號名稱或個人頁網址）", ph: "例如：natgeo",
    hint: "下載這個帳號所有的精選動態。要登入才能看，請先在「⚙ 設定」上傳 cookies.txt。"},
  avatar: {label: "Instagram 帳號（一行一個，可以貼帳號名稱或個人頁網址）", ph: "例如：natgeo",
    hint: "下載這個帳號的大頭貼（最高解析度）。"}
};
let DMODE = "post";
function setDMode(m) {
  DMODE = m in DMODES ? m : "post";
  document.querySelectorAll("#dMode button").forEach(b => b.classList.toggle("on", b.dataset.mode === DMODE));
  $("#dUrlsLabel").textContent = DMODES[DMODE].label;
  $("#dUrls").placeholder = DMODES[DMODE].ph;
  $("#dModeHint").textContent = DMODES[DMODE].hint;
  $("#dPrev").style.display = DMODE === "post" ? "" : "none";
  ["dFmt", "dVq", "dAq"].forEach(k => $("#" + k).closest("label").style.display = DMODE === "post" ? "" : "none");
}
document.querySelectorAll("#dMode button").forEach(b => b.onclick = () => setDMode(b.dataset.mode));
setDMode("post");

// 帳號名稱或個人頁網址 → 對應的 Instagram 網址
function igModeUrls(text, mode) {
  const out = [];
  for (let t of text.split(/[\s,，、]+/)) {
    t = t.trim();
    if (!t) continue;
    const m = t.match(/instagram\.com\/(?:stories\/)?([A-Za-z0-9_.]{1,30})/i);
    let u = m ? m[1] : t.replace(/^@/, "");
    if (!/^[A-Za-z0-9_.]{1,30}$/.test(u) || ["p", "reel", "reels", "stories", "explore"].includes(u)) continue;
    out.push(mode === "stories" ? `https://www.instagram.com/stories/${u}/` : `https://www.instagram.com/${u}/${mode}/`);
  }
  return [...new Set(out)];
}

async function startDownload(pick) {
  const urls = DMODE === "post" ? ($("#dUrls").value.match(/https?:\/\/[^\s"'<>，。]+/g) || []) : igModeUrls($("#dUrls").value, DMODE);
  if (!urls.length) return toast(DMODE === "post" ? "沒有找到網址" : "沒有找到帳號名稱");
  const out = $("#dOut").value.trim();
  if (!out) return toast("請選擇要存到哪個 NAS 資料夾");
  localStorage.setItem("dOut", out);
  ["dFmt", "dVq", "dAq"].forEach(k => localStorage.setItem(k, $("#" + k).value));
  const common = {type: "download", fmt: $("#dFmt").value, vq: $("#dVq").value, aq: $("#dAq").value, out};
  if (pick) {                                  // 預覽挑選後只下載勾選的
    await api("/api/jobs", {...common, urls: [pick.url], pick: pick.items});
    $("#dUrls").value = ""; closeModal(); toast(pick.items.length ? `已加入下載（勾選 ${pick.items.length} 個）` : "已加入下載（全部）"); jobsIntoView();
    return;
  }
  const singles = [];
  for (const u of urls) {
    const isList = /[?&]list=(?!RD|UL)/.test(u) || /youtube\.com\/playlist\?/.test(u) || /youtube\.com\/(@|channel\/|c\/|user\/)/.test(u) ||
      /space\.bilibili\.com\/\d+\/(video|lists|favlist|channel\/(seriesdetail|collectiondetail))/.test(u) ||
      /bilibili\.com\/(medialist\/play|list\/)/.test(u);
    if (isList && confirm(`這是播放清單或頻道：\n${u}\n\n按「確定」下載整個清單（最多 500 部），按「取消」只下載這一部。`)) {
      let url = u;
      if (/youtube\.com\/(@|channel\/|c\/|user\/)/.test(u) && !/\/(videos|shorts|streams|playlists)/.test(u)) url = u.replace(/\/?(\?.*)?$/, "/videos$1");
      await api("/api/jobs", {...common, urls: [url], playlist: true});
    } else singles.push(isList && /[?&]v=/.test(u) ? u.replace(/[&?]list=[^&]+/, "") : u);
  }
  let added = urls.length - singles.length;
  if (singles.length) {
    const r = await api("/api/jobs", {...common, urls: singles});
    added += r.ids.length;
    const dups = Object.entries(r.dups || {});
    if (dups.length) {                         // 下載過的：問一下要不要再下載一次
      const list = dups.slice(0, 8).map(([u, e]) => `・${(e.title || u).slice(0, 60)}（${new Date(e.t * 1000).toLocaleDateString()} 下載過）`).join("\n");
      if (confirm(`這 ${dups.length} 個以前下載過了：\n${list}${dups.length > 8 ? "\n…" : ""}\n\n還要再下載一次嗎？`)) {
        const r2 = await api("/api/jobs", {...common, urls: dups.map(d => d[0]), force: true});
        added += r2.ids.length;
      }
    }
  }
  $("#dUrls").value = "";
  toast(added ? `已加入 ${added} 個下載` : "沒有加入新的下載");
  if (added) jobsIntoView();
}

// 下載紀錄
(function () {
  const box = document.querySelector('[data-fold="d5"]');
  if (!box) return;
  let timer = 0;
  const size = n => n >= 1 << 30 ? (n / (1 << 30)).toFixed(2) + " GB" : (n / (1 << 20)).toFixed(1) + " MB";
  const load = async () => {
    const r = await api("/api/dlhist?" + new URLSearchParams({q: $("#dhQ").value.trim()})).catch(() => null);
    if (!r) return;
    $("#dhCount").textContent = `共 ${r.total} 筆`;
    $("#dhList").innerHTML = r.rows.length ? '<ul class="filelist dh">' + r.rows.map(e => {
      const files = (e.files || []).slice(0, 20).map((f, i) => e.exists[i]
        ? `<a href="/api/file?${new URLSearchParams({path: f, dl: 1})}" title="${esc(f)}">⬇ ${esc(f.split("/").pop())}</a>`
        : `<span class="hint" title="${esc(f)}">（已移走）${esc(f.split("/").pop())}</span>`).join(" ");
      return `<li><div><b>${esc(e.title)}</b>${e.part ? ' <span class="hint">（只下載部分）</span>' : ""}</div>
        <div class="hint">${new Date(e.t * 1000).toLocaleString()}・${esc(e.fmt || "")}・${size(e.size || 0)}・<a href="${esc(e.url)}" target="_blank" rel="noopener">原網址</a></div>
        <div>${files}</div>
        <div class="row"><button class="small" data-dhre="${esc(e.url)}">再下載一次</button><button class="small ghost" data-dhdel="${e.id}">刪除紀錄</button></div></li>`;
    }).join("") + "</ul>" : '<div class="empty">' + ($("#dhQ").value ? "找不到符合的紀錄" : "還沒有下載紀錄") + "</div>";
  };
  box.addEventListener("toggle", () => { if (box.open) load(); });
  $("#dhQ").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  $("#dhClear").onclick = async () => {
    if (!confirm("要清除全部下載紀錄嗎？\n（只刪紀錄，不會刪掉檔案；之後貼上同樣的網址就不會再提醒）")) return;
    const r = await api("/api/dlhist/delete", {all: true}); toast(`已清除 ${r.deleted} 筆`); load();
  };
  $("#dhList").addEventListener("click", async ev => {
    const d = ev.target.closest("[data-dhdel]"), re = ev.target.closest("[data-dhre]");
    if (d) { await api("/api/dlhist/delete", {id: d.dataset.dhdel}); load(); }
    if (re) { setDMode("post"); $("#dUrls").value = re.dataset.dhre; $("#dUrls").scrollIntoView({block: "center"}); toast("網址已放回上面，確認格式後按「加入下載」"); }
  });
})();

// 預覽挑選：先看貼文裡有哪些照片／影片，勾選要的再下載
async function previewPick() {
  const urls = $("#dUrls").value.match(/https?:\/\/[^\s"'<>，。]+/g) || [];
  if (!urls.length) return toast("請先貼一個貼文網址");
  if (urls.length > 1) toast("一次只能預覽一個網址，先預覽第一個");
  const btn = $("#dPrev");
  btn.disabled = true; btn.textContent = "讀取中…";
  let r = null;
  try { r = await api("/api/preview", {url: urls[0]}); } catch (e) {}
  btn.disabled = false; btn.textContent = "🔍 預覽挑選";
  if (!r) return;
  if (!r.ok) return toast(r.msg || "這個網址不能預覽", 6000);
  const cells = r.items.map(it => `<label class="pvi"><input type="checkbox" data-i="${it.i}" checked>` +
    (it.thumb ? `<img loading="lazy" src="/api/pthumb?k=${r.key}&f=${it.thumb}">` : `<div class="pvph">${it.kind === "video" ? "🎬" : "🖼"}</div>`) +
    `<span>${it.i + 1}${it.kind === "video" ? "・影片" : "・照片"}</span></label>`).join("");
  openModal(`預覽挑選：@${r.user}`, `<div class="hint">${esc((r.title || "").slice(0, 120))}</div>
    <div class="row"><button id="pvAll">全選</button><button id="pvNone">全不選</button><span class="hint" id="pvCnt"></span></div>
    <div class="pvgrid">${cells}</div>
    <div class="row"><button class="accent" id="pvGo">下載選取的項目</button></div>`);
  const boxes = () => [...document.querySelectorAll(".pvgrid input")];
  const cnt = () => { const n = boxes().filter(b => b.checked).length; $("#pvCnt").textContent = `已選 ${n} / ${boxes().length}`; $("#pvGo").disabled = !n; };
  document.querySelector(".pvgrid").addEventListener("change", cnt);
  $("#pvAll").onclick = () => { boxes().forEach(b => b.checked = true); cnt(); };
  $("#pvNone").onclick = () => { boxes().forEach(b => b.checked = false); cnt(); };
  $("#pvGo").onclick = () => {
    const sel = boxes().filter(b => b.checked).map(b => +b.dataset.i);
    startDownload({url: r.url, items: sel.length === boxes().length ? [] : sel});
  };
  cnt();
}

// 貼上網址時先辨識網站、登入狀態（停下來 0.6 秒才查）
(function () {
  const ta = $("#dUrls"), box = $("#dHint");
  if (!ta || !box) return;
  let timer = 0, last = "";
  ta.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const urls = (ta.value.match(/https?:\/\/[^\s"'<>，。]+/g) || []).slice(0, 20);
      const key = urls.join("\n");
      if (key === last) return;
      last = key;
      if (!urls.length) { box.innerHTML = ""; return; }
      const r = await fetch("/api/siteinfo", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({urls})})
        .then(x => x.json()).catch(() => null);
      if (!r || !r.ok) return;
      box.innerHTML = r.items.map(i => {
        const warn = i.login === "expired" || (i.login === "none" && i.note);
        const tag = i.login === "ok" ? "（已登入）" : "";
        return `<div class="${warn ? "warn" : ""}">${esc(i.site)}${tag}${i.short ? "・短網址，下載時會自動還原" : ""}${i.note ? "：" + esc(i.note).replace(/\n/g, "<br>") : ""}</div>`;
      }).join("");
    }, 600);
  });
})();

// 下載引擎自我測試
(function () {
  const box = document.querySelector('[data-fold="d4"]');
  if (!box) return;
  let URLS = {};
  const draw = (res) => {
    const by = Object.fromEntries((res || []).map(x => [x.site, x]));
    $("#stList").innerHTML = '<table><tr><th>網站</th><th>測試網址</th><th>結果</th></tr>' + Object.keys(URLS).map(k => {
      const x = by[k];
      const out = !x ? '<span class="hint">還沒測</span>' : x.ok ? `<span class="ok">✔ 正常（${x.secs} 秒）</span>`
        : `<span class="bad">✘ ${esc(x.short || "失敗")}</span><div class="hint">${esc((x.short === "未知錯誤" ? x.raw : x.detail || "").slice(0, 160))}</div>`;
      return `<tr><td>${esc(k)}</td><td><input data-st="${esc(k)}" value="${esc(URLS[k] || "")}" placeholder="貼一個公開網址"></td><td>${out}</td></tr>`;
    }).join("") + "</table>";
  };
  const load = async () => {
    const r = await api("/api/selftest").catch(() => null);
    if (!r) return;
    URLS = r.urls || {};
    draw(r.results);
    if (r.t) $("#stTime").textContent = "上次測試：" + new Date(r.t * 1000).toLocaleString();
  };
  box.addEventListener("toggle", () => { if (box.open) load(); });
  $("#stRun").onclick = async () => {
    const urls = {};
    document.querySelectorAll("#stList [data-st]").forEach(i => urls[i.dataset.st] = i.value.trim());
    const n = Object.values(urls).filter(Boolean).length;
    if (!n) return toast("請至少貼一個網址");
    $("#stRun").disabled = true; $("#stMsg").textContent = `測試中（${n} 個網站，最多約 1～2 分鐘）…`;
    try {
      const r = await api("/api/selftest", {urls});
      URLS = r.urls; draw(r.results);
      $("#stTime").textContent = "上次測試：" + new Date(r.t * 1000).toLocaleString();
      const bad = r.results.filter(x => !x.ok).length;
      toast(bad ? `${bad} 個網站有問題` : "全部正常");
    } catch (e) {}
    $("#stRun").disabled = false; $("#stMsg").textContent = "";
  };
})();

// ───────── 工作清單 ─────────
function applyJobFilter() {
  const f = $("#jFilter") ? $("#jFilter").value : "all", q = ($("#jSearch") ? $("#jSearch").value : "").trim().toLowerCase();
  for (const j of JOBS.values()) {
    const el = document.getElementById("job" + j.id); if (!el) continue;
    const okS = f === "all" || (f === "run" ? ["run", "wait"].includes(j.state) : f === "done" ? j.state === "done" : ["fail", "cancel"].includes(j.state));
    el.classList.toggle("hidden", !(okS && (!q || String(j.title).toLowerCase().includes(q))));
  }
}
async function clearJobs(scope) {
  const n = [...JOBS.values()].filter(j => scope === "done" ? j.state === "done" : ["fail", "cancel"].includes(j.state)).length;
  if (!n) return toast(scope === "done" ? "沒有已完成的工作" : "沒有失敗的工作");
  if (!confirm(`清除 ${n} 個${scope === "done" ? "已完成" : "失敗／取消"}的工作記錄？（不會刪除影片檔案）`)) return;
  const r = await api("/api/jobs-clear", {scope}).catch(e => toast(e.message));
  if (r) toast(`已清除 ${r.removed} 個`);
}
function jobsIntoView() { $("#jobsPanel").scrollIntoView({behavior: "smooth", block: "start"}); }
function renderJob(j) {
  let el = document.getElementById("job" + j.id);
  if (!el) {
    el = document.createElement("div"); el.id = "job" + j.id;
    const list = $("#jobs"); list.insertBefore(el, list.firstChild);
  }
  document.getElementById("noJobs")?.remove();
  el.className = "job " + j.state;
  // 進度分色：百分比藍、速度綠、已用橘、剩餘紫
  let speed = j.speed || "", left = j.eta || "";
  if (speed.includes("剩")) { left = left || speed.split("剩")[1].trim(); speed = speed.split("剩")[0].trim(); }
  if (speed === "轉檔中") speed = "";
  if (j.now) j._skew = j.now - Date.now() / 1000;
  const run = j.state === "run";
  // 處理速度（例如語音辨識 5.0x＝1 分鐘處理 5 分鐘的影片），和預估總共要多久、幾點完成
  const mult = j.mult ? `<span class="c-speed">${j.title && j.title.startsWith("語音轉字幕") ? "辨識速度" : "處理速度"} ${esc(j.mult)}</span>` : "";
  let total = "";
  if (run && j.eta_sec > 0 && j.started) {
    const usedSec = Date.now() / 1000 + (j._skew || 0) - j.started;
    const fin = new Date(Date.now() + j.eta_sec * 1000);
    total = `<span class="c-left">預估共 ${clockText(usedSec + j.eta_sec)}，約 ${fin.toLocaleTimeString("zh-TW", {hour12: false, hour: "2-digit", minute: "2-digit"})} 完成</span>`;
  }
  const prog = run ? `${j.pct > 0 ? `<b class="c-pct">${Math.round(j.pct)}%</b>` : ""}${speed ? `<span class="c-speed">磁碟速度 ${esc(speed)}</span>` : ""}${mult}<span class="c-used" data-used="${j.id}">${esc(usedText(j))}</span>${left ? `<span class="c-left">剩餘 ${esc(left)}</span>` : ""}${total}` : "";
  const outs = (j.outputs || []).slice(0, 6).map(p => /\.\w{2,5}$/.test(base(p))
    ? `<a href="/api/file?${new URLSearchParams({path: p, dl: 1})}" title="${esc(p)}">⬇ ${esc(base(p))}</a>`
    : `<span class="hint" title="${esc(p)}">📁 ${esc(base(p))}</span>`).join("");
  el.innerHTML = `<div class="t">${esc(j.title)}</div>
    ${j.state === "run" ? `<div class="prog"><i style="width:${Math.max(2, j.pct)}%"></i></div>` : ""}
    <div class="s"><span>${esc(j.status)}</span>${prog}</div>
    ${j.state === "fail" && j.detail ? `<div class="hint">${esc(j.detail)}</div>` : ""}
    ${(j.links || []).length ? `<div class="links">${j.links.map(u => `<button class="cp" data-cp="${esc(u)}" title="點一下複製網址">📋 ${esc(u)}</button><a href="${esc(u)}" target="_blank" rel="noopener" title="開啟">↗</a>`).join("")}</div>` : ""}
    <div class="tail">${(j.tail || []).map(x => `<div>${linkify(x)}</div>`).join("")}</div>
    <div class="acts">${["wait", "run"].includes(j.state) ? `<button data-a="cancel">取消</button>` : `<button data-a="retry">重試</button><button data-a="remove">移除</button>`}
    <button data-a="log">紀錄</button>${outs}</div>`;
  el.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
    const a = b.dataset.a;
    if (a === "log") return showLog(j.id);
    await api(`/api/jobs/${j.id}/${a}`, {});
  });
  const n = [...JOBS.values()];
  if (j.title && j.title.includes("語音模型") && j.state === "done" && !j._mref) {   // 模型下載完：更新表單上的狀態
    j._mref = true;
    MODELS_CACHE = null;
    document.querySelectorAll(".mstat").forEach(x => modelStatus(x.id.replace(/_st$/, "")));
  }
  if (j.title && j.title.startsWith("合併")) {       // 合併分頁顯示最近一次合併的進度
    const mp = $("#mergeProg");
    if (mp) mp.innerHTML = ["wait", "run"].includes(j.state)
      ? `<div class="t">${esc(j.title)}</div>${j.state === "run" ? `<div class="prog"><i style="width:${Math.max(2, j.pct)}%"></i></div>` : ""}<div class="s"><span>${esc(j.status)}</span>${prog}</div>`
      : `<div class="s"><span>${esc(j.status)}</span></div>`;
  }
  applyJobFilter();
  if (DL_JOBS.has(j.id)) {
    const fin = !["run", "wait"].includes(j.state);
    document.querySelectorAll(".mstat").forEach(x => modelStatus(x.id.replace(/_st$/, ""), fin ? true : false));
  }
  $("#jobsCount").textContent = `執行中 ${n.filter(x => x.state === "run").length}、等待 ${n.filter(x => x.state === "wait").length}、共 ${n.length} 個` + (totalEta(n) ? "　⏱ " + totalEta(n) : "");
}
function clockText(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60, p = n => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
function usedText(j) { return j.started ? "已用 " + clockText(Date.now() / 1000 + (j._skew || 0) - j.started) : ""; }
setInterval(() => {                  // 已用時間每秒走
  if (document.hidden) return;
  document.querySelectorAll("[data-used]").forEach(el => { const j = JOBS.get(+el.dataset.used); if (j) el.textContent = usedText(j); });
}, 1000);

// ───────── 訂閱 ─────────
async function loadSubs() {
  const ul = $("#subList"); if (!ul) return;
  const js = await api("/api/subs").catch(() => null); if (!js) return;
  ul.innerHTML = "";
  if (!js.subs.length) { ul.innerHTML = `<div class="empty">還沒有訂閱</div>`; return; }
  for (const s of js.subs) {
    const li = document.createElement("li");
    li.innerHTML = `<span>${esc(s.name || s.url)}<br><small class="hint">每 ${s.every_h} 小時檢查 ・ 已記住 ${s.seen_n} 部 ・ ${esc(s.last_msg || "")}${s.last_check ? " ・ 上次 " + new Date(s.last_check * 1000).toLocaleString("zh-TW", {hour12: false}) : ""}</small></span>
      <button data-a="check">立即檢查</button><button data-a="toggle">${s.enabled ? "暫停" : "啟用"}</button><button data-a="delete">刪除</button>`;
    li.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
      if (b.dataset.a === "delete" && !confirm("確定刪除這個訂閱？")) return;
      await api(`/api/subs/${s.id}/${b.dataset.a}`, {});
      loadSubs();
    });
    ul.appendChild(li);
  }
}
async function addSub() {
  const url = $("#subUrl").value.trim();
  if (!url) return toast("請先輸入網址");
  try {
    await api("/api/subs", {url, every_h: +$("#subEvery").value, first_all: $("#subAll").checked, out: $("#subOut").value.trim(),
      fmt: $("#dFmt").value, vq: $("#dVq").value, aq: $("#dAq").value});
    $("#subUrl").value = ""; toast("已新增訂閱，會馬上檢查一次"); loadSubs();
  } catch (e) { toast(e.message); }
}
setInterval(() => { if (!document.hidden) loadSubs(); }, 30000);

// ───────── 上傳 ─────────
async function pickUploadFile() {
  const ps = await browse({mode: "files", kind: "video", title: "選擇要上傳的影片（可以多選）"});
  if (ps && ps.length) {
    const i = $("#uFile"); i.dataset.list = JSON.stringify(ps);
    i.value = ps.length === 1 ? ps[0] : `${ps.length} 個檔案：${ps.map(base).join("、")}`;
  }
}
async function startUpload() {
  let files = [];
  try { files = JSON.parse($("#uFile").dataset.list || "[]"); } catch (e) { files = []; }
  if (!files.length && $("#uFile").value.trim().startsWith("/")) files = [$("#uFile").value.trim()];
  if (!files.length) return toast("請先選擇影片");
  const targets = [$("#uYt").checked && "yt", $("#uDrive").checked && "drive", $("#uBili").checked && "bili"].filter(Boolean);
  if (!targets.length) return toast("請至少勾選一個上傳位置");
  const st = await api("/api/upload-status").catch(() => null);
  if (st) {
    const need = [];
    if (targets.includes("yt") && !st.yt) need.push("YouTube");
    if (targets.includes("drive") && !st.drive) need.push("雲端硬碟");
    if (targets.includes("bili") && !st.bili) need.push("B 站");
    if (need.length) return toast(`還沒登入 ${need.join("、")}，請先到下方「帳號登入」登入`);
  }
  try {
    await api("/api/jobs", {type: "upload", files, targets, title: $("#uTitle").value.trim(), desc: $("#uDesc").value,
      tags: $("#uTags").value, privacy: $("#uPriv").value, playlist: $("#uPlaylist").value.trim(), language: $("#uLang").value,
      folder: $("#uFolder").value.trim(), tid: +$("#uTid").value,
      subs: $("#uSubs").checked && targets.includes("yt"), sub_model: $("#uSubModel").value});
    toast(files.length > 1 ? `已加入 ${files.length} 個上傳工作` : "已加入工作：上傳"); jobsIntoView();
  } catch (e) { toast(e.message); }
}
async function loadUploadAccounts() {
  const box = $("#uAccounts"); if (!box) return;
  const s = await api("/api/upload-status").catch(() => null); if (!s) return;
  const gDone = s.yt && s.drive;
  const one = (part, label, ok) => `<div class="row"><span>${label}：${ok ? "已登入" : "未登入"}</span>
    ${ok ? `<button data-out="${part}">登出</button>` : `<button data-login="${part}" ${s.google_client ? "" : "disabled"}>登入${label}</button>
      ${part === "yt" ? `<button data-paste="yt" ${s.google_client ? "" : "disabled"} title="要上傳字幕請用這個">登入（可上傳字幕）</button>` : ""}`}</div>
    <div id="dev_${part}"></div>`;
  box.innerHTML = `
    <div class="acc"><b>Google</b>
      ${s.google_client ? "" : `<div class="hint">請先在「⚙ 設定」上傳 Google 憑證檔（電視與受限輸入裝置類型）</div>`}
      ${one("yt", "YouTube", s.yt)}${one("drive", "雲端硬碟", s.drive)}
      <div class="hint">要自動上傳字幕：用「登入（可上傳字幕）」，需要「電腦版應用程式」類型的 Google 憑證；「登入」用的代碼方式（電視類型憑證）Google 不允許上傳字幕。</div>
      <div class="hint">按「登入」後會出現一組代碼，用手機或電腦打開 google.com/device，輸入代碼並同意即可，這個頁面會自動完成登入。</div>
    </div>
    <div class="acc"><b>B 站</b>：${s.bili ? "已登入 " + esc(s.bili_user || "") : "未登入"}
      <div class="row"><button id="bQr">產生 QR Code</button>${s.bili ? `<button id="bOut">登出</button>` : ""}</div>
      <div id="bQrBox"></div></div>`;
  box.querySelectorAll("button[data-login]").forEach(b => b.onclick = async () => {
    const part = b.dataset.login, holder = $("#dev_" + part);
    try {
      const r = await api("/api/google/device", {part});
      holder.innerHTML = `<div class="devcode">代碼：<b>${esc(r.user_code)}</b>　<a href="${esc(r.url)}" target="_blank">打開 ${esc(r.url)}</a><div class="hint" id="devMsg_${part}">等待授權…</div></div>`;
      const timer = setInterval(async () => {
        const p = await api("/api/google/device-poll", {part}).catch(() => null);
        if (!p) return;
        if (p.state === "ok") { clearInterval(timer); toast("Google 登入完成"); loadUploadAccounts(); }
        else if (p.state === "wait") { const m = $("#devMsg_" + part); if (m) m.textContent = p.msg; }
        else { clearInterval(timer); const m = $("#devMsg_" + part); if (m) m.textContent = p.msg; }
      }, 4000);
    } catch (e) { toast(e.message); }
  });
  box.querySelectorAll("button[data-paste]").forEach(b => b.onclick = async () => {
    const part = b.dataset.paste, holder = $("#dev_" + part);
    try {
      const r = await api("/api/google/start", {part});
      holder.innerHTML = `<div class="devcode"><ol class="hint" style="margin:4px 0 4px 18px"><li><a href="${esc(r.url)}" target="_blank">打開 Google 登入頁</a>，同意授權</li>
        <li>最後會跳到一個「無法連線」的頁面（網址是 127.0.0.1 開頭），這是正常的</li><li>把那個頁面<b>網址列整段網址</b>複製，貼到下面</li></ol>
        <input id="pasteUrl_${part}" placeholder="http://127.0.0.1:53682/?state=...&code=..." style="width:100%"><div class="row"><button class="accent" id="pasteOk_${part}">完成登入</button></div>
        <div class="hint" id="pasteMsg_${part}"></div></div>`;
      $("#pasteOk_" + part).onclick = async () => {
        try { await api("/api/google/finish", {part, url: $("#pasteUrl_" + part).value}); toast("Google 登入完成"); loadUploadAccounts(); }
        catch (e) { $("#pasteMsg_" + part).textContent = e.message; }
      };
    } catch (e) { toast(e.message); }
  });
  if (s.yt) loadPlaylists(false);
  box.querySelectorAll("button[data-out]").forEach(b => b.onclick = async () => {
    await api("/api/google/logout", {part: b.dataset.out}); loadUploadAccounts();
  });
  $("#bQr").onclick = async () => {
    const r = await api("/api/bili/qr", {});
    $("#bQrBox").innerHTML = `<div class="qrbox">${r.svg}</div><div class="hint" id="bMsg">請用 B 站 App 掃描，並在手機上確認登入</div>`;
    const timer = setInterval(async () => {
      const p = await api("/api/bili/poll", {}).catch(() => null);
      if (!p) return;
      if (p.state === "ok") { clearInterval(timer); toast("B 站登入完成"); loadUploadAccounts(); }
      else if (p.state === "expired") { clearInterval(timer); $("#bMsg").textContent = p.msg; }
      else $("#bMsg").textContent = p.msg;
    }, 2000);
  };
  if ($("#bOut")) $("#bOut").onclick = async () => { await api("/api/bili/logout", {}); loadUploadAccounts(); };
}

async function showLog(id) {
  const js = await api(`/api/jobs/${id}`);
  const j = js.job;
  openModal(j.title, `${j.detail ? `<p><b>${esc(j.short)}</b>：${esc(j.detail)}</p>` : ""}<pre class="log" id="logPre">${esc(j.logs.join("\n"))}</pre>
    <div class="row"><button onclick="copyText(document.getElementById('logPre').textContent)">複製</button>
    <button onclick="dlText(document.getElementById('logPre').textContent, ${JSON.stringify("工作記錄-" + id + ".txt").replace(/"/g, "&quot;")})">下載成文字檔</button></div>`);
  const pre = $("#logPre"); pre.scrollTop = pre.scrollHeight; pre.dataset.id = id;
}
function dlText(t, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([t], {type: "text/plain;charset=utf-8"})); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}
function connectEvents() {
  const es = new EventSource("/api/events");
  es.addEventListener("job", e => { const j = JSON.parse(e.data); JOBS.set(j.id, j); renderJob(j); });
  es.addEventListener("remove", e => { const {id} = JSON.parse(e.data); JOBS.delete(id); document.getElementById("job" + id)?.remove(); });
  es.addEventListener("log", e => {
    const {id, v} = JSON.parse(e.data); const pre = $("#logPre");
    const jj = JOBS.get(+id);
    if (jj) {
      if (v.trim()) jj.tail = [...(jj.tail || []), v].slice(-6);
      const box = document.querySelector(`#job${id} .tail`);
      if (box) box.innerHTML = jj.tail.map(x => `<div>${linkify(x)}</div>`).join("");
    }
    if (pre && pre.dataset.id == id) { const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20; pre.textContent += "\n" + v; if (atEnd) pre.scrollTop = pre.scrollHeight; }
  });
  es.onerror = () => { es.close(); setTimeout(() => { loadJobs(); connectEvents(); }, 3000); };
}
let JOBS_KEY = "";
async function loadJobs() {
  const js = await api("/api/jobs");
  const key = JSON.stringify(js.jobs);
  if (key === JOBS_KEY) return;                 // 內容沒變就不重畫，省 CPU 也不會閃
  JOBS_KEY = key;
  $("#jobs").innerHTML = ""; JOBS.clear();
  for (const j of js.jobs) { JOBS.set(j.id, j); renderJob(j); }
  if (!js.jobs.length) $("#jobs").innerHTML = `<div class="empty" id="noJobs">還沒有工作</div>`;
}

// ───────── 設定 ─────────
async function openSettings() {
  const s = (await api("/api/info")).settings;
  const yt = await api("/api/ytdlp").catch(() => ({version: "?"}));
  const nf = await api("/api/notify").then(r => r.cfg).catch(() => ({}));
  const gc = await api("/api/upload-status").then(x => ({ok: x.google_client})).catch(() => ({ok: false}));
  openModal("設定", `<div class="grid" style="grid-template-columns:1fr">
    <label>登入密碼（目前${s.password ? "已設定" : "沒有設定，任何人都能使用"}）
      <span class="pathpick"><input id="stPw" type="password" placeholder="輸入新密碼；留空按儲存＝取消密碼"><button id="stPwBtn">儲存</button></span></label>
    <label>同時下載數量<span class="pathpick"><input id="stMax" type="number" min="1" max="8" value="${s.max_downloads}"><button id="stMaxBtn">儲存</button></span></label>
    <label>工作記錄保留天數（0＝不自動清除）<span class="pathpick"><input id="stKeep" type="number" min="0" max="3650" value="${s.job_keep_days ?? 30}"><button id="stKeepBtn">儲存</button></span>
      <span class="fhint">超過天數的「已完成／失敗」工作會自動清掉；進行中的不會動。</span></label>
    <label>自動上傳 YouTube 的資料夾<span class="fhint">已移到「上傳」分頁</span></label>
    <label>cookies.txt（需要登入的影片用）：${s.cookies ? "已上傳（" + esc(s.cookies_sites.join("、")) + "）" : "還沒上傳"}
      <span class="pathpick"><input type="file" id="stCk" accept=".txt"><button id="stCkDel">刪除</button></span>
      <span class="fhint">在電腦瀏覽器登入網站後，用擴充功能（例如 Get cookies.txt LOCALLY）匯出 cookies.txt，再選擇上傳。</span></label>
    <label>Google 憑證檔（上傳 YouTube、雲端硬碟用）：${gc.ok ? "已設定" : "還沒設定"}
      <span class="pathpick"><input type="file" id="stGc" accept=".json"><button id="stGcDel">刪除</button></span>
      <span class="fhint">到 Google Cloud Console →「API 和服務」→「憑證」，建立「電視與受限輸入裝置」類型的 OAuth 用戶端，下載 JSON 後在這裡上傳。（需同時啟用 YouTube Data API v3 和 Google Drive API）</span></label>
    <label>通知（傳到手機）
      <span class="fhint">Telegram：和 @BotFather 建立機器人取得 token，再把機器人加進聊天後填 chat id。Webhook 可填 Discord、ntfy.sh 等網址。（LINE Notify 已經停止服務）</span>
      <input id="nTok" placeholder="Telegram Bot token" value="${esc(nf.tg_token || "")}">
      <input id="nChat" placeholder="Telegram chat id" value="${esc(nf.tg_chat || "")}">
      <input id="nHook" placeholder="Webhook 網址（Discord／ntfy，可留空）" value="${esc(nf.webhook || "")}">
      <span class="fhint">自動上傳：</span>
      <span class="pathpick"><label class="chk"><input type="checkbox" id="nOk" ${nf.on_ok ? "checked" : ""}> 成功</label>
        <label class="chk"><input type="checkbox" id="nFail" ${nf.on_fail ? "checked" : ""}> 失敗</label>
        <label class="chk"><input type="checkbox" id="nSkip" ${nf.on_skip ? "checked" : ""}> 太短略過</label></span>
      <span class="fhint">下載、訂閱、直播：</span>
      <span class="pathpick"><label class="chk"><input type="checkbox" id="nDlOk" ${nf.on_dl_ok ? "checked" : ""}> 下載完成</label>
        <label class="chk"><input type="checkbox" id="nDlFail" ${nf.on_dl_fail ? "checked" : ""}> 下載失敗</label>
        <label class="chk"><input type="checkbox" id="nSub" ${nf.on_sub ? "checked" : ""}> 訂閱有新影片</label>
        <label class="chk"><input type="checkbox" id="nLive" ${nf.on_live ? "checked" : ""}> 直播開始／結束錄影</label></span>
      <span class="pathpick"><button id="nSave">儲存</button><button id="nTest">傳測試通知</button></span></label>
    <label>磁碟剩餘空間低於幾 GB 就暫停下載／轉檔並通知（0＝不檢查）
      <span class="pathpick"><input id="stDisk" type="number" min="0" max="500" step="0.5" value="${s.disk_min_gb ?? 2}"><button id="stDiskBtn">儲存</button></span></label>
    <label>設定備份（資料夾、範本、直播錄影、訂閱…；不含密碼、登入、cookies）
      <span class="pathpick"><a class="btnlink" href="/api/config/export">匯出設定</a><input type="file" id="stImp" accept=".json"></span></label>
    <label>下載引擎（yt-dlp）：${esc(yt.version)}　<span class="fhint">每天自動更新</span><span><button id="stYt">立即更新下載引擎</button></span></label>
    <label>程式版本：${esc(INFO.version)}<span><button id="stUp">檢查程式更新</button></span></label></div>`);
  $("#stPwBtn").onclick = async () => { await api("/api/settings", {password: $("#stPw").value}); toast($("#stPw").value ? "已設定密碼" : "已取消密碼"); closeModal(); };
  $("#stKeepBtn").onclick = async () => { await api("/api/settings", {job_keep_days: +$("#stKeep").value || 0}); toast("已儲存"); };
  $("#nSave").onclick = async () => {
    await api("/api/notify", {tg_token: $("#nTok").value, tg_chat: $("#nChat").value, webhook: $("#nHook").value,
      on_ok: $("#nOk").checked, on_fail: $("#nFail").checked, on_skip: $("#nSkip").checked,
      on_dl_ok: $("#nDlOk").checked, on_dl_fail: $("#nDlFail").checked, on_sub: $("#nSub").checked, on_live: $("#nLive").checked}); toast("通知設定已儲存");
  };
  $("#nTest").onclick = async () => { try { await $("#nSave").onclick(); await api("/api/notify/test", {}); toast("已傳出測試通知，請看手機"); } catch (e) { toast(e.message); } };
  $("#stDiskBtn").onclick = async () => { await api("/api/settings", {disk_min_gb: +$("#stDisk").value || 0}); toast("已儲存"); checkDisk(); };
  $("#stImp").onchange = async e => {
    try { const r = await api("/api/config/import", {text: await e.target.files[0].text()}); toast(`已還原 ${r.n} 項設定`); closeModal(); loadAutoUpload(true); }
    catch (err) { toast(err.message); }
  };
  $("#stMaxBtn").onclick = async () => { await api("/api/settings", {max_downloads: +$("#stMax").value}); toast("已儲存"); };
  $("#stCk").onchange = async e => { const t = await e.target.files[0].text(); await api("/api/cookies", {text: t}); toast("已上傳 cookies.txt"); openSettings(); };
  $("#stCkDel").onclick = async () => { await api("/api/cookies", {text: ""}); toast("已刪除"); openSettings(); };
  $("#stGc").onchange = async e => {
    try { await api("/api/google/client", {text: await e.target.files[0].text()}); toast("已設定 Google 憑證"); openSettings(); }
    catch (err) { toast(err.message); }
  };
  $("#stGcDel").onclick = async () => { await api("/api/google/client", {text: ""}); toast("已刪除"); openSettings(); };
  $("#stYt").onclick = async e => { e.target.disabled = true; e.target.textContent = "更新中…"; const r = await api("/api/ytdlp-update", {}).catch(() => null); if (r) toast("下載引擎：" + r.version); openSettings(); };
  $("#stUp").onclick = () => checkUpdate(true);
}
$("#btnSettings").onclick = openSettings;
$("#btnModels").onclick = () => openModels();
async function openModels() {
  const r = await api("/api/models").catch(e => toast(e.message)); if (!r) return;
  MODELS_CACHE = r.models;
  const rows = r.models.map((m, i) => {
    const dl = m.installed ? "" : dlStatusLine(m.name);
    return `<div class="mrow"><div style="flex:1"><b>${esc(m.name)}</b><div class="hint">${m.installed ? `<span style="color:#2e7d32">● 已下載　${human(m.size)}</span>` : (dl ? esc(dl) : `<span style="color:#e65100">○ 未下載　約 ${m.mb} MB</span>`)}</div></div>
      ${m.installed ? `<button data-md="del" data-i="${i}">刪除</button>` : `<button class="accent" data-md="dl" data-i="${i}">下載</button>`}</div>`;
  }).join("");
  openModal("語音模型管理", `<div class="hint">模型資料夾：${esc(r.folder)}　共佔用 ${human(r.total)}　硬碟剩餘 ${human(r.free || 0)}</div>${rows}
    <div class="hint">Whisper、Breeze 的模型很大，NAS 的 CPU 辨識會很慢（建議 SenseVoice，或 Whisper 小／快速）。下載中斷後再按一次「下載」會從中斷處繼續。</div>`);
  $("#mBody").querySelectorAll("[data-md]").forEach(b => b.onclick = async () => {
    const m = r.models[+b.dataset.i];
    if (b.dataset.md === "dl") {
      if ([...JOBS.values()].some(j => ["run", "wait"].includes(j.state) && DL_JOBS.get(j.id) === m.name)) return toast("這個模型已經在下載了");
      const ids = await api("/api/jobs", {type: "op", op: "model_download", params: {model: m.name}}).catch(e => toast(e.message));
      if (ids && ids.ids) { ids.ids.forEach(i => DL_JOBS.set(i, m.name)); toast("已加入工作：下載模型"); closeModal(); jobsIntoView(); }
    } else {
      if (!confirm(`刪除模型「${m.name}」？之後要用時需要重新下載。`)) return;
      const d = await api("/api/models/delete", {name: m.name}).catch(e => toast(e.message));
      if (d) { toast(`已刪除，釋放 ${human(d.freed || 0)}`); openModels(); }
    }
  });
}

async function checkUpdate(manual) {
  let r;
  if (manual) { try { r = await api("/api/update"); } catch (e) { return; } }
  else { try { r = await (await fetch("/api/update")).json(); } catch (e) { return; } if (!r.ok) return; }
  const bar = $("#updateBar");
  if (r.newer) {
    bar.innerHTML = `有新版本 ${esc(r.latest)}（目前 ${esc(r.current)}）　${esc(r.notes || "")}<button class="accent" id="doUp">立即更新</button>`;
    bar.classList.remove("hidden");
    $("#doUp").onclick = () => runUpdate();
    if (manual) closeModal();
  } else if (manual) toast("已經是最新版 " + r.current);
  return r;
}

let UPDATING = false;
async function runUpdate() {
  if (UPDATING) return;
  // 更新會重新啟動程式，正在進行的工作會被中斷，先確認
  const jl = await api("/api/jobs").catch(() => ({jobs: []}));
  const busy = (jl.jobs || []).filter(j => j.state === "run" || j.state === "wait").length;
  if (busy && !confirm(`還有 ${busy} 個工作進行中（下載、轉檔、字幕或上傳）。\n更新會中斷這些工作，確定現在更新嗎？`)) return;
  UPDATING = true;
  const b = $("#doUp"); if (b) { b.disabled = true; b.textContent = "更新中…"; }
  toast("更新中，請稍候…", 8000);
  const u = await api("/api/update", {}).catch(() => null);
  UPDATING = false;
  if (u && u.updated) { toast("更新完成，重新啟動中…", 8000); setTimeout(() => hardReload(), 8000); }
  else if (b) { b.disabled = false; b.textContent = "立即更新"; }
}

// 點右上角的版本號：有新版就詢問後直接更新，沒有就顯示已是最新
async function clickVersion() {
  toast("檢查更新中…");
  let r;
  try { r = await api("/api/update"); } catch (e) { return; }
  if (!r.newer) return toast("已經是最新版 " + r.current);
  if (confirm(`有新版本 ${r.latest}（目前 ${r.current}）\n${r.notes || ""}\n\n要現在更新嗎？`)) runUpdate();
}

// ───────── 登入 ─────────
function showLogin() {
  if ($("#loginPw")) return;
  openModal("請輸入密碼", `<div class="row"><input id="loginPw" type="password" placeholder="密碼"><button class="accent" id="loginBtn">登入</button></div>`);
  const go = async () => {
    const r = await fetch("/api/login", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password: $("#loginPw").value})});
    if (r.ok) location.reload(); else toast("密碼不對");
  };
  $("#loginBtn").onclick = go; $("#loginPw").onkeydown = e => { if (e.key === "Enter") go(); }; $("#loginPw").focus();
}

// ───────── 啟動 ─────────
async function init() {
  const a = await (await fetch("/api/auth")).json();
  if (a.need && !a.authed) return showLogin();
  INFO = await api("/api/info");
  $("#ver").textContent = INFO.version;
  $("#ver").title = "點一下檢查並更新程式"; $("#ver").style.cursor = "pointer"; $("#ver").onclick = clickVersion;
  for (const t of INFO.transitions) $("#mTrans").insertAdjacentHTML("beforeend", `<option>${esc(t)}</option>`);
  renderMerge(); splitHint();
  const comp = INFO.ops.find(o => o.key === "compress");
  if (comp) renderForm("#compressForm", comp);
  opList("#subsList", "#subsForm", o => o.cat === "字幕", "subtitle_burn");
  opList("#toolsList", "#toolsForm", o => o.cat !== "字幕" && o.key !== "compress", "convert");
  ["dFmt", "dVq", "dAq", "dOut"].forEach(k => { const v = localStorage.getItem(k); if (v) $("#" + k).value = v; });
  if (!$("#dOut").value && INFO.roots.length) $("#dOut").value = INFO.data + "/" + INFO.roots[0];
  showTab(localStorage.getItem("tab") || "merge");
  await loadJobs(); loadSubs(); loadLive(); connectEvents(); checkUpdate(false);
}
init();


// ───────── 字幕編輯 ─────────
let SE_CUES = [];
function fmtT(x) { x = Math.max(0, x); const h = Math.floor(x / 3600), m = Math.floor(x % 3600 / 60), s = x % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${s.toFixed(3).padStart(6, "0")}`; }
async function pickSrt() { const ps = await browse({mode: "file", kind: "subtitle", title: "選擇字幕檔"}); if (ps) $("#seFile").value = ps; }
async function loadSrt() {
  const p = $("#seFile").value.trim(); if (!p) return toast("請先選擇字幕檔");
  try {
    const js = await api(`/api/sub/read?path=${encodeURIComponent(p)}`);
    SE_CUES = js.cues; renderCues();
  } catch (e) { toast(e.message); }
}
function renderCues() {
  const box = $("#seCues");
  if (!SE_CUES.length) { box.innerHTML = `<div class="empty">沒有字幕</div>`; return; }
  box.innerHTML = SE_CUES.map((c, i) => `<div class="cue"><span class="hint">${i + 1}</span>
    <input data-k="a" data-i="${i}" value="${fmtT(c.a)}" title="開始時間（秒數）"><input data-k="b" data-i="${i}" value="${fmtT(c.b)}" title="結束時間（秒數）">
    <input data-k="t" data-i="${i}" value="${esc(c.t)}" class="ct">
    <button data-del="${i}">✕</button></div>`).join("");
  box.querySelectorAll("input").forEach(inp => inp.onchange = () => {
    const c = SE_CUES[+inp.dataset.i], k = inp.dataset.k;
    if (k === "t") c.t = inp.value; else c[k] = parseT(inp.value, c[k]);
    renderCues();
  });
  box.querySelectorAll("button[data-del]").forEach(b => b.onclick = () => { SE_CUES.splice(+b.dataset.del, 1); renderCues(); });
}
function parseT(s, fallback) {
  const m = s.trim().split(":").map(Number);
  if (m.some(isNaN)) return fallback;
  return m.length === 3 ? m[0] * 3600 + m[1] * 60 + m[2] : m.length === 2 ? m[0] * 60 + m[1] : m[0];
}
async function saveSrt(asNew) {
  const p = $("#seFile").value.trim(); if (!p || !SE_CUES.length) return toast("請先載入字幕");
  let out = "";
  if (asNew) { out = p.replace(/\.srt$/i, "") + "_編輯.srt"; }
  try {
    const r = await api("/api/sub/save", {path: p, out, cues: SE_CUES});
    toast(`已儲存 ${r.n} 句字幕`);
  } catch (e) { toast(e.message); }
}

async function loadPlaylists(manual) {
  const sel = $("#uPlaylist"); if (!sel) return;
  const keep = sel.value;
  try {
    const r = await api("/api/youtube/playlists");
    sel.innerHTML = `<option value="">不加入播放清單</option>` + r.playlists.map(p => `<option value="${esc(p.name)}">${esc(p.name)}</option>`).join("");
    if (keep) sel.value = keep;
    if (manual) toast(`已讀取 ${r.playlists.length} 個播放清單`);
  } catch (e) { if (manual) toast(e.message); }
}

// ───────── 語音辨識模型狀態 ─────────
let MODELS_CACHE = null;
const DL_JOBS = new Map();      // 工作編號 → 模型名稱（下載中的模型）
function dlStatusLine(name) {
  const j = [...JOBS.values()].filter(x => DL_JOBS.get(x.id) === name).sort((a, b) => b.id - a.id)[0];
  if (!j) return "";
  if (j.state === "run") return `⬇ 下載中 ${Math.round(j.pct || 0)}%${j.speed ? "　" + j.speed : ""}${j.eta ? "　剩餘 " + j.eta : ""}`;
  if (j.state === "wait") return "⏳ 等待下載…";
  if (j.state === "fail") return `✘ 下載失敗：${j.detail || j.short || ""}（再按一次「下載」會從中斷處繼續）`;
  return "";
}
async function modelStatus(selId, force) {
  const st = $("#" + selId + "_st"); if (!st) return;
  if (!MODELS_CACHE || force !== false) MODELS_CACHE = await api("/api/models").then(r => r.models).catch(() => MODELS_CACHE || []);
  const m = MODELS_CACHE.find(x => x.name === $("#" + selId).value);
  if (!m) { st.textContent = ""; return; }
  const dl = m.installed ? "" : dlStatusLine(m.name);
  st.className = "mstat " + (m.installed ? "ok" : "no");
  if (dl) { st.textContent = dl; return; }
  st.textContent = m.installed ? `● 已下載（${human(m.size)}）` : `● 未下載（約 ${m.mb} MB，按「下載」或開始辨識時自動下載）`;
}

// ───────── 複製到剪貼簿（NAS 用 http 開時瀏覽器不給用 navigator.clipboard，改用舊方法）─────────
function copyText(t, msg) {
  const done = () => toast(msg || "已複製");
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(t).then(done, () => legacyCopy(t) && done());
  } else if (legacyCopy(t)) done();
  else prompt("請按 Ctrl+C 複製：", t);
}
function legacyCopy(t) {
  const ta = document.createElement("textarea");
  ta.value = t; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;top:-1000px;opacity:0";
  document.body.appendChild(ta); ta.select(); ta.setSelectionRange(0, t.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  ta.remove(); return ok;
}
function linkify(x) {
  return esc(x).replace(/https?:\/\/[^\s，。）)<]+/g, u => `<span class="cp" data-cp="${u}" title="點一下複製網址">${u}</span>`);
}
document.addEventListener("click", e => {
  const c = e.target.closest(".cp[data-cp]");
  if (c) { e.preventDefault(); copyText(c.dataset.cp.replace(/&amp;/g, "&"), "已複製網址：" + c.dataset.cp.replace(/&amp;/g, "&")); }
});

// ───────── 直播錄影 ─────────
async function loadLive() {
  const ul = $("#liveList"); if (!ul) return;
  const js = await api("/api/live").catch(() => null); if (!js) return;
  if (!js.live.length) { ul.innerHTML = `<div class="empty">還沒有直播</div>`; return; }
  ul.innerHTML = "";
  for (const c of js.live) {
    const li = document.createElement("li");
    const st = c.recording ? `<b style="color:#e53935">● 錄影中</b>` : esc(c.last_msg || "");
    li.innerHTML = `<span>${esc(c.name || c.url)}<br><small class="hint">${esc(c.url)} ・ ${c.enabled ? `每 ${Math.round(c.every_s / 60)} 分鐘檢查` : "已暫停"} ・ ${st}${c.last_check ? " ・ 上次 " + new Date(c.last_check * 1000).toLocaleTimeString("zh-TW", {hour12: false}) : ""}</small></span>
      <button data-a="check">立即檢查</button><button data-a="toggle">${c.enabled ? "暫停" : "啟用"}</button><button data-a="delete">刪除</button>`;
    li.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
      if (b.dataset.a === "delete" && !confirm("確定刪除這個直播？（已錄好的檔案不會刪）")) return;
      await api(`/api/live/${c.id}/${b.dataset.a}`, {});
      if (b.dataset.a === "check") toast("檢查中，幾秒後更新");
      setTimeout(loadLive, b.dataset.a === "check" ? 6000 : 0);
    });
    ul.appendChild(li);
  }
}
async function addLive() {
  const url = $("#lvUrl").value.trim();
  if (!url) return toast("請輸入直播網址");
  try {
    await api("/api/live", {url, every_s: +$("#lvEvery").value, out: $("#lvOut").value.trim()});
    $("#lvUrl").value = ""; toast("已新增，正在檢查是否開播"); setTimeout(loadLive, 500); setTimeout(loadLive, 8000);
  } catch (e) { toast(e.message); }
}
setInterval(() => { if (!document.hidden) loadLive(); }, 30000);

// ───────── 自動上傳（上傳分頁）─────────
let AU_WS = null;
let AU_MODELS = [];   // 字幕可選的模型（從 /api/models 讀）
// 稍後上傳：選什麼時候開始
function pickLater(p) {
  const now = new Date(), pad = n => String(n).padStart(2, "0");
  const at = (h, m) => { const d = new Date(); d.setHours(h, m, 0, 0); if (d <= now) d.setDate(d.getDate() + 1); return d; };   // 下一次的這個時間
  const day = d => d.toDateString() === now.toDateString() ? "今天" : "明天";
  const t23 = at(23, 0), t8 = at(8, 0), t16 = at(16, 15);
  const opts = [["1 小時後", new Date(+now + 3600e3)], ["3 小時後", new Date(+now + 3 * 3600e3)], ["6 小時後", new Date(+now + 6 * 3600e3)],
    [`${day(t23)}晚上 23:00`, t23], [`${day(t8)}早上 08:00`, t8], [`${day(t16)} 16:15（YouTube 額度重置後）`, t16]];
  const local = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const label = d => d.toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"});
  openModal(`稍後上傳：${p.host}`, `<div class="hint">${p.parts} 個片段，${human(p.size)}。到時間時如果還在錄影，會等錄完再上傳；檔案先放著不動。</div>
    <div class="later-opts">${opts.map(([t, d], k) => `<button data-lk="${k}">${t}<small>${label(d)}</small></button>`).join("")}</div>
    <div class="row"><label>自訂時間 <input type="datetime-local" id="laterAt" value="${local(opts[1][1])}" min="${local(now)}"></label><button class="accent" id="laterGo">確定</button></div>`);
  const send = async d => {
    if (!(d > new Date())) return toast("請選以後的時間");
    try {
      await api("/api/autoupload/act", {folder: p.folder, hkey: p.hkey, act: "later", at: Math.floor(+d / 1000)});
      closeModal(); toast(`已排定 ${label(d)} 開始上傳`); setTimeout(() => loadAutoUpload(false), 800);
    } catch (e) { toast(e.message); }
  };
  document.querySelectorAll("[data-lk]").forEach(b => b.onclick = () => send(opts[+b.dataset.lk][1]));
  $("#laterGo").onclick = () => send(new Date($("#laterAt").value));
}

function fmtLeft(sec) { sec = Math.max(0, Math.round(sec)); const m = Math.floor(sec / 60); return m >= 60 ? `${Math.floor(m / 60)} 小時 ${m % 60} 分` : `${m} 分 ${sec % 60} 秒`; }
let AU_LAST = "";
async function loadAutoUpload(full) {
  const box = $("#auPending"); if (!box) return;
  const r = await api("/api/autoupload").catch(() => null); if (!r) return;
  const auKey = JSON.stringify(r);
  if (!full && auKey === AU_LAST && AU_WS !== null) return;   // 內容沒變就不重畫
  AU_LAST = auKey;
  if (full || AU_WS === null) {
    api("/api/models").then(m => { AU_MODELS = m.models || []; fillUSubModel(); if (AU_WS) drawAuWS(); }).catch(() => {});
    AU_WS = r.watches.filter(w => w.action === "upload").map(w => ({dir: w.dir, gap: w.gap || 30, title: w.title || "", desc: w.desc || "", privacy: w.privacy || "", tags: w.tags || "", playlist: w.playlist || "", minlen: w.minlen ?? 3, subs: !!w.subs, sub_model: w.sub_model || "", manual: !!w.manual, window: w.window || ""}));
    $("#auOrder").value = r.up_order || "oldest";
    $("#auLimit").value = r.yt_limit ?? 6;
    $("#auToday").textContent = `今天已上傳 ${r.yt_today || 0} 支` + (r.yt_limit ? `／上限 ${r.yt_limit} 支` : "");
    $("#auKeep").value = r.done_keep_days || 0;
    $("#auDel").checked = !!r.done_delete;
    $("#auThumb").checked = !!r.up_thumb;
    drawAuWS();
    $("#auTitle").value = r.tpl.title || ""; $("#auDesc").value = r.tpl.desc || "";
    $("#auPrev").textContent = "範例：" + r.preview;
  }
  $("#uQuota").textContent = `這個額度週期（每天 16:10 起算）已上傳 ${r.today} 支到 YouTube，上一個週期傳了 ${r.prev_today || 0} 支（YouTube 每天大約只能上傳 6 支，${new Date(r.reset_at * 1000).toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"})} 重置）`;
  let h = "";
  if (!r.watches.length) h += `<div class="empty">還沒有設定自動上傳的資料夾</div>`;
  else if (!r.pending.length) h += `<div class="empty">目前沒有等待上傳的直播</div>`;
  r.pending.forEach((p, i) => {
    const fmtAt = t => new Date(t * 1000).toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"});
    if (p.later) {                                // 稍後上傳
      h += `<div class="au-p st-later"><div class="au-info"><b>${esc(p.host)}</b>　${p.parts} 個片段，${human(p.size)}　`
        + `<span class="c-left">🕒 ${fmtAt(p.later)} 開始上傳</span>（還有 ${fmtLeft(p.left)}${p.recording ? "，目前還在錄影，錄完才會上傳" : ""}）</div>`
        + `<span class="au-act"><button data-au="later" data-i="${i}">改時間</button><button data-au="later_cancel" data-i="${i}">取消稍後</button>`
        + `<button class="accent" data-au="now" data-i="${i}">⬆ 立即上傳</button><button data-au="skip" data-i="${i}">這場不上傳</button></span></div>`;
      return;
    }
    h += `<div class="au-p ${p.recording ? "st-rec" : p.manual ? "st-manual" : "st-wait"}"><div class="au-info"><b>${esc(p.host)}</b>　${p.parts} 個片段，${human(p.size)}　` + (p.recording
      ? `<span class="tag tag-rec">● 還在錄影中</span>` + (p.want ? `　<span class="c-left">✅ 已標記：錄完就上傳</span>`
        : p.manual ? `　<span class="c-left">⏸ 錄完不會自動上傳（手動確認）</span>`
        : `　<span class="c-left">✅ 錄完後會自動上傳（再等 ${Math.round((p.gap || 1800) / 60)} 分鐘沒新檔）</span>`)
      : p.manual ? `<span class="c-left">錄完了，等你確認</span>（要上傳請按右邊的「這場要上傳」）`
      : p.window ? `<span class="c-left">⏰ 錄完了，等到上傳時段 ${esc(p.window)} 才開始</span>`
      : `<span class="c-left">${fmtLeft(p.left)}後開始${p.parts > 1 ? "合併並" : ""}上傳</span>（${Math.round(p.gap / 60)} 分鐘沒有新錄影就當作直播結束）`)
      + `</div><span class="au-act">${p.recording ? (p.want ? "" : `<button class="accent" data-au="want" data-i="${i}">這場要上傳</button>`) : `<button class="accent" data-au="now" data-i="${i}">⬆ ${p.manual ? "這場要上傳" : "立即上傳"}</button>`}<button data-au="later" data-i="${i}">🕒 稍後上傳</button><button data-au="skip" data-i="${i}">這場不上傳</button></span></div>`;
  });
  for (const q of r.retry) h += `<div class="au-p st-retry">⏳ ${esc(q.title)}：YouTube 額度用完，${new Date(q.at * 1000).toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"})} 自動重試</div>`;
  box.innerHTML = h;
  box.querySelectorAll("[data-au]").forEach(b => b.onclick = async () => {
    const p = r.pending[+b.dataset.i], act = b.dataset.au;
    if (act === "later") return pickLater(p);
    if (act === "later_cancel" && !confirm(`取消「${p.host}」這場的稍後上傳？會回到原本的自動上傳規則。`)) return;
    if (act === "skip" && !confirm(`「${p.host}」這場（${p.parts} 個片段）不要自動上傳？檔案不會刪除，之後也不會再自動上傳這幾個片段。`)) return;
    if (act === "want" && !confirm(`「${p.host}」這場錄完後就直接上傳（不用等 ${Math.round(p.gap / 60)} 分鐘的直播結束判定）？`)) return;
    if (act === "now" && !confirm(`現在就${p.parts > 1 ? `合併 ${p.parts} 個片段並` : ""}上傳「${p.host}」這場？之後如果主播又開播，新的錄影會算成另一場。`)) return;
    try {
      await api("/api/autoupload/act", {folder: p.folder, hkey: p.hkey, act});
      toast(act === "now" ? "已開始處理，馬上會出現在下方工作清單" : act === "want" ? "已標記，這場錄完就會上傳"
        : act === "later_cancel" ? "已取消稍後上傳" : "已略過這場");
      setTimeout(() => loadAutoUpload(false), 1500);
    } catch (e) { toast(e.message); }
  });
  $("#auHist").innerHTML = r.history.length ? `<div class="au-hhead"><span class="hint">最近自動上傳</span><button class="ghost" data-hclear="1" title="清除下面全部記錄（不會刪除 YouTube 上的影片）">🗑 清除全部記錄</button></div>` + r.history.map(x =>
    `<div class="au-h st-${x.state === "done" ? "ok" : x.state === "skip" ? "skip" : "bad"}"><button class="ghost au-x" data-hrm="${x.t}" title="移除這筆記錄">✕</button>${new Date(x.t * 1000).toLocaleString("zh-TW", {hour12: false, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"})}　${x.state === "done" ? "✔" : x.state === "skip" ? "⏭" : "✘"} ${esc(x.title.replace(/^自動(合併 \d+ 段並)?上傳 YouTube：/, ""))}　${(x.links || []).map(u => `<span class="cp" data-cp="${esc(u)}" title="點一下複製">${esc(u)}</span>`).join(" ")}${x.state !== "done" ? `<small class="hint">　${esc(x.status)}</small>` : ""}</div>`).join("") : "";
}
document.addEventListener("click", async e => {      // 移除自動上傳記錄
  const rm = e.target.closest("[data-hrm]"), cl = e.target.closest("[data-hclear]");
  if (!rm && !cl) return;
  if (cl && !confirm("清除全部自動上傳記錄？（只清掉這個清單，不會刪除 YouTube 上的影片或檔案）")) return;
  try { await api("/api/autoupload/hist", rm ? {act: "remove", t: +rm.dataset.hrm} : {act: "clear"}); toast(rm ? "已移除這筆記錄" : "已清除全部記錄"); loadAutoUpload(false); }
  catch (err) { toast(err.message); }
});
const _auT = {};
function auPreview(i) {
  clearTimeout(_auT[i]);
  _auT[i] = setTimeout(async () => {
    const w = AU_WS[i], box = document.querySelector(`[data-pv="${i}"]`); if (!w || !box) return;
    const r = await api("/api/autoupload/preview", {dir: w.dir, title: w.title || $("#auTitle").value.trim(), desc: w.desc || $("#auDesc").value}).catch(() => null);
    if (!r) return;
    box.innerHTML = `<div class="hint">預覽（${r.real ? "用這個資料夾最新的錄影" : "範例檔名"}：${esc(r.name)}）</div><div><b>標題：</b>${esc(r.title)}</div>${r.desc ? `<div style="white-space:pre-wrap"><b>說明：</b>${esc(r.desc)}</div>` : ""}` + r.warn.map(x => `<div class="mwarn">⚠ ${esc(x)}</div>`).join("");
  }, 400);
}
function fillUSubModel() {
  const sel = $("#uSubModel"); if (!sel) return;
  const cur = sel.value; sel.innerHTML = auModelOpts(cur);
}
function auModelOpts(cur) {
  const sv = (AU_MODELS.find(m => m.name.includes("SenseVoice")) || {}).name || "";
  const sel = cur || sv;
  const list = AU_MODELS.length ? AU_MODELS : (sv ? [{name: sv, installed: false}] : []);
  return list.map(m => `<option value="${esc(m.name)}"${m.name === sel ? " selected" : ""}>${esc(m.name)}${m.installed ? "" : "（未下載，第一次會自動下載）"}</option>`).join("");
}
function drawAuWS() {
  const el = $("#auWList");
  el.innerHTML = AU_WS.length ? AU_WS.map((w, i) => `<div class="wrow wcard"><div class="wno">${i + 1}</div><span class="pathpick"><input data-i="${i}" class="wdir" value="${esc(w.dir)}" placeholder="選擇資料夾"><button data-pick="${i}">📁 選擇</button></span>
    <label class="wgap">直播結束判定<input data-g="${i}" type="number" min="1" max="720" value="${w.gap}">分鐘</label><button class="ghost" data-del="${i}" title="移除這個資料夾（不會刪除檔案）">✕ 移除</button>
    <details class="wtpl"${w.title || w.desc || w.privacy || w.tags || w.playlist ? " open" : ""}><summary>這個資料夾自己的設定${w.title || w.desc || w.privacy || w.tags || w.playlist ? "（已設定）" : "（留空＝用共用設定）"}</summary>
      <input data-t="${i}" value="${esc(w.title || "")}" placeholder="標題範本，例如 【{主播}】{日期} 直播" style="width:100%">
      <textarea data-d="${i}" rows="3" placeholder="說明範本（可用 {檔名} {主播} {標題} {日期} {時間} {片段數}）" style="width:100%">${esc(w.desc || "")}</textarea>
      <div class="wopts"><label>隱私<select data-p="${i}"><option value="">預設（公開）</option><option value="public"${w.privacy === "public" ? " selected" : ""}>公開</option><option value="unlisted"${w.privacy === "unlisted" ? " selected" : ""}>不公開（有連結的人）</option><option value="private"${w.privacy === "private" ? " selected" : ""}>私人</option></select></label>
        <label>標籤<input data-tg="${i}" value="${esc(w.tags || "")}" placeholder="用逗號分開"></label>
        <label>播放清單<input data-pl="${i}" value="${esc(w.playlist || "")}" placeholder="留空＝依主播名稱自動對應"></label>
        <label class="chk"><input data-sb="${i}" type="checkbox"${w.subs ? " checked" : ""}> 上傳前先自動產生字幕（沒有模型會先自動下載）</label>
        <label>字幕模型<select data-sm="${i}">${auModelOpts(w.sub_model)}</select></label>
        <label class="chk"><input data-mn="${i}" type="checkbox"${w.manual ? " checked" : ""}> 手動確認：錄完不自動上傳，我按「這場要上傳」才上傳</label>
        <label>只在這個時段上傳<input data-wn="${i}" value="${esc(w.window || "")}" placeholder="例 02:00-08:00，留空＝隨時" style="width:170px"></label>
        <label>短於<input data-ml="${i}" type="number" min="0" max="600" value="${w.minlen ?? 3}" style="width:60px">分鐘不上傳（0＝都上傳）</label></div>
      <div class="wprev" data-pv="${i}"></div>
      <div class="row"><button class="accent" data-sv="${i}">💾 儲存這個資料夾的設定</button></div></details></div>`).join("")
    : `<div class="empty">還沒有設定資料夾，按下面「＋ 新增資料夾」。可以設定很多個，每個資料夾各自有標題、隱私、字幕等設定。</div>`;
  const cnt = $("#auCount"); if (cnt) cnt.textContent = AU_WS.length ? `已設定 ${AU_WS.length} 個資料夾` : "資料夾有新錄影就上傳到 YouTube";
  el.querySelectorAll(".wdir").forEach(x => x.onchange = () => AU_WS[+x.dataset.i].dir = x.value.trim());
  el.querySelectorAll("[data-g]").forEach(x => x.onchange = () => AU_WS[+x.dataset.g].gap = +x.value || 30);
  el.querySelectorAll("[data-t]").forEach(x => x.oninput = () => { AU_WS[+x.dataset.t].title = x.value; auPreview(+x.dataset.t); });
  el.querySelectorAll("[data-d]").forEach(x => x.oninput = () => { AU_WS[+x.dataset.d].desc = x.value; auPreview(+x.dataset.d); });
  el.querySelectorAll("[data-p]").forEach(x => x.onchange = () => AU_WS[+x.dataset.p].privacy = x.value);
  el.querySelectorAll("[data-tg]").forEach(x => x.onchange = () => AU_WS[+x.dataset.tg].tags = x.value);
  el.querySelectorAll("[data-pl]").forEach(x => x.onchange = () => AU_WS[+x.dataset.pl].playlist = x.value.trim());
  el.querySelectorAll("[data-sb]").forEach(x => x.onchange = () => AU_WS[+x.dataset.sb].subs = x.checked);
  el.querySelectorAll("[data-sm]").forEach(x => x.onchange = () => AU_WS[+x.dataset.sm].sub_model = x.value);
  el.querySelectorAll("[data-mn]").forEach(x => x.onchange = () => AU_WS[+x.dataset.mn].manual = x.checked);
  el.querySelectorAll("[data-wn]").forEach(x => x.onchange = () => AU_WS[+x.dataset.wn].window = x.value.trim());
  el.querySelectorAll("[data-ml]").forEach(x => x.onchange = () => AU_WS[+x.dataset.ml].minlen = Math.max(0, +x.value || 0));
  AU_WS.forEach((_, i) => auPreview(i));
  el.querySelectorAll("[data-pick]").forEach(b => b.onclick = async () => {
    const d = await browse({mode: "folder", title: "選擇要自動上傳的資料夾"}); if (d) { AU_WS[+b.dataset.pick].dir = d; drawAuWS(); } });
  el.querySelectorAll("[data-sv]").forEach(b => b.onclick = () => $("#auSave").click());
  el.querySelectorAll("[data-del]").forEach(b => b.onclick = () => { AU_WS.splice(+b.dataset.del, 1); drawAuWS(); });
}
document.addEventListener("DOMContentLoaded", () => {
  if (!$("#auAdd")) return;
  $("#auAdd").onclick = async () => {
    AU_WS.push({dir: "", gap: 30, title: "", desc: "", privacy: "", tags: "", playlist: "", minlen: 3, subs: false, sub_model: "", manual: false, window: ""}); drawAuWS();
    const d = await browse({mode: "folder", title: "選擇要自動上傳的資料夾"});
    if (d) { AU_WS[AU_WS.length - 1].dir = d; drawAuWS(); }
  };
  // 折疊面板：記住你上次展開／收起的狀態；② 和 ④ 預設收起
  document.querySelectorAll("#tab-upload details.fold").forEach(d => {
    let saved = null; try { saved = localStorage.getItem("fold_" + d.dataset.fold); } catch (e) {}
    if (saved === "1") d.open = true; else if (saved === "0") d.open = false;
    d.addEventListener("toggle", () => { try { localStorage.setItem("fold_" + d.dataset.fold, d.open ? "1" : "0"); } catch (e) {} });
  });
  const us = $("#uSubs"), ub = $("#uYt");
  const syncSubs = () => $("#uSubModelBox").classList.toggle("hidden", !(us.checked && ub.checked));
  if (us) { us.onchange = syncSubs; ub.addEventListener("change", syncSubs); syncSubs(); }
  $("#auSave").onclick = auSaveAll;
  async function auSaveAll() {
    const list = AU_WS.filter(w => w.dir).map(w => ({dir: w.dir, action: "upload", gap: w.gap, title: w.title || "", desc: w.desc || "", privacy: w.privacy || "", tags: w.tags || "", playlist: w.playlist || "", minlen: w.minlen ?? 3, subs: !!w.subs, sub_model: w.sub_model || "", manual: !!w.manual, window: w.window || ""}));
    try {
      const r = await api("/api/settings", {watches: list, done_keep_days: +$("#auKeep").value || 0, done_delete: $("#auDel").checked, up_thumb: $("#auThumb").checked, up_order: $("#auOrder").value, yt_daily_limit: +$("#auLimit").value || 0, up_tpl: {title: $("#auTitle").value.trim(), desc: $("#auDesc").value}});
      toast(r.baseline ? `已儲存 ${list.length} 個資料夾。新加入資料夾裡現有的 ${r.baseline} 個錄影檔不會上傳，只上傳之後新錄的` : `已儲存（${list.length} 個資料夾）`, 7000);
      loadAutoUpload(true);
    } catch (e) { toast(e.message); }
  }
});
document.addEventListener("click", e => { if (e.target.closest("#tabs button[data-tab=upload]")) loadAutoUpload(true); });
setInterval(() => { if (!document.hidden && !$("#tab-upload").classList.contains("hidden") && $("#tab-upload").offsetParent) loadAutoUpload(false); }, 15000);

// ───────── 磁碟空間警告 ─────────
async function checkDisk() {
  const r = await api("/api/disk").catch(() => null); const bar = $("#diskBar"); if (!r || !bar) return;
  if (r.low) { bar.textContent = `⚠ NAS 磁碟空間不足：剩 ${human(r.free)}（低於 ${human(r.min)}），下載與轉檔已暫停，清出空間後會自動繼續`; bar.classList.remove("hidden"); }
  else bar.classList.add("hidden");
}
checkDisk(); setInterval(() => { if (!document.hidden) checkDisk(); }, 60000);
// 分頁切回來時馬上更新一次（背景時不輪詢，省 NAS 資源）
document.addEventListener("visibilitychange", () => { if (!document.hidden) { loadSubs(); loadLive(); checkDisk(); } });


// 字體大小 A− / A+（記在這個瀏覽器）
(function () {
  let z = 1;
  try { z = parseFloat(localStorage.getItem("vt_zoom")) || 1; } catch (e) {}
  const apply = () => {
    document.body.style.zoom = z; try { localStorage.setItem("vt_zoom", z); } catch (e) {}
    document.getElementById("fzUp").title = `字體放大（目前 ${Math.round(z * 100)}%）`;
    document.getElementById("fzPct").textContent = Math.round(z * 100) + "%";
  };
  apply();
  const step = d => { z = Math.min(1.8, Math.max(0.7, Math.round((z + d) * 100) / 100)); apply(); };
  document.getElementById("fzDown").onclick = () => step(-0.1);
  document.getElementById("fzPct").onclick = () => { z = 1; apply(); };
  document.getElementById("fzUp").onclick = () => step(0.1);
})();

// 深色／淺色／跟隨系統
(function () {
  const modes = ["auto", "light", "dark"], names = {auto: "🌓 自動", light: "☀ 淺色", dark: "🌙 深色"};
  let m = "auto"; try { m = localStorage.getItem("vt_theme") || "auto"; } catch (e) {}
  const b = document.getElementById("btnTheme");
  const apply = () => { document.documentElement.dataset.theme = m; b.textContent = names[m]; try { localStorage.setItem("vt_theme", m); } catch (e) {} };
  b.onclick = () => { m = modes[(modes.indexOf(m) + 1) % 3]; apply(); };
  apply();
})();

// 工作佇列：預估全部做完的時間（只算進行中、有剩餘時間的）
function etaSec(t) {
  const m = String(t || "").match(/(\d+):(\d+)(?::(\d+))?/);
  if (!m) return 0;
  return m[3] !== undefined ? (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]) : (+m[1]) * 60 + (+m[2]);
}
function totalEta(list) {
  const run = list.filter(j => j.state === "run" && j.eta);
  if (!run.length) return "";
  const sec = Math.max(...run.map(j => etaSec(j.eta)));
  if (!sec) return "";
  const at = new Date(Date.now() + sec * 1000);
  return `進行中的工作預計 ${at.toLocaleTimeString("zh-TW", {hour12: false, hour: "2-digit", minute: "2-digit"})} 前做完`;
}

// 上傳統計（展開 ⑤ 時載入）
(function () {
  const box = document.querySelector('[data-fold="u5"]');
  if (!box) return;
  const gb = b => (b / 1073741824).toFixed(1) + " GB";
  const table = (o, del) => {
    const rows = Object.entries(o).sort((a, b) => b[1].ok - a[1].ok);
    if (!rows.length) return '<div class="empty">還沒有資料</div>';
    return '<table><tr><th>主播</th><th>成功</th><th>失敗</th><th>大小</th>' + (del ? '<th></th>' : '') + '</tr>' +
      rows.map(([h, e]) => `<tr><td>${esc(h)}</td><td>${e.ok}</td><td>${e.fail}</td><td>${gb(e.size)}</td>` +
        (del ? `<td><button class="small" data-del-host="${esc(h)}">刪除</button></td>` : '') + '</tr>').join("") + "</table>";
  };
  const del = async body => {
    const r = await api("/api/upstats/delete", body).catch(() => null);
    if (r) { toast(`已刪除 ${r.deleted} 筆紀錄`); load(); }
  };
  const load = async () => {
    const r = await api("/api/upstats").catch(() => null);
    if (!r) { $("#upStats").textContent = "讀取失敗"; return; }
    const sum = o => Object.values(o).reduce((s, e) => ({ok: s.ok + e.ok, size: s.size + e.size}), {ok: 0, size: 0});
    const m = sum(r.this), t = sum(r.all), w = sum(r.week || {});
    $("#stSum").textContent = `${r.month} 上傳 ${m.ok} 支（${gb(m.size)}）`;
    const reasons = Object.entries(r.reasons || {}).sort((a, b) => b[1] - a[1]);
    const reasonTbl = reasons.length
      ? '<table><tr><th>失敗原因</th><th>次數</th></tr>' + reasons.map(([k, n]) => `<tr><td>${esc(k)}</td><td>${n}</td></tr>`).join("") + "</table>"
      : '<div class="empty">沒有失敗紀錄</div>';
    $("#upStats").innerHTML = `<h4>最近 7 天（${w.ok} 支成功，${gb(w.size)}）</h4>${table(r.week || {})}` +
      `<h4>本月（${r.month}）</h4>${table(r.this)}<h4>累計（從開始記錄）</h4>${table(r.all, true)}<h4>失敗原因（累計）</h4>${reasonTbl}` +
      `<div class="hint">累計共 ${t.ok} 支成功，${gb(t.size)}；NAS 剩餘空間 ${gb(r.disk.free)}</div>` +
      (r.n_all ? `<div class="btnrow"><button class="danger" id="upDelAll">清空全部上傳紀錄</button></div>` : "");
  };
  box.addEventListener("toggle", () => { if (box.open) load(); });
  box.addEventListener("click", e => {
    const h = e.target.closest("[data-del-host]");
    if (h) {
      const host = h.dataset.delHost;
      if (confirm(`要刪除「${host}」的所有上傳紀錄嗎？\n（只刪紀錄，不會刪影片或 YouTube 上的影片）`)) del({host});
      return;
    }
    if (e.target.closest("#upDelAll")) {
      if (confirm("要清空全部上傳紀錄嗎？\n（只刪紀錄，不會刪影片或 YouTube 上的影片，之後的統計會從零開始）")) del({all: true});
    }
  });
})();
