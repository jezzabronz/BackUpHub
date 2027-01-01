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
// One line: space used over time, with the limit as a dashed line.
function usageChart(title, points, limit, limitName) {
  if (points.length < 2) return el("div", { className: "chart" }, el("h3", { textContent: title }), soft("The graph starts once there are a few hours of history."));
  const W = 480, H = 200, L = 62, R = 12, T = 18, B = 24, t0 = points[0][0], t1 = points[points.length - 1][0];
  const most = Math.max(...points.map(p => p[1]), limit || 0, 1), unit = 1024 ** Math.min(5, Math.floor(Math.log(most) / Math.log(1024)));
  const rough = most / unit / 4, power = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 5, 10].map(n => n * power).find(n => n >= rough) * unit, top = Math.ceil(most / step) * step;
  const x = t => L + (W - L - R) * (t - t0) / (t1 - t0), y = v => H - B - (H - T - B) * v / top;
  const pic = svg("svg", { viewBox: `0 0 ${W} ${H}`, tabindex: 0, role: "img", "aria-label": title + ": " + size(points[points.length - 1][1]) + " used now" + (limit ? " of " + size(limit) : "") + ". Use the arrow keys to read earlier values." });
  for (let v = 0; v <= top * 1.001; v += step) pic.append(svg("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }), svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, v ? size(v).replace(".0 ", " ") : "0"));
  const short = t => new Date(t * 1000).toLocaleString([], t1 - t0 < 2 * 86400 ? { weekday: "short", hour: "numeric" } : { day: "numeric", month: "short" });
  pic.append(svg("text", { x: L, y: H - 6 }, short(t0)), svg("text", { x: W - R, y: H - 6, "text-anchor": "end" }, short(t1)));
  const path = points.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1)).join("");
  pic.append(svg("path", { class: "area", d: path + `L${x(t1)} ${y(0)}L${L} ${y(0)}Z` }), svg("path", { class: "line", d: path }));
  if (limit) pic.append(svg("line", { class: "limit", x1: L, x2: W - R, y1: y(limit), y2: y(limit) }), svg("text", { x: W - R, y: y(limit) - 5, "text-anchor": "end" }, limitName + " " + size(limit)));
  const cross = svg("line", { class: "cross", y1: T, y2: H - B }), dot = svg("circle", { class: "dot", r: 5 }), reading = el("div", { className: "soft reading" });
  pic.append(cross, dot);
  let at = points.length - 1;
  const show = i => {
    at = Math.max(0, Math.min(points.length - 1, i));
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
  pic.onpointerleave = () => show(points.length - 1);
  pic.onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); show(at + d); } };
  const daily = new Map(points.map(p => [new Date(p[0] * 1000).toLocaleDateString(), p[1]]));
  return el("div", { className: "chart" }, el("h3", { textContent: title }), pic, reading, el("details", {}, el("summary", { textContent: "Show as a table" }), el("div", { className: "scroll" },
    el("table", {}, el("tr", {}, el("th", { textContent: "Day" }), el("th", { textContent: "Used at the end of it" })), [...daily].reverse().map(([d, v]) => el("tr", {}, el("td", { textContent: d }), el("td", { textContent: size(v) })))))));
}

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
      el("ul", {}, el("li", { textContent: "The recovery key. The client showed it when it was paired. It is not stored on this server, and without it nobody can open encrypted backups. Readable backups do not need it." }),
        el("li", { textContent: "This server, or its backup disks connected to another machine." })),
      para("Do this now, while everything works: on the client, choose Show recovery key and save it in a password manager and on paper. Then open the backups here once to prove the key works.")),
    card("Choose how to recover",
      el("h3", { textContent: "A. Get a few files" }),
      el("ol", {}, step("Open the backups.", para("On the server page, choose Browse and restore beside the lost machine and enter its recovery key. Readable backups have their own Browse button with the job's name, and need no key.")),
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
      para("Readable backups are normal folders inside readable in the storage folder: one per machine, then one per job, then one per date. Copy out what you need."),
      para("Encrypted backups are standard restic repositories. Install restic and use the recovery key as the password. There is one folder per client inside the storage folder. Everything is under /host in the backup:"),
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
  await browse(c.name, src, serverPage, ["zip", "tar"], [button("Delete encrypted backups", () => deletePage(c)), button("Lock", async () => { await api("POST", src + "/lock"); await serverPage(); })]);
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

async function serverPage() {
  clearInterval(timer);
  const s = await api("GET", "/server"), out = el("div");
  const addr = field("Address clients use to reach this server", { value: s.address || "", placeholder: "192.168.1.20" });
  const name = field("Name for the new client", { placeholder: "HomeServer" });
  const list = el("div"), graphs = el("div", { className: "charts" }), quota = quotaField(), sharing = soft("");
  const quotaPage = c => {
    clearInterval(timer);
    const q = quotaField(c.quota);
    main.replaceChildren(card("Quota for " + c.name, c.used !== null && para("It uses " + size(c.used) + " now."),
      para("The client is warned at 90%. When the quota is full, its new backups stop and it is told why. Nothing is deleted."), ...q.node,
      el("div", { className: "row" }, button("Save quota", async () => { await api("PUT", "/server/clients/" + c.id + "/quota", { quota: q.value() }); await serverPage(); }, "primary"), button("Back", serverPage))));
  };
  const draw = (d, u) => graphs.replaceChildren(usageChart("Whole backup disk", u.disk, d.disk_total, "Disk size"),
    ...d.clients.filter(c => c.used !== null).map(c => usageChart(c.name, u.clients[c.id] || [], c.quota, "Quota")));
  const showCode = (r, text) => { out.replaceChildren(soft(text), code(r.code)); out.scrollIntoView({ block: "center" }); };
  const fill = d => { const given = d.clients.filter(c => !c.revoked).reduce((n, c) => n + (c.quota || 0), 0);
    sharing.textContent = given ? "Quotas add up to " + size(given) + (given > d.disk_total ? ", which is more than this disk holds." : ".") : "";
    list.replaceChildren(...(d.clients.length ? d.clients.map(c => {
    const st = c.last_status && JSON.parse(c.last_status);
    return el("div", { className: "item" },
      el("div", {}, el("strong", { textContent: c.name }), soft(c.revoked ? "No longer connected. Its backups are still here." : "Last heard from: " + when(c.last_seen)),
        c.used === null ? soft("Measuring the space it uses") : c.quota ? meter(c.used, c.quota) : soft(size(c.used) + " used, no quota"),
        (st || []).map(j => el("div", { className: j.failing ? "failed" : j.overdue ? "warning" : j.status, textContent: j.name + ": " + j.status + (j.overdue ? ", overdue" : "") + (j.message ? ". " + j.message : "") }))),
      el("div", { className: "row" }, c.encrypted && button("Browse and restore", async () => {
        try { await openClient(c); } catch (e) { if (e.status !== 423) throw e; unlockPage(c); }
      }), c.readable.map(b => button("Browse " + b.name, () => browse(b.name + " from " + c.name, "/server/sources/" + c.id + "." + b.id, serverPage, ["tar"]))), button("Replace this machine", async () => showCode(await api("POST", "/server/clients/" + c.id + "/replace"),
        "Paste this into the new machine, with the recovery key for " + c.name + ". The old machine is cut off when the code is used. It works once and expires in an hour.")),
      button("Quota", () => quotaPage(c)), button("Old backups", () => keepPage(c)), !c.revoked && button("Revoke", async () => { if (confirm("Cut off " + c.name + "? Its existing backups stay on the disk.")) { await api("DELETE", "/server/clients/" + c.id); fill(await api("GET", "/server")); } })));
  }) : [soft("No clients yet. Create a pairing code to add one.")])); };
  fill(s);
  main.replaceChildren(
    card("Machine died? Start here", soft("Steps to get files back from this server, or move to a new machine."), el("div", { className: "row" }, button("Open the recovery guide", guidePage))),
    card("Clients", list),
    card("Add a client", name.node, quota.node, soft("Old backups of a new client are deleted automatically, and deleted files after 6 months. Change this with Old backups, beside its name."), el("div", { className: "row" }, button("Create pairing code", async () => showCode(await api("POST", "/server/invites", { name: name.input.value.trim(), quota: quota.value() }),
      "Paste this into the client. It works once and expires in an hour."), "primary")), out),
    card("Storage", meter(s.disk_total - s.disk_free, s.disk_total), sharing, graphs,
      s.address && el("div", { className: s.store_running ? "ok" : "failed", textContent: s.store_running ? "Ready for backups" : "Storage service is not running" }),
      addr.node, el("div", { className: "row" }, button("Save address", async () => { await api("PUT", "/server/address", { address: addr.input.value.trim() }); await serverPage(); }))),
    await tailnetCard("server", serverPage), await monitorCard(true));
  draw(s, await api("GET", "/server/usage"));
  timer = setInterval(async () => { try { fill(await api("GET", "/server")); } catch (e) { say(e.message); } }, 10000);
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

const POLICY = `"tagOwners": {
  "tag:backuphub-server": ["autogroup:admin"],
  "tag:backuphub-client": ["autogroup:admin"]
},
"grants": [
  {"src": ["tag:backuphub-client"], "dst": ["tag:backuphub-server"], "ip": ["tcp:PORT", "tcp:8200"]}
],`;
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
      j.backups.length ? el("details", {}, el("summary", { textContent: "Show them" }), el("div", { className: "scroll" }, j.backups.map(b => el("div", { textContent: day(b) })))) : null)) : [soft("There are no readable backups.")]));
    return jobs.reduce((n, j) => n + j.backups.length + j.trash, 0);
  };
  const turn = el("label", { className: "check" }, on, "Delete old backups automatically");
  main.replaceChildren(card("Old backups of " + c.name, soft("Deleted files stay in the trash can of each job, even after the last backup that held them has gone. Ages count back from the newest backup, so a machine that is switched off loses nothing."),
    turn, ...Object.values(f).map(x => x.node).flat(), c.encrypted && soft("The server cannot open encrypted backups, so it cannot do this to them by itself. Choose Browse and restore, enter the recovery key, then Delete encrypted backups."), out,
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

// Folders on the left, the open folder on the right. Each root has its own load(path) and its own row(item, open).
function explorer(roots) {
  const tree = el("ul", { className: "tree" }), list = el("div", { className: "files" }), crumbs = el("div", { className: "crumbs" }), nodes = new Map();
  let asked = 0, now = [null, "/"];
  const key = (root, path) => roots.indexOf(root) + path, up = path => path.replace(/\/[^/]+$/, "") || "/";
  function node(root, path, name) {
    const kids = el("ul", { hidden: true }), twist = el("button", { type: "button", className: "twist", textContent: "\u25b8" }), label = button(name, () => open(root, path), "link");
    const n = { kids, label, loaded: false, show(folders) {
      n.loaded = true;
      const known = new Set(folders.map(f => f.path));
      for (const k of [...kids.children]) if (!known.has(k.dataset.path)) { nodes.delete(key(root, k.dataset.path)); k.remove(); }
      folders.forEach((f, i) => { const old = nodes.get(key(root, f.path)), li = old ? old.li : node(root, f.path, f.name).li; if (kids.children[i] !== li) kids.insertBefore(li, kids.children[i] || null); });
      twist.style.visibility = folders.length ? "" : "hidden";
    }, expand(on) { kids.hidden = !on; twist.textContent = on ? "\u25be" : "\u25b8"; twist.setAttribute("aria-expanded", on); } };
    twist.setAttribute("aria-label", "Folders in " + name); n.expand(false);
    twist.onclick = async () => {
      try { if (kids.hidden && !n.loaded) n.show((await root.load(path)).filter(x => x.dir)); n.expand(kids.hidden); } catch (e) { say(e.message); }
    };
    n.li = el("li", {}, el("div", { className: "branch" }, twist, label), kids);
    n.li.dataset.path = path;
    nodes.set(key(root, path), n);
    return n;
  }
  async function open(root, path) {
    const mine = ++asked, wait = setTimeout(() => list.replaceChildren(soft("Loading...")), 400);
    let items;
    try { items = await root.load(path); } finally { clearTimeout(wait); }
    if (mine !== asked) return;
    now = [root, path];
    const here = nodes.get(key(root, path));
    if (here) { here.show(items.filter(x => x.dir)); here.expand(true); }
    for (let p = up(path); path !== "/" ; p = up(p)) { nodes.get(key(root, p))?.expand(true); if (p === "/") break; }
    nodes.forEach(n => n.label.toggleAttribute("aria-current", n === here));
    const parts = path.split("/").filter(Boolean);
    crumbs.replaceChildren(...[path !== "/" && button("Up one level", () => open(root, up(path))), button(root.name, () => open(root, "/"), "link"),
      parts.map((p, i) => [" / ", button(p, () => open(root, "/" + parts.slice(0, i + 1).join("/")), "link")])].flat(3).filter(Boolean));
    const rows = items.map(n => el("div", { className: "item" }, ...root.row(n, () => open(root, n.path))));
    list.replaceChildren(...(root.note ? [soft(root.note)] : []), ...(rows.length ? rows : [soft(root.empty || "This folder is empty.")]));
    list.scrollTop = 0;
  }
  tree.append(...roots.map(r => node(r, "/", r.name).li));
  return { node: el("div", { className: "explorer" }, el("nav", { ariaLabel: "Folders" }, tree), el("div", { className: "pane" }, crumbs, list)),
    open: (i = 0, path = "/") => open(roots[i], path),
    // The same place in another backup, or the top if it is not there.
    async reload() {
      roots.forEach((r, i) => { const n = nodes.get(i + "/"); n.loaded = false; if (r !== now[0]) n.expand(false); });
      const [root, path] = now[0] ? now : [roots[0], "/"];
      try { await open(root, path); } catch { await open(root, "/"); }
    } };
}
const nameOf = (n, open) => el("div", {}, n.dir ? button(n.name + "/", open, "link") : el("div", { textContent: n.name }), (n.size || n.mtime) && !n.dir ? soft([size(n.size), n.mtime && "modified " + when(typeof n.mtime === "string" ? Date.parse(n.mtime) / 1000 : n.mtime)].filter(Boolean).join(", ")) : null);

function hostPicker(chosen) {
  const picked = el("div");
  const showPicked = () => picked.replaceChildren(...[...chosen].map(p => el("div", { className: "item" }, el("div", { textContent: p }), button("Remove", () => { chosen.delete(p); showPicked(); }))));
  const files = explorer([{ name: "This machine", load: path => api("GET", "/client/files?path=" + encodeURIComponent(path)),
    row: (n, open) => [nameOf(n, open), button("Add", () => { chosen.add(n.path); showPicked(); })] }]);
  showPicked();
  files.open().catch(e => say(e.message));
  return [files.node, soft("Chosen:"), picked];
}

async function browse(title, src, back, archives, extra) {
  const snaps = await api("GET", src + "/snapshots"), targets = await api("GET", "/targets");
  clearInterval(timer);
  const result = el("div", { role: "status" }), ask = el("div");
  const pick = field("Backup from", {}, "select");
  pick.input.append(...snaps.map(s => el("option", { value: s.id, textContent: when(s.time) + (s.name ? ", " + s.name : "") + (s.paths.length ? " (" + s.paths.join(", ") + ")" : "") + (s.status === "warning" ? ", some files skipped" : "") })));
  const base = () => src + "/" + pick.input.value;
  const link = (n, text, archive) => el("a", { href: "/api" + base() + "/download?path=" + encodeURIComponent(n.path) + (archive ? "&archive=" + archive : ""), textContent: text });
  const show = (snap, path) => el("a", { href: "/api" + snap + "/download?show=true&path=" + encodeURIComponent(path), target: "_blank", rel: "noopener", textContent: "Open" });
  function askRestore(path, snap = base()) {
    const where = field("Location", {}, "select"), folder = field("New folder inside it (leave blank for a dated one)", { placeholder: "recovery/restored" });
    where.input.append(...targets.map(t => el("option", { value: t.name, textContent: t.name + " (" + size(t.free) + " free)" })));
    ask.replaceChildren(el("h3", { textContent: path === "/" ? "Restore everything in this backup" : "Restore " + path }), ...where.node, ...folder.node,
      el("div", { className: "row" }, button("Start restore", async () => { await api("POST", snap + "/restore", { path, target: where.input.value, folder: folder.input.value.trim() }); ask.replaceChildren(); await poll(); }, "primary"), button("Cancel", () => ask.replaceChildren())));
    ask.scrollIntoView({ block: "center" });
  }
  async function versions(path) {
    ask.replaceChildren(el("h3", { textContent: "Versions of " + path }), soft("Looking through the backups..."));
    ask.scrollIntoView({ block: "center" });
    const found = await api("GET", src + "/versions?path=" + encodeURIComponent(path));
    ask.replaceChildren(el("h3", { textContent: "Versions of " + path }), ...(found.length ? found.map((v, i) => el("div", { className: "item version" },
      el("div", {}, el("strong", { textContent: "Modified " + when(v.mtime) + (i ? "" : " (newest kept)") }),
        soft(size(v.size) + ". In " + (v.backups === 1 ? "the backup from " + when(v.last) : v.backups + " backups, " + when(v.first) + " to " + when(v.last)))),
      el("div", { className: "row" }, v.view && show(src + "/" + v.snapshot, path), el("a", { href: "/api" + src + "/" + v.snapshot + "/download?path=" + encodeURIComponent(path), textContent: "Download" }),
        button("Restore this version", () => askRestore(path, src + "/" + v.snapshot))))) : [soft("No backup holds this file.")]),
      el("div", { className: "row" }, button("Close", () => ask.replaceChildren())));
    ask.scrollIntoView({ block: "center" });
  }
  async function poll() {
    const r = (await api("GET", "/restores"))[0];
    if (!r) return;
    result.className = r.status;
    result.textContent = r.status === "running" ? "Restoring " + r.path + " to " + r.to + ". This can take a while." : r.status === "ok" ? "Finished. " + r.path + " was restored to " + r.to : "Restore of " + r.path + " failed: " + r.message;
  }
  const at = async url => (await api("GET", url)).map(n => ({ ...n, dir: n.type === "dir" }));
  const files = explorer([
    { name: "Backup", load: path => at(base() + "/files?path=" + encodeURIComponent(path)), row: (n, open) => [nameOf(n, open),
      el("div", { className: "row" }, n.type === "file" && [n.view && show(base(), n.path), link(n, "Download"), button("Versions", () => versions(n.path))], n.dir && archives.map(a => link(n, a.toUpperCase(), a)), button("Restore", () => askRestore(n.path)))] },
    { name: "Trash can", empty: "No deleted files here.", note: "Files that were in an earlier backup and have since been deleted, from every date.",
      load: path => at(src + "/trash?path=" + encodeURIComponent(path)), row(n, open) {
        const from = src + "/" + n.snapshot, get = more => "/api" + from + "/download?path=" + encodeURIComponent(n.path) + more, name = nameOf(n, open);
        name.append(soft((n.dir ? "Last deletion found " : "Deletion found ") + when(n.deleted)));
        return [name, el("div", { className: "row" }, n.type === "file" && [n.view && show(from, n.path), el("a", { href: get(""), textContent: "Download" })], n.dir && n.snapshot && archives.includes("tar") && el("a", { href: get("&archive=tar"), textContent: "TAR" }),
          n.snapshot && button("Restore", () => askRestore(n.path, from)))];
      } }]);
  pick.input.onchange = () => { ask.replaceChildren(); files.reload().catch(e => say(e.message)); };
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
        el("div", {}, el("div", { textContent: f.name }), el("div", { className: "soft" }, el("span", { className: "tag " + f.what, textContent: { replaced: "Replaced", deleted: "Deleted", new: "New" }[f.what] }), " in the backup from " + when(f.time) + (f.times > 1 ? ". Changed " + f.times + " times" : ""))),
        el("div", { className: "row" }, button("Versions", () => versions(f.path)))))].filter(Boolean));
    note.textContent = !d.compared ? "There are not two backups to compare in this time." : (d.folders.length || d.files.length ? "Compared " + (d.compared + 1) + " backups." : "No matching changes in this time.") + (d.more ? " " + d.more + " more files are not shown. Search by name to find them." : "");
  }
  const again = () => openChanges(folder).catch(e => say(e.message));
  days.input.onchange = fresh.onchange = search.input.onchange = again;
  const byDate = el("div", {}, ...pick.node, files.node, el("div", { className: "row" }, button("Restore everything", () => askRestore("/"))));
  const byChange = el("div", { hidden: true }, ...days.node, ...search.node, el("label", { className: "check" }, fresh, "Also show new files"), note, changedHere, changed);
  const tabs = [["Browse by date", byDate], ["Recently changed files", byChange]].map(([text, view]) => button(text, async () => {
    byDate.hidden = view !== byDate; byChange.hidden = view !== byChange;
    tabs.forEach(t => t.setAttribute("aria-pressed", t.textContent === text));
    ask.replaceChildren();
    if (view === byChange && !asked) await openChanges("/");
  }));
  tabs.forEach((t, i) => t.setAttribute("aria-pressed", !i));
  main.replaceChildren(card("Restore from " + title, el("div", { className: "row" }, button("Back", back), extra),
    ...(snaps.length ? [el("div", { className: "row" }, tabs), byDate, byChange, ask, result].flat() : [soft("There are no backups here yet.")])));
  if (snaps.length) { await files.open(); await poll(); timer = setInterval(() => poll().catch(e => say(e.message)), 2000); }
}

function jobForm(j, clock) {
  if (j.kind === "copies") {
    const name = field("Name", { value: j.name }), sched = scheduleEditor(j.schedule, clock);
    return { node: [...name.node, ...sched.node], value: () => ({ name: name.input.value.trim(), kind: "copies", paths: [], excludes: [], schedule: sched.value() }) };
  }
  const chosen = new Set(j.paths), name = field("Name", { placeholder: "Photos", value: j.name }), kind = field("Storage", {}, "select");
  const ex = field("Leave out (one pattern per line)", { rows: 3, placeholder: "cache", value: j.excludes.join("\n") }, "textarea"), sched = scheduleEditor(j.schedule, clock);
  kind.input.append(el("option", { value: "encrypted", textContent: "Encrypted, on the server" }), el("option", { value: "readable", textContent: "Readable, on the server" }));
  kind.input.value = j.kind;
  const old = el("input", { type: "checkbox", checked: true }), convert = el("div", {}, el("label", { className: "check" }, old, "Also unencrypt the backups already made"),
    soft("The next backup starts with this. It sends your recovery key to the server, which uses it once and does not keep it. The encrypted copies stay until you delete them on the server's page."));
  const about = soft(""), explain = () => { convert.hidden = !(j.id && j.kind === "encrypted" && kind.input.value === "readable"); about.textContent = kind.input.value === "encrypted" ? "Nobody can read these files on the server's disk without your recovery key. Best for a server you do not fully control."
    : "Kept as normal dated folders. Anyone who can use the server or its disks can open them. Best for your own server."; };
  kind.input.onchange = explain; explain();
  return { node: [...name.node, ...kind.node, about, convert, el("label", { textContent: "Files and folders" }), ...hostPicker(chosen), ...ex.node, ...sched.node, soft("If this machine is off at the set time, the backup starts when it is back on.")],
    value() {
      if (!chosen.size) throw new Error("Add at least one file or folder");
      return { name: name.input.value.trim(), kind: kind.input.value, paths: [...chosen], excludes: ex.input.value.split("\n").map(x => x.trim()).filter(Boolean), schedule: sched.value(), unencrypt: !convert.hidden && old.checked };
    } };
}
function editPage(j, clock) {
  clearInterval(timer);
  const form = jobForm(j, clock);
  main.replaceChildren(card("Edit " + j.name, ...form.node, el("div", { className: "row" },
    button("Save changes", async () => { await api("PUT", "/client/jobs/" + j.id, form.value()); await clientPage(); }, "primary"), button("Back", clientPage),
    button("Delete job", async () => {
      if (!confirm("Delete the job " + j.name + "? It will not run again. Backups it already made are kept on the server, under Browse all backups.")) return;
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

async function allBackups() {
  const kept = await api("GET", "/client/readable");
  clearInterval(timer);
  main.replaceChildren(card("All backups on the server", el("div", { className: "item" }, el("div", {}, el("strong", { textContent: "Encrypted backups" }), soft("From every encrypted job")), button("Browse encrypted", () => browse("the server", "/client/sources/remote", allBackups, ["zip", "tar"]))),
    kept.map(b => el("div", { className: "item" }, el("div", {}, el("strong", { textContent: b.name }), soft("Readable")), button("Browse " + b.name, () => browse(b.name, "/client/sources/readable." + b.id, allBackups, ["tar"])))),
    el("div", { className: "row" }, button("Back", clientPage))));
}

async function clientPage() {
  clearInterval(timer);
  const s = await api("GET", "/client"), keyOut = el("div"), jobs = el("div"), runs = el("div");
  const showKey = k => keyOut.replaceChildren(soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: k }));
  const names = {}, trouble = el("div"), space = el("div"), graph = el("div"), live = liveCard();
  let running = null;
  const watch = async () => {
    const r = (await api("GET", "/client/progress")).running, changed = running !== (r && r.id);
    running = r && r.id;
    live.show(r);
    if (changed) fill(await api("GET", "/client"));
  };
  const fill = d => {
    trouble.replaceChildren(...d.problems.map(p => el("div", { className: "failed", textContent: p })));
    const q = d.storage && d.storage.quota;
    space.replaceChildren(...[q ? meter(d.storage.used, d.storage.total) : d.used !== null && soft(size(d.used) + " used on the server"), q && d.storage.free < d.storage.total - d.storage.used && el("div", { className: "warning", textContent: "The server's disk itself has only " + size(d.storage.free) + " free" })].filter(Boolean));
    d.jobs.forEach(j => names[j.id] = j.name);
    const last = {}; d.runs.forEach(r => last[r.job] ??= r);
    jobs.replaceChildren(...(d.jobs.length ? d.jobs.map(j => {
      const r = last[j.id];
      return el("div", { className: "item" }, el("div", {}, el("strong", { textContent: j.name }), soft((j.kind === "readable" ? "Readable, on the server: " : j.kind === "copies" ? "Newest backup of every job on this server" : j.kind === "encrypted" ? "Encrypted, on the server: " : "No longer supported: ") + j.paths.join(", ")), soft(describe(j.schedule) + (j.next ? ". Next: " + when(j.next) : "")),
        r ? el("div", { className: r.status, textContent: r.status === "running" ? "Running" : "Last run " + r.status + ", " + when(r.finished) }) : soft("Never run")),
        el("div", { className: "row" }, button("Back up now", async () => { await api("POST", "/client/jobs/" + j.id + "/run"); await watch(); live.node.scrollIntoView({ block: "nearest" }); }), button("Edit", () => editPage(j, d.clock)), button("Browse and restore", () => j.kind === "copies" ? allBackups() : browse(j.name, "/client/sources/" + j.id, clientPage, j.kind === "encrypted" ? ["zip", "tar"] : ["tar"]))));
    }) : [soft("No backup jobs yet. Add one below.")]));
    runs.replaceChildren(...(d.runs.length ? d.runs.slice(0, 15).map(r => el("div", { className: "item" }, el("div", {}, names[r.job] || "Job " + r.job, soft(when(r.started)), r.message && soft(r.message)), el("span", { className: r.status, textContent: r.status }))) : [soft("Nothing has run yet.")]));
  };
  fill(s);
  await watch();
  const pairCode = field("Pairing code from the server", { rows: 3 }, "textarea");
  const recovery = field("Recovery key (only when replacing a lost machine)", { type: "password", autocomplete: "off" }), form = jobForm({ name: "", kind: "encrypted", paths: [], excludes: [], schedule: OFF }, s.clock);
  const copying = jobForm({ name: "Copy of this server's backups", kind: "copies", schedule: { ...OFF, freq: "daily", time: "04:00" } }, s.clock);
  const copyCard = s.has_server && s.server && !s.jobs.some(j => j.kind === "copies") ? [card("Copy this server's backups to the other server",
    soft("Sends the newest backup of every job that other machines keep here. The other server keeps its own dated history of them. Readable backups can be read there too. Encrypted ones stay encrypted."), ...copying.node,
    el("div", { className: "row" }, button("Save copy job", async () => { await api("POST", "/client/jobs", copying.value()); await clientPage(); }, "primary")))] : [];
  const pairing = s.server
    ? card("Server", el("div", { className: "ok", textContent: "Paired with " + s.server.host + (s.server.via === "tailscale" ? ", through Tailscale" : "") }), el("div", { className: "row" }, button("Browse all backups", allBackups), button("Show recovery key", async () => showKey((await api("GET", "/client/recovery-key")).recovery_key))), keyOut)
    : card("Pair with a server", pairCode.node, recovery.node, el("div", { className: "row" }, button("Pair", async () => { const r = await api("POST", "/client/pair", { code: pairCode.input.value, recovery_key: recovery.input.value }); await clientPage(); main.prepend(card("Recovery key", soft("Save this somewhere off this machine. Without it, encrypted backups cannot be recovered if this machine is lost."), el("code", { textContent: r.recovery_key }))); }, "primary")));
  main.replaceChildren(live.node, card("Backup jobs", trouble, jobs), ...(s.server ? [card("Your storage", space, graph)] : []), pairing, ...copyCard,
    card("Add a job", ...form.node, el("div", { className: "row" }, button("Save job", async () => { await api("POST", "/client/jobs", form.value()); await clientPage(); }, "primary"))), card("History", runs), await tailnetCard("client", clientPage), await monitorCard());
  // Fetched after the page is up, because the server may be slow or away.
  if (s.server) api("GET", "/client/usage").then(u => graph.replaceChildren(usageChart("Space used", u, s.storage && s.storage.quota ? s.storage.total : 0, "Quota"))).catch(() => {});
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
  document.getElementById("version").textContent = state.version ? "v" + state.version : "";
  out.hidden = !state.signed_in;
  const other = document.getElementById("other");
  other.hidden = !state.other_port;
  if (state.other_port) { other.href = "https://" + location.hostname + ":" + state.other_port + "/"; other.textContent = "Go to the " + (state.role === "server" ? "client" : "server") + " page"; }
  out.onclick = async () => { await api("POST", "/logout").catch(() => {}); start(); };
  if (!state.signed_in) signIn(state); else if (state.role === "server") await serverPage(); else await clientPage();
}
start().catch(e => say(e.message));
