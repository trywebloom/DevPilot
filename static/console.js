const $ = id => document.getElementById(id);
let pending, job, commands = [], fixes = 0;

async function api(url, body) {
  const r = await fetch(url, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${r.status}).`);
  return data;
}
function on(id, fn) {
  $(id).onclick = async () => {
    $(id).disabled = true; $("note").textContent = "Working...";
    let keep = false;
    try { keep = await fn(); if ($("note").textContent === "Working...") $("note").textContent = ""; }
    catch (e) { $("note").textContent = e.message; }
    $(id).disabled = keep === true;
  };
}
async function refresh() {
  const chosen = $("commands").value;
  commands = await api("/api/terminal/commands");
  $("commands").replaceChildren(...commands.map(c => new Option(c.id, c.id)));
  if (commands.some(c => c.id === chosen)) $("commands").value = chosen;
  showDetail();
  $("backups").replaceChildren(...(await api("/api/project/backups")).map(b => new Option(b, b)));
}
on("analyze", async () => {
  const r = await api("/api/project/analyze");
  const a = r.architecture || {};
  const findings = (r.findings || []).map(f =>
    `[${String(f.severity || "info").toUpperCase()}] ${f.file || f.source || ""} ${f.line ? "line " + f.line : ""} — ${f.message || f.type}`
  );
  $("analysisSummary").textContent =
    `Health score: ${r.health_score}/100 (heuristic) · ${r.files_scanned} files scanned · ${(r.frameworks || []).join(", ") || "Framework not detected"} · ${r.dependency_count} dependencies · ${r.broken_import_count || 0} unresolved local imports`;
  $("analysisReport").textContent = [
    "ENTRY POINTS",
    ...((a.entrypoints || []).length ? a.entrypoints : ["None detected"]),
    "",
    "PROJECT DIRECTORIES",
    ...((a.directories || []).length ? a.directories : ["Root only"]),
    "",
    "IMPORT RELATIONSHIPS",
    String(r.import_relationship_count || 0),
    "",
    "FINDINGS",
    ...(findings.length ? findings : ["No findings from the current checks."]),
    "",
    "LIMITATIONS",
    ...(r.limitations || [])
  ].join("\n");
  $("analysisReport").hidden = false;
});
const current = () => commands.find(c => c.id === $("commands").value);
function showDetail() {
  const c = current();
  $("detail").textContent = c ? `Folder: ${c.folder}\nCommand: ${c.command}\nRuns: ${c.detail}` : "No commands found in this project.";
}
$("commands").onchange = showDetail;

async function propose(task) {
  $("review").hidden = true; pending = null;
  const { proposal } = await api("/api/project/propose", { task });
  if (!proposal.changes.length) throw new Error(proposal.summary || "No changes proposed.");
  const { previews } = await api("/api/project/diff-preview", { changes: proposal.changes });
  pending = { changes: proposal.changes, hashes: Object.fromEntries(previews.map(p => [p.path, p.sha256])) };
  $("summary").textContent = proposal.summary || "";
  $("diff").textContent = previews.map(p => p.diff).join("\n\n");
  $("review").hidden = false;
}
on("propose", () => { fixes = 0; return propose($("task").value); });
on("ask", async () => {
  $("answer").textContent = (await api("/api/chat", { message: $("task").value })).reply;
  $("answer").hidden = false;
});
on("apply", async () => {
  const r = await api("/api/project/apply", { ...pending, approved: true });
  pending = null; $("review").hidden = true; await refresh();
  $("note").textContent = `Applied ${r.modified_files.join(", ")}. Run your tests or reload the preview.`;
});
$("reject").onclick = () => { pending = null; $("review").hidden = true; };
on("restore", async () => {
  const body = { backup_id: $("backups").value, approved: true };
  if (!confirm(`Restore backup ${body.backup_id}?`)) return;
  try { await api("/api/project/rollback", body); }
  catch (e) {
    if (!e.message.includes("Confirm again") || !confirm(e.message)) throw e;
    await api("/api/project/rollback", { ...body, force: true });
  }
  $("note").textContent = "Backup restored.";
});

async function poll() {
  const s = await api(`/api/terminal/jobs/${job}`);
  const done = s.exit_code !== null;
  $("output").textContent = `$ ${s.command}\n${s.output}\n${done ? (s.timed_out ? "Timed out." : "Exit code " + s.exit_code) : "Running..."}`;
  $("stop").disabled = done; $("fix").disabled = !s.output; $("diagnose").disabled = !s.output;
  if (!done) setTimeout(poll, 1000);
}
on("run", async () => {
  const c = current();
  if (!c) throw new Error("No command selected.");
  job = (await api("/api/terminal/run", { command_id: c.id, shown: `${c.command} | ${c.detail}`, approved: true })).job_id;
  await poll();
  if (c.server && c.detail === "Static preview") setTimeout(() => $("reload").click(), 1500);
});
on("stop", async () => { await api(`/api/terminal/jobs/${job}/stop`, {}); return true; });
on("diagnose", async () => {
  const r = await api("/api/debug/analyze", {
    output: $("output").textContent.slice(-12000),
    command: current()?.command || ""
  });
  const lines = [
    "TYPE: " + r.error_type,
    "SEVERITY: " + r.severity,
    "SUMMARY: " + r.summary,
    "",
    "PROBABLE CAUSES",
    ...(r.probable_causes.length ? r.probable_causes.map(x => "• " + x) : ["• None identified"]),
    "",
    "SUGGESTED CHECKS",
    ...r.suggested_checks.map((x, i) => (i + 1) + ". " + x),
    "",
    "LIMITATIONS",
    ...r.limitations
  ];
  if (r.location) lines.splice(3, 0, "LOCATION: " + r.location.file + ":" + r.location.line);
  $("diagnosis").textContent = lines.join("\n");
  $("diagnosis").hidden = false;
});
on("fix", async () => {
  if (fixes >= 3) throw new Error("Three fix attempts reached. Check the error yourself or rewrite the task.");
  fixes++;
  const out = $("output").textContent.slice(-3000).replace(/(key|token|secret|password)(\s*[:=]\s*)\S+/gi, "$1$2[hidden]");
  await propose(`${$("task").value.slice(0, 1000)}\nFix the error in this command output:\n${out}`);
});
on("reload", () => { $("frame").src = "http://127.0.0.1:5500/?t=" + Date.now(); });
api("/api/config").then(c => $("info").textContent = `${c.provider} / ${c.model} / ${c.project_root}`);
refresh().catch(e => $("note").textContent = e.message);
