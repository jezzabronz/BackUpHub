"use strict";
const main = document.getElementById("main"), notice = document.getElementById("notice");
let timer;

// Text always goes in as text, so odd file names can never become HTML.
function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
function say(msg) { notice.textContent = msg || ""; notice.hidden = !msg; }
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
const when = t => t ? new Date(t * 1000).toLocaleString() : "Never";
function size(n) { let i = 0; n = n || 0; while (n >= 1024 && i < 5) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + ["B", "KiB", "MiB", "GiB", "TiB", "PiB"][i]; }

function signIn(state) {
  const code = field("Setup code (shown in the container log)", { autocomplete: "off" });
  const pw = field(state.setup_needed ? "Choose a password (12 characters or more)" : "Password", { type: "password", autocomplete: state.setup_needed ? "new-password" : "current-password" });
  const go = button(state.setup_needed ? "Finish setup" : "Sign in", async () => {
    await api("POST", state.setup_needed ? "/setup" : "/login", { code: code.input.value, password: pw.input.value });
    await start();
  }, "primary");
  pw.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  main.replaceChildren(card(state.setup_needed ? "Set up this " + state.role : "Sign in", state.setup_needed ? code.node : null, pw.node, el("div", { className: "row" }, go)));
}

const step = (title, ...kids) => el("li", {}, el("strong", { textContent: title }), ...kids);
const para = t => el("p", { textContent: t });
const code = t => el("code", { textContent: t });

async function guidePage() {
  clearInterval(timer);
  const s = await api("GET", "/server"), id = s.clients.length ? s.clients[0].id : "CLIENT_ID";
  main.replaceChildren(
    card("Recovery guide", button("Back", serverPage),
      para("Use this when the backed-up machine has died, or you need files and cannot reach it. Nothing here changes or deletes a backup."),
      el("h3", { textContent: "What you need" }),
      el("ul", {}, el("li", { textContent: "The recovery key. The client showed it when it was paired. It is not stored on this server, and without it nobody can open the backups." }),
        el("li", { textContent: "This server, or its backup disks connected to another machine." })),
      para("Do this now, while everything works: on the client, choose Show recovery key and save it in a password manager and on paper. Then open the backups here once to prove the key works.")),
    card("Choose how to recover",
      el("h3", { textContent: "A. Get a few files" }),
      el("ol", {}, step("Open the backups.", para("On the server page, choose Browse and restore beside the lost machine and enter its recovery key.")),
        step("Pick a backup date.", para("The newest is first. Choose an older one if files were damaged or deleted before the last backup.")),
        step("Download.", para("Files download as they are. Folders download as a ZIP, or as a TAR, which keeps Linux owners and permissions."))),
      el("h3", { textContent: "B. Restore to a disk or network share" }),
      para("Best for a large restore when the replacement machine is not ready yet."),
      el("ol", {}, step("Connect the disk to this server and mount it under /mnt.", para("Find its name first, then replace sdX1:"), code("lsblk -f\nsudo mkdir -p /mnt/recovery\nsudo mount /dev/sdX1 /mnt/recovery"),
          para("For a Windows or Samba share (needs the cifs-utils package):"), code("sudo mount -t cifs //ADDRESS/SHARE /mnt/recovery -o username=NAME")),
        step("Open the backups and choose a date, as in A."),
        step("Choose Restore beside a folder.", para("Set the location to mnt and the folder to recovery/restored. To restore the whole backup, choose Restore everything instead.")),
        step("Wait for it to say Finished.", para("You can leave the page. The restore keeps running, but restarting this server stops it.")),
        step("Unmount before unplugging.", code("sudo umount /mnt/recovery")),
        para("Linux owners and permissions need a Linux filesystem such as ext4 or Btrfs. FAT, exFAT and most network shares cannot keep them.")),
      el("h3", { textContent: "C. Move to a replacement machine" }),
      el("ol", {}, step("Install Linux, Docker and BackUpHub on the new machine.", para("Follow the client steps at github.com/jezzabronz/BackUpHub, open its web page and finish setup.")),
        step("Make a code here.", para("On the server page, choose Replace this machine beside the old one. The old machine is cut off when the code is used.")),
        step("Pair the new machine.", para("Paste the code and the recovery key into its web page.")),
        step("Restore.", para("On the new machine, choose Browse all backups. Restore to a folder first, check it, then move files into place. Do not copy old system folders such as /etc, /usr or /boot over a new installation.")),
        step("Bring containers back.", para("Move each app folder to its old location, then in each one run:"), code("docker compose up -d"), para("If an app will not start, check that file owners match the old ones. Databases may need restoring from a database dump.")),
        step("Create the backup jobs and schedules again.", para("They are not carried over. New backups join the existing history, so unchanged data is not sent again.")))),
    card("If this web page is not available",
      el("h3", { textContent: "Forgotten server password" }),
      para("In the backuphub folder on this server, reset only the login. Backups and clients are not affected. A new setup code appears in the log."),
      code("docker compose down\nsudo rm data/auth.db\ndocker compose up -d\ndocker logs backuphub"),
      el("h3", { textContent: "This server's system disk died too" }),
      para("Connect the backup disks to any Linux machine, install BackUpHub there as a server and point it at the same storage folder. The old backups are listed as Found on disk. The recovery key opens them."),
      el("h3", { textContent: "Without BackUpHub at all" }),
      para("The backups are standard restic repositories. Install restic and use the recovery key as the password. There is one folder per client inside the storage folder. Everything is under /host in the backup:"),
      code("sudo restic -r /STORAGE_FOLDER/" + id + " snapshots\nsudo restic -r /STORAGE_FOLDER/" + id + " restore latest:/host --target /mnt/recovery"),
      para("latest is the newest backup of any job. If there are several jobs, use an ID from the snapshots list.")));
  scrollTo(0, 0);
}

function unlockPage(c) {
  clearInterval(timer);
  const key = field("Recovery key for " + c.name, { type: "password", autocomplete: "off" });
  const go = button("Open backups", async () => {
    await api("POST", "/server/sources/" + c.id + "/unlock", { recovery_key: key.input.value });
    await openClient(c);
  }, "primary");
  key.input.onkeydown = e => { if (e.key === "Enter") go.click(); };
  main.replaceChildren(card("Open encrypted backups", soft("The key is kept in memory only, and forgotten after 30 minutes without use."), key.node, el("div", { className: "row" }, go, button("Back", serverPage), button("Recovery guide", guidePage))));
}
async function openClient(c) {
  const src = "/server/sources/" + c.id;
  await browse(c.name, src, serverPage, true, button("Lock", async () => { await api("POST", src + "/lock"); await serverPage(); }));
}

async function serverPage() {
  clearInterval(timer);
  const s = await api("GET", "/server"), out = el("div");
  const addr = field("Address clients use to reach this server", { value: s.address || "", placeholder: "192.168.1.20" });
  const name = field("Name for the new client", { placeholder: "HomeServer" });
  const list = el("div");
  const showCode = (r, text) => { out.replaceChildren(soft(text), code(r.code)); out.scrollIntoView({ block: "center" }); };
  const fill = d => list.replaceChildren(...(d.clients.length ? d.clients.map(c => {
    const st = c.last_status && JSON.parse(c.last_status);
    return el("div", { className: "item" },
      el("div", {}, el("strong", { textContent: c.name }), soft(c.revoked ? "No longer connected. Its backups are still here." : "Last heard from: " + when(c.last_seen)),
        (st || []).map(j => el("div", { className: j.failing ? "failed" : j.overdue ? "warning" : j.status, textContent: j.name + ": " + j.status + (j.overdue ? ", overdue" : "") + (j.message ? ". " + j.message : "") }))),
      el("div", { className: "row" }, button("Browse and restore", async () => {
        try { await openClient(c); } catch (e) { if (e.status !== 423) throw e; unlockPage(c); }
      }), button("Replace this machine", async () => showCode(await api("POST", "/server/clients/" + c.id + "/replace"),
        "Paste this into the new machine, with the recovery key for " + c.name + ". The old machine is cut off when the code is used. It works once and expires in an hour.")),
      !c.revoked && button("Revoke", async () => { if (confirm("Cut off " + c.name + "? Its existing backups stay on the disk.")) { await api("DELETE", "/server/clients/" + c.id); fill(await api("GET", "/server")); } })));
  }) : [soft("No clients yet. Create a pairing code to add one.")]));
  fill(s);
  main.replaceChildren(
    card("Machine died? Start here", soft("Steps to get files back from this server, or move to a new machine."), el("div", { className: "row" }, button("Open the recovery guide", guidePage))),
    card("Clients", list),
    card("Add a client", name.node, el("div", { className: "row" }, button("Create pairing code", async () => showCode(await api("POST", "/server/invites", { name: name.input.value.trim() }),
      "Paste this into the client. It works once and expires in an hour."), "primary")), out),
    card("Storage", el("div", { textContent: size(s.disk_free) + " free of " + size(s.disk_total) }),
      s.address && el("div", { className: s.store_running ? "ok" : "failed", textContent: s.store_running ? "Ready for backups" : "Storage service is not running" }),
      addr.node, el("div", { className: "row" }, button("Save address", async () => { await api("PUT", "/server/address", { address: addr.input.value.trim() }); await serverPage(); }))),
    await monitorCard());
  timer = setInterval(async () => { try { fill(await api("GET", "/server")); } catch (e) { say(e.message); } }, 10000);
}

async function monitorCard() {
  const s = await api("GET", "/monitor/settings"), out = el("div"), warn = field("Warn when storage is this full (%)", { type: "number", min: 10, max: 99, value: s.storage_warn });
  return card("Monitoring and phone alerts", soft("Home Assistant can watch this machine and alert your phone about failed or overdue backups, lost connections and low storage. The code can only read status, not your files."),
    s.last_read && soft("Last read by a monitor: " + when(s.last_read)), warn.node,
    el("div", { className: "row" }, button("Save", async () => { await api("PUT", "/monitor/settings", { storage_warn: +warn.input.value }); }),
      button("Create connection code", async () => {
        if (s.connected && !confirm("The current code will stop working. Make a new one?")) return;
        const r = await api("POST", "/monitor/code"); s.connected = true;
        out.replaceChildren(soft("Paste this into the BackUpHub integration in Home Assistant."), code(r.code));
      })), out);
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

function hostPicker(chosen) {
  const list = el("div", { className: "files" }), here = soft("/"), picked = el("div");
  const showPicked = () => picked.replaceChildren(...[...chosen].map(p => el("div", { className: "item" }, el("div", { textContent: p }), button("Remove", () => { chosen.delete(p); showPicked(); }))));
  async function open(path) {
    const items = await api("GET", "/client/files?path=" + encodeURIComponent(path));
    here.textContent = path;
    const up = path !== "/" && el("div", { className: "item" }, button("Up one level", () => open(path.replace(/\/[^/]+$/, "") || "/"), "link"));
    list.replaceChildren(...[up, ...items.map(n => el("div", { className: "item" },
      n.dir ? button(n.name + "/", () => open(n.path), "link") : el("div", { textContent: n.name }),
      button("Add", () => { chosen.add(n.path); showPicked(); })))].filter(Boolean));
  }
  showPicked();
  open("/").catch(e => say(e.message));
  return [here, list, picked];
}

async function browse(title, src, back, archives, extra) {
  const snaps = await api("GET", src + "/snapshots"), targets = await api("GET", "/targets");
  clearInterval(timer);
  const list = el("div", { className: "files" }), here = soft("/"), result = el("div", { role: "status" }), ask = el("div");
  const pick = field("Backup from", {}, "select");
  pick.input.append(...snaps.map(s => el("option", { value: s.id, textContent: when(s.time) + (s.name ? ", " + s.name : "") + " (" + s.paths.join(", ") + ")" + (s.status === "warning" ? ", some files skipped" : "") })));
  const base = () => src + "/" + pick.input.value;
  const link = (n, text, archive) => el("a", { href: "/api" + base() + "/download?path=" + encodeURIComponent(n.path) + (archive ? "&archive=" + archive : ""), textContent: text });
  function askRestore(path) {
    const where = field("Location", {}, "select"), folder = field("New folder inside it (leave blank for a dated one)", { placeholder: "recovery/restored" }), snap = base();
    where.input.append(...targets.map(t => el("option", { value: t.name, textContent: t.name + " (" + size(t.free) + " free)" })));
    ask.replaceChildren(el("h3", { textContent: path === "/" ? "Restore everything in this backup" : "Restore " + path }), ...where.node, ...folder.node,
      el("div", { className: "row" }, button("Start restore", async () => { await api("POST", snap + "/restore", { path, target: where.input.value, folder: folder.input.value.trim() }); ask.replaceChildren(); await poll(); }, "primary"), button("Cancel", () => ask.replaceChildren())));
    ask.scrollIntoView({ block: "center" });
  }
  async function poll() {
    const r = (await api("GET", "/restores"))[0];
    if (!r) return;
    result.className = r.status;
    result.textContent = r.status === "running" ? "Restoring " + r.path + " to " + r.to + ". This can take a while." : r.status === "ok" ? "Finished. " + r.path + " was restored to " + r.to : "Restore of " + r.path + " failed: " + r.message;
  }
  async function open(path) {
    const items = await api("GET", base() + "/files?path=" + encodeURIComponent(path));
    here.textContent = path;
    const up = path !== "/" && el("div", { className: "item" }, button("Up one level", () => open(path.replace(/\/[^/]+$/, "") || "/"), "link"));
    list.replaceChildren(...[up, ...items.map(n => el("div", { className: "item" },
      el("div", {}, n.type === "dir" ? button(n.name + "/", () => open(n.path), "link") : el("div", { textContent: n.name }), n.type === "file" && soft(size(n.size))),
      el("div", { className: "row" }, n.type === "file" && link(n, "Download"), n.type === "dir" && archives && [link(n, "ZIP", "zip"), link(n, "TAR", "tar")], button("Restore", () => askRestore(n.path)))))].filter(Boolean));
  }
  pick.input.onchange = () => { ask.replaceChildren(); open("/").catch(e => say(e.message)); };
  main.replaceChildren(card("Restore from " + title, el("div", { className: "row" }, button("Back", back), extra),
    ...(snaps.length ? [pick.node, here, list, el("div", { className: "row" }, button("Restore everything", () => askRestore("/"))), ask, result].flat() : [soft("There are no backups here yet.")])));
  if (snaps.length) { await open("/"); await poll(); timer = setInterval(() => poll().catch(e => say(e.message)), 2000); }
}

function jobForm(j, clock) {
  const chosen = new Set(j.paths), name = field("Name", { placeholder: "Photos", value: j.name }), kind = field("Storage", {}, "select");
  const ex = field("Leave out (one pattern per line)", { rows: 3, placeholder: "cache", value: j.excludes.join("\n") }, "textarea"), sched = scheduleEditor(j.schedule, clock);
  kind.input.append(el("option", { value: "encrypted", textContent: "Encrypted, on the server" }), el("option", { value: "plain", textContent: "Plain files, on this machine" }));
  kind.input.value = j.kind;
  kind.input.disabled = !!j.id;
  return { node: [...name.node, ...kind.node, el("label", { textContent: "Files and folders" }), ...hostPicker(chosen), ...ex.node, ...sched.node, soft("If this machine is off at the set time, the backup starts when it is back on.")],
    value() {
      if (!chosen.size) throw new Error("Add at least one file or folder");
      return { name: name.input.value.trim(), kind: kind.input.value, paths: [...chosen], excludes: ex.input.value.split("\n").map(x => x.trim()).filter(Boolean), schedule: sched.value() };
    } };
}
function editPage(j, clock) {
  clearInterval(timer);
  const form = jobForm(j, clock);
  main.replaceChildren(card("Edit " + j.name, ...form.node, el("div", { className: "row" },
    button("Save changes", async () => { await api("PUT", "/client/jobs/" + j.id, form.value()); await clientPage(); }, "primary"), button("Back", clientPage),
    button("Delete job", async () => {
      if (!confirm("Delete the job " + j.name + "? It will not run again. Backups it already made are kept" + (j.kind === "plain" ? " in folder " + j.id + " of the plain backup folder." : " on the server, under Browse all backups."))) return;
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
    amount.textContent = !p ? "Getting ready" : p.counting ? "Still counting. " + size(p.bytes_done) + " and " + files(p.files_done) + " checked so far"
      : size(p.bytes_done) + " of " + size(p.bytes_total) + ", " + p.files_done.toLocaleString() + " of " + files(p.files_total) + " checked";
    time.textContent = "Running for " + duration(r.elapsed) + (p && p.seconds_left ? ", about " + duration(p.seconds_left) + " left" : "");
    now.replaceChildren(...(p ? p.current : []).map(f => el("div", { textContent: f })));
  } };
}

async function clientPage() {
  clearInterval(timer);
  const s = await api("GET", "/client"), keyOut = el("div"), jobs = el("div"), runs = el("div");
  const showKey = k => keyOut.replaceChildren(soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: k }));
  const names = {}, trouble = el("div"), live = liveCard();
  let running = null;
  const watch = async () => {
    const r = (await api("GET", "/client/progress")).running, changed = running !== (r && r.id);
    running = r && r.id;
    live.show(r);
    if (changed) fill(await api("GET", "/client"));
  };
  const fill = d => {
    trouble.replaceChildren(...d.problems.map(p => el("div", { className: "failed", textContent: p })));
    d.jobs.forEach(j => names[j.id] = j.name);
    const last = {}; d.runs.forEach(r => last[r.job] ??= r);
    jobs.replaceChildren(...(d.jobs.length ? d.jobs.map(j => {
      const r = last[j.id];
      return el("div", { className: "item" }, el("div", {}, el("strong", { textContent: j.name }), soft((j.kind === "plain" ? "Plain, on this machine: " : "Encrypted, on the server: ") + j.paths.join(", ")), soft(describe(j.schedule) + (j.next ? ". Next: " + when(j.next) : "")),
        j.same_disk && el("div", { className: "warning", textContent: "These copies are on the same disk as the originals, so they are lost if that disk fails." }),
        r ? el("div", { className: r.status, textContent: r.status === "running" ? "Running" : "Last run " + r.status + ", " + when(r.finished) }) : soft("Never run")),
        el("div", { className: "row" }, button("Back up now", async () => { await api("POST", "/client/jobs/" + j.id + "/run"); await watch(); live.node.scrollIntoView({ block: "nearest" }); }), button("Edit", () => editPage(j, d.clock)), button("Browse and restore", () => browse(j.name, "/client/sources/" + j.id, clientPage, j.kind === "encrypted"))));
    }) : [soft("No backup jobs yet. Add one below.")]));
    runs.replaceChildren(...(d.runs.length ? d.runs.slice(0, 15).map(r => el("div", { className: "item" }, el("div", {}, names[r.job] || "Job " + r.job, soft(when(r.started)), r.message && soft(r.message)), el("span", { className: r.status, textContent: r.status }))) : [soft("Nothing has run yet.")]));
  };
  fill(s);
  await watch();
  const pairCode = field("Pairing code from the server", { rows: 3 }, "textarea");
  const recovery = field("Recovery key (only when replacing a lost machine)", { type: "password", autocomplete: "off" }), form = jobForm({ name: "", kind: "encrypted", paths: [], excludes: [], schedule: OFF }, s.clock);
  const pairing = s.server
    ? card("Server", el("div", { className: "ok", textContent: "Paired with " + s.server.host }), el("div", { className: "row" }, button("Browse all backups", () => browse("the server", "/client/sources/remote", clientPage, true)), button("Show recovery key", async () => showKey((await api("GET", "/client/recovery-key")).recovery_key))), keyOut)
    : card("Pair with a server", pairCode.node, recovery.node, el("div", { className: "row" }, button("Pair", async () => { const r = await api("POST", "/client/pair", { code: pairCode.input.value, recovery_key: recovery.input.value }); await clientPage(); main.prepend(card("Recovery key", soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: r.recovery_key }))); }, "primary")));
  main.replaceChildren(live.node, card("Backup jobs", trouble, jobs), pairing,
    card("Add a job", ...form.node, el("div", { className: "row" }, button("Save job", async () => { await api("POST", "/client/jobs", form.value()); await clientPage(); }, "primary"))), card("History", runs), await monitorCard());
  let tick = 0, waiting = false;
  timer = setInterval(async () => {
    if (waiting) return;  // a slow answer must not pile up more questions
    waiting = true;
    try { await watch(); if (++tick % 5 === 0) fill(await api("GET", "/client")); } catch (e) { say(e.message); } finally { waiting = false; }
  }, 1000);
}

async function start() {
  clearInterval(timer);
  const state = await api("GET", "/state"), out = document.getElementById("logout");
  document.getElementById("role").textContent = state.role === "server" ? "Server" : "Client";
  out.hidden = !state.signed_in;
  out.onclick = async () => { await api("POST", "/logout").catch(() => {}); start(); };
  if (!state.signed_in) signIn(state); else if (state.role === "server") await serverPage(); else await clientPage();
}
start().catch(e => say(e.message));
