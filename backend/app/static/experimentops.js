const state = { token: "", role: "", experiments: [], alerts: [], evaluations: [], selected: null };
const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function headers(extra = {}) {
  return { Authorization: `Bearer ${state.token}`, ...extra };
}

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: headers(options.headers || {}) });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.message || `请求失败 (${response.status})`);
  }
  return response.json();
}

function toast(message) {
  $("toast").textContent = message;
  $("toast").classList.add("visible");
  setTimeout(() => $("toast").classList.remove("visible"), 2400);
}

function percent(value) {
  return `${(value * 100).toFixed(1)}%`;
}

async function login(role, password) {
  const response = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: `${role}@demo.local`, password }),
  });
  if (!response.ok) throw new Error("账号或密码不正确");
  const token = await response.json();
  state.token = token.access_token;
  const user = await api("/api/v1/auth/me");
  state.role = user.role;
  $("session-role").textContent = `${user.display_name} · ${user.role}`;
  $("logout-button").hidden = false;
  $("login-view").hidden = true;
  $("workspace").hidden = false;
  await loadOverview();
}

async function loadOverview() {
  [state.experiments, state.alerts, state.evaluations] = await Promise.all([
    api("/api/v1/experiments"),
    api("/api/v1/alerts"),
    api("/api/v1/evaluations"),
  ]);
  renderExperiments();
  renderEvaluation();
}

function renderEvaluation() {
  const panel = $("evaluation-list");
  const evaluation = state.evaluations[0];
  if (!evaluation) {
    panel.innerHTML = '<p class="muted">暂无评测结果。</p>';
    return;
  }
  const rows = Object.entries(evaluation.metrics).map(([name, metric]) => `
    <div class="evaluation-row"><span>${escapeHtml(name)}</span><span>${percent(metric.success_rate)}</span><span>${metric.average_cost.toFixed(2)} cost</span></div>`).join("");
  panel.innerHTML = `${rows}<p class="evaluation-claim">${escapeHtml(evaluation.superiority_claim)}</p>`;
}

function renderExperiments() {
  const list = $("experiment-list");
  list.replaceChildren();
  state.experiments.forEach((experiment) => {
    const alert = state.alerts.find((item) => item.experiment_id === experiment.id);
    const button = document.createElement("button");
    button.className = `experiment-card${state.selected?.alert_id === alert?.id ? " active" : ""}`;
    const neutral = Math.abs(experiment.relative_change) < .05;
    button.innerHTML = `
      <header><h3>${escapeHtml(experiment.name)}</h3><span class="severity">${escapeHtml(alert?.severity || "—")}</span></header>
      <div class="metric-delta ${neutral ? "neutral" : ""}">${percent(experiment.relative_change)}</div>
      <div class="metric-caption">A ${percent(experiment.control_rate)} → B ${percent(experiment.treatment_rate)}</div>`;
    button.addEventListener("click", () => startInvestigation(alert));
    list.appendChild(button);
  });
}

async function startInvestigation(alert) {
  if (state.role === "operator") {
    toast("运营角色为只读权限，请切换分析师发起调查");
    return;
  }
  $("investigation-title").textContent = "Agent 正在组织调查证据…";
  try {
    const detail = await api(`/api/v1/alerts/${alert.id}/investigations`, {
      method: "POST",
      headers: { "Idempotency-Key": `console-${alert.id}-${Date.now()}` },
    });
    state.selected = detail;
    renderExperiments();
    renderInvestigation(detail);
    await readTrace(detail.id, 0);
  } catch (error) {
    toast(error.message);
  }
}

function renderInvestigation(detail) {
  state.selected = detail;
  $("investigation-empty").hidden = true;
  $("investigation-content").hidden = false;
  $("investigation-title").textContent = `调查 ${detail.id.slice(-8)}`;
  $("budget-value").textContent = detail.budget_remaining.toFixed(2);
  $("diagnosis-summary").innerHTML = `
    <strong>${escapeHtml(detail.root_cause || "正在形成假设")}</strong>
    <span>置信度 ${percent(detail.confidence)} · ${escapeHtml(detail.summary)}</span>`;
  const trace = $("investigation-trace");
  trace.replaceChildren();
  detail.steps.forEach((step, index) => {
    const previous = detail.steps[index - 1];
    const parallel = previous && previous.batch_id === step.batch_id;
    const item = document.createElement("li");
    item.className = `trace-step${parallel ? " parallel" : ""}`;
    item.innerHTML = `
      <div class="trace-meta"><span>${escapeHtml(step.phase)} / ${escapeHtml(step.batch_id)}</span><span>-${step.cost.toFixed(2)}</span></div>
      <h4>${escapeHtml(step.action)}</h4><p>${escapeHtml(step.observation)}</p>`;
    trace.appendChild(item);
  });
  const evidence = $("evidence-list");
  evidence.replaceChildren();
  detail.evidence.forEach((entry) => {
    const item = document.createElement("article");
    item.className = "evidence-item";
    item.innerHTML = `<b>${escapeHtml(entry.evidence_type)}</b><p>${escapeHtml(entry.summary)}</p>`;
    evidence.appendChild(item);
  });
  $("memory-count").textContent = `召回历史记忆 ${detail.recalled_memory_ids.length} 条`;
  renderApproval(detail);
}

function renderApproval(detail) {
  const panel = $("approval-content");
  if (!detail.approval) {
    panel.innerHTML = `<div class="status-block"><strong>无需高风险处置</strong><p class="muted">本次调查以只读诊断结束，未执行暂停或回滚。</p></div>`;
    return;
  }
  if (detail.approval.status === "pending") {
    const disabled = state.role !== "approver";
    panel.innerHTML = `<div class="approval-card">
      <p class="section-code">PENDING HUMAN DECISION</p>
      <div class="action-name">${escapeHtml(detail.approval.action)}</div>
      <p class="muted">证据已达到处置阈值。动作只会发送到合成实验网关。</p>
      <div class="approval-actions">
        <button id="approve-action" class="approve-button" ${disabled ? "disabled" : ""}>批准并验证</button>
        <button id="reject-action" class="reject-button" ${disabled ? "disabled" : ""}>拒绝</button>
      </div>${disabled ? '<p class="muted">请使用审批人账号完成决策。</p>' : ""}</div>`;
    if (!disabled) {
      $("approve-action").addEventListener("click", () => decide("approved"));
      $("reject-action").addEventListener("click", () => decide("rejected"));
    }
    return;
  }
  panel.innerHTML = `<div class="status-block"><strong>${escapeHtml(detail.approval.status)}</strong>
    <p>${escapeHtml(detail.approval.action)}</p><p class="muted">执行：${detail.action_executed ? "已执行" : "未执行"}<br>恢复验证：${detail.recovery_verified ? "通过" : "未通过"}</p></div>`;
}

async function decide(decision) {
  try {
    const detail = await api(`/api/v1/approvals/${state.selected.approval.id}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": `console-${state.selected.approval.id}-${decision}` },
      body: JSON.stringify({ decision, expected_version: state.selected.version, comment: "Console decision" }),
    });
    renderInvestigation(detail);
    toast(decision === "approved" ? "处置已执行，恢复验证完成" : "处置已拒绝");
  } catch (error) { toast(error.message); }
}

async function readTrace(investigationId, lastEventId) {
  const response = await fetch(`/api/v1/investigations/${investigationId}/events`, {
    headers: headers({ "Last-Event-ID": String(lastEventId) }),
  });
  if (!response.ok) return;
  const text = await response.text();
  const ids = [...text.matchAll(/^id: (\d+)$/gm)].map((match) => Number(match[1]));
  if (ids.length) sessionStorage.setItem(`trace:${investigationId}`, String(ids.at(-1)));
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try { await login($("login-role").value, $("login-password").value); }
  catch (error) { $("login-error").textContent = error.message; }
});
$("refresh-button").addEventListener("click", () => loadOverview().catch((error) => toast(error.message)));
$("logout-button").addEventListener("click", () => window.location.reload());
