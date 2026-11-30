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
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => showTab(b.dataset.tab));

// ───────── 對話框 ─────────
function openModal(title, html) { $("#mTitle").textContent = title; $("#mBody").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); $("#mBody").innerHTML = ""; }
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

// ───────── NAS 檔案瀏覽 ─────────
// mode: file（單選）、files（多選）、folder（選資料夾）、save（選資料夾＋檔名）
function browse({mode = "file", kind = "", title = "選擇檔案", start = "", name = ""} = {}) {
  return new Promise(resolve => {
    let cur = start || localStorage.getItem("lastDir") || "";
    let sel = new Set();
    openModal(title, `<div class="fs"><div class="row"><button id="fsUp">⬆ 上一層</button>
      <button id="fsMk">＋ 新資料夾</button><label class="chk" style="margin-left:auto"><button id="fsUpBtn">⬆ 上傳到這裡</button></label>
      <input type="file" id="fsFile" multiple class="hidden"></div>
      <div class="path" id="fsPath"></div><div class="items" id="fsItems"></div>
      ${mode === "save" ? `<label style="margin-top:8px">檔名<input id="fsName" value="${esc(name)}"></label>` : ""}
      <div class="row" style="justify-content:flex-end"><span class="hint" id="fsSel"></span>
      <button onclick="closeModal()">取消</button><button class="accent" id="fsOk">${mode === "folder" ? "選這個資料夾" : "確定"}</button></div></div>`);
    async function load(path) {
      let js;
      try { js = await api("/api/fs?" + new URLSearchParams({path, kind: mode.startsWith("file") ? kind : ""})); }
      catch (e) { if (path) return load(""); return; }
      cur = js.path; sel.clear(); localStorage.setItem("lastDir", cur);
      $("#fsPath").textContent = cur; $("#fsUp").disabled = !js.parent;
      $("#fsUp").onclick = () => load(js.parent);
      const items = $("#fsItems"); items.innerHTML = "";
      if (!js.dirs.length && !js.files.length) items.innerHTML = `<div class="empty">（這個資料夾沒有${mode.startsWith("file") ? "符合的檔案" : "子資料夾"}）</div>`;
      for (const d of js.dirs) {
        const el = document.createElement("div"); el.className = "it";
        el.innerHTML = `<span>📁</span><span class="n">${esc(d.name)}</span>`;
        el.onclick = () => load(d.path); items.appendChild(el);
      }
      if (mode !== "folder") for (const f of js.files) {
        const el = document.createElement("div"); el.className = "it";
        el.innerHTML = `<span>${mode === "files" ? "☐" : "📄"}</span><span class="n">${esc(f.name)}</span><span class="z">${human(f.size)}</span>`;
        el.onclick = () => {
          if (mode === "save") { $("#fsName").value = f.name; return; }
          if (mode === "file") { closeModal(); resolve(f.path); return; }
          if (sel.has(f.path)) sel.delete(f.path); else sel.add(f.path);
          el.classList.toggle("sel", sel.has(f.path)); el.firstChild.textContent = sel.has(f.path) ? "☑" : "☐";
          $("#fsSel").textContent = sel.size ? `已選 ${sel.size} 個` : "";
        };
        items.appendChild(el);
      }
    }
    $("#fsOk").onclick = () => {
      if (mode === "folder") { closeModal(); resolve(cur); }
      else if (mode === "save") { const n = $("#fsName").value.trim(); closeModal(); resolve(n ? cur + "/" + n : ""); }
      else if (mode === "files") { closeModal(); resolve([...sel]); }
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
async function pickMerge() { const ps = await browse({mode: "files", kind: "video", title: "選擇要合併的影片（可以多選）"}); if (ps && ps.length) { mergeFiles.push(...ps); renderMerge(); } }
function renderMerge() {
  const ol = $("#mergeList"); ol.innerHTML = "";
  if (!mergeFiles.length) { ol.innerHTML = `<div class="empty">按「＋ 加入影片…」選擇 NAS 上的影片</div>`; return; }
  mergeFiles.forEach((f, i) => {
    const li = document.createElement("li");
    li.innerHTML = `<span>${esc(base(f))}</span><button ${i ? "" : "disabled"}>↑</button><button ${i < mergeFiles.length - 1 ? "" : "disabled"}>↓</button><button>✕</button>`;
    const [up, dn, rm] = li.querySelectorAll("button");
    up.onclick = () => { [mergeFiles[i - 1], mergeFiles[i]] = [mergeFiles[i], mergeFiles[i - 1]]; renderMerge(); };
    dn.onclick = () => { [mergeFiles[i + 1], mergeFiles[i]] = [mergeFiles[i], mergeFiles[i + 1]]; renderMerge(); };
    rm.onclick = () => { mergeFiles.splice(i, 1); renderMerge(); };
    ol.appendChild(li);
  });
}
async function startMerge() {
  if (mergeFiles.length < 2) return toast("至少要選兩個影片");
  await api("/api/jobs", {type: "merge", files: mergeFiles, mode: $("#mMode").value, transition: $("#mTrans").value,
    tdur: $("#mTdur").value, output: $("#mOut").value.trim()});
  toast("已加入工作：合併"); jobsIntoView();
}

// ───────── 分割 ─────────
const SPLIT_HINT = {
  every: ["每段長度", "例如 10:00（每 10 分鐘一段）或 60（每 60 秒）"],
  parts: ["段數", "例如 3（平均切成 3 段）"],
  at: ["切開的時間點", "例如 1:30 5:00 12:45（用空格或逗號分開）"],
  clip: ["要擷取的片段", "例如 0:10-0:45 2:00-2:30（開始-結束，用空格分開）"],
  delete: ["要刪除的片段", "例如 0:00-0:05 1:00-1:30"],
  lengths: ["每段長度", "例如 30 1:00 45（剩下的自成最後一段）"]};
function splitHint() {
  const h = SPLIT_HINT[$("#sHow").value];
  $("#sValLabel").textContent = h[0]; $("#sVal").placeholder = h[1];
  $("#sHint").textContent = "時間格式：秒數、分:秒 或 時:分:秒。快速模式（不勾精準）很快、畫質不變，但切點可能早一兩秒。";
  $("#sMerge").parentElement.classList.toggle("hidden", $("#sHow").value !== "clip");
}
function previewSplit() {
  const v = $("#sPreview"), f = $("#sFile").value;
  if (!f) return v.classList.add("hidden");
  v.src = "/api/file?" + new URLSearchParams({path: f}); v.classList.remove("hidden");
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
      case "int": case "float": inp = `<input type="number" id="${id}" value="${esc(val)}" ${f.lo != null ? `min="${f.lo}"` : ""} ${f.hi != null ? `max="${f.hi}"` : ""} step="${f.step || (f.kind === "int" ? 1 : "any")}">`; break;
      case "video": case "audio": case "image": case "subtitle":
        inp = `<span class="pathpick"><input id="${id}" value="" placeholder="按右邊選擇"><button type="button" data-pick="${f.kind}" data-id="${id}">選擇…</button></span>`; break;
      case "images":
        inp = `<span class="pathpick"><input id="${id}" readonly placeholder="可以選很多張" data-list="[]"><button type="button" data-pickm="image" data-id="${id}">選擇…</button></span>`; break;
      case "output": inp = `<span class="pathpick"><input id="${id}" value="" placeholder="留空＝自動命名，存在原檔旁邊"><button type="button" data-save="${id}">…</button></span>`; break;
      case "outdir": inp = `<span class="pathpick"><input id="${id}" value="" placeholder="留空＝自動"><button type="button" data-dir="${id}">…</button></span>`; break;
      default: inp = `<input id="${id}" value="${esc(val)}">`;
    }
    h += `<label data-f="${f.key}">${esc(f.label)}${inp}${hint}</label>`;
  }
  h += `</div><div class="row"><button class="accent big" id="go_${op.key}">▶ 開始</button></div></div>`;
  el.innerHTML = h;
  el.querySelectorAll("[data-pick]").forEach(b => b.onclick = async () => { const p = await browse({kind: KIND_EXT[b.dataset.pick]}); if (p) $("#" + b.dataset.id).value = p; });
  el.querySelectorAll("[data-pickm]").forEach(b => b.onclick = async () => { const ps = await browse({mode: "files", kind: "image", title: "選擇圖片（可以多選）"}); if (ps && ps.length) { const i = $("#" + b.dataset.id); i.dataset.list = JSON.stringify(ps); i.value = `${ps.length} 張：${ps.map(base).join("、")}`; } });
  el.querySelectorAll("[data-save]").forEach(b => b.onclick = () => pickSave(b.dataset.save));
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
async function startDownload() {
  const urls = ($("#dUrls").value.match(/https?:\/\/[^\s"'<>，。]+/g) || []);
  if (!urls.length) return toast("沒有找到網址");
  const out = $("#dOut").value.trim();
  if (!out) return toast("請選擇要存到哪個 NAS 資料夾");
  localStorage.setItem("dOut", out);
  ["dFmt", "dVq", "dAq"].forEach(k => localStorage.setItem(k, $("#" + k).value));
  const common = {type: "download", fmt: $("#dFmt").value, vq: $("#dVq").value, aq: $("#dAq").value, out};
  const singles = [];
  for (const u of urls) {
    const isList = /[?&]list=(?!RD|UL)/.test(u) || /youtube\.com\/playlist\?/.test(u) || /youtube\.com\/(@|channel\/|c\/|user\/)/.test(u);
    if (isList && confirm(`這是播放清單或頻道：\n${u}\n\n按「確定」下載整個清單（最多 500 部），按「取消」只下載這一部。`)) {
      let url = u;
      if (/youtube\.com\/(@|channel\/|c\/|user\/)/.test(u) && !/\/(videos|shorts|streams|playlists)/.test(u)) url = u.replace(/\/?(\?.*)?$/, "/videos$1");
      await api("/api/jobs", {...common, urls: [url], playlist: true});
    } else singles.push(isList && /[?&]v=/.test(u) ? u.replace(/[&?]list=[^&]+/, "") : u);
  }
  if (singles.length) await api("/api/jobs", {...common, urls: singles});
  $("#dUrls").value = ""; toast(`已加入 ${urls.length} 個下載`); jobsIntoView();
}

// ───────── 工作清單 ─────────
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
  const prog = run ? `${j.pct > 0 ? `<b class="c-pct">${Math.round(j.pct)}%</b>` : ""}${speed ? `<span class="c-speed">磁碟速度 ${esc(speed)}</span>` : ""}<span class="c-used" data-used="${j.id}">${esc(usedText(j))}</span>${left ? `<span class="c-left">剩餘 ${esc(left)}</span>` : ""}` : "";
  const outs = (j.outputs || []).slice(0, 6).map(p => /\.\w{2,5}$/.test(base(p))
    ? `<a href="/api/file?${new URLSearchParams({path: p, dl: 1})}" title="${esc(p)}">⬇ ${esc(base(p))}</a>`
    : `<span class="hint" title="${esc(p)}">📁 ${esc(base(p))}</span>`).join("");
  el.innerHTML = `<div class="t">${esc(j.title)}</div>
    ${j.state === "run" ? `<div class="prog"><i style="width:${Math.max(2, j.pct)}%"></i></div>` : ""}
    <div class="s"><span>${esc(j.status)}</span>${prog}</div>
    ${j.state === "fail" && j.detail ? `<div class="hint">${esc(j.detail)}</div>` : ""}
    <div class="tail">${(j.tail || []).map(x => `<div>${esc(x)}</div>`).join("")}</div>
    <div class="acts">${["wait", "run"].includes(j.state) ? `<button data-a="cancel">取消</button>` : `<button data-a="retry">重試</button><button data-a="remove">移除</button>`}
    <button data-a="log">紀錄</button>${outs}</div>`;
  el.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
    const a = b.dataset.a;
    if (a === "log") return showLog(j.id);
    await api(`/api/jobs/${j.id}/${a}`, {});
  });
  const n = [...JOBS.values()];
  if (j.title && j.title.startsWith("合併")) {       // 合併分頁顯示最近一次合併的進度
    const mp = $("#mergeProg");
    if (mp) mp.innerHTML = ["wait", "run"].includes(j.state)
      ? `<div class="t">${esc(j.title)}</div>${j.state === "run" ? `<div class="prog"><i style="width:${Math.max(2, j.pct)}%"></i></div>` : ""}<div class="s"><span>${esc(j.status)}</span>${prog}</div>`
      : `<div class="s"><span>${esc(j.status)}</span></div>`;
  }
  $("#jobsCount").textContent = `執行中 ${n.filter(x => x.state === "run").length}、等待 ${n.filter(x => x.state === "wait").length}、共 ${n.length} 個`;
}
function clockText(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60, p = n => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
function usedText(j) { return j.started ? "已用 " + clockText(Date.now() / 1000 + (j._skew || 0) - j.started) : ""; }
setInterval(() => {                  // 已用時間每秒走
  document.querySelectorAll("[data-used]").forEach(el => { const j = JOBS.get(+el.dataset.used); if (j) el.textContent = usedText(j); });
}, 1000);

async function showLog(id) {
  const js = await api(`/api/jobs/${id}`);
  const j = js.job;
  openModal(j.title, `${j.detail ? `<p><b>${esc(j.short)}</b>：${esc(j.detail)}</p>` : ""}<pre class="log" id="logPre">${esc(j.logs.join("\n"))}</pre>
    <div class="row"><button onclick="navigator.clipboard.writeText(document.getElementById('logPre').textContent).then(()=>toast('已複製'))">複製</button></div>`);
  const pre = $("#logPre"); pre.scrollTop = pre.scrollHeight; pre.dataset.id = id;
}
function connectEvents() {
  const es = new EventSource("/api/events");
  es.addEventListener("job", e => { const j = JSON.parse(e.data); JOBS.set(j.id, j); renderJob(j); });
  es.addEventListener("remove", e => { const {id} = JSON.parse(e.data); JOBS.delete(id); document.getElementById("job" + id)?.remove(); });
  es.addEventListener("log", e => {
    const {id, v} = JSON.parse(e.data); const pre = $("#logPre");
    const jj = JOBS.get(+id);
    if (jj) {
      jj.tail = [...(jj.tail || []), v].slice(-6);
      const box = document.querySelector(`#job${id} .tail`);
      if (box) box.innerHTML = jj.tail.map(x => `<div>${esc(x)}</div>`).join("");
    }
    if (pre && pre.dataset.id == id) { const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20; pre.textContent += "\n" + v; if (atEnd) pre.scrollTop = pre.scrollHeight; }
  });
  es.onerror = () => { es.close(); setTimeout(() => { loadJobs(); connectEvents(); }, 3000); };
}
async function loadJobs() {
  const js = await api("/api/jobs");
  $("#jobs").innerHTML = ""; JOBS.clear();
  for (const j of js.jobs) { JOBS.set(j.id, j); renderJob(j); }
  if (!js.jobs.length) $("#jobs").innerHTML = `<div class="empty" id="noJobs">還沒有工作</div>`;
}

// ───────── 設定 ─────────
async function openSettings() {
  const s = (await api("/api/info")).settings;
  const yt = await api("/api/ytdlp").catch(() => ({version: "?"}));
  openModal("設定", `<div class="grid" style="grid-template-columns:1fr">
    <label>登入密碼（目前${s.password ? "已設定" : "沒有設定，任何人都能使用"}）
      <span class="pathpick"><input id="stPw" type="password" placeholder="輸入新密碼；留空按儲存＝取消密碼"><button id="stPwBtn">儲存</button></span></label>
    <label>同時下載數量<span class="pathpick"><input id="stMax" type="number" min="1" max="8" value="${s.max_downloads}"><button id="stMaxBtn">儲存</button></span></label>
    <label>cookies.txt（需要登入的影片用）：${s.cookies ? "已上傳（" + esc(s.cookies_sites.join("、")) + "）" : "還沒上傳"}
      <span class="pathpick"><input type="file" id="stCk" accept=".txt"><button id="stCkDel">刪除</button></span>
      <span class="fhint">在電腦瀏覽器登入網站後，用擴充功能（例如 Get cookies.txt LOCALLY）匯出 cookies.txt，再選擇上傳。</span></label>
    <label>下載引擎（yt-dlp）：${esc(yt.version)}　<span class="fhint">每天自動更新</span><span><button id="stYt">立即更新下載引擎</button></span></label>
    <label>程式版本：${esc(INFO.version)}<span><button id="stUp">檢查程式更新</button></span></label></div>`);
  $("#stPwBtn").onclick = async () => { await api("/api/settings", {password: $("#stPw").value}); toast($("#stPw").value ? "已設定密碼" : "已取消密碼"); closeModal(); };
  $("#stMaxBtn").onclick = async () => { await api("/api/settings", {max_downloads: +$("#stMax").value}); toast("已儲存"); };
  $("#stCk").onchange = async e => { const t = await e.target.files[0].text(); await api("/api/cookies", {text: t}); toast("已上傳 cookies.txt"); openSettings(); };
  $("#stCkDel").onclick = async () => { await api("/api/cookies", {text: ""}); toast("已刪除"); openSettings(); };
  $("#stYt").onclick = async e => { e.target.disabled = true; e.target.textContent = "更新中…"; const r = await api("/api/ytdlp-update", {}).catch(() => null); if (r) toast("下載引擎：" + r.version); openSettings(); };
  $("#stUp").onclick = () => checkUpdate(true);
}
$("#btnSettings").onclick = openSettings;

async function checkUpdate(manual) {
  let r;
  if (manual) { try { r = await api("/api/update"); } catch (e) { return; } }
  else { try { r = await (await fetch("/api/update")).json(); } catch (e) { return; } if (!r.ok) return; }
  const bar = $("#updateBar");
  if (r.newer) {
    bar.innerHTML = `有新版本 ${esc(r.latest)}（目前 ${esc(r.current)}）　${esc(r.notes || "")}<button class="accent" id="doUp">立即更新</button>`;
    bar.classList.remove("hidden");
    $("#doUp").onclick = async () => {
      $("#doUp").disabled = true; $("#doUp").textContent = "更新中…";
      const u = await api("/api/update", {}).catch(() => null);
      if (u && u.updated) { toast("更新完成，重新啟動中…", 8000); setTimeout(() => location.reload(), 8000); }
    };
    if (manual) closeModal();
  } else if (manual) toast("已經是最新版 " + r.current);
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
  for (const t of INFO.transitions) $("#mTrans").insertAdjacentHTML("beforeend", `<option>${esc(t)}</option>`);
  renderMerge(); splitHint();
  const comp = INFO.ops.find(o => o.key === "compress");
  if (comp) renderForm("#compressForm", comp);
  opList("#subsList", "#subsForm", o => o.cat === "字幕", "subtitle_burn");
  opList("#toolsList", "#toolsForm", o => o.cat !== "字幕" && o.key !== "compress", "convert");
  ["dFmt", "dVq", "dAq", "dOut"].forEach(k => { const v = localStorage.getItem(k); if (v) $("#" + k).value = v; });
  if (!$("#dOut").value && INFO.roots.length) $("#dOut").value = INFO.data + "/" + INFO.roots[0];
  showTab(localStorage.getItem("tab") || "merge");
  await loadJobs(); connectEvents(); checkUpdate(false);
}
init();
