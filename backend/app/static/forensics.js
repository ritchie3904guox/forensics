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
    const cursor = Number(sessionStorage.getItem(`trace:${detail.id}`) || 0);
    await readTrace(detail.id, cursor);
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
  $("lifecycle-state").textContent = `${detail.status} / ${detail.reasoning_phase}`;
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
  renderProvenance(detail);
  $("memory-count").textContent = `召回历史记忆 ${detail.recalled_memory_ids.length} 条`;
  renderApproval(detail);
}

function renderProvenance(detail) {
  const hypotheses = $("hypothesis-list");
  hypotheses.replaceChildren();
  (detail.hypotheses || []).forEach((entry) => {
    const item = document.createElement("div");
    item.className = "hypothesis-chip";
    item.innerHTML = `<b>${escapeHtml(entry.status)}</b> ${escapeHtml(entry.statement)}`;
    hypotheses.appendChild(item);
  });

  const models = $("model-decision-list");
  models.replaceChildren();
  (detail.model_decisions || []).forEach((entry) => {
    const item = document.createElement("div");
    item.className = "provenance-item";
    item.innerHTML = `<b>${escapeHtml(entry.decision_type)}</b><small>${escapeHtml(entry.provider || "runtime")} / ${escapeHtml(entry.model || detail.policy_used)} / ${escapeHtml(entry.trace_id || "no-trace")}</small>${escapeHtml(entry.reason_summary)}`;
    models.appendChild(item);
  });

  const facts = $("tool-fact-list");
  facts.replaceChildren();
  (detail.evidence || []).filter((entry) => entry.source_type === "tool").forEach((entry) => {
    const item = document.createElement("div");
    item.className = "provenance-item";
    item.innerHTML = `<b>${escapeHtml(entry.action_name)}</b><small>${escapeHtml(entry.evidence_type)} / ${escapeHtml(entry.id)}</small>${escapeHtml(entry.observation || entry.summary)}`;
    facts.appendChild(item);
  });

  const memories = $("memory-list");
  memories.replaceChildren();
  (detail.recalled_memory_ids || []).forEach((memoryId) => {
    const item = document.createElement("div");
    item.className = "provenance-item";
    item.textContent = memoryId;
    memories.appendChild(item);
  });

  const runbooks = $("runbook-list");
  runbooks.replaceChildren();
  (detail.evidence || []).filter((entry) => entry.evidence_type === "runbook").flatMap((entry) => entry.payload.items || []).forEach((entry) => {
    const item = document.createElement("div");
    item.className = "provenance-item";
    item.innerHTML = `<b>${escapeHtml(entry.title)}</b><small>${escapeHtml(entry.version)} / ${escapeHtml((entry.citations || []).join(", "))}</small>`;
    runbooks.appendChild(item);
  });
  runbooks.dataset.knowledgeVersions = (detail.knowledge_versions || []).join(",");
}

function renderApproval(detail) {
  const panel = $("approval-content");
  if (["pending", "running", "verifying"].includes(detail.status)) {
    panel.innerHTML = `<div class="status-block"><strong>${escapeHtml(detail.status)}</strong><p class="muted">The worker is advancing the governed lifecycle. No action can bypass the safety gate.</p></div>`;
    return;
  }
  if (detail.status === "needs_human") {
    panel.innerHTML = `<div class="approval-card"><p class="section-code">NEEDS HUMAN</p><p>${escapeHtml(detail.needs_human_reason || detail.summary)}</p></div>`;
    return;
  }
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
  let cursor = lastEventId;
  for (let reconnect = 0; reconnect < 5 && state.selected?.id === investigationId; reconnect += 1) {
    try {
      const response = await fetch(`/api/v1/investigations/${investigationId}/events`, {
        headers: headers({ "Last-Event-ID": String(cursor) }),
      });
      if (!response.ok || !response.body) return;
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        const blocks = buffer.split("\n\n");
        buffer = blocks.pop() || "";
        for (const block of blocks) {
          const id = Number(block.match(/^id: (\d+)$/m)?.[1] || 0);
          if (id > cursor) {
            cursor = id;
            sessionStorage.setItem(`trace:${investigationId}`, String(cursor));
            const detail = await api(`/api/v1/investigations/${investigationId}`);
            renderInvestigation(detail);
          }
        }
        if (done) break;
      }
      const detail = await api(`/api/v1/investigations/${investigationId}`);
      renderInvestigation(detail);
      if (["awaiting_approval", "needs_human", "completed", "failed"].includes(detail.status)) return;
    } catch (error) {
      if (reconnect === 4) toast(error.message);
    }
    await new Promise((resolve) => setTimeout(resolve, 500 * (reconnect + 1)));
  }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try { await login($("login-role").value, $("login-password").value); }
  catch (error) { $("login-error").textContent = error.message; }
});
$("refresh-button").addEventListener("click", () => loadOverview().catch((error) => toast(error.message)));
$("logout-button").addEventListener("click", () => window.location.reload());
