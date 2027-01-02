"use strict";
const main = document.getElementById("main"), notice = document.getElementById("notice");
let timer, state;

// Text always goes in as text, so odd file names can never become HTML.
function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
function say(msg, how = "") { notice.textContent = msg || ""; notice.hidden = !msg; notice.className = how; }
async function api(method, url, body) {
  const r = await fetch("/api" + url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw Object.assign(new Error(Array.isArray(d) ? d.map(x => x.msg).join(". ") : d || "Request failed (" + r.status + ")"), { status: r.status });
  }
  return data;
}
function button(text, fn, cls = "") {
  const b = el("button", { type: "button", textContent: text, className: cls });
  b.onclick = async () => { b.disabled = true; say(); try { await fn(); } catch (e) { say(e.message); } finally { b.disabled = false; } };
  return b;
}
function field(label, props = {}, tag = "input") {
  const input = el(tag, { id: "f" + Math.random().toString(36).slice(2), ...props });
  return { input, node: [el("label", { htmlFor: input.id, textContent: label }), input] };
}
const card = (title, ...kids) => el("section", {}, el("h2", { textContent: title }), ...kids);
const soft = t => el("div", { className: "soft", textContent: t });
const brief = t => t ? new Date(t * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "Never";
const when = t => t ? new Date(t * 1000).toLocaleString() : "Never";
function size(n) { let i = 0; n = n || 0; while (n >= 1024 && i < 5) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + ["B", "KiB", "MiB", "GiB", "TiB", "PiB"][i]; }

const GIB = 2 ** 30;
function quotaField(value) {
  const f = field("Quota in GiB (leave blank for no limit)", { type: "number", min: 0.01, step: "any", placeholder: "500", value: value ? +(value / GIB).toFixed(2) : "" });
  return { node: f.node, value() {
    if (!f.input.validity.valid || (f.input.value && +f.input.value < 0.01)) throw new Error("The quota must be a number of GiB, or blank");
    return f.input.value ? Math.round(+f.input.value * GIB) : null;
  } };
}
function meter(used, total) {
  const percent = 100 * used / total, bar = el("progress", { max: 100, value: Math.min(100, percent) });
  bar.setAttribute("aria-label", "Space used");
  return el("div", { className: "meter" + (percent >= 100 ? " full" : "") }, bar,
    el("div", { className: percent >= 100 ? "failed" : percent >= 90 ? "warning" : "soft", textContent: size(used) + " of " + size(total) + " used (" + percent.toFixed(percent < 10 ? 1 : 0) + "%)" + (percent >= 100 ? ". Full: new backups have stopped" : percent >= 90 ? ". Nearly full" : "") }));
}
function svg(tag, attrs, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}
// Draws again whenever its width changes, so that lines and letters keep their size on every screen.
function drawn(make) {
  const box = el("div", { className: "drawing" });
  let width = 480;
  const draw = () => box.replaceChildren(make(width, parseFloat(getComputedStyle(document.documentElement).fontSize) / 16));
  draw();
  new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w && w !== width) { width = w; draw(); } }).observe(box);
  return box;
}
// One line: space used over time, with the limit as a dashed line.
function usageChart(title, points, limit, limitName) {
  if (points.length < 2) return el("div", { className: "chart" }, title && el("h3", { textContent: title }), soft("The graph starts once there are a few hours of history."));
  const reading = el("div", { className: "soft reading" }), last = points.length - 1, t0 = points[0][0], t1 = points[last][0];
  let at = last;
  const picture = (W, k) => {
    const H = Math.round(Math.max(200 * k, Math.min(W * .34, 320 * k))), L = 66 * k, R = 12, T = 20 * k, B = 26 * k;
    const most = Math.max(...points.map(p => p[1]), limit || 0, 1), unit = 1024 ** Math.min(5, Math.floor(Math.log(most) / Math.log(1024)));
    const rough = most / unit / 4, power = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 5, 10].map(n => n * power).find(n => n >= rough) * unit, top = Math.ceil(most / step) * step;
    const x = t => L + (W - L - R) * (t - t0) / (t1 - t0), y = v => H - B - (H - T - B) * v / top;
    const pic = svg("svg", { viewBox: `0 0 ${W} ${H}`, tabindex: 0, role: "img", "aria-label": (title || "Space used") + ": " + size(points[last][1]) + " used now" + (limit ? " of " + size(limit) : "") + ". Use the arrow keys to read earlier values." });
    for (let v = 0; v <= top * 1.001; v += step) pic.append(svg("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }), svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, v ? size(v).replace(".0 ", " ") : "0"));
    const short = t => new Date(t * 1000).toLocaleString([], t1 - t0 < 2 * 86400 ? { weekday: "short", hour: "numeric" } : { day: "numeric", month: "short" });
    pic.append(svg("text", { x: L, y: H - 6 }, short(t0)), svg("text", { x: W - R, y: H - 6, "text-anchor": "end" }, short(t1)));
    const path = points.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1)).join("");
    pic.append(svg("path", { class: "area", d: path + `L${x(t1)} ${y(0)}L${L} ${y(0)}Z` }), svg("path", { class: "line", d: path }));
    if (limit) pic.append(svg("line", { class: "limit", x1: L, x2: W - R, y1: y(limit), y2: y(limit) }), svg("text", { x: W - R, y: y(limit) - 5, "text-anchor": "end" }, limitName + " " + size(limit)));
    const cross = svg("line", { class: "cross", y1: T, y2: H - B }), dot = svg("circle", { class: "dot", r: 5 });
    pic.append(cross, dot);
    const show = i => {
      at = Math.max(0, Math.min(last, i));
      const [t, v] = points[at];
      cross.setAttribute("x1", x(t)); cross.setAttribute("x2", x(t)); dot.setAttribute("cx", x(t)); dot.setAttribute("cy", y(v));
      reading.textContent = when(t) + ": " + size(v);
    };
    show(at);
    pic.onpointermove = pic.onpointerdown = e => {
      const box = pic.getBoundingClientRect(), t = t0 + (t1 - t0) * ((e.clientX - box.left) * W / box.width - L) / (W - L - R);
      let best = 0;
      points.forEach((p, i) => { if (Math.abs(p[0] - t) < Math.abs(points[best][0] - t)) best = i; });
      show(best);
    };
    pic.onpointerleave = () => show(last);
    pic.onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); show(at + d); } };
    return pic;
  };
  const daily = new Map(points.map(p => [new Date(p[0] * 1000).toLocaleDateString(), p[1]]));
  return el("div", { className: "chart" }, title && el("h3", { textContent: title }), drawn(picture), reading, el("details", {}, el("summary", { textContent: "Show as a table" }), el("div", { className: "scroll" },
    el("table", {}, el("tr", {}, el("th", { textContent: "Day" }), el("th", { textContent: "Used at the end of it" })), [...daily].reverse().map(([d, v]) => el("tr", {}, el("td", { textContent: d }), el("td", { textContent: size(v) })))))));
}
// A ring with a list beside it. Each part keeps its colour while its place in the list stays the same.
function shareChart(parts, empty) {
  const total = parts.reduce((n, p) => n + p.bytes, 0);
  if (!total) return soft(empty || "Nothing is stored yet.");
  const plain = parts.filter(p => p.id !== "trash"), most = 6;
  let shown = plain.map((p, i) => ({ ...p, slot: "s" + (i + 1) }));
  if (shown.length > most) {  // the smallest ones share one grey part
    const big = new Set([...shown].sort((a, b) => b.bytes - a.bytes).slice(0, most - 1)), rest = shown.filter(p => !big.has(p));
    shown = [...shown.filter(p => big.has(p)).map((p, i) => ({ ...p, slot: "s" + (i + 1) })), { name: rest.length + " smaller ones", bytes: rest.reduce((n, p) => n + p.bytes, 0), slot: "s0" }];
  }
  shown.push(...parts.filter(p => p.id === "trash").map(p => ({ ...p, slot: "trash" })));
  const share = p => { const n = 100 * p.bytes / total; return n > 0 && n < 1 ? "<1%" : Math.round(n) + "%"; };
  const R = 80, r = 52, pic = svg("svg", { viewBox: "-88 -88 176 176", role: "img", "aria-label": "Space used: " + shown.map(p => p.name + " " + size(p.bytes) + ", " + share(p)).join("; ") });
  const amount = svg("text", { class: "amount", y: 2, "text-anchor": "middle" }), label = svg("text", { class: "caption", y: 20, "text-anchor": "middle" });
  const rows = [], arcs = [];
  const point = on => {
    const p = shown[on];
    amount.textContent = size(p ? p.bytes : total); label.textContent = p ? share(p) : "in total";
    [...arcs, ...rows].forEach(x => x && x.classList.toggle("dim", !!p && x.dataset.part !== String(on)));
  };
  let turn = 0;
  shown.forEach((p, i) => {
    const a = turn, b = turn += 2 * Math.PI * p.bytes / total, at = (ring, t) => (ring * Math.sin(t)).toFixed(3) + " " + (-ring * Math.cos(t)).toFixed(3), big = b - a > Math.PI ? 1 : 0;
    if (p.bytes) {
      const arc = b - a > 2 * Math.PI - 1e-6 ? svg("circle", { r: (R + r) / 2, class: "whole " + p.slot, "stroke-width": R - r }) : svg("path", { class: "slice " + p.slot, d: `M${at(R, a)}A${R} ${R} 0 ${big} 1 ${at(R, b)}L${at(r, b)}A${r} ${r} 0 ${big} 0 ${at(r, a)}Z` });
      arc.dataset.part = i; arc.onpointerenter = arc.onpointerdown = () => point(i); arcs.push(arc);
    }
    const row = el("li", {}, el("span", { className: "swatch " + p.slot }), el("span", { className: "name", textContent: p.name }), el("span", { className: "number", textContent: size(p.bytes) }), el("span", { className: "number soft", textContent: share(p) }));
    row.dataset.part = i; row.onpointerenter = row.onpointerdown = () => point(i); rows.push(row);
  });
  pic.append(...arcs, amount, label);
  point(-1);
  const all = el("div", { className: "share" }, pic, el("ul", {}, rows));
  all.onpointerleave = () => point(-1);
  return all;
}
// How long things took: one bar each, all from the same start.
function bars(rows, text, empty) {
  const most = Math.max(...rows.map(r => r.value), 0);
  return rows.length ? el("div", { className: "bars" }, rows.map(r => { const bar = el("span", { className: "fill" }); bar.style.width = Math.max(.5, 100 * r.value / (most || 1)) + "%";
    return [el("span", { className: "name", textContent: r.name }), el("span", { className: "track" }, bar), el("span", { className: "number", textContent: text(r.value) })]; })) : soft(empty);
}
// A square for each job and day, showing the worst result of that day.
const RESULTS = { ok: ["\u2713", "All OK"], warning: ["!", "Some files skipped"], failed: ["\u2715", "Failed"] };
function calendar(jobs, runs) {
  const days = [...Array(14)].map((_, i) => { const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - 13 + i); return d; }), found = new Map();
  for (const r of runs) if (RESULTS[r.status]) { const k = r.job + " " + new Date(r.started * 1000).toDateString(), rank = ["ok", "warning", "failed"], old = found.get(k); found.set(k, { n: (old ? old.n : 0) + 1, status: old && rank.indexOf(old.status) > rank.indexOf(r.status) ? old.status : r.status }); }
  return el("div", { className: "wide" }, el("table", { className: "days" }, el("tr", {}, el("th", { textContent: "Job" }), days.map(d => el("th", { textContent: d.getDate(), title: d.toLocaleDateString() }))),
    jobs.map(j => el("tr", {}, el("th", { textContent: j.name }), days.map(d => {
      const f = found.get(j.id + " " + d.toDateString()), says = d.toLocaleDateString() + ": " + (f ? RESULTS[f.status][1] + ", " + f.n + (f.n === 1 ? " backup" : " backups") : "No backup"), mark = el("span", { className: "mark " + (f ? f.status : "none"), title: says, textContent: f ? RESULTS[f.status][0] : "" });
      mark.setAttribute("role", "img"); mark.setAttribute("aria-label", says);
      return el("td", {}, mark);
    })))), el("div", { className: "key soft" }, Object.entries(RESULTS).map(([k, [sign, text]]) => el("span", {}, el("span", { className: "mark " + k, textContent: sign }), text)), el("span", {}, el("span", { className: "mark none" }), "No backup")));
}
const tile = (label, value, note, cls = "") => el("div", { className: "tile" }, el("div", { className: "soft", textContent: label }), el("div", { className: "value " + cls, textContent: value }), el("div", { className: "soft", textContent: note || "" }));
const spread = (...kids) => el("div", { className: "spread" }, ...kids);
// The open tab is kept in the address, so Back, a reload and a bookmark all return to it.
function tabbed(list, shown = () => {}) {
  const bar = el("div", { className: "tabs", role: "tablist" }), panels = list.map(([id, , ...kids]) => el("div", { id: "panel-" + id, className: "panel", role: "tabpanel" }, ...kids));
  const open = (at, focus) => list.forEach(([id], i) => {
    const on = i === at; panels[i].hidden = !on; heads[i].setAttribute("aria-selected", on); heads[i].tabIndex = on ? 0 : -1;
    if (on) { history.replaceState(null, "", "#" + id); if (focus) heads[i].focus(); heads[i].scrollIntoView({ block: "nearest", inline: "nearest" }); shown(id); }
  });
  const heads = list.map(([id, text], i) => {
    const b = el("button", { type: "button", id: "tab-" + id, textContent: text }); b.setAttribute("role", "tab"); b.setAttribute("aria-controls", "panel-" + id); panels[i].setAttribute("aria-labelledby", b.id);
    b.onclick = () => { say(); open(i); };
    b.onkeydown = e => { const to = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: list.length - 1 }[e.key]; if (to !== undefined) { e.preventDefault(); open((to + list.length) % list.length, true); } };
    return b;
  });
  bar.append(...heads);
  return { bar, panels, start: () => open(Math.max(0, list.findIndex(([id]) => "#" + id === location.hash))) };
}
const goTab = id => history.replaceState(null, "", "#" + id);

// The window of the app for Windows and Mac. It has no tabs and no Back button.
const DESKTOP = navigator.userAgent.includes("BackUpHub desktop");
if (DESKTOP) document.addEventListener("click", e => { const a = e.target.closest?.("a[href^='/api/']"); if (a && !a.target) a.download = ""; }, true);

function signIn(state) {
  const given = location.hash.match(/^#setup=([0-9a-f]+)$/);  // the installer passes it on
  const code = field(given ? "Setup code (filled in for you)" : DESKTOP ? "Setup code (run the installer again to have it filled in)" : "Setup code (shown in the container log)", { autocomplete: "off" });
  if (given) { code.input.value = given[1]; history.replaceState(null, "", "/"); }
  const pw = field(state.setup_needed ? "Choose a password (12 characters or more)" : "Password", { type: "password", autocomplete: state.setup_needed ? "new-password" : "current-password" });
  const second = field("Code from your authenticator app, or a spare code", { autocomplete: "one-time-code", inputMode: "text" }), ask = el("div", { hidden: true }, ...second.node);
  const go = button(state.setup_needed ? "Finish setup" : "Sign in", async () => {
    try { await api("POST", state.setup_needed ? "/setup" : "/login", { code: state.setup_needed ? code.input.value : second.input.value, password: pw.input.value }); }
    catch (e) { if (e.status !== 428) throw e; ask.hidden = false; second.input.focus(); return say(e.message, "plain"); }
    await start();
  }, "primary");
  second.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  pw.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  main.replaceChildren(card(state.setup_needed ? state.role === "new" ? "Welcome to BackUpHub" : "Set up this " + state.role : "Sign in", state.setup_needed ? code.node : null, pw.node, ask, el("div", { className: "row" }, go)));
}

const step = (title, ...kids) => el("li", {}, el("strong", { textContent: title }), ...kids);
const para = t => el("p", { textContent: t });
const code = t => el("code", { textContent: t });

async function guidePage() { goTab("recovery"); await serverPage(); scrollTo(0, 0); }
function guideCards(s) {
  const id = s.clients.length ? s.clients[0].id : "CLIENT_ID";
  return [
    card("Recovery guide",
      para("Use this when the backed-up machine has died, or you need files and cannot reach it. Nothing here changes or deletes a backup."),
      el("h3", { textContent: "What you need" }),
      el("ul", {}, el("li", { textContent: "The recovery key. The client showed it when it was paired. It is not stored on this server, and without it nobody can open encrypted backups. Compact and readable backups do not need it." }),
        el("li", { textContent: "This server, or its backup disks connected to another machine." })),
      para("Do this now, while everything works: on the client, choose Show recovery key and save it in a password manager and on paper. Then open the backups here once to prove the key works.")),
    card("Choose how to recover",
      el("h3", { textContent: "A. Get a few files" }),
      el("ol", {}, step("Open the backups.", para("On the server page, open Clients, choose Browse beside Encrypted backups of the lost machine, and enter its recovery key. Readable backups have a Browse button each, and need no key.")),
        step("Pick a backup date.", para("The newest is first. Choose an older one if files were damaged or deleted before the last backup.")),
        step("Download.", para("Click a file to download it as it is. Open a folder to download it as a ZIP, or as a TAR, which keeps Linux owners and permissions."))),
      el("h3", { textContent: "B. Restore to a disk or network share" }),
      para("Best for a large restore when the replacement machine is not ready yet."),
      el("ol", {}, step("Connect the disk to this server and mount it under /mnt.", para("Find its name first, then replace sdX1:"), code("lsblk -f\nsudo mkdir -p /mnt/recovery\nsudo mount /dev/sdX1 /mnt/recovery"),
          para("For a Windows or Samba share (needs the cifs-utils package):"), code("sudo mount -t cifs //ADDRESS/SHARE /mnt/recovery -o username=NAME")),
        step("Open the backups and choose a date, as in A."),
        step("Open the folder you need and choose Restore this folder.", para("Set the location to mnt and the folder to recovery/restored. To restore the whole backup, choose Restore everything before opening a folder.")),
        step("Wait for it to say Finished.", para("You can leave the page. The restore keeps running, but restarting this server stops it.")),
        step("Unmount before unplugging.", code("sudo umount /mnt/recovery")),
        para("Linux owners and permissions need a Linux filesystem such as ext4 or Btrfs. FAT, exFAT and most network shares cannot keep them.")),
      el("h3", { textContent: "C. Move to a replacement machine" }),
      el("ol", {}, step("Install Linux, Docker and BackUpHub on the new machine.", para("Follow the client steps at github.com/jezzabronz/BackUpHub, open its web page and finish setup.")),
        step("Make a code here.", para("Under Clients, choose Replace this machine on the old one. The old machine is cut off when the code is used.")),
        step("Pair the new machine.", para("Paste the code and the recovery key into its web page.")),
        step("Restore.", para("On the new machine, choose Browse all backups. Restore to a folder first, check it, then move files into place. Do not copy old system folders such as /etc, /usr or /boot over a new installation.")),
        step("Bring containers back.", para("Move each app folder to its old location, then in each one run:"), code("docker compose up -d"), para("If an app will not start, check that file owners match the old ones. Databases may need restoring from a database dump.")),
        step("Create the backup jobs and schedules again.", para("They are not carried over. New backups join the existing history, so unchanged data is not sent again.")))),
    card("If this web page is not available",
      el("h3", { textContent: "Forgotten server password" }),
      para("In the backuphub folder on this server, reset only the login. Backups and clients are not affected. A new setup code appears in the log."),
      code("docker compose down\nsudo rm data/auth.db\ndocker compose up -d\ndocker logs backuphub"),
      el("h3", { textContent: "This server's system disk died too" }),
      para("Connect the backup disks to any Linux machine, install BackUpHub there, choose Store backups for other machines, and pick the same disk and folder. The old backups are listed as Found on disk. The recovery key opens them."),
      el("h3", { textContent: "Without BackUpHub at all" }),
      para("Readable backups are normal folders inside readable in the storage folder: one per machine, then one per job, then one per date. Copy out what you need."),
      para("Compact backups are in the folders that end in -compact. Without BackUpHub, open them with the free program restic, version 0.17 or newer. They have no password: restic -r FOLDER --insecure-no-password snapshots, then restic -r FOLDER --insecure-no-password restore ID --target /somewhere."),
      para("Encrypted backups are standard restic repositories. Install restic and use the recovery key as the password. There is one folder per client inside the storage folder. Everything is under /host in the backup:"),
      code("sudo restic -r /STORAGE_FOLDER/" + id + " snapshots\nsudo restic -r /STORAGE_FOLDER/" + id + " restore latest:/host --target /mnt/recovery"),
      para("latest is the newest backup of any job. If there are several jobs, use an ID from the snapshots list."))];
}

function unlockPage(c) {
  clearInterval(timer);
  const key = field("Recovery key for " + c.name, { type: "password", autocomplete: "off" });
  const go = button("Open backups", async () => {
    await api("POST", "/server/sources/" + c.id + "/unlock", { recovery_key: key.input.value });
    await openClient(c);
  }, "primary");
  key.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  main.replaceChildren(card("Open encrypted backups", soft("You are asked every time. The backups lock again when you leave them, sign out, or do nothing for 30 minutes."), key.node, el("div", { className: "row" }, go, button("Back", serverPage), button("Recovery guide", guidePage))));
}
async function openClient(c) {
  const src = "/server/sources/" + c.id;
  await browse(c.name, src, serverPage, ["zip", "tar"], [button("Delete encrypted backups", () => deletePage(c))], "Lock and go back");
}
async function deletePage(c) {
  const src = "/server/sources/" + c.id, jobs = new Map();
  const old = await api("GET", src + "/old");
  for (const s of await api("GET", src + "/snapshots")) jobs.set(s.name, [...(jobs.get(s.name) || []), s]);
  clearInterval(timer);
  main.replaceChildren(card("Delete encrypted backups of " + c.name,
    para("This frees their space and cannot be undone. If you unencrypted them, first check that the readable copies are there and open one."),
    old.length ? el("div", { className: "item" }, el("div", {}, el("strong", { textContent: "Only the old ones" }), soft(old.length + " backups that the Old backups settings no longer need")), button("Delete old ones", async () => {
      if (prompt("This deletes " + old.length + " old encrypted backups for good. Type DELETE to go ahead.") !== "DELETE") return;
      await api("POST", src + "/delete", { snapshots: old });
      await deletePage(c);
    })) : null,
    ...[...jobs].map(([name, list]) => el("div", { className: "item" },
      el("div", {}, el("strong", { textContent: name || "Unnamed" }), soft(list.length + (list.length === 1 ? " backup, " : " backups, ") + when(list[list.length - 1].time) + " to " + when(list[0].time))),
      button("Delete these", async () => {
        if (prompt("This deletes " + list.length + " encrypted backups of " + name + " for good. Type DELETE to go ahead.") !== "DELETE") return;
        await api("POST", src + "/delete", { snapshots: list.map(s => s.id) });
        await deletePage(c);
      }))), ...(jobs.size ? [] : [soft("There are no encrypted backups.")]),
    el("div", { className: "row" }, button("Back", serverPage))));
}

// Encrypted backups lock whenever they are left, whichever way that happens.
addEventListener("pagehide", () => { if (state && state.role === "server" && state.signed_in) fetch("/api/server/lock", { method: "POST", keepalive: true }).catch(() => {}); });
addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
async function serverPage() {
  clearInterval(timer);
  await api("POST", "/server/lock");
  const s = await api("GET", "/server"), out = el("div");
  const addr = field("Address clients use to reach this server", { value: s.address || "", placeholder: "192.168.1.20" });
  const name = field("Name for the new client", { placeholder: "HomeServer" });
  const list = el("div", { className: "spread clients" }), tiles = el("div", { className: "tiles" }), shares = el("div"), health = el("div"), graphs = spread(), whole = el("div"), quota = quotaField(), only = onlyBox(false), sharing = soft("");
  const quotaPage = c => {
    clearInterval(timer);
    const q = quotaField(c.quota), only = onlyBox(!!c.encrypted_only);
    main.replaceChildren(card("Quota and privacy for " + c.name, c.used !== null && para("It uses " + size(c.used) + " now."),
      para("The client is warned at 90%. When the quota is full, its new backups stop and it is told why. Nothing is deleted."), ...q.node, only.node,
      el("div", { className: "row" }, button("Save", async () => { await api("PUT", "/server/clients/" + c.id + "/quota", { quota: q.value(), encrypted_only: only.input.checked }); await serverPage(); }, "primary"), button("Back", serverPage))));
  };
  const showCode = (r, text) => { out.replaceChildren(soft(text), code(r.code)); out.scrollIntoView({ block: "center" }); };
  const jobsOf = c => c.last_status ? JSON.parse(c.last_status) : [], worst = j => j.failing ? "failed" : j.overdue ? "warning" : j.status;
  const result = j => el("span", { className: worst(j), textContent: j.name + ": " + j.status + (j.overdue ? ", overdue" : "") + (j.message ? ". " + j.message : "") });
  // Every client has the same parts in the same places, whatever it has or lacks.
  const clientCard = c => {
    const jobs = jobsOf(c), sized = new Map(c.parts.map(p => [p.id, p])), left = new Map(c.readable.map(b => [b.id, b])), amount = id => sized.has(id) ? size(sized.get(id).bytes) : c.used === null ? "Measuring" : "";
    const line = (name, last, space, action) => el("tr", {}, el("td", {}, name), el("td", {}, last), el("td", { className: "number", textContent: space }), el("td", { className: "act" }, action));
    const open = b => { const x = button("Browse", () => browse(b.name + " from " + c.name, "/server/sources/" + c.id + "." + b.id, serverPage, packs(b))); x.setAttribute("aria-label", "Browse " + b.name); return x; };
    const rows = jobs.map(j => { const b = ["readable", "compact"].includes(j.kind) && [...left.values()].find(x => x.compact === (j.kind === "compact") && (j.uid ? x.id.endsWith(j.uid) : x.name === j.name)); if (b) left.delete(b.id); return line(el("div", {}, result(j), ["encrypted", "compact"].includes(j.kind) && soft(j.kind === "compact" ? "Compact" : "Encrypted")), brief(j.last_success), b ? amount(b.id) : "", b && open(b)); });
    rows.push(...[...left.values()].map(b => line(b.name, jobs.some(j => j.uid && b.id.endsWith(j.uid)) ? (b.compact ? "Older, compact" : "Older, normal folders") : "No longer a job", amount(b.id), open(b))));
    if (c.encrypted) { const b = button("Browse", () => unlockPage(c)); b.setAttribute("aria-label", "Browse encrypted backups"); rows.push(line(el("div", {}, "Encrypted backups", soft("From every encrypted job")), "", amount("encrypted"), b)); }
    return el("section", { className: "client" }, el("h2", { textContent: c.name }), soft((c.revoked ? "No longer connected. Its backups are still here." : "Last heard from: " + brief(c.last_seen)) + (c.encrypted_only ? ". Only encrypted backups accepted" : "")),
      el("div", {}, c.used === null ? soft("Measuring the space it uses") : c.quota ? meter(c.used, c.quota) : soft(size(c.used) + " used, no quota")),
      c.unusual.length > 0 && c.unusual.map(u => el("div", { className: "warning odd" }, u.text + ". This can be ransomware or a folder deleted by mistake, or nothing. Until you choose This is fine, no old backups of it are deleted.",
        el("div", { className: "row" }, button("See what changed", () => browse(u.name + " from " + c.name, "/server/sources/" + c.id + "." + u.src, serverPage, packs({ compact: u.src.startsWith("compact-") }), null, "Back", true)), button("This is fine", async () => { await api("POST", "/server/sources/" + c.id + "." + u.src + "/fine"); fill(await api("GET", "/server")); })))),
      shareChart(c.parts, c.used === null ? "Measuring the space it uses" : ""),
      rows.length ? el("div", { className: "wide" }, el("table", { className: "list" }, el("tr", {}, ["Backup", "Last good", "Space", ""].map((textContent, i) => el("th", { textContent, className: i === 2 ? "number" : "" }))), rows)) : soft("No backups yet."),
      el("div", {}, c.undo && el("div", { className: "item" }, soft("It deleted old encrypted backups on " + when(c.undo) + ". They can be put back for " + s.undo_days + " days."), button("Put back deleted backups", async () => { if (confirm("Put back the encrypted backups that " + c.name + " deleted on " + when(c.undo) + "?")) { await api("POST", "/server/clients/" + c.id + "/undo"); fill(await api("GET", "/server")); } }))),
      el("div", { className: "row manage" }, button("Quota and privacy", () => quotaPage(c)), button("Old backups", () => keepPage(c)), c.readable.length > 0 && button("Clean up", () => cleanPage(c.id)),
        button("Replace this machine", async () => showCode(await api("POST", "/server/clients/" + c.id + "/replace"), "Paste this into the new machine, with the recovery key for " + c.name + ". The old machine is cut off when the code is used. It works once and expires in an hour.")),
        !c.revoked && button("Revoke", async () => { if (confirm("Cut off " + c.name + "? Its existing backups stay on the disk.")) { await api("DELETE", "/server/clients/" + c.id); fill(await api("GET", "/server")); } })));
  };
  let before = "";
  const checks = card("Is the stored data still good?"), fillChecks = d => {
    const done = d.clients.filter(c => c.scrub), bad = done.filter(c => c.scrub.damaged), now = d.scrub.now;
    checks.replaceChildren(el("h2", { textContent: "Is the stored data still good?" }), soft("Disks can damage data without saying so. Everything here is read again about every " + d.scrub.days + " days, a little each day, and compared with what was stored. Encrypted backups are checked too, without their key."),
      now ? el("div", { textContent: "Checking now: " + size(now.bytes) + " of " + size(now.of) }) : "",
      ...done.map(c => el("div", { className: c.scrub.damaged ? "failed" : "ok" }, c.name + ": " + (c.scrub.damaged ? c.scrub.damaged + " damaged " + (c.scrub.damaged === 1 ? "file" : "files") : "no damage found") + ". Last checked " + brief(c.scrub.at) + ", " + size(c.scrub.bytes),
        c.scrub.damaged ? el("details", {}, el("summary", { textContent: "Show them" }), el("div", { className: "scroll" }, c.scrub.paths.map(textContent => el("div", { textContent })))) : null)),
      done.length || now ? "" : soft("Not checked yet. It starts by itself."),
      bad.length ? para("Back up to another disk as soon as you can, because this one may be failing. The machine's own files are not affected, so a new job on a good disk makes a whole new backup.") : "",
      el("div", { className: "row" }, button("Check everything now", async () => { if (!confirm("Read every backup on the disk now? On a big disk this takes hours. Backups go on as usual.")) return; await api("POST", "/server/scrub"); setTimeout(async () => fill(await api("GET", "/server")), 1500); })));
  };
  const fill = d => {
    const now = JSON.stringify(d); if (now === before) return; before = now;  // so nothing moves under the pointer
    fillChecks(d);
    const given = d.clients.filter(c => !c.revoked).reduce((n, c) => n + (c.quota || 0), 0), jobs = d.clients.filter(c => !c.revoked).flatMap(jobsOf), bad = jobs.filter(j => ["failed", "warning"].includes(worst(j))).length, here = d.clients.filter(c => !c.revoked);
    sharing.textContent = given ? "Quotas add up to " + size(given) + (given > d.disk_total ? ", which is more than this disk holds." : ".") : "";
    tiles.replaceChildren(tile("Clients", String(here.length), here.length ? "Connected to this server" : "Add one under Clients"), tile("Backup jobs", !jobs.length ? "None yet" : bad ? bad + " of " + jobs.length + " need a look" : "All " + jobs.length + " OK", "", bad ? "warning" : ""),
      tile("Backups use", size(d.clients.reduce((n, c) => n + (c.used || 0), 0)), "On this server"), tile("Free space", d.disk_total ? size(d.disk_free) : "Unknown", d.disk_total ? "Of " + size(d.disk_total) + (d.full_in ? ". Full in " + d.full_in + " at this pace" : "") : ""));
    shares.replaceChildren(shareChart(d.clients.map(c => ({ id: c.id, name: c.name, bytes: c.used || 0 }))));
    health.replaceChildren(...(d.clients.length ? d.clients.map(c => el("div", { className: "item" }, el("div", {}, c.name, soft(c.revoked ? "No longer connected" : "Last heard from: " + brief(c.last_seen))),
      (b => el("span", { className: b ? "warning" : c.revoked || !jobsOf(c).length ? "soft" : "ok", textContent: c.revoked ? "Cut off" : !jobsOf(c).length ? "No jobs yet" : b ? b + " of " + jobsOf(c).length + " need a look" : "All OK" }))(c.revoked ? 0 : jobsOf(c).filter(j => ["failed", "warning"].includes(worst(j))).length))) : [soft("No clients yet. Create a pairing code to add one.")]));
    list.replaceChildren(...(d.clients.length ? d.clients.map(clientCard) : [card("Clients", soft("No clients yet. Create a pairing code to add one."))]));
  };
  fill(s);
  const disk = fileSystem(async () => (await api("GET", "/server")).clients.map(c => {
    const src = "/server/sources/" + c.id, amount = id => { const p = c.parts.find(x => x.id === id); return p ? size(p.bytes) : ""; };
    return { id: c.id, name: c.name, note: c.used === null ? "" : size(c.used), kids: async () => [
      ...c.readable.map(b => ({ id: b.id, name: b.name, note: [twice(b, c.readable), amount(b.id)].filter(Boolean).join(", "), src: src + "." + b.id, archives: packs(b), more: () => browse(b.name + " from " + c.name, src + "." + b.id, serverPage, packs(b)) })),
      ...(c.encrypted ? [{ id: "encrypted", name: "Encrypted backups", owner: c.name, note: "Needs the recovery key", unlock: key => api("POST", src + "/unlock", { recovery_key: key }), kids: async () => byJob(src, await api("GET", src + "/snapshots"), () => openClient(c), c.readable.map(b => b.name)) }] : [])] };
  }), "Open a machine, then one of its backups");
  const album = disk && photoCard(disk);
  const tabs = tabbed([
    ["overview", "Overview", tiles, el("div", { className: "three" }, card("Space by client", shares), card("Whole backup disk over time", whole), card("Clients", health))],
    ["explorer", "Explorer", disk.node], ["photos", "Photos", album.node],
    ["clients", "Clients", list, card("Add a client", name.node, quota.node, only.node, soft("Old backups of a new client are deleted automatically, and deleted files after 6 months. Change this with Old backups, on its card."), el("div", { className: "row" }, button("Create pairing code", async () => showCode(await api("POST", "/server/invites", { name: name.input.value.trim(), quota: quota.value(), encrypted_only: only.input.checked }),
      "Paste this into the client. It works once and expires in an hour."), "primary")), out)],
    ["storage", "Storage", card("Storage", s.storage.chosen && soft("Kept in " + s.storage.name),
      s.disk_total > 0 && meter(s.disk_total - s.disk_free, s.disk_total), sharing,
      addr.node, el("div", { className: "row" }, button("Save address", async () => { await api("PUT", "/server/address", { address: addr.input.value.trim() }); await serverPage(); }))), checks, graphs],
    ["recovery", "Recovery", ...guideCards(s)],
    ["settings", "Settings", spread(await tailnetCard("server", serverPage), await monitorCard(true), await alertsCard(), await twoStepCard(), roleCard(state))]], id => { disk.shown(id === "explorer"); album.shown(id === "photos"); });
  main.replaceChildren(tabs.bar,
    s.storage.problem ? card("The backup disk needs attention", el("div", { className: "failed", textContent: s.storage.problem }), state.guided && el("div", { className: "row" }, button("Choose a disk", async () => { const parts = await storageStep(); main.replaceChildren(card("Where should backups be kept?", ...parts.slice(0, -1), el("div", { className: "row" }, parts.at(-1), button("Back", serverPage)))); }))) : "",
    s.address ? el("div", { className: "ready " + (s.store_running ? "ok" : "failed"), textContent: s.store_running ? "Ready for backups" : "Storage service is not running" }) : el("div", { className: "ready warning", textContent: "Clients cannot connect until this server has an address. Set it under Storage." }), ...tabs.panels);
  tabs.start();
  timer = setInterval(async () => { try { fill(await api("GET", "/server")); } catch (e) { say(e.message); } }, 10000);
  const u = await api("GET", "/server/usage");
  whole.replaceChildren(usageChart("", u.disk, s.disk_total, "Disk size"));
  graphs.replaceChildren(...s.clients.filter(c => c.used !== null).map(c => card(c.name, usageChart("", u.clients[c.id] || [], c.quota, "Quota"))));
}

async function monitorCard(disk) {
  const s = await api("GET", "/monitor/settings"), out = el("div"), warn = field("Warn when storage is this full (%)", { type: "number", min: 10, max: 99, value: s.storage_warn });
  return card("Monitoring and phone alerts", soft("Home Assistant can watch this machine and alert your phone about failed or overdue backups, lost connections and low storage. The code can only read status, not your files."),
    s.last_read && soft("Last read by a monitor: " + when(s.last_read)), disk && warn.node,
    el("div", { className: "row" }, disk && button("Save", async () => { await api("PUT", "/monitor/settings", { storage_warn: +warn.input.value }); }),
      button("Create connection code", async () => {
        if (s.connected && !confirm("The current code will stop working. Make a new one?")) return;
        const r = await api("POST", "/monitor/code"); s.connected = true;
        out.replaceChildren(soft("Paste this into the BackUpHub integration in Home Assistant."), code(r.code));
      })), out);
}

// A second step when signing in.
async function twoStepCard() {
  const s = await api("GET", "/two-step"), box = card("Two-step sign-in"), fill = (...kids) => box.replaceChildren(el("h2", { textContent: "Two-step sign-in" }), ...kids.filter(Boolean));
  const pw = () => field("Your password", { type: "password", autocomplete: "current-password" }), six = () => field("Code from the app", { autocomplete: "one-time-code" });
  const redo = async () => box.replaceWith(await twoStepCard());
  if (s.on) {
    const p = pw(), c = six();
    fill(el("div", { className: "ok", textContent: "On. " + s.spare + (s.spare === 1 ? " spare code" : " spare codes") + " left." }), el("details", {}, el("summary", { textContent: "Turn it off" }), ...p.node, ...c.node,
      el("div", { className: "row" }, button("Turn off", async () => { await api("POST", "/two-step/off", { password: p.input.value, code: c.input.value }); await redo(); }))));
    return box;
  }
  const p = pw();
  fill(soft("Signing in then also needs a code from an app on your phone, such as Google Authenticator or Aegis. A stolen password is not enough any more." + (state.other_port ? " This page and the other one on this machine are set up separately." : "")), ...p.node, el("div", { className: "row" }, button("Set up", async () => {
    const r = await api("POST", "/two-step/start", { password: p.input.value }), c = six(), n = r.picture.length + 8;
    const qr = svg("svg", { viewBox: `0 0 ${n} ${n}`, role: "img", "aria-label": "QR code for the authenticator app", class: "qr" });
    qr.append(svg("rect", { width: n, height: n, fill: "#fff" }), svg("path", { fill: "#000", d: r.picture.map((row, y) => [...row].map((x, i) => x === "1" ? `M${i + 4} ${y + 4}h1v1h-1z` : "").join("")).join("") }));
    fill(para("Scan this with the app, then enter the code that it shows."), qr, el("details", {}, el("summary", { textContent: "I cannot scan it" }), para("Enter this key in the app:"), code(r.secret)), ...c.node, el("div", { className: "row" }, button("Turn on", async () => {
      const d = await api("POST", "/two-step/finish", { code: c.input.value });
      fill(el("div", { className: "ok", textContent: "Two-step sign-in is on." }), para("Save these spare codes, away from your phone. Each signs you in once if you lose it."), code(d.spare.join("\n")), el("div", { className: "row" }, button("I have saved them", redo, "primary")));
    }, "primary")));
  })));
  return box;
}

async function alertsCard() {
  const s = await api("GET", "/alerts"), check = (text, checked) => { const input = el("input", { type: "checkbox", checked }); return { input, node: el("label", { className: "check" }, input, text) }; };
  const n = check("ntfy", s.ntfy.enabled), url = field("Address of the topic", { value: s.ntfy.url, placeholder: "https://ntfy.sh/a-long-secret-name" }), token = field("Access token" + (s.ntfy.has_token ? " (saved, leave empty to keep it)" : ", if the topic needs one"), { type: "password", autocomplete: "off" });
  const m = check("Email", s.email.enabled), host = field("Mail server", { value: s.email.host, placeholder: "smtp.example.com" }), port = field("Port", { type: "number", min: 1, max: 65535, value: s.email.port }), sec = field("Encryption", {}, "select"),
    user = field("User name", { value: s.email.user, autocomplete: "off" }), pass = field("Password" + (s.email.has_password ? " (saved, leave empty to keep it)" : ""), { type: "password", autocomplete: "new-password" }), from = field("From", { value: s.email.sender, placeholder: "backups@example.com" }), to = field("To", { value: s.email.to, placeholder: "me@example.com" });
  sec.input.append(...[["starttls", "STARTTLS (usually port 587)"], ["tls", "TLS (usually port 465)"], ["none", "None"]].map(([value, textContent]) => el("option", { value, textContent }))); sec.input.value = s.email.security;
  const about = check("When something is wrong, and when it is fixed", s.problems), week = check("A summary every week", s.weekly), day = field("Day", {}, "select"), hour = field("Hour", {}, "select");
  day.input.append(...["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((textContent, value) => el("option", { value, textContent }))); day.input.value = s.day;
  hour.input.append(...Array.from({ length: 24 }, (_, value) => el("option", { value, textContent: String(value).padStart(2, "0") + ":00" }))); hour.input.value = s.hour;
  const inNtfy = el("div", { className: "under" }, soft("Free phone alerts through an app. Anyone who knows the topic's name can read it, so make it long and random."), ...url.node, ...token.node), inMail = el("div", { className: "under" }, ...[host, port, sec, user, pass, from, to].flatMap(x => x.node)), inWeek = el("div", { className: "under" }, ...day.node, ...hour.node);
  const show = () => { inNtfy.hidden = !n.input.checked; inMail.hidden = !m.input.checked; inWeek.hidden = !week.input.checked; };
  for (const x of [n, m, week]) x.input.onchange = show;
  show();
  const save = () => api("PUT", "/alerts", { ntfy: { enabled: n.input.checked, url: url.input.value.trim(), token: token.input.value || null }, email: { enabled: m.input.checked, host: host.input.value.trim(), port: +port.input.value, security: sec.input.value, user: user.input.value.trim(), password: pass.input.value || null, sender: from.input.value.trim(), to: to.input.value.trim() },
    problems: about.input.checked, weekly: week.input.checked, day: +day.input.value, hour: +hour.input.value });
  return card("Email and ntfy alerts", soft("For alerts without Home Assistant. Messages name your machines and jobs, and can name files that could not be backed up."), n.node, inNtfy, m.node, inMail, el("h3", { textContent: "What to send" }), about.node, week.node, inWeek,
    Object.entries(s.errors).map(([w, e]) => el("div", { className: "failed", textContent: "The last message by " + w + " did not go out. " + e })),
    el("div", { className: "row" }, button("Save", async () => { await save(); say("Saved.", "good"); }, "primary"), button("Save and send a test", async () => { await save(); await api("POST", "/alerts/test"); say("Sent. Check that it has arrived.", "good"); })));
}

// Encrypted backups in rented storage, without a backup server.
const CLOUDS = [["Backblaze B2", "https://s3.us-west-004.backblazeb2.com", "The Endpoint is shown with your bucket. Make an application key that may read and write this bucket."], ["Amazon S3", "https://s3.amazonaws.com", "Enter the bucket's region too."], ["Another one", "https://", "Any storage that is compatible with S3, such as Wasabi, Cloudflare R2, Hetzner or your own MinIO."]];
async function cloudCard() {
  const d = await api("GET", "/client/cloud"), p = d.place, out = el("div"), redo = async () => box.replaceWith(await cloudCard());
  const which = field("Provider", {}, "select"), hint = soft(""), url = field("Endpoint", { value: p ? p.url : "", placeholder: CLOUDS[0][1] }), bucket = field("Bucket", { value: p ? p.bucket : "" }), folder = field("Folder in the bucket, different for each machine", { value: p ? p.folder : "backuphub" }), region = field("Region, if your provider needs one", { value: p ? p.region : "" }),
    id = field("Key ID", { value: p ? p.key_id : "", autocomplete: "off" }), secret = field("Secret key" + (p ? " (saved, leave empty to keep it)" : ""), { type: "password", autocomplete: "new-password" }), old = field("Recovery key", { type: "password", autocomplete: "off" });
  which.input.append(...CLOUDS.map(([textContent], value) => el("option", { value, textContent })));
  which.input.onchange = () => { const c = CLOUDS[which.input.value]; url.input.placeholder = c[1]; hint.textContent = c[2]; }; which.input.onchange();
  const showKey = k => out.replaceChildren(soft("Save this somewhere off this machine. Without it, nobody can open these backups if this machine is lost."), code(k));
  const form = [...(p ? [] : [...which.node, hint]), ...url.node, ...bucket.node, ...folder.node, ...region.node, ...id.node, ...secret.node, el("details", {}, el("summary", { textContent: "Open the backups of a machine that was lost" }), soft("Use the same bucket and folder as that machine, and its recovery key."), ...old.node),
    el("div", { className: "row" }, button(p ? "Save" : "Connect", async () => {
      const r = await api("PUT", "/client/cloud", { url: url.input.value.trim(), bucket: bucket.input.value.trim(), folder: folder.input.value.trim(), region: region.input.value.trim(), key_id: id.input.value.trim(), secret: secret.input.value || null, recovery_key: old.input.value || null });
      const next = await cloudCard(); box.replaceWith(next); next.append(el("div", { className: "ok", textContent: r.found ? "Connected. There are backups here already." : "Connected. Now add or edit a job, and choose cloud storage." }), soft("Save this recovery key somewhere off this machine. Without it, nobody can open these backups if this machine is lost."), code(r.recovery_key));
    }, "primary"))];
  const k = d.keep, on = el("input", { type: "checkbox", checked: k.enabled }), num = (label, value, min) => field(label, { type: "number", min, max: 1000, value }), f = { recent: num("Days to keep every backup", k.recent, 1), daily: num("Then daily ones", k.daily, 0), weekly: num("Weekly ones", k.weekly, 0), monthly: num("Monthly ones", k.monthly, 0), months: num("Delete everything older than this many months", k.months, 1) };
  const box = p ? card("Cloud storage", el("div", { className: "ok", textContent: "Connected to " + p.bucket + " at " + p.url.replace(/^https?:\/\//, "") }), d.size !== null && soft(size(d.size) + " stored there"), d.last && d.last.error && el("div", { className: "failed", textContent: d.last.error }),
      el("details", {}, el("summary", { textContent: "Old backups" }), el("label", { className: "check" }, on, "Delete old backups"), ...Object.values(f).flatMap(x => x.node), el("div", { className: "row" }, button("Save", async () => { await api("PUT", "/client/cloud/keep", { enabled: on.checked, ...Object.fromEntries(Object.entries(f).map(([n, x]) => [n, +x.input.value])) }); say("Saved.", "good"); }))),
      el("details", {}, el("summary", { textContent: "Change the connection" }), ...form), el("div", { className: "row" }, button("Browse", () => browse("cloud storage", "/client/sources/cloud", clientPage, ["zip", "tar"])), button("Show recovery key", async () => showKey((await api("GET", "/client/cloud/recovery-key")).recovery_key)),
        button("Disconnect", async () => { if (!confirm("Disconnect from cloud storage? The backups there stay, and you go on paying for them until you delete them at your provider.")) return; await api("DELETE", "/client/cloud"); await redo(); })), out)
    : card("Cloud storage", soft("Keeps encrypted backups with a storage company, so they survive a fire or a theft. They are encrypted here first, and the company cannot read them. You pay the company for the space."), el("details", {}, el("summary", { textContent: "Set it up" }), ...form));
  return box;
}

async function speedCard() {
  const s = await api("GET", "/client/speed"), on = el("input", { type: "checkbox", checked: s.enabled }), mbit = field("At most, in megabits a second", { type: "number", min: 1, step: "any", value: s.mbit }), when = field("When", {}, "select"), a = field("From", { type: "time", value: s.start }), b = field("To", { type: "time", value: s.end });
  when.input.append(el("option", { value: "always", textContent: "Always" }), el("option", { value: "between", textContent: "Only between these times" })); when.input.value = s.always ? "always" : "between";
  const times = el("div", { className: "under" }, ...a.node, ...b.node), more = el("div", { className: "under" }, ...mbit.node, ...when.node, times), show = () => { more.hidden = !on.checked; times.hidden = when.input.value === "always"; };
  on.onchange = when.input.onchange = show; show();
  return card("Speed limit", soft("Keeps backups from using up your internet connection. It counts for everything that this machine sends to the server or the cloud, and starts with the next backup."), el("label", { className: "check" }, on, "Limit how fast backups are sent"), more,
    el("div", { className: "row" }, button("Save", async () => { await api("PUT", "/client/speed", { enabled: on.checked, mbit: +mbit.input.value, always: when.input.value === "always", start: a.input.value, end: b.input.value }); say("Saved.", "good"); }, "primary")));
}

// On the rescue stick: put a whole machine on a disk.
async function rescueCard(ready) {
  const box = card("Restore a whole machine"), fill = (...kids) => box.replaceChildren(el("h2", { textContent: "Restore a whole machine" }), ...kids.flat().filter(Boolean));
  async function follow() {
    for (;;) {
      const { state: s } = await api("GET", "/rescue"), notes = (s.notes || []).map(n => el("div", { className: "warning", textContent: n }));
      if (s.status === "ok") return fill(el("div", s.missing ? { className: "failed", textContent: "The machine is on its new disk, but some files are missing. See below which ones." } : { className: "ok", textContent: "Done. The machine is on its new disk." }), notes, para("Choose Restart, and take the stick out when the screen goes dark. Then pair the machine with the server again: on the server's page, choose Replace this machine once more."), el("div", { className: "row" }, button("Restart", async () => { await api("POST", "/rescue/restart"); fill(para("Restarting. Take the stick out now.")); }, "primary")));
      if (s.status === "failed") return fill(el("div", { className: "failed", textContent: "It did not work: " + s.message }), notes, el("div", { className: "row" }, button("Try again", choose)));
      const bar = el("progress", { max: 100 }); if (s.percent !== null) bar.value = s.percent;
      fill(el("strong", { textContent: s.step }), bar, soft((s.percent !== null ? s.percent + "%. " : "") + "Leave the machine on. Closing this page does no harm."), notes);
      await new Promise(done => setTimeout(done, 1500));
      if (!box.isConnected) return;
    }
  }
  async function choose() {
    fill(soft("Looking at the disks and the backups. This can take a minute."));
    const [d, groups] = await Promise.all([api("GET", "/rescue"), api("GET", "/rescue/sources")]), whole = groups.filter(g => g.whole), rest = groups.filter(g => !g.whole);
    if (!whole.length) return fill(el("div", { className: "warning", textContent: "None of these backups is of a whole machine. A whole one has the system and its programs: choose Whole machine when adding a job." }), para("The files that were backed up can still be restored with Explorer, or after installing Linux again."), button("Look again", choose));
    if (!d.disks.length) return fill(el("div", { className: "warning", textContent: "No empty or usable disk was found in this machine." }), button("Look again", choose));
    const from = field("Machine", {}, "select"), date = field("As it was on", {}, "select"), to = field("Onto this disk", {}, "select"), about = el("div");
    from.input.append(...whole.map((g, value) => el("option", { value, textContent: g.name + " (" + g.kind + ")" })));
    const dates = () => date.input.replaceChildren(...whole[from.input.value].snapshots.map((s, i) => el("option", { value: s.id, textContent: when(s.time) + (i ? "" : " (newest)") }))); from.input.onchange = dates; dates();
    to.input.append(el("option", { value: "", textContent: "Choose a disk" }), ...d.disks.map(x => el("option", { value: x.id, textContent: x.name + ", " + size(x.size) + (x.usb ? ", USB" : "") + (x.parts.length ? ", has data on it" : ", empty") })));
    to.input.onchange = () => { const x = d.disks.find(y => y.id === to.input.value); about.replaceChildren(...(x && x.parts.length ? [el("div", { className: "failed", textContent: "Everything on this disk will be deleted. It has: " + x.parts.join(", ") + "." })] : [])); };
    const more = rest.map(g => ({ g, input: el("input", { type: "checkbox" }) }));
    fill(soft("This deletes everything on the disk you choose, and puts the machine on it with its programs, settings and files."), from.node, date.node, more.length && [el("h3", { textContent: "Also restore the newest backup of" }), soft("Other jobs of this machine, in their old places on the same disk. Leave out what was on other disks.")], more.map(m => el("label", { className: "check" }, m.input, m.g.name + " (" + m.g.kind + ")")), to.node, about,
      el("div", { className: "row" }, button("Erase the disk and restore", async () => {
        const x = d.disks.find(y => y.id === to.input.value); if (!x) throw new Error("Choose a disk first");
        if (prompt("This deletes everything on " + x.name + " (" + size(x.size) + ") for good. Type ERASE to go ahead.") !== "ERASE") return;
        await api("POST", "/rescue/start", { disk: x.id, base: { src: whole[from.input.value].src, snapshot: date.input.value }, more: more.filter(m => m.input.checked).map(m => ({ src: m.g.src, snapshot: m.g.snapshots[0].id })) });
        follow().catch(e => say(e.message));
      }, "primary")));
  }
  if (!ready) { fill(para("This machine runs from the rescue stick. First connect it to your backups:"), el("ul", {}, el("li", { textContent: "From a backup server: on the server's page, choose Replace this machine beside the lost one. Paste the code below, with its recovery key." }), el("li", { textContent: "From cloud storage: open Settings, then Cloud storage, and use Open the backups of a machine that was lost." }))); return box; }
  if ((await api("GET", "/rescue")).state.status === "idle") choose().catch(e => fill(el("div", { className: "failed", textContent: e.message }), button("Try again", choose))); else follow().catch(e => say(e.message));
  return box;
}

const POLICY = `"tagOwners": {
  "tag:backuphub-server": ["autogroup:admin"],
  "tag:backuphub-client": ["autogroup:admin"]
},
"grants": [
  {"src": ["tag:backuphub-client"], "dst": ["tag:backuphub-server"], "ip": ["tcp:PORT", "tcp:8200"]}
],`;
// How a job's backups can be downloaded, and how to tell two sets of the same job apart.
const packs = b => b.compact ? ["zip", "tar"] : ["tar"];
const twice = (b, all) => all.filter(x => x.name === b.name).length > 1 ? (b.compact ? "Compact" : "Normal folders") : "";
// Work on a client's existing backups: removing files that are now left out, and moving normal folders to compact storage.
async function cleanPage(cid) {
  clearInterval(timer);
  const list = el("div"), work = el("div"), before = {};
  const load = async () => (await api("GET", "/server")).clients.find(c => c.id === cid);
  let c = await load(), showing = "";
  const jobs = () => c.last_status ? JSON.parse(c.last_status) : [], jobOf = b => jobs().find(j => j.uid && b.id.endsWith(j.uid)), src = b => "/server/sources/" + cid + "." + b.id;
  const start = async (b, path, body) => { await api("POST", src(b) + path, body); work.replaceChildren(); await poll(); work.scrollIntoView({ block: "nearest" }); };
  function leaveOut(b) {
    const j = jobOf(b), what = field("Delete what these patterns match (one per line)", { rows: 6, value: j ? j.excludes.join("\n") : "" }, "textarea");
    const patterns = () => what.input.value.split("\n").map(x => x.trim()).filter(Boolean);
    showing = "";
    work.replaceChildren(el("h3", { textContent: "Delete files from old backups of " + b.name }),
      soft(j && j.excludes.length ? "These are the patterns that the job leaves out now." : "Use the same patterns as under Leave out in the job. If the job does not leave them out too, its next backup adds them again."), ...what.node,
      el("div", { className: "row" }, button("Show what would be deleted", () => { before[b.id] = patterns(); return start(b, "/leave-out", { patterns: patterns() }); }, "primary")));
    work.scrollIntoView({ block: "nearest" });
  }
  function report(t) {
    const b = c.readable.find(x => t.src === cid + "." + x.id) || { id: "", name: "this job" }, r = t.result || {};
    const head = el("h3", { textContent: t.title + (b.id ? ": " + b.name : "") });
    if (t.status !== "ok") return [head, el("div", { className: t.status === "failed" ? "failed" : "", textContent: t.status === "failed" ? t.message : t.message + "..." }), t.status === "running" && soft("This can take a long time. You can leave this page, and it will go on.")];
    if (r.copied !== undefined) return [head, el("div", { className: "ok", textContent: r.copied ? r.copied + (r.copied === 1 ? " backup copied." : " backups copied.") : "Everything was copied already." }), soft("Open some files from the compact copy to check it. Then you can delete the old normal folders.")];
    if (r.deleted_folders) return [head, el("div", { className: "ok", textContent: "Deleted." })];
    if (r.deleted) return [head, el("div", { className: "ok", textContent: "Deleted from " + r.backups + (r.backups === 1 ? " backup" : " backups") + ". This freed " + size(r.bytes) + "." })];
    if (!r.backups) return [head, el("div", { textContent: "No backup has anything that matches." })];
    return [head, el("div", {}, r.total.toLocaleString() + (r.total === 1 ? " file or folder" : " files and folders") + " in " + r.backups + (r.backups === 1 ? " backup or trash can date" : " backups and trash can dates") + ". " + (r.before_compression ? size(r.bytes) + " before compression. The space it frees can be much less." : "Deleting them frees " + size(r.bytes) + ".")),
      el("div", { className: "scroll" }, r.items.map(i => el("div", {}, i.path + (i.bytes ? "  " + size(i.bytes) : "")))), r.total > r.items.length && soft("The " + r.items.length + " biggest are shown."),
      before[b.id] ? el("div", { className: "row" }, button("Delete these for good", async () => {
        if (prompt("This deletes them from every backup of " + b.name + " and from its trash can. It cannot be undone. Type DELETE to go ahead.") !== "DELETE") return;
        await start(b, "/leave-out", { patterns: before[b.id], go: true });
      })) : soft("Choose Delete left-out files again to go on.")];
  }
  function fill() {
    list.replaceChildren(...c.readable.map(b => {
      const j = jobOf(b), p = c.parts.find(x => x.id === b.id), moved = !b.compact && c.readable.some(x => x.id === "compact-" + b.id), done = !b.compact && (!j || j.kind !== "readable");
      return el("div", { className: "item" }, el("div", {}, el("strong", { textContent: b.name }), soft((b.compact ? "Compact" : "Normal folders") + (p ? ", " + size(p.bytes) : ""))),
        el("div", { className: "row" }, button("Delete left-out files", () => leaveOut(b)),
          done && !c.encrypted_only && button("Copy to compact storage", async () => { if (confirm("Copy the older backups of " + b.name + " into compact storage? The normal folders stay until you delete them, so the disk needs room for both for a while.")) await start(b, "/to-compact"); }),
          done && moved && button("Delete normal folders", async () => {
            if (prompt("This deletes the old normal folders of " + b.name + ". It first checks that all of them have a compact copy. It cannot be undone. Type DELETE to go ahead.") === "DELETE") await start(b, "/delete-folders");
          })));
    }));
  }
  async function poll() {
    const t = (await api("GET", "/server/tasks")).filter(t => t.src.startsWith(cid + ".")).sort((a, b) => b.started - a.started)[0], now = JSON.stringify(t || "");
    if (!t || now === showing) return;
    const first = showing === ""; showing = now;
    if (first && t.status !== "running" && !work.childElementCount && Date.now() / 1000 - t.started > 3600) return;
    c = await load(); fill();
    work.replaceChildren(...report(t).filter(Boolean));
  }
  fill();
  main.replaceChildren(card("Clean up backups of " + c.name, soft("Leaving something out of a job only affects new backups. Here you can also delete it from the old ones and from the trash can. If you changed a job from normal folders to Compact, you can move its older backups too."), list, work,
    el("div", { className: "row" }, button("Back", serverPage))));
  scrollTo(0, 0);
  await poll();
  timer = setInterval(() => { if (showing.includes('"running"') || !work.childElementCount) poll().catch(e => say(e.message)); }, 1500);
}
async function keepPage(c) {
  const k = await api("GET", "/server/clients/" + c.id + "/keep"), on = el("input", { type: "checkbox", checked: k.enabled }), out = el("div");
  clearInterval(timer);
  const number = (label, name, min) => field(label, { type: "number", min, step: 1, value: k[name], required: true });
  const f = { recent: number("Keep every backup for this many days", "recent", 1), daily: number("Then one a day, for this many days", "daily", 0), weekly: number("Then one a week, for this many weeks", "weekly", 0),
    monthly: number("Then one a month, for this many months", "monthly", 0), months: number("Delete everything older than this many months, and empty the trash can of files deleted longer ago", "months", 1) };
  const value = () => {
    const v = { enabled: on.checked };
    for (const [name, x] of Object.entries(f)) { if (!x.input.checkValidity()) throw new Error("Every number must be a whole number, and not too small"); v[name] = +x.input.value; }
    return v;
  };
  const preview = async () => {
    const jobs = await api("POST", "/server/clients/" + c.id + "/keep/preview", value()), day = s => s.replace("_", " ").replace(/(\d\d)(\d\d)(\d\d)$/, "$1:$2:$3");
    out.replaceChildren(el("h3", { textContent: "What these numbers would delete now" }), ...(jobs.length ? jobs.map(j => el("div", {}, el("strong", { textContent: j.name }), soft(j.backups.length + " of " + j.total + " backups" + (j.trash ? ", and files deleted on " + j.trash + " dates" : "")),
      j.backups.length ? el("details", {}, el("summary", { textContent: "Show them" }), el("div", { className: "scroll" }, j.backups.map(b => el("div", { textContent: day(b) })))) : null)) : [soft("There are no backups that the server can open.")]));
    return jobs.reduce((n, j) => n + j.backups.length + j.trash, 0);
  };
  const turn = el("label", { className: "check" }, on, "Delete old backups automatically");
  main.replaceChildren(card("Old backups of " + c.name, soft("Deleted files stay in the trash can of each job, even after the last backup that held them has gone. Ages count back from the newest backup, so a machine that is switched off loses nothing."),
    turn, ...Object.values(f).map(x => x.node).flat(), c.encrypted && soft("The server cannot open encrypted backups, so it cannot do this to them by itself. The client can, under Old encrypted backups on its page. It uses these numbers. Or choose Browse and restore, enter the recovery key, then Delete encrypted backups."), out,
    el("div", { className: "row" }, button("Show what would be deleted", preview), button("Save", async () => {
      const v = value(), n = await preview();
      if (v.enabled && n && !confirm("Save, and delete these old backups now? This cannot be undone.")) return;
      await api("PUT", "/server/clients/" + c.id + "/keep", v);
      await serverPage();
    }, "primary"), button("Back", serverPage))));
  scrollTo(0, 0);
}
async function tailnetCard(role, reload) {
  const t = await api("GET", "/tailnet"), key = field("Auth key", { type: "password", autocomplete: "off", placeholder: "tskey-auth-..." }), tag = "tag:backuphub-" + role;
  const intro = soft(role === "server" ? "Lets clients on other networks back up to this server through Tailscale. You do not need to open any ports on a router." : "Lets this machine reach its backup server from another network. Only needed if they are not on the same network.");
  const link = (href, textContent) => el("a", { href, textContent, target: "_blank", rel: "noopener" });
  if (t.joined) return card("Remote access", intro,
    el("div", { className: t.connected ? "ok" : "warning", textContent: t.connected ? "Connected to Tailscale as " + t.address : t.needs_login ? "Tailscale needs a new key. Disconnect, then connect again" : "Connecting to Tailscale" }),
    t.connected && !t.tags.includes(tag) && el("div", { className: "warning", textContent: "This machine does not have the tag " + tag + ", so the access rules below do not cover it." }),
    role === "server" && soft("New pairing codes include this address. Clients that are already paired learn it by themselves."),
    el("div", { className: "row" }, button("Disconnect from Tailscale", async () => {
      if (!confirm(role === "server" ? "Clients on other networks will not be able to back up. Disconnect?" : "Disconnect from Tailscale? If the server is on another network, backups will fail.")) return;
      await api("DELETE", "/tailnet"); await reload();
    })));
  if (!t.available) return card("Remote access", intro, para("Install the Tailscale app on this computer, with the same account as the server. Backups then find their way by themselves."));
  return card("Remote access", intro, el("details", {}, el("summary", { textContent: "How to get a key" }), el("ol", {},
    step("Create a free account at Tailscale.", el("p", {}, link("https://tailscale.com", "tailscale.com"), ". Use the same account for the server and its clients.")),
    step("Once per account, limit what clients can reach.", para("In the Tailscale console, open the access controls and add this. If tagOwners or grants is already there, add the lines inside it instead."), code(POLICY.replace("PORT", role === "server" ? location.port || "443" : "8443")),
      para("A new account also has a rule that lets every device reach every other. In that rule, change the \"src\" from \"*\" to \"autogroup:member\". Your own devices keep working, and BackUpHub clients can then reach only the backup server. Without this step, clients can reach all your devices.")),
    step("Make a key.", el("p", {}, "On the ", link("https://console.tailscale.com/admin/settings/keys", "Keys page"), ", choose Generate auth key. Turn on Tags and choose " + tag + ". Leave Reusable and Ephemeral off.")),
    step("Paste it here."))), key.node,
    el("div", { className: "row" }, button("Connect to Tailscale", async () => { await api("POST", "/tailnet", { auth_key: key.input.value.trim() }); await reload(); }, "primary")));
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
function describe(s) {
  if (s.freq === "off") return "Only when started by hand";
  if (s.freq === "hourly") return s.every === 1 ? "Every hour" : "Every " + s.every + " hours";
  return (s.freq === "daily" ? "Every day" : "Every " + s.days.map(d => DAYS[d]).join(", ")) + " at " + s.time;
}
function scheduleEditor(s, clock) {
  const freq = field("Schedule", {}, "select"), every = field("Hours between backups", {}, "select"), time = field("Time (the client's clock now says " + clock + ")", { type: "time", value: s.time });
  freq.input.append(...[["off", "Only when I start it"], ["hourly", "Every few hours"], ["daily", "Every day"], ["weekly", "On chosen days"]].map(([v, t]) => el("option", { value: v, textContent: t })));
  every.input.append(...[1, 2, 3, 4, 6, 8, 12].map(n => el("option", { value: n, textContent: n })));
  freq.input.value = s.freq; every.input.value = s.every;
  const boxes = DAYS.map((d, i) => el("input", { type: "checkbox", checked: s.days.includes(i) }));
  const days = el("div", { className: "row" }, DAYS.map((d, i) => el("label", { className: "check" }, boxes[i], d)));
  const hours = el("div", {}, every.node), at = el("div", {}, time.node);
  const sync = () => { hours.hidden = freq.input.value !== "hourly"; at.hidden = !["daily", "weekly"].includes(freq.input.value); days.hidden = freq.input.value !== "weekly"; };
  freq.input.onchange = sync; sync();
  return { node: [...freq.node, hours, days, at], value: () => ({ freq: freq.input.value, every: +every.input.value, time: time.input.value || "02:00", days: boxes.flatMap((b, i) => b.checked ? [i] : []) }) };
}
const OFF = { freq: "off", every: 6, time: "02:00", days: [] };

const KINDS = { image: "jpg jpeg png gif webp svg heic bmp tif tiff raw", video: "mp4 mkv mov avi webm m4v", audio: "mp3 flac wav ogg m4a aac", archive: "zip tar gz tgz xz 7z rar zst bz2", document: "pdf doc docx odt xls xlsx ods ppt pptx csv txt md", code: "js py sh yml yaml json html css conf ini xml c cpp go rs java php sql toml env log" };
function icon(n) {
  const ext = !n.dir && /[^.]\.([a-z0-9]{1,5})$/i.exec(n.name)?.[1].toLowerCase(), kind = n.dir ? "folder" : Object.keys(KINDS).find(k => KINDS[k].split(" ").includes(ext)) || "other";
  const pic = svg("svg", { viewBox: "0 0 48 48", class: "icon " + kind, "aria-hidden": "true" });
  if (n.dir) pic.append(svg("path", { class: "back", d: "M4 11a3 3 0 0 1 3-3h11l5 5h18a3 3 0 0 1 3 3v22a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z" }), svg("path", { class: "front", d: "M4 19h40v19a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z" }));
  else pic.append(svg("path", { class: "sheet", d: "M10 4h19l10 10v27a3 3 0 0 1-3 3H10a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3z" }), svg("path", { class: "fold", d: "M29 4l10 10H29z" }), svg("rect", { class: "band", x: 3, y: 25, width: 32, height: 13, rx: 2 }), svg("text", { x: 19, y: 35, "text-anchor": "middle" }, (ext || "file").toUpperCase().slice(0, 4)));
  return pic;
}
const modified = n => n.mtime ? when(typeof n.mtime === "string" ? Date.parse(n.mtime) / 1000 : n.mtime) : "";
// Folders on the left, the open folder on the right, and below it what can be done with the file that was clicked, or else
// with the open folder. Each root has its own load(path) and actions(item). An item in the top folder has the path "/".
function explorer(roots) {
  const tree = el("ul", { className: "tree" }), list = el("div", { className: "files" }), crumbs = el("div", { className: "crumbs" }), chosen = el("div", { className: "chosen" }), nodes = new Map(), known = new Map();
  let asked = 0, now = [null, "/"], view = "list", mates = [];
  try { view = localStorage.getItem("files") === "icons" ? "icons" : "list"; } catch { /* not allowed in this browser */ }
  const key = (root, path) => roots.indexOf(root) + path, up = path => path.replace(/\/[^/]+$/, "") || "/";
  const views = [["list", "List"], ["icons", "Icons"]].map(([v, text]) => button(text, () => setView(v)));
  function setView(v) {
    view = v;
    try { localStorage.setItem("files", v); } catch { /* it is only forgotten */ }
    list.classList.toggle("icons", v === "icons");
    views.forEach((b, i) => b.setAttribute("aria-pressed", v === ["list", "icons"][i]));
  }
  setView(view);
  function node(root, path, name) {
    const kids = el("ul", { hidden: true }), twist = el("button", { type: "button", className: "twist", textContent: "\u25b8" }), label = button(name, () => open(root, path), "link");
    const n = { kids, label, loaded: false, show(folders) {
      n.loaded = true;
      const here = new Set(folders.map(f => f.path));
      for (const k of [...kids.children]) if (!here.has(k.dataset.path)) { nodes.delete(key(root, k.dataset.path)); k.remove(); }
      folders.forEach((f, i) => { const old = nodes.get(key(root, f.path)), li = old ? old.li : node(root, f.path, f.name).li; if (kids.children[i] !== li) kids.insertBefore(li, kids.children[i] || null); });
      twist.style.visibility = folders.length ? "" : "hidden";
    }, expand(on) { kids.hidden = !on; twist.textContent = on ? "\u25be" : "\u25b8"; twist.setAttribute("aria-expanded", on); } };
    twist.setAttribute("aria-label", "Folders in " + name); n.expand(false);
    twist.onclick = async () => {
      try { if (kids.hidden && !n.loaded) { const found = await load(root, path); if (found.form) return void await open(root, path); n.show(found.filter(x => x.dir)); } n.expand(kids.hidden); } catch (e) { say(e.message); }
    };
    n.li = el("li", {}, el("div", { className: "branch" }, twist, label), kids);
    n.li.dataset.path = path;
    nodes.set(key(root, path), n);
    return n;
  }
  async function load(root, path) {
    const items = await root.load(path);
    items.forEach(n => known.set(key(root, n.path), n));
    return items;
  }
  function choose(root, n, entry) {
    for (const e of list.querySelectorAll("[aria-pressed=true]")) e.setAttribute("aria-pressed", false);
    entry?.setAttribute("aria-pressed", true);
    const about = [root.about?.(n), !n.dir && size(n.size), !n.dir && modified(n) && "modified " + modified(n)].filter(Boolean).join(", "), actions = root.actions(n, mates);
    chosen.replaceChildren(el("div", {}, el("strong", { textContent: n.path === "/" ? root.name : n.name }), soft(about || (n.dir ? n.path === "/" ? root.note || "" : "This folder" : ""))), el("div", { className: "row" }, actions));
  }
  async function open(root, path) {
    const mine = ++asked, wait = setTimeout(() => list.replaceChildren(soft("Loading...")), 400);
    let items;
    try { items = await load(root, path); } finally { clearTimeout(wait); }
    if (mine !== asked) return;
    now = [root, path]; mates = items;
    const here = nodes.get(key(root, path)), folder = known.get(key(root, path)) || { path, dir: true, name: path.split("/").pop() };
    if (here && !items.form) { here.show(items.filter(x => x.dir)); here.expand(true); }
    for (let p = up(path); path !== "/" ; p = up(p)) { nodes.get(key(root, p))?.expand(true); if (p === "/") break; }
    nodes.forEach(n => n.label.toggleAttribute("aria-current", n === here));
    const parts = path.split("/").filter(Boolean);
    crumbs.replaceChildren(el("div", {}, ...[path !== "/" && button("Up one level", () => open(root, up(path))), button(root.name, () => open(root, "/"), "link"),
      parts.map((p, i) => [" / ", button(known.get(key(root, "/" + parts.slice(0, i + 1).join("/")))?.name || p, () => open(root, "/" + parts.slice(0, i + 1).join("/")), "link")])].flat(3).filter(Boolean)), el("div", { className: "views", role: "group", ariaLabel: "View" }, views));
    const entries = items.map(n => {
      const e = el("button", { type: "button", className: "entry", title: n.name }, icon(n), el("span", { className: "name", textContent: n.name }), n.note && el("span", { className: "detail", textContent: n.note }), !n.dir && el("span", { className: "detail", textContent: modified(n) }), !n.dir && el("span", { className: "detail size", textContent: n.size === undefined ? "" : size(n.size) }));
      if (n.dir) { e.onclick = () => open(root, n.path).catch(x => say(x.message)); e.setAttribute("aria-label", n.name + ", folder"); }
      else { e.setAttribute("aria-pressed", false); e.onclick = () => e.getAttribute("aria-pressed") === "true" ? choose(root, folder) : choose(root, n, e); if (n.view && root.at) e.ondblclick = () => { choose(root, n, e); viewer(items, n, root.at); }; }
      return e;
    });
    list.replaceChildren(...(items.form ? [items.form] : entries.length ? entries : [soft(root.empty || "This folder is empty.")]));
    list.scrollTop = 0;
    choose(root, folder);
    await root.opened?.(path);
  }
  tree.append(...roots.map(r => node(r, "/", r.name).li));
  return { node: el("div", { className: "explorer" }, el("nav", { ariaLabel: "Folders" }, tree), el("div", { className: "pane" }, crumbs, list, chosen)),
    open: (i = 0, path = "/") => open(roots[i], path),
    // What was below this folder is read again when it is next opened.
    forget(path, i = 0) { const n = nodes.get(i + path); if (n) { n.show([]); n.loaded = false; n.expand(false); n.li.querySelector(".twist").style.visibility = ""; } },
    // The same place in another backup, or the top if it is not there.
    async reload() {
      roots.forEach((r, i) => { const n = nodes.get(i + "/"); n.loaded = false; if (r !== now[0]) n.expand(false); });
      const [root, path] = now[0] ? now : [roots[0], "/"];
      try { await open(root, path); } catch { await open(root, "/"); }
    } };
}

function hostPicker(chosen) {
  const picked = el("div");
  const showPicked = () => picked.replaceChildren(...(chosen.size ? [...chosen].map(p => el("div", { className: "item" }, el("div", { textContent: p }), button("Remove", () => { chosen.delete(p); showPicked(); }))) : [soft("Nothing yet. Open a folder above, or click a file, then choose Add.")]));
  const files = explorer([{ name: "This machine", note: "Open a folder, or click a file, to add it", load: path => api("GET", "/client/files?path=" + encodeURIComponent(path)),
    actions: n => n.path === "/" ? [] : [button(n.dir ? "Add this folder" : "Add this file", () => { chosen.add(n.path); showPicked(); }, "primary")] }]);
  showPicked();
  files.open().catch(e => say(e.message));
  files.node.choose = paths => { chosen.clear(); paths.forEach(p => chosen.add(p)); showPicked(); };
  return [files.node, el("h3", { textContent: "To back up" }), picked];
}

// The fewest removed and added lines that turn a into b: ["=", line, nr in a, nr in b], ["-", line, nr in a] and ["+", line, 0, nr in b].
// Null if they have too little in common to line up.
function diffLines(a, b, most = 3000) {
  let top = 0, end = 0;
  while (top < a.length && top < b.length && a[top] === b[top]) top++;
  while (end < a.length - top && end < b.length - top && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const n = a.length - top - end, m = b.length - top - end, far = Math.min(n + m, most), at = far + 1, v = new Int32Array(2 * far + 3), steps = [], middle = [];
  let found = n + m === 0;
  for (let d = 0; d <= far && !found; d++) {
    steps.push(v.slice(at - d - 1, at + d + 2));
    for (let k = -d; k <= d; k += 2) {
      let x = k === -d || (k !== d && v[at + k - 1] < v[at + k + 1]) ? v[at + k + 1] : v[at + k - 1] + 1;
      while (x < n && x - k < m && a[top + x] === b[top + x - k]) x++;
      v[at + k] = x;
      if (x >= n && x - k >= m) { found = true; break; }
    }
  }
  if (!found) return null;
  for (let d = steps.length - 1, x = n, y = m; d >= 0; d--) {
    const was = steps[d], value = k => was[k + d + 1], k = x - y, down = k === -d || (k !== d && value(k - 1) < value(k + 1)), from = down ? k + 1 : k - 1, px = d ? value(from) : 0, py = d ? px - from : 0;
    while (x > px && y > py && (d === 0 || x - 1 >= px + (down ? 0 : 1) && y - 1 >= py + (down ? 1 : 0))) { x--; y--; middle.push(["=", a[top + x], top + x + 1, top + y + 1]); }
    if (d) { if (down) { y--; middle.push(["+", b[top + y], 0, top + y + 1]); } else { x--; middle.push(["-", a[top + x], top + x + 1, 0]); } }
  }
  middle.reverse();
  const out = [];
  for (let i = 0; i < top; i++) out.push(["=", a[i], i + 1, i + 1]);
  // Within one change, everything removed comes before everything added.
  for (let i = 0; i < middle.length;) {
    if (middle[i][0] === "=") { out.push(middle[i++]); continue; }
    let j = i; while (j < middle.length && middle[j][0] !== "=") j++;
    const run = middle.slice(i, j); out.push(...run.filter(l => l[0] === "-"), ...run.filter(l => l[0] === "+")); i = j;
  }
  for (let i = end; i > 0; i--) out.push(["=", a[a.length - i], a.length - i + 1, b.length - i + 1]);
  return out;
}
// What changed between two texts, as in a code review.
function diffView(before, after) {
  const lines = t => { const l = t.split("\n"); if (l.at(-1) === "") l.pop(); return l; }, many = (n, what) => n.toLocaleString() + (n === 1 ? " line " : " lines ") + what;
  if (before === after) return soft("The text is the same in both versions. Only the file's date changed.");
  const diff = diffLines(lines(before), lines(after));
  if (!diff) return soft("These versions have too little in common to compare line by line.");
  const added = diff.filter(l => l[0] === "+").length, removed = diff.filter(l => l[0] === "-").length;
  if (!added && !removed) return soft("Only the line break at the very end differs.");
  const row = ([sign, text, from, to], other) => {
    const cell = el("td", { className: "code" }), clean = t => t.replace(/\r/g, "\u240d");
    text = clean(text);
    if (other === undefined) cell.textContent = text;
    else {  // a changed line: mark the part that differs
      other = clean(other);
      let s = 0, e = 0;
      while (s < text.length && s < other.length && text[s] === other[s]) s++;
      while (e < text.length - s && e < other.length - s && text.at(-1 - e) === other.at(-1 - e)) e++;
      cell.append(text.slice(0, s), s + e > 0 ? el("mark", { textContent: text.slice(s, text.length - e) }) : text.slice(s, text.length - e), text.slice(text.length - e));
    }
    return el("tr", { className: { "+": "added", "-": "removed", "=": "" }[sign] }, el("td", { className: "nr", textContent: from || "" }), el("td", { className: "nr", textContent: to || "" }), el("td", { className: "sign", textContent: sign === "=" ? "" : sign === "-" ? "\u2212" : "+" }), cell);
  };
  const body = el("tbody"), LIMIT = 6000, NEAR = 3;
  // Long unchanged parts stay folded until they are asked for, a few hundred lines at a time.
  const fold = list => {
    const tr = el("tr", { className: "fold" }), more = el("button", { type: "button", className: "link", textContent: "Show " + many(list.length, "that did not change") });
    more.onclick = () => { tr.replaceWith(...list.slice(0, 500).map(l => row(l)), ...(list.length > 500 ? [fold(list.slice(500))] : [])); };
    tr.append(el("td", { colSpan: 4 }, more));
    return tr;
  };
  let i = 0;
  while (i < diff.length && body.childElementCount < LIMIT) {
    let j = i;
    if (diff[i][0] === "=") {
      while (j < diff.length && diff[j][0] === "=") j++;
      const head = i ? NEAR : 0, tail = j < diff.length ? NEAR : 0, part = diff.slice(i, j);
      if (part.length > head + tail + 2) body.append(...part.slice(0, head).map(l => row(l)), fold(part.slice(head, part.length - tail)), ...part.slice(part.length - tail, tail ? undefined : part.length - tail).map(l => row(l)));
      else body.append(...part.map(l => row(l)));
    } else {
      while (j < diff.length && diff[j][0] !== "=") j++;
      const run = diff.slice(i, j), gone = run.filter(l => l[0] === "-"), come = run.filter(l => l[0] === "+"), pairs = gone.length === come.length;
      body.append(...[...gone.map((l, n) => row(l, pairs ? come[n][1] : undefined)), ...come.map((l, n) => row(l, pairs ? gone[n][1] : undefined))].slice(0, LIMIT));
    }
    i = j;
  }
  return el("div", {}, el("p", { className: "changes" }, el("span", { className: "ok", textContent: "+ " + many(added, "added") }), el("span", { className: "failed", textContent: "\u2212 " + many(removed, "removed") })),
    el("table", { className: "diff" }, body), body.childElementCount >= LIMIT && soft("There are more changes than can be shown here. Download both versions to see them all."));
}

// Shows a file over the page. Photos and videos lead to the next photo or video in the folder, and other files to the next file.
// at(file) says which backup a file is in, and its path there.
const FORMATS = { pdf: "pdf", video: "mp4 m4v webm ogv mov", audio: "mp3 m4a aac ogg oga opus wav flac" }, TEXT_LIMIT = 1 << 20, COMPARE_LIMIT = 4 << 20;
function viewer(mates, first, at, comparing = false) {
  const format = n => { if (n.preview) return "image"; const ext = n.name.split(".").pop().toLowerCase(); return n.view === "text" ? "text" : n.view === "page" && ext !== "svg" ? "page" : Object.keys(FORMATS).find(f => FORMATS[f].split(" ").includes(ext)) || "image"; };
  const visual = n => ["image", "video"].includes(format(n)), list = (mates || [first]).filter(n => n === first || (!n.dir && n.view && visual(n) === visual(first)));
  const url = (n, show) => { const a = at(n); if (show && n.preview) return "/api" + n.preview; return "/api" + a.from + "/download?" + (show ? "show=true&" : "") + "path=" + encodeURIComponent(a.path); };
  const title = el("strong"), count = el("span", { className: "soft", role: "status" }), stage = el("div", { className: "stage" }), tab = el("a", { target: "_blank", rel: "noopener", textContent: "New tab", hidden: DESKTOP }), save = el("a", { textContent: "Download" });
  let i = list.indexOf(first), stop = new AbortController(), plain = stop, x0 = null;
  const fail = (signal, text) => { if (!signal.aborted) stage.replaceChildren(el("p", { className: "sorry", textContent: text || "Your browser could not show this file. Download it instead." })); };
  async function read(from, limit, signal) {
    const r = await fetch(from, { signal });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "This file could not be opened");
    const reader = r.body.getReader(), decode = new TextDecoder();
    let out = "", got = 0, done = false;
    while (got < limit && !done) { const part = await reader.read(); done = part.done; if (!done) { got += part.value.length; out += decode.decode(part.value, { stream: true }); } }
    if (!done) reader.cancel().catch(() => {});
    return [out, done];
  }
  async function text(n, signal) {
    const [out, done] = await read(url(n, true), TEXT_LIMIT, signal);
    if (!signal.aborted) stage.replaceChildren(el("div", { className: "text" }, !done && soft("Only the start is shown, because the file is large. Download it to see the rest."), el("pre", { textContent: out || "This file is empty.", tabIndex: 0 })));
  }
  // Text that has an older version can be compared with it.
  const compare = el("button", { type: "button", hidden: true });
  const same = (v, n) => n.mtime && v.size === n.size && Math.abs(v.mtime - (typeof n.mtime === "string" ? Date.parse(n.mtime) / 1000 : n.mtime)) < .002;
  async function lookBack(n, signal) {
    const a = at(n), cut = a.from.lastIndexOf("/"), src = a.from.slice(0, cut), snap = a.from.slice(cut + 1);
    await new Promise(done => setTimeout(done, n.versions ? 0 : 400));  // not for every file that is only passed on the way
    if (signal.aborted) return;
    const all = n.versions || await api("GET", src + "/versions?path=" + encodeURIComponent(a.path));
    let now = all.findIndex(v => v.snapshot === snap); if (now < 0) now = all.findIndex(v => same(v, n));
    const older = now < 0 ? [] : all.slice(now + 1);
    if (signal.aborted || !older.length) return;
    const back = () => go(i), open = () => differences(n, src, a.path, older, signal).catch(e => fail(signal, e.message));
    compare.textContent = "Compare with previous"; compare.hidden = false;
    compare.onclick = () => { compare.textContent = "Show the file"; compare.onclick = back; open(); };
    if (comparing) { comparing = false; compare.onclick(); }
  }
  async function differences(n, src, path, older, signal) {
    const pick = field("Compared with the version from", {}, "select"), out = el("div", {}, soft("Comparing..."));
    pick.input.append(...older.map((v, x) => el("option", { value: x, textContent: when(v.mtime) + (x ? "" : " (previous)") })));
    plain.abort();  // the file may still be loading, and must not take the place of the comparison
    stage.className = "stage text"; stage.replaceChildren(el("div", { className: "text" }, el("div", { className: "when" }, ...pick.node), out));
    const after = read(url(n, true), COMPARE_LIMIT, signal);
    let asked = 0;
    const show = async () => {
      const mine = ++asked, v = older[pick.input.value];
      out.replaceChildren(soft("Comparing..."));
      const [[new_, all], [old, whole]] = await Promise.all([after, read("/api" + src + "/" + v.snapshot + "/download?show=true&path=" + encodeURIComponent(path), COMPARE_LIMIT, signal)]);
      if (mine === asked && !signal.aborted) out.replaceChildren(all && whole ? diffView(old, new_) : soft("This file is too large to compare here. Download both versions instead."));
    };
    pick.input.onchange = () => show().catch(e => fail(signal, e.message));
    await show();
  }
  function go(to) {
    const held = document.activeElement;
    if (held === compare || stage.contains(held)) close.focus();  // these go away, and the arrow keys have to keep working
    stop.abort(); plain.abort(); stop = new AbortController(); plain = new AbortController(); compare.hidden = true;
    i = (to + list.length) % list.length;
    const n = list[i], signal = stop.signal, f = format(n), src = url(n, true);
    title.textContent = n.name; count.textContent = list.length > 1 ? (i + 1) + " of " + list.length : ""; tab.href = src; save.href = url(n);
    stage.className = "stage " + f;
    if (["text", "page"].includes(n.view)) lookBack(n, signal).catch(() => {});  // the file itself can still be read
    if (f === "text") { stage.replaceChildren(soft("Loading...")); const s = plain.signal; text(n, s).catch(e => fail(s, e.message)); return; }
    if (f === "pdf" || f === "page") {
      const frame = el("iframe", { title: n.name });
      if (f === "page") frame.setAttribute("sandbox", "");  // nothing in a web page from a backup may run
      frame.src = src; stage.replaceChildren(frame); return;
    }
    const shown = f === "image" ? el("img", { alt: n.name }) : el(f, { controls: true, autoplay: true });
    shown.onerror = () => fail(signal);
    // The next photo is fetched ahead, so stepping through them is quick.
    if (f === "image") shown.onload = () => { const next = list[(i + 1) % list.length]; if (!signal.aborted && list.length > 1 && format(next) === "image") new Image().src = url(next, true); };
    shown.src = src; stage.replaceChildren(shown);
  }
  const arrow = (text, label, by) => { const b = el("button", { type: "button", className: "arrow", textContent: text, hidden: list.length < 2 }); b.setAttribute("aria-label", label); b.onclick = () => go(i + by); return b; };
  const close = el("button", { type: "button", textContent: "Close" }), box = el("dialog", { className: "viewer" }, el("div", { className: "top" }, el("div", {}, title, count), el("div", { className: "row" }, compare, tab, save, close)), el("div", { className: "middle" }, arrow("\u2039", "Previous", -1), stage, arrow("\u203a", "Next", 1)));
  box.setAttribute("aria-label", "File viewer");
  close.onclick = () => box.close();
  box.onclick = e => { if (e.target === box) box.close(); };
  box.onclose = () => { stop.abort(); plain.abort(); stage.replaceChildren(); box.remove(); };
  box.onkeydown = e => { const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (by && list.length > 1 && !e.target.closest("video,audio,select")) { e.preventDefault(); go(i + by); } };
  stage.addEventListener("touchstart", e => { x0 = e.touches.length === 1 && visual(list[i]) ? e.touches[0].clientX : null; }, { passive: true });
  stage.addEventListener("touchend", e => { const dx = x0 === null ? 0 : e.changedTouches[0].clientX - x0; x0 = null; if (Math.abs(dx) > 60 && list.length > 1) go(i + (dx < 0 ? 1 : -1)); });
  document.body.append(box); box.showModal(); close.focus(); go(i);
}

// What can be done with files in a backup, and the places on the page where it asks and answers.
function restorer(targets) {
  const result = el("div", { role: "status" }), ask = el("div");
  let again;
  const link = (from, path, text, archive) => el("a", { href: "/api" + from + "/download?path=" + encodeURIComponent(path) + (archive ? "&archive=" + archive : ""), textContent: text });
  const show = (n, mates, at) => n.view && button("Open", () => viewer(mates, n, at));
  function askRestore(path, from) {
    const where = field("Location", {}, "select"), folder = field("New folder inside it (leave blank for a dated one)", { placeholder: "recovery/restored" });
    where.input.append(...targets.map(t => el("option", { value: t.name, textContent: t.name + " (" + size(t.free) + " free)" })));
    ask.replaceChildren(el("h3", { textContent: path === "/" ? "Restore everything in this backup" : "Restore " + path }), ...where.node, ...folder.node,
      el("div", { className: "row" }, button("Start restore", async () => { await api("POST", from + "/restore", { path, target: where.input.value, folder: folder.input.value.trim() }); ask.replaceChildren(); await poll(); }, "primary"), button("Cancel", () => ask.replaceChildren())));
    ask.scrollIntoView({ block: "center" });
  }
  async function versions(src, path) {
    ask.replaceChildren(el("h3", { textContent: "Versions of " + path }), soft("Looking through the backups..."));
    ask.scrollIntoView({ block: "center" });
    const found = await api("GET", src + "/versions?path=" + encodeURIComponent(path));
    ask.replaceChildren(el("h3", { textContent: "Versions of " + path }), ...(found.length ? found.map((v, i) => el("div", { className: "item version" },
      el("div", {}, el("strong", { textContent: "Modified " + when(v.mtime) + (i ? "" : " (newest kept)") }),
        soft(size(v.size) + ". In " + (v.backups === 1 ? "the backup from " + when(v.last) : v.backups + " backups, " + when(v.first) + " to " + when(v.last)))),
      el("div", { className: "row" }, show({ ...v, name: path.split("/").pop(), versions: found }, null, () => ({ from: src + "/" + v.snapshot, path })),
        ["text", "page"].includes(v.view) && i < found.length - 1 && button("Compare with previous", () => viewer(null, { ...v, name: path.split("/").pop(), versions: found }, () => ({ from: src + "/" + v.snapshot, path }), true)), link(src + "/" + v.snapshot, path, "Download"),
        button("Restore this version", () => askRestore(path, src + "/" + v.snapshot))))) : [soft("No backup holds this file.")]),
      el("div", { className: "row" }, button("Close", () => ask.replaceChildren())));
    ask.scrollIntoView({ block: "center" });
  }
  // Follows a restore until it is finished, or the page is left.
  async function poll() {
    clearTimeout(again);
    let r;
    try { r = (await api("GET", "/restores"))[0]; } catch (e) { say(e.message); r = { status: "unknown" }; }
    if (!r) return;
    if (r.status !== "unknown") {
      result.className = r.status;
      result.textContent = r.status === "running" ? "Restoring " + r.path + " to " + r.to + ". This can take a while." : r.status === "ok" ? "Finished. " + r.path + " was restored to " + r.to : "Restore of " + r.path + " failed: " + r.message;
    }
    if (["running", "unknown"].includes(r.status) && result.isConnected) again = setTimeout(poll, 2000);
  }
  const fileActions = (src, snap, n, archives, mates, at) => { const from = src + "/" + snap; return n.dir
    ? [button(n.path === "/" ? "Restore everything" : "Restore this folder", () => askRestore(n.path, from), "primary"), archives.map(a => link(from, n.path, "Download as " + a.toUpperCase(), a))]
    : [button("Restore", () => askRestore(n.path, from), "primary"), show(n.item || n, mates, at), link(from, n.path, "Download"), button("Older versions", () => versions(src, n.path))]; };
  return { ask, result, askRestore, versions, poll, link, show, fileActions };
}

// The photos in every backup, by month. Each backup is asked by itself, and what has come in is shown meanwhile.
function photoCard(disk) {
  const state = soft(""), pick = field("Month", {}, "select"), turn = el("div", { className: "row" }), grid = el("div", { className: "photos" }), ask = el("div"), nav = el("div", { hidden: true }, ...pick.node, turn), box = card("Photos", state, nav, grid, ask);
  const nice = m => m === "unknown" ? "No date" : new Date(+m.slice(0, 4), m.slice(5) - 1, 1).toLocaleDateString(undefined, { year: "numeric", month: "long" });
  let sources, months = new Map(), round = 0, tools;
  const from = p => p.src + "/" + p.snapshot;
  async function open(m) {
    const mine = ++round, all = [], seen = new Set(); let more = 0;
    pick.input.value = m; grid.replaceChildren(); ask.replaceChildren(); state.textContent = "Loading " + nice(m) + "...";
    const results = await Promise.all([...months.get(m)].map(src => api("GET", src + "/photos?month=" + m).then(d => ({ src, d })).catch(e => ({ src, e }))));
    if (mine !== round) return;
    for (const { src, d } of results) if (d) { more += d.more; for (const p of d.photos) { const id = (disk.many ? src.split(".")[0] : "") + p.path; if (!seen.has(id)) { seen.add(id); all.push({ ...p, src }); } } }
    all.sort((a, b) => b.taken - a.taken);
    for (const p of all) if (!p.movie && p.view !== "media") p.preview = from(p) + "/thumb?side=1600&path=" + encodeURIComponent(p.path);
    for (const p of all) p.view = "media";
    const bad = results.find(r => r.e);
    state.textContent = all.length + (all.length === 1 ? " photo or film" : " photos and films") + " in " + nice(m) + "." + (more ? " " + more + " more are not shown." : "") + (bad ? " One backup could not be read: " + bad.e.message : "");
    grid.replaceChildren(...all.map(p => {
      const b = button("", () => viewer(all, p, x => ({ from: from(x), path: x.path })), "photo"), name = el("span", { className: "name", textContent: p.name });
      if (p.movie) b.append(el("span", { className: "film", textContent: "\u25b6" }), name);
      else { const img = el("img", { alt: p.name, loading: "lazy", src: "/api" + from(p) + "/thumb?path=" + encodeURIComponent(p.path) }); img.onerror = () => img.replaceWith(name); b.append(img); }
      b.title = p.path + "\n" + when(p.taken) + (p.deleted ? "\nDeleted, found missing on " + when(p.deleted) : "");
      const redo = button("Restore", async () => { tools ??= restorer(await api("GET", "/targets")); ask.replaceChildren(tools.ask, tools.result); await tools.versions(p.src, p.path); }, "link"); redo.setAttribute("aria-label", "Versions of " + p.name);
      return el("figure", {}, b, el("figcaption", {}, p.deleted && el("span", { className: "tag deleted", textContent: "Deleted" }), redo));
    }));
  }
  const step = by => () => { const i = pick.input.selectedIndex + by; if (i >= 0 && i < pick.input.options.length) return open(pick.input.options[i].value); };
  turn.append(button("Newer", step(-1)), button("Older", step(1)));
  pick.input.onchange = () => open(pick.input.value).catch(e => say(e.message));
  async function start() {
    state.textContent = "Looking for photos. The first time can take a few minutes.";
    const [list, skipped] = await disk.everySource(), counts = new Map(), failed = [];
    for (const [i, [name, k]] of list.entries()) {
      state.textContent = "Looking for photos in " + name + " (" + (i + 1) + " of " + list.length + "). The first time can take a few minutes.";
      try { for (const [m, n] of (await api("GET", k.src + "/photos")).months) { counts.set(m, (counts.get(m) || 0) + n); if (!months.has(m)) months.set(m, new Set()); months.get(m).add(k.src); } } catch (e) { failed.push(name + ": " + e.message); }
      if (!box.isConnected) return;
    }
    const order = [...counts.keys()].sort((a, b) => a === "unknown" ? 1 : b === "unknown" ? -1 : b < a ? -1 : 1);
    const note = (skipped.length ? " Photos in encrypted backups are not shown, because the server cannot open them." : "") + (failed.length ? " Could not look in " + failed.join("; ") : "");
    if (note) box.append(soft(note.trim()));
    if (!order.length) { state.textContent = "No photos were found in the backups."; return; }
    pick.input.replaceChildren(...order.map(value => el("option", { value, textContent: nice(value) + " (" + counts.get(value) + ")" }))); nav.hidden = false;
    await open(order[0]);
  }
  return { node: box, shown(on) { if (on && !sources) { sources = true; start().catch(e => { sources = false; state.textContent = e.message; }); } } };
}

// Every backup as one set of folders. top() gives the first level. A folder there has either kids(), or the src its files come from.
// One with unlock(key) is encrypted: it asks for the key each time it is entered, and locks again when it is left.
function fileSystem(top, rootNote) {
  const bar = el("div", { className: "when", hidden: true }), box = el("div"), places = new Map(), picked = new Map();
  let first, tools, files, unlocked = null, lastPath = "/";
  const join = (path, id) => (path === "/" ? "" : path) + "/" + id, within = (path, base) => path === base || path.startsWith(base + "/");
  async function find(path) {
    let kids = await (first ??= top()), base = "", node;
    const parts = path.split("/").filter(Boolean);
    for (let i = 0; i < parts.length; i++) {
      node = kids.find(k => k.id === parts[i]);
      if (!node) throw new Error("That folder is no longer there");
      base += "/" + node.id;
      if (node.src) return { node, base, rest: "/" + parts.slice(i + 1).join("/") };
      if (node.unlock && unlocked !== base) return { locked: node, base };
      try { kids = node.found ??= await node.kids(); } catch (e) { if (e.status === 423) return { locked: node, base }; throw e; }
    }
    return { kids, node, base };
  }
  function keyForm(node, base, path) {
    const key = field("Recovery key for " + node.owner, { type: "password", autocomplete: "off" });
    const go = button("Unlock", async () => { await node.unlock(key.input.value); unlocked = base; await files.open(0, path); }, "primary");
    key.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
    return Object.assign([], { form: el("div", { className: "unlock" }, el("strong", { textContent: "These backups are encrypted" }), soft("You are asked every time. They lock again when you open something else."), key.node, el("div", { className: "row" }, go)) });
  }
  async function snapsOf(node) { return node.snaps ??= await api("GET", node.src + "/snapshots"); }
  async function load(path) {
    const at = await find(path);
    if (at.locked) { unlocked = null; return keyForm(at.locked, at.base, path); }
    if (at.kids) return at.kids.map(k => ({ name: k.name, note: k.note, path: join(path, k.id), dir: true }));
    const snaps = await snapsOf(at.node);
    if (!snaps.length) return [];
    const snap = snaps.find(x => x.id === picked.get(at.base)) || snaps[0], here = { node: at.node, snap: snap.id };
    places.set(path, { ...here, path: at.rest });
    try {
      return (await api("GET", at.node.src + "/" + snap.id + "/files?path=" + encodeURIComponent(at.rest))).map(n => {
        const full = at.base + n.path;
        places.set(full, { ...here, path: n.path });
        return { ...n, dir: n.type === "dir", path: full };
      });
    } catch (e) {
      if (e.status !== 423) throw e;  // the server locks them after 30 minutes without use
      unlocked = null; first = null; const now = await find(path); return now.locked ? keyForm(now.locked, now.base, path) : []; }
  }
  async function lock() {
    if (!unlocked) return;
    const was = unlocked; unlocked = null; first = null;
    for (const p of [...places.keys()]) if (within(p, was)) places.delete(p);
    files.forget(was); tools.ask.replaceChildren();
    await api("POST", "/server/lock");
  }
  async function opened(path) {
    lastPath = path;
    if (unlocked && !within(path, unlocked)) await lock();
    const at = await find(path), snaps = at.node && at.node.src ? await snapsOf(at.node) : [];
    if (path !== lastPath) return;  // something else was opened while this was being looked up
    bar.hidden = !snaps.length; bar.replaceChildren();
    if (!snaps.length) return;
    const pick = field("Files as they were on", {}, "select");
    pick.input.append(...snaps.map((x, i) => el("option", { value: x.id, textContent: when(x.time) + (i ? "" : " (newest)") + (x.status === "warning" ? ", some files skipped" : "") })));
    pick.input.value = (snaps.find(x => x.id === picked.get(at.base)) || snaps[0]).id;
    pick.input.onchange = async () => {
      picked.set(at.base, pick.input.value); tools.ask.replaceChildren(); files.forget(at.base);
      // The same folder on that date, or the top if it was not there yet.
      try { await files.open(0, path); } catch { await files.open(0, at.base).catch(e => say(e.message)); }
    };
    bar.append(...pick.node, button("Deleted and changed files", at.node.more));
  }
  const root = { name: "Backups", note: rootNote, load, opened, at: n => { const p = places.get(n.path); return { from: p.node.src + "/" + p.snap, path: p.path }; }, actions(n, mates) {
    const p = places.get(n.path);
    return p ? tools.fileActions(p.node.src, p.snap, { ...n, path: p.path, item: n }, p.node.archives, mates, this.at) : [];
  } };
  async function enter() {
    if (!files) {
      box.replaceChildren(soft("Loading..."));
      tools = restorer(await api("GET", "/targets")); files = explorer([root]);
      files.node.classList.add("tall");
      box.replaceChildren(bar, files.node, tools.ask, tools.result);
    }
    first = null;
    try { await files.open(0, lastPath); } catch (e) { if (lastPath === "/") throw e; await files.open(); }
  }
  // [name, folder] for every backup that can be opened, and who has some that cannot.
  async function everySource() {
    const todo = [], skipped = [];
    for (const top0 of await top()) {
      if (top0.src) { todo.push([top0.name, top0]); continue; }
      try { for (const k of await top0.kids()) k.src ? todo.push([(disk.many ? top0.name + ": " : "") + k.name, k]) : k.unlock && skipped.push(k.owner); } catch (e) { if (e.status !== 423) throw e; skipped.push(top0.name); }
    }
    // Every encrypted job is in the same place, so it only has to be searched once.
    return [[...new Map(todo.map(([name, k]) => [k.src, [todo.filter(x => x[1].src === k.src).length > 1 ? "Encrypted backups" : name, k]])).values()], skipped];
  }
  // Looks in every backup that can be opened, one after the other, because each can take a while.
  const wanted = field("Find a file in every backup", { type: "search", placeholder: "holiday 2019 jpg" }), hits = el("div");
  let round = 0;
  const go = button("Search", async () => {
    const q = wanted.input.value.trim(), mine = ++round;
    if (!q) return hits.replaceChildren();
    tools ??= restorer(await api("GET", "/targets"));
    const state = soft("Looking"), list = el("div", { className: "files" });
    const [once, skipped] = await everySource();
    hits.replaceChildren(state, list);
    let n = 0, failed = [];
    for (const [i, [name, k]] of once.entries()) {
      state.textContent = "Looking in " + name + " (" + (i + 1) + " of " + once.length + "). The first search can take a few minutes.";
      let d;
      try { d = await api("GET", k.src + "/search?q=" + encodeURIComponent(q)); } catch (e) { failed.push(name + ": " + e.message); continue; }
      if (mine !== round || !hits.isConnected) return;
      n += d.files.length + d.more;
      if (d.files.length) list.append(el("h3", { textContent: name }), ...d.files.map(f => el("div", { className: "item" }, el("div", {}, button(f.name, async () => { await tools.versions(k.src, f.path); tools.ask.scrollIntoView({ block: "nearest" }); }, "link"), soft(f.path), f.deleted && el("span", { className: "tag deleted", textContent: "Deleted" }), f.deleted && soft("Found missing on " + when(f.deleted))))), d.more ? soft(d.more.toLocaleString() + " more are not shown. Add another word to narrow it down.") : "");
    }
    state.textContent = (n ? n.toLocaleString() + (n === 1 ? " file" : " files") + " found." : "No file has all of these words in its name or folder.") + (skipped.length ? " Encrypted backups were not searched, because the server cannot open them. Search on the page of that machine." : "") + (failed.length ? " Could not look in " + failed.join("; ") : "");
  });
  wanted.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  const finder = el("div", { className: "finder" }, ...wanted.node, el("div", { className: "row" }, go), hits);
  const disk = { many: rootNote.startsWith("Open a machine") };
  let busy = Promise.resolve();
  return { everySource, many: rootNote.startsWith("Open a machine"), node: card("Explorer", finder, box), shown(on) {
    busy = busy.then(async () => {
      if (on) return enter();
      if (!unlocked) return;
      const out = unlocked.replace(/\/[^/]+$/, "") || "/";
      await lock(); await files.open(0, out);
    }).catch(e => { if (!files) box.replaceChildren(); say(e.message); });
  } };
}
// The snapshots of every encrypted job are kept together, so they are sorted into a folder for each job.
function byJob(src, snaps, more, readable) {
  const jobs = new Map();
  for (const x of snaps) jobs.set(x.name, [...(jobs.get(x.name) || []), x]);
  return [...jobs].map(([name, list]) => ({ id: encodeURIComponent(name || "unnamed"), name: name || "Unnamed", src, snaps: list, archives: ["zip", "tar"], more, note: (readable.includes(name) ? "Left from before this job was changed, " : "") + list.length + (list.length === 1 ? " backup" : " backups") }));
}

async function browse(title, src, back, archives, extra, leave = "Back", changedFirst) {
  const snaps = await api("GET", src + "/snapshots"), targets = await api("GET", "/targets");
  clearInterval(timer);
  const { ask, result, askRestore, versions, poll, link, show, fileActions } = restorer(targets);
  const pick = field("Backup from", {}, "select");
  pick.input.append(...snaps.map(s => el("option", { value: s.id, textContent: when(s.time) + (s.name ? ", " + s.name : "") + (s.paths.length ? " (" + s.paths.join(", ") + ")" : "") + (s.status === "warning" ? ", some files skipped" : "") })));
  const base = () => src + "/" + pick.input.value;
  const at = async url => (await api("GET", url)).map(n => ({ ...n, dir: n.type === "dir" }));
  const files = explorer([
    { name: "Backup", note: "Everything in this backup", load: path => at(base() + "/files?path=" + encodeURIComponent(path)), at: n => ({ from: base(), path: n.path }), actions(n, mates) { return fileActions(src, pick.input.value, n, archives, mates, this.at); } },
    { name: "Trash can", empty: "No deleted files here.", note: "Files that were in an earlier backup and have since been deleted",
      about: n => n.deleted && (n.dir ? "last deletion found " : "deletion found ") + when(n.deleted), load: path => at(src + "/trash?path=" + encodeURIComponent(path)), at: n => ({ from: src + "/" + n.snapshot, path: n.path }), actions(n, mates) {
        if (!n.snapshot) return [];
        const from = src + "/" + n.snapshot;
        return [button(n.dir ? "Restore this folder" : "Restore", () => askRestore(n.path, from), "primary"), n.type === "file" && [show(n, mates, this.at), link(from, n.path, "Download")],
          n.dir && archives.includes("tar") && link(from, n.path, "Download as TAR", "tar")];
      } }]);
  // Backups that are never deleted, whatever the settings for old backups say.
  const pinned = el("div", { className: "item" }), label = (s, i) => { const o = pick.input.options[i]; o.dataset.plain ??= o.textContent; o.textContent = o.dataset.plain + (s.pinned != null ? ", kept forever" + (s.pinned ? ": " + s.pinned : "") : ""); };
  const showPin = () => {
    const i = pick.input.selectedIndex, s = snaps[i], keep = async (on, note) => { await api("PUT", src + "/pin", { snapshot: s.id, keep: on, note }); s.pinned = on ? note : null; label(s, i); showPin(); };
    if (!s || !("pinned" in s)) return;
    pinned.replaceChildren(soft(s.pinned != null ? "This backup is kept forever" + (s.pinned ? ": " + s.pinned : "") + "." : "This backup is deleted one day, when newer ones take its place."),
      s.pinned != null ? button("Stop keeping it", async () => { if (confirm("Let this backup be deleted when it is old? That can happen straight away.")) await keep(false, ""); })
        : button("Keep forever", async () => { const note = prompt("Keep this backup forever. What is it for? (may be left empty)", ""); if (note !== null) await keep(true, note.trim().slice(0, 100)); }));
  };
  snaps.forEach(label); showPin();
  pick.input.onchange = () => { ask.replaceChildren(); showPin(); files.reload().catch(e => say(e.message)); };
  // Recently changed files, folder by folder.
  const days = field("Changed in the last", {}, "select"), search = field("Find by name", { type: "search", placeholder: "report.txt" });
  const fresh = el("input", { type: "checkbox" }), changedHere = soft("/"), changed = el("div", { className: "files" }), note = soft("");
  days.input.append(...[[1, "24 hours"], [7, "7 days"], [30, "30 days"]].map(([v, t]) => el("option", { value: v, textContent: t })));
  let folder = "/", asked = 0;
  async function openChanges(path) {
    const mine = ++asked;
    folder = path;
    note.textContent = "Comparing backups. The first look can take a few minutes.";
    let d;
    try { d = await api("GET", src + "/changes?days=" + days.input.value + "&new=" + fresh.checked + "&path=" + encodeURIComponent(path) + "&search=" + encodeURIComponent(search.input.value.trim())); }
    catch (e) { if (mine === asked) note.textContent = ""; throw e; }
    if (mine !== asked) return;
    changedHere.textContent = path;
    const up = path !== "/" && el("div", { className: "item" }, button("Up one level", () => openChanges(path.replace(/\/[^/]+$/, "") || "/"), "link"));
    const count = n => n + (n === 1 ? " changed file" : " changed files");
    changed.replaceChildren(...[up, ...d.folders.map(f => el("div", { className: "item" },
      el("div", {}, button(f.name + "/", () => { search.input.value = ""; return openChanges(f.path); }, "link"), soft(count(f.count) + ", latest " + when(f.time))))),
      ...d.files.map(f => el("div", { className: "item" },
        el("div", {}, button(f.name, () => versions(src, f.path), "link"), el("div", { className: "soft" }, el("span", { className: "tag " + f.what, textContent: { replaced: "Replaced", deleted: "Deleted", new: "New" }[f.what] }), " in the backup from " + when(f.time) + (f.times > 1 ? ". Changed " + f.times + " times" : "")))))].filter(Boolean));
    note.textContent = !d.compared ? "There are not two backups to compare in this time." : (d.folders.length || d.files.length ? "Compared " + (d.compared + 1) + " backups." : "No matching changes in this time.") + (d.more ? " " + d.more + " more files are not shown. Search by name to find them." : "");
  }
  const again = () => openChanges(folder).catch(e => say(e.message));
  days.input.onchange = fresh.onchange = search.input.onchange = again;
  const byDate = el("div", {}, ...pick.node, pinned, files.node);
  const byChange = el("div", { hidden: true }, ...days.node, ...search.node, el("label", { className: "check" }, fresh, "Also show new files"), note, changedHere, changed);
  const tabs = [["Browse by date", byDate], ["Recently changed files", byChange]].map(([text, view]) => button(text, async () => {
    byDate.hidden = view !== byDate; byChange.hidden = view !== byChange;
    tabs.forEach(t => t.setAttribute("aria-pressed", t.textContent === text));
    ask.replaceChildren();
    if (view === byChange && !asked) await openChanges("/");
  }));
  tabs.forEach((t, i) => t.setAttribute("aria-pressed", !i));
  main.replaceChildren(card("Restore from " + title, el("div", { className: "row" }, button(leave, back), extra),
    ...(snaps.length ? [el("div", { className: "row" }, tabs), byDate, byChange, ask, result].flat() : [soft("There are no backups here yet.")])));
  if (snaps.length) { await files.open(); if (changedFirst) tabs[1].click(); await poll(); }
}

function jobForm(j, clock, encryptedOnly, canCompact, place = { server: true }) {
  if (j.kind === "copies") {
    const name = field("Name", { value: j.name }), sched = scheduleEditor(j.schedule, clock);
    return { node: [...name.node, ...sched.node], value: () => ({ name: name.input.value.trim(), kind: "copies", paths: [], excludes: [], schedule: sched.value() }) };
  }
  const chosen = new Set(j.paths), name = field("Name", { placeholder: "Photos", value: j.name }), kind = field("Storage", {}, "select");
  const ex = field("Leave out (one pattern per line)", { rows: 3, placeholder: "cache", value: j.excludes.join("\n") }, "textarea"), sched = scheduleEditor(j.schedule, clock);
  const offer = (value, textContent, ok) => ok || j.kind === value ? [el("option", { value, textContent })] : [];
  kind.input.append(...offer("compact", "Compact (recommended)", place.server && !encryptedOnly && canCompact), ...offer("readable", "Readable, as normal folders", place.server && !place.native && !encryptedOnly), ...offer("encrypted", "Encrypted", place.server || !place.cloud), ...offer("cloud", "Encrypted, in cloud storage", place.cloud));
  kind.input.value = j.kind;
  const old = el("input", { type: "checkbox", checked: true }), convert = el("div", {}, el("label", { className: "check" }, old, "Also unencrypt the backups already made"),
    soft("The next backup starts with this. It sends your recovery key to the server, which uses it once and does not keep it. The encrypted copies stay until you delete them on the server's page."));
  const about = soft(""), explain = () => { convert.hidden = !(j.id && j.kind === "encrypted" && kind.input.value === "readable"); about.textContent = kind.input.value === "cloud" ? "Sent straight to the cloud storage from Settings, and not to your server. Nobody can read it without your recovery key. Keep a job on your own server as well: it is faster and costs nothing to restore from." : kind.input.value === "compact" ? "Takes the least space: files are compressed, and identical data is stored once. Anyone who can use the server can open them, and you can browse them there without a key. On the disk itself they are not normal files." + (j.id && j.kind === "readable" ? " Older backups stay in normal folders. You can move them on the server's page, under Clients, then Clean up." : "") : kind.input.value === "encrypted" ? "Nobody can read these files on the server's disk without your recovery key. Best for a server you do not fully control."
    : "Kept as normal dated folders, which can be opened without BackUpHub. A file that changes is stored whole again, and files are only compressed if the server's disk does that." + (!canCompact && !encryptedOnly ? " Update BackUpHub on the server to save space with Compact." : ""); };
  kind.input.onchange = explain; explain();
  // Caches and such, found by looking through the chosen folders.
  const ideas = el("div"), suggest = button("Suggest things to leave out", async () => {
    if (!chosen.size) throw new Error("Add at least one file or folder first");
    await api("POST", "/client/suggest", { paths: [...chosen], excludes: ex.input.value.split("\n").map(x => x.trim()).filter(Boolean) });
    let d;
    while ((d = await api("GET", "/client/suggest")).status === "running") {
      ideas.replaceChildren(soft("Looking through the folders. " + d.files.toLocaleString() + " files so far.")); await new Promise(done => setTimeout(done, 700));
      if (!ideas.isConnected) return;
    }
    if (d.status !== "ok") { ideas.replaceChildren(); throw new Error(d.message); }
    const picks = d.found.map(f => ({ ...f, input: el("input", { type: "checkbox", checked: true }) }));
    ideas.replaceChildren(...(picks.length ? [...picks.map(f => el("label", { className: "check idea" }, f.input, el("span", {}, el("strong", { textContent: f.pattern }), " " + size(f.bytes) + " in " + f.files.toLocaleString() + (f.files === 1 ? " file" : " files"), soft(f.about + (f.pattern.startsWith("/") ? "" : ". Such as " + f.example))))),
      el("div", { className: "row" }, button("Leave these out", () => { ex.input.value = [...ex.input.value.split("\n").filter(x => x.trim()), ...picks.filter(f => f.input.checked).map(f => f.pattern)].join("\n"); ideas.replaceChildren(soft("Added. Save the job to use them.")); }))] : [soft("Nothing big was found that is not worth backing up.")]),
      d.whole ? "" : soft("There was no time to look at everything."));
  });
  // Everything that a rescue stick needs to bring this machine back.
  const whole = !place.native && button("Whole machine", async () => {
    const m = await api("GET", "/client/machine"), old = ex.input.value.split("\n").filter(x => x.trim());
    ex.input.value = [...new Set([...old, ...m.excludes])].join("\n"); picker[0].choose(m.paths);
    ideas.replaceChildren(soft("This takes the system and its programs, so that a rescue stick can put the whole machine on a new disk. " + (m.disks.length ? "These other disks are left out. Use a job of their own for them: " + m.disks.join(", ") + "." : "")));
  });
  const picker = hostPicker(chosen);
  const safe = el("input", { type: "checkbox", checked: j.id ? !!j.databases : true });
  return { node: [...name.node, ...kind.node, about, convert, el("label", { textContent: "Files and folders" }), ...picker, ...ex.node, el("div", { className: "row" }, suggest, whole), ideas,
    el("label", { className: "check" }, safe, "Make safe copies of databases first"), soft("Copying a database while a program uses it can give a copy that does not open. This makes a proper copy of each SQLite database in these folders, and of databases in Docker if you allow that under Settings. The copies need room on this machine."), ...sched.node, soft("If this machine is off at the set time, the backup starts when it is back on.")],
    value() {
      if (!chosen.size) throw new Error("Add at least one file or folder");
      return { name: name.input.value.trim(), kind: kind.input.value, paths: [...chosen], excludes: ex.input.value.split("\n").map(x => x.trim()).filter(Boolean), schedule: sched.value(), databases: safe.checked, unencrypt: !convert.hidden && old.checked };
    } };
}
function editPage(j, clock, encryptedOnly, canCompact, place) {
  clearInterval(timer);
  const form = jobForm(j, clock, encryptedOnly, canCompact, place);
  main.replaceChildren(card("Edit " + j.name, ...form.node, el("div", { className: "row" },
    button("Save changes", async () => { await api("PUT", "/client/jobs/" + j.id, form.value()); await clientPage(); }, "primary"), button("Back", clientPage),
    button("Delete job", async () => {
      if (!confirm("Delete the job " + j.name + "? It will not run again. Backups it already made are kept, and can still be browsed.")) return;
      await api("DELETE", "/client/jobs/" + j.id);
      await clientPage();
    }))));
  scrollTo(0, 0);
}

function duration(s) {
  s = Math.round(s);
  return s < 60 ? s + " s" : s < 3600 ? Math.floor(s / 60) + " min" : Math.floor(s / 3600) + " h " + Math.floor(s % 3600 / 60) + " min";
}
// The card is updated in place, so the bar moves smoothly and nothing jumps.
function liveCard() {
  const name = el("strong"), percent = el("span", { className: "percent" }), bar = el("progress", { max: 100 }), amount = soft(""), time = soft(""), now = el("div", { className: "now" });
  bar.setAttribute("aria-label", "Backup progress");
  const node = card("Backing up now", el("div", { className: "live-top" }, name, percent), bar, amount, time, now);
  node.hidden = true;
  return { node, show(r) {
    node.hidden = !r;
    if (!r) return;
    const p = r.progress, known = p && p.percent !== null, files = n => n.toLocaleString() + (n === 1 ? " file" : " files");
    name.textContent = r.name;
    percent.textContent = known ? p.percent + "%" : "";
    if (known) bar.value = p.percent; else bar.removeAttribute("value");
    amount.textContent = !p ? "Getting ready" : p.step ? p.step + ". " + size(p.bytes_done) + " of " + size(p.bytes_total) : p.counting ? "Still counting. " + size(p.bytes_done) + " and " + files(p.files_done) + " checked so far"
      : size(p.bytes_done) + " of " + size(p.bytes_total) + ", " + p.files_done.toLocaleString() + " of " + files(p.files_total) + " checked";
    time.textContent = "Running for " + duration(r.elapsed) + (p && p.seconds_left ? ", about " + duration(p.seconds_left) + " left" : "");
    now.replaceChildren(...(p ? p.current : []).map(f => el("div", { textContent: f })));
  } };
}

const tested = t => t.files === 0 ? "There were no files to test." : t.files + (t.files === 1 ? " file was" : " files were") + " read back whole" + (t.compared ? ", and " + t.compared + (t.compared === 1 ? " was" : " were") + " the same as the original." : ". None could be compared, because the originals have changed since.");
const proved = t => t ? t.ok ? el("div", { className: "soft", title: tested(t), textContent: "Restore tested " + brief(t.at) + ": " + t.files + (t.files === 1 ? " file" : " files") + " came back whole" }) : el("div", { className: "failed", textContent: "Test restore failed " + brief(t.at) + ": " + t.message }) : null;
// Databases in Docker can only be copied by running a command in their containers, so that has to be allowed first.
async function databaseCard() {
  const d = await api("GET", "/client/databases"), again = async on => { await api("PUT", "/client/databases", { docker: on }); card0.replaceWith(await databaseCard()); };
  const card0 = card("Databases in Docker", soft("SQLite databases are always copied safely, if the job says so. PostgreSQL, MySQL and MariaDB servers that run in Docker need a command run inside their container."),
    d.docker ? [el("div", { className: d.error ? "failed" : "ok", textContent: d.error || (d.found.length ? "Copied before each backup of a job that makes safe copies:" : "Allowed, but no running database was found.") }), d.found.map(x => el("div", { textContent: x.name + ", " + x.kind }))]
      : d.available ? para("BackUpHub only uses this to find and copy databases. But using Docker is as powerful as being the administrator of this machine, so a break-in to BackUpHub could do more harm.") : soft("Docker was not found on this machine."),
    (d.available || d.docker) && el("div", { className: "row" }, button(d.docker ? "Stop using Docker" : "Allow BackUpHub to use Docker", () => again(!d.docker))));
  return card0;
}

async function allBackups() {
  const kept = await api("GET", "/client/readable");
  clearInterval(timer);
  const line = (name, about, text, go) => { const b = button("Browse", go); b.setAttribute("aria-label", text); return el("tr", {}, el("td", {}, name), el("td", { className: "soft", textContent: about }), el("td", { className: "act" }, b)); };
  main.replaceChildren(card("All backups on the server", el("table", { className: "list" }, line("Encrypted backups", "From every encrypted job", "Browse encrypted", () => browse("the server", "/client/sources/remote", allBackups, ["zip", "tar"])),
    kept.map(b => line(b.name, b.compact ? "Compact" : "Readable", "Browse " + b.name, () => browse(b.name, "/client/sources/readable." + b.id, allBackups, packs(b))))),
    el("div", { className: "row" }, button("Back", clientPage))));
}

async function addPage() {
  const s = await api("GET", "/client"), form = jobForm({ name: "", kind: !s.server && s.cloud ? "cloud" : s.can_compact && !s.encrypted_only ? "compact" : "encrypted", paths: [], excludes: [], schedule: OFF }, s.clock, s.encrypted_only, s.can_compact, s);
  clearInterval(timer); goTab("jobs");
  main.replaceChildren(card("Add a job", ...form.node, el("div", { className: "row" }, button("Save job", async () => { await api("POST", "/client/jobs", form.value()); await clientPage(); }, "primary"), button("Back", clientPage))));
  scrollTo(0, 0);
}

async function clientPage() {
  clearInterval(timer);
  const s = await api("GET", "/client"), keyOut = el("div"), jobs = el("div"), runs = el("div"), tiles = el("div", { className: "tiles" }), month = el("div"), times = el("div");
  const showKey = k => keyOut.replaceChildren(soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: k }));
  const trouble = el("div", { className: "trouble" }), space = el("div"), graph = el("div"), shares = el("div"), live = liveCard();
  let running = null, before = "", latest;
  // Asked for after the page is up, because the server may be slow or away.
  const measure = async () => {
    const [u, parts] = await Promise.all([api("GET", "/client/usage"), api("GET", "/client/parts")]);
    graph.replaceChildren(usageChart("", u, latest.storage && latest.storage.quota ? latest.storage.total : 0, "Quota"));
    shares.replaceChildren(shareChart(parts, "No sizes yet. They appear after the first backup, if the server is connected and up to date."));
  };
  const watch = async () => {
    const r = (await api("GET", "/client/progress")).running, changed = running !== (r && r.id);
    running = r && r.id;
    live.show(r);
    if (changed) { fill(await api("GET", "/client")); if (!r && s.server) setTimeout(() => measure().catch(() => {}), 4000); }
  };
  const fill = d => {
    latest = d;
    const now = JSON.stringify({ ...d, clock: 0 }); if (now === before) return; before = now;  // so nothing moves under the pointer
    trouble.replaceChildren(...d.problems.map(p => el("div", { className: "failed", textContent: p })));
    const q = d.storage && d.storage.quota, names = Object.fromEntries(d.jobs.map(j => [j.id, j.name]));
    space.replaceChildren(...[q ? meter(d.storage.used, d.storage.total) : d.used !== null && soft(size(d.used) + " used on the server"), q && d.storage.free < d.storage.total - d.storage.used && el("div", { className: "warning", textContent: "The server's disk itself has only " + size(d.storage.free) + " free" })].filter(Boolean));
    const last = {}, took = {}; d.runs.forEach(r => last[r.job] ??= r);
    d.recent.forEach(r => { if (r.finished && r.status !== "failed") took[r.job] ??= r.finished - r.started; });
    const done = d.jobs.map(j => last[j.id]).filter(Boolean), bad = done.filter(r => ["failed", "warning"].includes(r.status)).length, newest = Math.max(0, ...d.recent.filter(r => ["ok", "warning"].includes(r.status)).map(r => r.finished)), next = d.jobs.filter(j => j.next).sort((a, b) => a.next - b.next)[0];
    tiles.replaceChildren(tile("Backup jobs", !d.jobs.length ? "None yet" : !done.length ? "Not run yet" : bad ? bad + " of " + d.jobs.length + " need a look" : "All OK", d.jobs.length + (d.jobs.length === 1 ? " job" : " jobs"), done.some(r => r.status === "failed") ? "failed" : bad ? "warning" : ""),
      tile("Last good backup", newest ? duration(Date.now() / 1000 - newest) + " ago" : "None yet", newest ? brief(newest) : ""), tile("Next backup", next ? brief(next.next) : "Not planned", next ? next.name : ""),
      tile("Space used", d.used === null ? "Unknown" : size(d.used), q ? "Of a quota of " + size(d.storage.total) + (d.full_in ? ". Full in " + d.full_in + " at this pace" : "") : "On the server"));
    month.replaceChildren(d.jobs.length ? calendar(d.jobs, d.recent) : soft("No backup jobs yet."));
    times.replaceChildren(bars(d.jobs.filter(j => took[j.id] !== undefined).map(j => ({ name: j.name, value: took[j.id] })), duration, "Nothing has run in the last two weeks."));
    jobs.replaceChildren(...(d.jobs.length ? d.jobs.map(j => {
      const r = last[j.id];
      return el("div", { className: "job" }, el("div", {}, el("strong", { textContent: j.name }), soft((j.kind === "readable" ? "Readable, on the server: " : j.kind === "compact" ? "Compact, on the server: " : j.kind === "copies" ? "Newest backup of every job on this server" : j.kind === "encrypted" ? "Encrypted, on the server: " : j.kind === "cloud" ? "Encrypted, in cloud storage: " : "No longer supported: ") + j.paths.join(", "))),
        el("div", {}, describe(j.schedule), soft(j.next ? "Next: " + brief(j.next) : "")),
        el("div", {}, r ? el("div", { className: r.status, textContent: r.status === "running" ? "Running" : "Last run " + r.status + ", " + brief(r.finished) }) : soft("Never run"), proved((d.status[j.id] || {}).proof)),
        d.unusual.includes(j.uid) && el("div", { className: "warning odd" }, "Far more files than usual changed. Choose Browse and restore, then Recently changed files, to see them. No old backups are deleted until you choose this.", el("div", { className: "row" }, button("This is fine", async () => { await api("POST", "/client/jobs/" + j.id + "/fine"); fill(await api("GET", "/client")); }))),
        el("div", { className: "row" }, r && j.kind !== "copies" && button("Test a restore", async () => { say("Reading some files back. This can take two minutes.", "plain"); const t = await api("POST", "/client/jobs/" + j.id + "/prove"); fill(await api("GET", "/client")); t.ok ? say(tested(t), "good") : say("The test restore failed: " + t.message); }), button("Back up now", async () => { await api("POST", "/client/jobs/" + j.id + "/run"); await watch(); live.node.scrollIntoView({ block: "nearest" }); }), button("Browse and restore", () => j.kind === "copies" ? allBackups() : browse(j.name, "/client/sources/" + j.id, clientPage, j.kind === "readable" ? ["tar"] : ["zip", "tar"])), button("Edit", () => editPage(j, d.clock, d.encrypted_only, d.can_compact, d))));
    }) : [soft("No backup jobs yet. Choose Add a job to make one.")]));
    runs.replaceChildren(d.runs.length ? el("table", { className: "list" }, el("tr", {}, ["Job", "Started", "Took", "Result"].map(textContent => el("th", { textContent }))), d.runs.map(r => el("tr", {}, el("td", {}, names[r.job] || "Job " + r.job, r.message && soft(r.message)), el("td", { textContent: brief(r.started) }), el("td", { textContent: r.finished ? duration(r.finished - r.started) : "" }), el("td", { className: r.status, textContent: r.status })))) : soft("Nothing has run yet."));
  };
  fill(s);
  await watch();
  const pairCode = field("Pairing code from the server", { rows: 3 }, "textarea"), recovery = field("Recovery key (only when replacing a lost machine)", { type: "password", autocomplete: "off" });
  const copying = jobForm({ name: "Copy of this server's backups", kind: "copies", schedule: { ...OFF, freq: "daily", time: "04:00" } }, s.clock);
  const copyCard = s.has_server && s.server && !s.jobs.some(j => j.kind === "copies") ? card("Copy this server's backups to the other server",
    soft("Sends the newest backup of every job that other machines keep here. The other server keeps its own dated history of them. Readable backups can be read there too. Compact and encrypted ones are copied as they are."), ...copying.node,
    el("div", { className: "row" }, button("Save copy job", async () => { await api("POST", "/client/jobs", copying.value()); await clientPage(); }, "primary"))) : null;
  const pairing = s.server
    ? card("Server", el("div", { className: "ok", textContent: "Paired with " + s.server.host + (s.server.via === "tailscale" ? ", through Tailscale" : "") }), el("div", { className: "row" }, button("Show recovery key", async () => showKey((await api("GET", "/client/recovery-key")).recovery_key))), keyOut)
    : card("Pair with a server", pairCode.node, recovery.node, el("div", { className: "row" }, button("Pair", async () => { const r = await api("POST", "/client/pair", { code: pairCode.input.value, recovery_key: recovery.input.value }); await clientPage(); main.prepend(card("Recovery key", soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: r.recovery_key }))); }, "primary")));
  const disk = (s.server || s.cloud) && fileSystem(async () => [
    ...(!s.server ? [] : await api("GET", "/client/readable")).map(b => { const src = "/client/sources/readable." + b.id; return { id: b.id, name: b.name, note: b.compact ? "Compact" : "Readable", src, archives: packs(b), more: () => browse(b.name, src, clientPage, packs(b)) }; }),
    ...(s.cloud ? [{ id: "cloud", name: "Cloud storage", note: "Encrypted", kids: async () => byJob("/client/sources/cloud", await api("GET", "/client/sources/cloud/snapshots"), () => browse("cloud storage", "/client/sources/cloud", clientPage, ["zip", "tar"]), s.jobs.filter(j => j.kind !== "cloud").map(j => j.name)) }] : []),
    s.server && { id: "encrypted", name: "Encrypted backups", note: "From every encrypted job", kids: async () => byJob("/client/sources/remote", await api("GET", "/client/sources/remote/snapshots"), () => browse("the server", "/client/sources/remote", clientPage, ["zip", "tar"]), s.jobs.filter(j => j.kind !== "encrypted").map(j => j.name)) }].filter(Boolean), "This machine's backups");
  const album = disk && photoCard(disk);
  const tabs = tabbed([
    ["overview", "Overview", tiles, el("div", { className: "four" }, s.server && card("What uses the space", space, shares), s.server && card("Space used over time", graph), card("Recent days", month), card("How long the latest backup took", times))],
    ...(disk ? [["explorer", "Explorer", disk.node], ["photos", "Photos", album.node]] : []),
    ["jobs", "Jobs", card("Backup jobs", el("div", { className: "row top" }, button("Add a job", addPage, "primary"), s.server && button("Browse all backups", allBackups)), jobs), spread(s.server && s.jobs.some(j => j.kind === "encrypted") && oldCard(s), copyCard)],
    ["history", "History", card("History", el("div", { className: "wide" }, runs))],
    ["settings", "Settings", spread(s.server && pairing, await cloudCard(), await databaseCard(), await speedCard(), await tailnetCard("client", clientPage), await monitorCard(), await alertsCard(), await twoStepCard(), roleCard(state))]], id => { if (disk) { disk.shown(id === "explorer"); album.shown(id === "photos"); } });
  main.replaceChildren(tabs.bar, trouble, s.rescue ? await rescueCard(s.server || s.cloud) : "", live.node, s.server ? "" : pairing, ...tabs.panels);
  tabs.start();
  if (s.server) measure().catch(() => {});
  let tick = 0, waiting = false;
  timer = setInterval(async () => {
    if (waiting) return;  // a slow answer must not pile up more questions
    waiting = true;
    try { await watch(); if (++tick % 5 === 0) fill(await api("GET", "/client")); } catch (e) { say(e.message); } finally { waiting = false; }
  }, 1000);
}

// The first visit, one question at a time. Everything here can also be done later on the normal page.
let later = false;
const ROLES = [["client", "Back up this machine", "Its files go to a backup server on another machine."], ["server", "Store backups for other machines", "This machine has the disk that the backups are kept on."],
  ["both", "Both", "It stores backups for others, and backs itself up to another server. You get a page for each, with the same password."]];
// The machine's page goes away for a moment while it starts again.
async function restarted(ready) {
  clearInterval(timer);
  main.replaceChildren(card("One moment", soft("BackUpHub is starting again with your choice.")));
  for (let i = 0; i < 90; i++) {
    await new Promise(done => setTimeout(done, 700));
    try { if (await ready()) return start(); } catch { /* not back yet */ }
  }
  throw new Error("It is taking longer than expected. Reload this page in a minute");
}
function rolePage() {
  main.replaceChildren(card("What should this machine do?", soft("You can add the other one later."), el("div", { className: "choices" }, ROLES.map(([role, title, about]) => {
    const b = button("", async () => { await api("POST", "/role", { role }); await restarted(async () => (await api("GET", "/state")).role !== "new"); }, "choice");
    b.append(el("strong", { textContent: title }), soft(about));
    return b;
  }))));
}
function stepCard(title, number, of, next, ...kids) {
  main.replaceChildren(card(title, soft("Step " + number + " of " + of), ...kids, el("div", { className: "row" }, next, button("Finish later", async () => { later = true; await start(); }))));
  scrollTo(0, 0);
}
async function storageStep() {
  const disks = await api("GET", "/server/storage"), folder = field("Folder on that disk", { value: "backuphub" }), about = el("div");
  const radios = disks.map(d => el("input", { type: "radio", name: "disk", value: d.id }));
  const best = Math.max(0, disks.findIndex(d => d.found) >= 0 ? disks.findIndex(d => d.found) : disks.findIndex(d => !d.system));
  const pick = () => { const d = disks[radios.findIndex(r => r.checked)];
    folder.input.parentElement.hidden = !d.folder;
    about.replaceChildren(...[d.found && el("div", { className: "ok", textContent: "There are BackUpHub backups here already. They will be kept and used." }), d.system && el("div", { className: "warning", textContent: "This is the system disk. If it fills up, this machine can stop working, and if it dies, the backups go with it. Another disk is better." })].filter(Boolean)); };
  const where = el("div", {}, ...folder.node);
  radios.forEach(r => { r.onchange = pick; });
  radios[best].checked = true; pick();
  return [el("fieldset", {}, el("legend", { textContent: "Disk" }), disks.map((d, i) => el("label", { className: "check disk" }, radios[i], el("span", {}, el("strong", { textContent: d.name }), soft(size(d.free) + " free of " + size(d.total) + (d.system ? ", system disk" : "")))))), about, where,
    el("details", {}, el("summary", { textContent: "My disk is not here" }), para("Disks mounted under /mnt or /media are listed. For one somewhere else, put its folder in a file called .env beside docker-compose.yml, then run docker compose up -d and reload this page:"), code("STORAGE_PATH=/path/to/backup-disk/backuphub")),
    button("Use this disk", async () => {
      await api("POST", "/server/storage", { disk: radios.find(r => r.checked).value, folder: folder.input.value.trim() });
      await restarted(async () => !(await api("GET", "/server")).storage.problem);
    }, "primary")];
}
async function serverSetup(s, at) {
  const go = n => serverSetup(s, n);
  if (!s.storage.chosen) { const parts = await storageStep(); return stepCard("Where should backups be kept?", 1, 4, parts.pop(), ...parts); }
  if (!s.address) {
    const addr = field("This machine's address", { value: location.hostname });
    return stepCard("How do other machines reach this one?", 2, 4, button("Continue", async () => { await api("PUT", "/server/address", { address: addr.input.value.trim() }); s = await api("GET", "/server"); await serverSetup(s, 3); }, "primary"),
      para("Use an address that stays the same. It cannot be changed while clients are connected."), ...addr.node);
  }
  if (at !== 4) { stepCard("Will any machine connect from another network?", 3, 4, button("Continue", () => go(4), "primary"), para("For a machine in another house, connect this server to Tailscale. If every machine is on this network, continue.")); main.append(await tailnetCard("server", () => go(3))); return; }
  const name = field("Name for the first client", { placeholder: "Laptop" }), quota = quotaField(), only = onlyBox(false), out = el("div");
  stepCard("Connect the first machine", 4, 4, button("Done", async () => { later = true; await start(); }), para("Install BackUpHub on the machine to back up, choose Back up this machine, and paste this code there."), ...name.node, ...quota.node, only.node,
    el("div", { className: "row" }, button("Create pairing code", async () => { const r = await api("POST", "/server/invites", { name: name.input.value.trim(), quota: quota.value(), encrypted_only: only.input.checked }); out.replaceChildren(soft("It works once and expires in an hour."), code(r.code)); }, "primary")), out);
}
async function clientSetup(s, at = 1) {
  const go = n => clientSetup(s, n);
  if (at === 1) return stepCard("Where is your backup server?", 1, 4, null, el("div", { className: "choices" }, [["On this network", "In the same building, or already reachable from here.", 3], ["On another network", "Somewhere else, such as a friend's house.", 2]].map(([title, about, to]) => {
    const b = button("", () => go(to), "choice"); b.append(el("strong", { textContent: title }), soft(about)); return b; })));
  if (at === 2) { stepCard("Connect to Tailscale", 2, 4, button("Continue", () => go(3), "primary"), para("This links the two networks without opening ports on a router. Whoever runs the server can send you the key to paste below.")); main.append(await tailnetCard("client", () => go(2))); return; }
  if (at === 3) {
    const paste = field("Pairing code from the server", { rows: 3 }, "textarea"), old = field("Recovery key (only when replacing a lost machine)", { type: "password", autocomplete: "off" });
    return stepCard("Connect to the server", 3, 4, button("Pair", async () => keyStep((await api("POST", "/client/pair", { code: paste.input.value, recovery_key: old.input.value })).recovery_key), "primary"),
      para("On the server's page, add a client to get this code."), ...paste.node, el("details", {}, el("summary", { textContent: "This replaces a machine that was lost" }), ...old.node));
  }
}
function keyStep(key) {
  const saved = el("input", { type: "checkbox" }), next = button("Continue", async () => { later = true; await start(); await addPage(); }, "primary");
  next.disabled = true;
  saved.onchange = () => { next.disabled = !saved.checked; };
  main.replaceChildren(card("Save your recovery key", soft("Step 4 of 4"), para("If this machine is lost, this key is the only way to open its encrypted backups. Nobody can recover it for you, not even whoever runs the server. Keep it in a password manager and on paper."), code(key),
    el("label", { className: "check" }, saved, "I have saved it somewhere other than this machine"), el("div", { className: "row" }, next)));
}
function onlyBox(on) {
  const input = el("input", { type: "checkbox", checked: on });
  return { input, node: el("div", {}, el("label", { className: "check" }, input, "Only accept encrypted backups"), soft("For someone else's machine. You will not be able to see their files, even by mistake.")) };
}
// Doing the other job as well.
function roleCard(state) {
  if (!state.guided || state.other_port) return null;
  const server = state.role === "server";
  return card(server ? "Back up this machine too" : "Store backups for other machines too", soft((server ? "Adds a client page, which backs this machine up to another server." : "Adds a server page, where other machines can send their backups.") + " It gets a page of its own with the same password. Nothing here changes."),
    el("div", { className: "row" }, button(server ? "Add the client" : "Add the server", async () => { await api("POST", "/role", { role: "both" }); await restarted(async () => (await api("GET", "/state")).other_port); })));
}
// Old encrypted backups can only be deleted from here, because only this machine has the key.
function oldCard(s) {
  const out = el("div", { role: "status" }), auto = el("input", { type: "checkbox", checked: s.thin.auto }), t = s.thin;
  if (t.at) out.replaceChildren(t.error ? el("div", { className: "failed", textContent: "Last try, " + when(t.at) + ", failed: " + t.error }) : soft("Last deleted " + t.count + " old backups on " + when(t.at)));
  auto.onchange = () => api("PUT", "/client/old", { auto: auto.checked }).catch(e => say(e.message));
  return card("Old encrypted backups", soft("The server cannot open these, so it cannot remove old ones by itself. This machine can, without giving anyone your recovery key."),
    el("label", { className: "check" }, auto, "Delete old encrypted backups automatically"), out, el("div", { className: "row" }, button("Show what would be deleted", async () => {
      const o = await api("GET", "/client/old"), wait = o.next && o.next * 1000 > Date.now();
      out.replaceChildren(...[el("div", { textContent: o.old + " of " + o.total + " encrypted backups are older than the server needs to keep." }), !o.enabled && el("div", { className: "warning", textContent: "Deleting old backups is turned off on the server." }), wait && soft("The next time they can be deleted is " + when(o.next) + "."),
        o.old && o.enabled && !wait && el("div", { className: "row" }, button("Delete these now", async () => {
          if (!confirm("Delete " + o.old + " old encrypted backups? For " + o.days + " days, whoever runs the server can still put them back.")) return;
          await api("POST", "/client/old/delete");
          out.replaceChildren(soft("Deleting. This can take a while, and you can leave this page."));
          const check = setInterval(async () => { if (!out.isConnected) return clearInterval(check);
            try { const n = await api("GET", "/client"); if (!n.thin.running) { clearInterval(check); out.replaceWith(oldCard(n).querySelector("[role=status]")); } } catch { /* try again */ } }, 2000);
        }, "primary"))].filter(Boolean));
    })));
}

async function start() {
  clearInterval(timer);
  state = await api("GET", "/state");
  const out = document.getElementById("logout");
  document.getElementById("role").textContent = { server: "Server", client: "Client" }[state.role] || "";
  document.getElementById("version").textContent = state.version ? "v" + state.version : "";
  out.hidden = !state.signed_in;
  const other = document.getElementById("other");
  other.hidden = !state.other_port;
  if (state.other_port) { other.href = "https://" + location.hostname + ":" + state.other_port + "/"; other.textContent = "Go to the " + (state.role === "server" ? "client" : "server") + " page"; }
  out.onclick = async () => { await api("POST", "/logout").catch(() => {}); start(); };
  if (!state.signed_in) return signIn(state);
  if (state.role === "new") return rolePage();
  if (state.guided && !later) {
    const s = await api("GET", state.role === "server" ? "/server" : "/client");
    if (state.role === "server" && !s.clients.length && (!s.storage.chosen || !s.address)) return serverSetup(s);
    if (state.role === "client" && !s.server && !s.jobs.length) return clientSetup(s);
  }
  await (state.role === "server" ? serverPage() : clientPage());
}
start().catch(e => say(e.message));
