const el = (id) => document.getElementById(id);
const labels = {
  awaiting_deployment: "Aguardando deploy", monitoring: "Monitorando",
  awaiting_approval: "Aguardando aprovação", drafting_alert: "Preparando alerta",
  insufficient: "Sem evidência suficiente", normal: "Normal", pre_alert: "Pré-alerta",
  incident: "Incidente", recovering: "Em recuperação", recovered: "Recuperado",
  above_warning: "Limiar atingido em uma janela", canceled: "Encerrado",
  terminated: "Encerrado", timed_out: "Prazo encerrado", failed: "Falhou",
};
const active = new Set(["awaiting_deployment", "monitoring", "awaiting_approval", "drafting_alert"]);
const uuid = /^[a-f0-9-]{36}$/i;
let token = sessionStorage.getItem("operator") || "";
let runId = localStorage.getItem("last-run") || "";
let attempt;
let current;
let timer;
let deciding = false;

async function api(path, method = "GET", body) {
  const response = await fetch("/api" + path, {
    method,
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(9000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Confira os dados informados.");
  return data;
}

function report(error) {
  el("error").textContent = error?.message || "";
  el("error").hidden = !error;
}

async function connect(value) {
  token = value;
  const config = await api("/config");
  sessionStorage.setItem("operator", token);
  const option = el("mode").options[1];
  option.disabled = !config.qwen;
  if (config.qwen) option.textContent = "Qwen local · " + config.qwen;
  el("login").hidden = true;
  el("controls").hidden = false;
  if (uuid.test(runId)) selectRun(runId);
}

function selectRun(id) {
  if (!uuid.test(id)) throw new Error("Informe o ID completo do monitor.");
  clearTimeout(timer);
  runId = id;
  current = null;
  localStorage.setItem("last-run", id);
  el("run-id").value = id;
  el("notice").hidden = true;
  void refresh(id);
}

function render(state) {
  current = state;
  el("tracking").hidden = false;
  el("status").textContent = labels[state.status] || state.status;
  el("stop").disabled = !active.has(state.status);
  const items = [];
  if (state.deployment) {
    for (const [name, value] of [
      ["Aplicação", state.deployment.service + " · " + state.deployment.environment],
      ["Deploy simulado", state.deployment.deployment_id],
      ["Commit", state.deployment.commit_sha],
      ["Saúde", labels[state.health]],
    ]) {
      const dt = document.createElement("dt");
      const dd = document.createElement("dd");
      dt.textContent = name;
      dd.textContent = value;
      items.push(dt, dd);
    }
  }
  el("deployment").replaceChildren(...items);
  el("notice").hidden = !state.pending;
  if (state.pending) {
    el("source").textContent = state.pending.draft_source === "qwen" ? "Resumo com Qwen" : "Mensagem padrão";
    el("message").textContent = state.pending.message;
    el("deadline").textContent = "Aprovação até " + new Date(state.pending.expires_at).toLocaleTimeString("pt-BR");
  }
  el("history").replaceChildren(...(state.history || []).map((row) => {
    const item = document.createElement("li");
    item.textContent = "p95 " + row.value + " ms · " + row.requests_per_minute + " req/min · " + labels[row.status];
    if (row.receipt_id) item.append(" · Comprovante simulado");
    if (row.delivery_status === "rejected") item.append(" · Alerta recusado");
    if (row.delivery_status === "expired") item.append(" · Aprovação expirada");
    return item;
  }));
}

async function refresh(id) {
  try {
    const state = await api("/runs/" + id);
    if (id !== runId) return;
    report(null);
    render(state);
    if (!active.has(state.status)) return;
  } catch (error) {
    if (id !== runId) return;
    report(error);
  }
  timer = setTimeout(() => void refresh(id), 1400);
}

el("connect").addEventListener("submit", async (event) => {
  event.preventDefault();
  try { await connect(el("token").value); report(null); }
  catch (error) { report(error); }
});
el("start").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  const mode = el("mode").value;
  attempt = attempt?.mode === mode ? attempt : { id: crypto.randomUUID(), mode };
  try {
    await api("/runs/" + attempt.id, "PUT", { mode });
    selectRun(attempt.id);
    attempt = null;
  } catch (error) { report(error); }
  finally { button.disabled = false; }
});
el("resume").addEventListener("submit", (event) => {
  event.preventDefault();
  try { selectRun(el("run-id").value.trim()); }
  catch (error) { report(error); }
});
el("stop").addEventListener("click", async () => {
  try { await api("/runs/" + runId, "DELETE"); }
  catch (error) { report(error); }
});

async function decide(decision) {
  if (deciding || !current?.pending) return;
  deciding = true;
  el("approve").disabled = el("reject").disabled = true;
  const { cycle, digest } = current.pending;
  try { await api("/runs/" + runId + "/decisions", "POST", { cycle, digest, decision }); }
  catch (error) { report(error); }
  finally {
    deciding = false;
    el("approve").disabled = el("reject").disabled = false;
  }
}
el("approve").addEventListener("click", () => void decide("approve"));
el("reject").addEventListener("click", () => void decide("reject"));
if (token) connect(token).catch(report);
