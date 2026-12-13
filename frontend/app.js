const $ = (s) => document.querySelector(s);
const history = [];
let sid = sessionStorage.getItem("sid");

const status = (t) => ($("#status").textContent = t);
const esc = (s) => s.replace(/[&<>"]/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[m]));
const render = (s) =>
  esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\[(\d+)\]/g, "<sup>$1</sup>").replace(/\n/g, "<br>");
const authHeaders = () => ({ "x-app-password": $("#pw").value });
const errText = (d) => (typeof d?.detail === "string" ? d.detail : "Something went wrong.");

function renderDocs(docs) {
  $("#docs").innerHTML = "";
  for (const d of docs) {
    const li = document.createElement("li");
    li.innerHTML = "<span></span><span></span>";
    li.children[0].textContent = d.name;
    li.children[1].textContent = `${d.chunks} passages`;
    $("#docs").append(li);
  }
  $("#q").disabled = $("#send").disabled = docs.length === 0;
}

async function addFiles(files) {
  if (!files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  if (sid) fd.append("session_id", sid);
  status("Uploading and indexing…");
  try {
    const res = await fetch("/api/upload", { method: "POST", headers: authHeaders(), body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) $("#pw").hidden = false;
      return status(errText(data));
    }
    sid = data.session_id;
    sessionStorage.setItem("sid", sid);
    renderDocs(data.docs);
    status(data.errors.length ? data.errors.join(" ") : "Ready. Ask a question.");
  } catch {
    status("Could not reach the server. Check your connection and try again.");
  }
}

function addMsg(cls, html) {
  document.querySelector(".empty")?.remove();
  const d = document.createElement("div");
  d.className = `msg ${cls}`;
  d.innerHTML = html;
  $("#chat").append(d);
  d.scrollIntoView({ block: "end" });
  return d;
}

async function ask(question) {
  addMsg("user", esc(question));
  const pending = addMsg("bot", "Searching your documents…");
  try {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: { "content-type": "application/json", ...authHeaders() },
      body: JSON.stringify({ session_id: sid, question, history: history.slice(-6) }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) $("#pw").hidden = false;
      throw new Error(errText(data));
    }
    history.push({ role: "user", content: question }, { role: "assistant", content: data.answer });
    const sources = data.sources
      .map((s) => `<div class="src"><b>[${s.n}] ${esc(s.doc)}${s.page ? `, p.${s.page}` : ""}</b><br>${esc(s.text.slice(0, 350))}…</div>`)
      .join("");
    pending.innerHTML = `${render(data.answer)}<details><summary>Sources (${data.sources.length})</summary>${sources}</details>`;
  } catch (e) {
    pending.innerHTML = `<span class="err">${esc(e.message)}</span>`;
  }
}

const drop = $("#drop"), fileInput = $("#file");
drop.onclick = () => fileInput.click();
drop.onkeydown = (e) => (e.key === "Enter" || e.key === " ") && fileInput.click();
fileInput.onchange = async () => { await addFiles([...fileInput.files]); fileInput.value = ""; };
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = async (e) => { e.preventDefault(); drop.classList.remove("over"); await addFiles([...e.dataTransfer.files]); };
$("#form").onsubmit = async (e) => {
  e.preventDefault();
  const q = $("#q").value.trim();
  if (!q) return;
  $("#q").value = "";
  $("#send").disabled = true;
  await ask(q);
  $("#send").disabled = false;
  $("#q").focus();
};
$("#q").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#form").requestSubmit(); } };

// Restore the index after a page refresh (the server keeps it for a couple of hours).
if (sid) {
  fetch(`/api/session/${sid}`, { headers: authHeaders() })
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((d) => { renderDocs(d.docs); status("Ready. Ask a question."); })
    .catch(() => { sid = null; sessionStorage.removeItem("sid"); });
}
