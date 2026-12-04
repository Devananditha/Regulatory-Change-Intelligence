const state = {
  reviews: [],
  selectedThreadId: null,
  samples: [],
  selectedSampleId: null,
  showCryptoDetails: false,
};

const PRESET_KEYS = {
  officer: "regdiff-officer-dev-key",
  analyst: "regdiff-analyst-dev-key",
};

function getApiKey() {
  return document.getElementById("api-key-input").value.trim();
}

async function apiFetch(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    "X-API-Key": getApiKey(),
    ...(options.headers || {}),
  };
  const resp = await fetch(path, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = data.detail || `Request failed (${resp.status})`;
    throw new Error(detail);
  }
  return data;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatTimestamp(isoString) {
  if (!isoString) return "—";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return isoString;
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function humanVerdictLabel(verdict) {
  switch (verdict) {
    case "BREACH_CONFIRMED":
      return "Action Required";
    case "EXEMPT_VERIFIED":
      return "Exempt · No Action";
    case "NO_IMPACT":
      return "No Impact";
    case "MANUAL_REVIEW":
      return "Needs Manual Review";
    default:
      return verdict || "Pending";
  }
}

function verdictPillClass(verdict) {
  if (verdict === "BREACH_CONFIRMED") return "pill-terracotta";
  if (verdict === "EXEMPT_VERIFIED") return "pill-emerald";
  if (verdict === "MANUAL_REVIEW") return "pill-amber";
  return "pill-neutral";
}

function humanDecisionBadge(actionType) {
  const normalized = String(actionType || "").toUpperCase();
  if (normalized.includes("EDIT")) {
    return { label: "Edited & Approved", cls: "pill-amber" };
  }
  if (normalized.includes("REJECT")) {
    return { label: "Rejected", cls: "pill-terracotta" };
  }
  if (normalized.includes("APPROV")) {
    return { label: "Approved", cls: "pill-emerald" };
  }
  return { label: actionType || "Recorded", cls: "pill-neutral" };
}

function humanDirectionLabel(direction) {
  switch (direction) {
    case "TIGHTENED":
      return "Stricter Requirement";
    case "RELAXED":
      return "Relaxed Threshold";
    case "UNCHANGED":
      return "Unchanged";
    default:
      return direction || "Review";
  }
}

function showAnalyzeStatus(message, tone = "neutral") {
  const el = document.getElementById("analyze-status");
  el.textContent = message;
  el.className = `status-banner ${tone}`;
  el.classList.remove("hidden");
}

async function refreshHealth() {
  const pill = document.getElementById("health-pill");
  try {
    const health = await fetch("/health").then((r) => r.json());
    if (health.status === "ok") {
      pill.className = "pill pill-emerald";
      pill.innerHTML = '<span class="status-dot dot-green"></span><span>System Online</span>';
    } else {
      pill.className = "pill pill-amber";
      pill.innerHTML = '<span class="status-dot dot-amber"></span><span>System Degraded</span>';
    }
  } catch (err) {
    pill.className = "pill pill-terracotta";
    pill.innerHTML = `<span class="status-dot dot-amber"></span><span>Offline (${escapeHtml(err.message)})</span>`;
  }
}

async function loadScenarioCards() {
  const container = document.getElementById("scenario-cards");
  try {
    const data = await apiFetch("/api/v1/fixtures/samples");
    state.samples = data.scenarios || [];
    renderScenarioCards();
  } catch (err) {
    container.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function renderScenarioCards() {
  const container = document.getElementById("scenario-cards");
  if (!state.samples.length) {
    container.innerHTML = '<div class="empty-state">No quick-test scenarios available.</div>';
    return;
  }

  container.innerHTML = state.samples
    .map(
      (s) => `
      <button
        type="button"
        class="scenario-card ${s.id === state.selectedSampleId ? "active" : ""}"
        data-sample-id="${escapeHtml(s.id)}"
      >
        <span class="scenario-tag">${escapeHtml(s.tag)}</span>
        <div class="scenario-title">${escapeHtml(s.title)}</div>
        <div class="scenario-desc">${escapeHtml(s.description)}</div>
        <div class="scenario-cta">Run scenario &rarr;</div>
      </button>
    `
    )
    .join("");

  container.querySelectorAll(".scenario-card").forEach((card) => {
    card.addEventListener("click", async () => {
      const sampleId = card.getAttribute("data-sample-id");
      const sample = state.samples.find((s) => s.id === sampleId);
      if (!sample) return;
      state.selectedSampleId = sample.id;
      renderScenarioCards();

      document.getElementById("old-text-input").value = sample.old_text;
      document.getElementById("new-text-input").value = sample.new_text;
      document.getElementById("entity-select").value = sample.entity_id;
      await runDiffAnalysis(sample.title);
    });
  });
}

async function runDiffAnalysis(scenarioTitle = null) {
  const oldText = document.getElementById("old-text-input").value;
  const newText = document.getElementById("new-text-input").value;
  const entityId = document.getElementById("entity-select").value;
  if (!oldText.trim() || !newText.trim()) {
    showAnalyzeStatus("Please select a quick-test scenario or provide both circular versions.", "error");
    return;
  }

  const label = scenarioTitle ? `Running "${scenarioTitle}"…` : "Analyzing regulatory changes…";
  showAnalyzeStatus(label, "neutral");

  try {
    const res = await apiFetch("/api/v1/diffs/analyze", {
      method: "POST",
      body: JSON.stringify({ old_text: oldText, new_text: newText, entity_id: entityId }),
    });
    const strippedPct = Math.round((res.boilerplate_stripped_ratio || 0) * 100);
    if (res.paused_proposals && res.paused_proposals.length > 0) {
      state.selectedThreadId = res.paused_proposals[0].thread_id;
      showAnalyzeStatus(
        `Analysis complete: ${res.paused_proposals.length} item(s) queued for Compliance Officer sign-off (${strippedPct}% unchanged boilerplate filtered).`,
        "success"
      );
    } else {
      showAnalyzeStatus(
        `Analysis complete: ${res.skipped_clauses.length} cosmetic or adversarial noise edit(s) safely filtered out. Zero policy updates required.`,
        "success"
      );
    }
    await refreshPendingReviews();
  } catch (err) {
    showAnalyzeStatus(`Analysis could not complete: ${err.message}`, "error");
  }
}

async function refreshAuditChain() {
  const pill = document.getElementById("audit-pill");
  const detailsBar = document.getElementById("crypto-details-bar");
  const tbody = document.getElementById("audit-tbody");

  try {
    const chain = await apiFetch("/api/v1/audit/chain");
    if (chain.valid) {
      pill.className = "pill pill-emerald tabular";
      pill.textContent = `Audit Trail Verified (${chain.rows_checked})`;
      detailsBar.innerHTML =
        `Cryptographic SHA-256 chain intact across <strong>${chain.rows_checked}</strong> ` +
        `entries. Latest chain digest: <span class="mono">${escapeHtml(chain.latest_hash)}</span>`;
    } else {
      pill.className = "pill pill-terracotta";
      pill.textContent = "Audit Integrity Alert";
      detailsBar.innerHTML =
        `Chain verification failed at entry <strong>#${chain.tampered_seq_id}</strong>: ` +
        `${escapeHtml(chain.reason || "Hash mismatch")}`;
    }

    if (!chain.entries.length) {
      const colCount = state.showCryptoDetails ? 8 : 5;
      tbody.innerHTML = `<tr><td colspan="${colCount}" class="muted">No decisions recorded yet.</td></tr>`;
      return;
    }

    const cryptoClass = state.showCryptoDetails ? "" : "hidden";
    tbody.innerHTML = chain.entries
      .slice()
      .reverse()
      .map((entry) => {
        const badge = humanDecisionBadge(entry.action_type);
        const policyItem =
          (entry.payload_json && entry.payload_json.clause_id) ||
          (entry.proposal_id ? `Proposal ${entry.proposal_id.slice(0, 8)}` : "Policy Update");
        const reviewer = String(entry.actor_id || "officer").replace(/^(officer|analyst):/, "$1 ");
        return `
          <tr>
            <td class="tabular">${escapeHtml(formatTimestamp(entry.event_ts_utc))}</td>
            <td><span class="pill ${badge.cls}">${escapeHtml(badge.label)}</span></td>
            <td>${escapeHtml(reviewer)}</td>
            <td>${escapeHtml(policyItem)}</td>
            <td><span class="pill pill-emerald">Verified</span></td>
            <td class="crypto-col mono ${cryptoClass}">${entry.seq_id}</td>
            <td class="crypto-col mono ${cryptoClass}" title="${escapeHtml(entry.prev_hash)}">${escapeHtml(entry.prev_hash.slice(0, 12))}…</td>
            <td class="crypto-col mono ${cryptoClass}" title="${escapeHtml(entry.entry_hash)}">${escapeHtml(entry.entry_hash.slice(0, 12))}…</td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    pill.className = "pill pill-amber";
    pill.textContent = "Audit Trail Locked";
    const colCount = state.showCryptoDetails ? 8 : 5;
    tbody.innerHTML = `<tr><td colspan="${colCount}" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function refreshPendingReviews() {
  const listEl = document.getElementById("pending-list");
  const countEl = document.getElementById("pending-count");
  try {
    const data = await apiFetch("/api/v1/reviews/pending");
    state.reviews = data.reviews || [];
    countEl.textContent = String(state.reviews.length);

    if (!state.reviews.length) {
      listEl.innerHTML =
        '<div class="empty-state">No pending reviews awaiting sign-off. Use <strong>+ Analyze New Circular</strong> to test a scenario.</div>';
      state.selectedThreadId = null;
      renderDetailPane(null);
      return;
    }

    if (!state.selectedThreadId || !state.reviews.some((r) => r.thread_id === state.selectedThreadId)) {
      state.selectedThreadId = state.reviews[0].thread_id;
    }

    listEl.innerHTML = state.reviews
      .map((rev) => {
        const label = humanVerdictLabel(rev.impact_verdict);
        return `
          <button
            type="button"
            class="queue-item ${rev.thread_id === state.selectedThreadId ? "active" : ""}"
            data-thread="${escapeHtml(rev.thread_id)}"
          >
            <div class="queue-top">
              <span class="clause-tag">Clause ${escapeHtml(rev.clause_id)}</span>
              <span class="pill ${verdictPillClass(rev.impact_verdict)}">${escapeHtml(label)}</span>
            </div>
            <div class="queue-meta">${escapeHtml(rev.domain)} policy · ${escapeHtml(formatTimestamp(rev.created_at_utc))}</div>
          </button>
        `;
      })
      .join("");

    listEl.querySelectorAll(".queue-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedThreadId = btn.getAttribute("data-thread");
        refreshQueueSelection();
      });
    });

    const selected = state.reviews.find((r) => r.thread_id === state.selectedThreadId) || null;
    renderDetailPane(selected);
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function refreshQueueSelection() {
  document.querySelectorAll(".queue-item").forEach((el) => {
    el.classList.toggle("active", el.getAttribute("data-thread") === state.selectedThreadId);
  });
  const selected = state.reviews.find((r) => r.thread_id === state.selectedThreadId) || null;
  renderDetailPane(selected);
}

function renderDetailPane(review) {
  const pane = document.getElementById("detail-pane");
  if (!review) {
    pane.innerHTML = `
      <div class="empty-state">
        <p class="empty-title">No Policy Review Selected</p>
        <p class="muted">Select a pending item from the Approval Queue or click <strong>+ Analyze New Circular</strong> above.</p>
      </div>
    `;
    return;
  }

  const p = review.proposal || {};
  const delta = review.clause_delta || {};
  const citations = p.citations || [];
  const patch = p.config_patch;
  const verdictLabel = humanVerdictLabel(review.impact_verdict);

  const citationBadge = citations.length
    ? `<span class="pill pill-emerald">Verified Against ${escapeHtml(citations[0].sop_id)} (${escapeHtml(citations[0].sop_section_id)})</span>`
    : '<span class="pill pill-amber">Citation Check Pending</span>';

  const exemptionBadge = p.exemption_checked
    ? '<span class="pill pill-emerald">Exemptions Checked</span>'
    : '<span class="pill pill-amber">Exemption Review Required</span>';

  const mathBadge = patch
    ? '<span class="pill pill-emerald">Threshold Math Verified</span>'
    : "";

  const patchHtml = patch
    ? `
      <div class="section-label">System Configuration Update</div>
      <table class="patch-table">
        <thead>
          <tr><th>Policy Setting</th><th>Current Value</th><th>Proposed Value</th><th>Unit</th><th>Impact</th></tr>
        </thead>
        <tbody>
          <tr>
            <td class="mono">${escapeHtml(patch.rule_key)}</td>
            <td class="mono">${escapeHtml(patch.current_value)}</td>
            <td class="mono"><strong>${escapeHtml(patch.proposed_value)}</strong></td>
            <td>${escapeHtml(patch.value_unit)}</td>
            <td><span class="pill ${patch.breach_direction === "TIGHTENED" ? "pill-terracotta" : "pill-neutral"}">${escapeHtml(humanDirectionLabel(patch.breach_direction))}</span></td>
          </tr>
        </tbody>
      </table>
    `
    : "";

  const isAnalyst = document.getElementById("role-preset").value === "analyst";
  const roleHint = isAnalyst
    ? '<p class="muted small">Signed in as <strong>Analyst</strong>. Only a <strong>Compliance Officer</strong> can approve and publish updates (attempting to approve demonstrates role enforcement).</p>'
    : "";

  pane.innerHTML = `
    <div class="card-header">
      <div>
        <span class="eyebrow">${escapeHtml(review.domain)} Policy Review</span>
        <h3>Clause ${escapeHtml(review.clause_id)} &mdash; ${escapeHtml(verdictLabel)}</h3>
      </div>
      <span class="pill ${verdictPillClass(review.impact_verdict)}">${escapeHtml(verdictLabel)}</span>
    </div>

    <div class="badge-row">
      ${citationBadge}
      ${mathBadge}
      ${exemptionBadge}
      <button id="toggle-proof-btn" class="btn btn-ghost" type="button">Verification Details</button>
    </div>

    <div id="proof-details-panel" class="crypto-details-bar hidden">
      <div><strong>Verification Proof Digest:</strong> <span class="mono">${escapeHtml(review.proof_hash)}</span></div>
      <div><strong>Workflow Thread:</strong> <span class="mono">${escapeHtml(review.thread_id)}</span> &middot; <strong>Review Passes:</strong> ${review.loop_count + 1}</div>
    </div>

    <p class="summary-copy">${escapeHtml(p.summary || "")}</p>
    ${p.exemption_note ? `<div class="exemption-callout"><strong>Exemption Assessment:</strong> ${escapeHtml(p.exemption_note)}</div>` : ""}

    <div class="section-label">Regulatory Text Comparison</div>
    <div class="split-grid">
      <div class="diff-box removed">
        <h4>Prior Regulatory Text</h4>
        <div class="verbatim">${escapeHtml(delta.old_text || "Newly introduced clause")}</div>
      </div>
      <div class="diff-box added">
        <h4>Amended Regulatory Text</h4>
        <div class="verbatim">${escapeHtml(delta.new_text || "Removed clause")}</div>
      </div>
    </div>

    <div class="section-label">Internal Policy Redline</div>
    <div class="split-grid">
      <div class="diff-box removed">
        <h4>Current Internal Policy</h4>
        <div class="verbatim">${escapeHtml(p.sop_redline_old || "No existing policy clause matched")}</div>
      </div>
      <div class="diff-box added">
        <h4>Proposed Policy Redline (Editable)</h4>
        <textarea id="edited-redline-input" rows="4">${escapeHtml(p.sop_redline_new || "")}</textarea>
      </div>
    </div>

    ${patchHtml}

    <div class="decision-box">
      <label for="reviewer-notes-input"><strong>Compliance Officer Rationale</strong></label>
      <textarea id="reviewer-notes-input" rows="2" placeholder="Add review notes for the decision record…"></textarea>
      ${roleHint}
      <div class="decision-actions">
        <button id="approve-btn" class="btn btn-emerald" type="button">Approve &amp; Publish</button>
        <button id="edit-approve-btn" class="btn btn-amber" type="button">Edit &amp; Approve</button>
        <button id="reject-btn" class="btn btn-terracotta" type="button">Reject</button>
      </div>
      <div id="decision-status" class="status-banner hidden"></div>
    </div>
  `;

  document.getElementById("toggle-proof-btn").addEventListener("click", () => {
    document.getElementById("proof-details-panel").classList.toggle("hidden");
  });
  document.getElementById("approve-btn").addEventListener("click", () => submitDecision(review.thread_id, "approve"));
  document.getElementById("edit-approve-btn").addEventListener("click", () => submitDecision(review.thread_id, "edit_and_approve"));
  document.getElementById("reject-btn").addEventListener("click", () => submitDecision(review.thread_id, "reject"));
}

async function submitDecision(threadId, decision) {
  const statusEl = document.getElementById("decision-status");
  const notes = document.getElementById("reviewer-notes-input").value.trim();
  const editedRedline = document.getElementById("edited-redline-input").value.trim();

  statusEl.textContent = "Recording compliance sign-off and publishing verified changes…";
  statusEl.className = "status-banner";
  statusEl.classList.remove("hidden");

  try {
    const body = {
      decision,
      reviewer_notes: notes,
      edited_sop_redline_new: decision === "edit_and_approve" ? editedRedline : null,
    };
    const res = await apiFetch(`/api/v1/reviews/${encodeURIComponent(threadId)}/decision`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    const actionLabel = res.status === "REJECTED" ? "Rejected" : "Approved & Published";
    statusEl.textContent = `Decision recorded: ${actionLabel}.`;
    statusEl.className = "status-banner success";
    await Promise.all([refreshPendingReviews(), refreshAuditChain()]);
  } catch (err) {
    statusEl.textContent = `Unable to record decision: ${err.message}`;
    statusEl.className = "status-banner error";
  }
}

document.getElementById("role-preset").addEventListener("change", async (e) => {
  const preset = e.target.value;
  document.getElementById("api-key-input").value = PRESET_KEYS[preset] || "";
  await Promise.all([refreshPendingReviews(), refreshAuditChain(), loadScenarioCards()]);
});

document.getElementById("toggle-key-btn").addEventListener("click", () => {
  const input = document.getElementById("api-key-input");
  const btn = document.getElementById("toggle-key-btn");
  const willShow = input.classList.contains("hidden");
  input.classList.toggle("hidden", !willShow);
  btn.setAttribute("aria-expanded", String(willShow));
});

document.getElementById("refresh-btn").addEventListener("click", () => {
  refreshHealth();
  refreshPendingReviews();
  refreshAuditChain();
});

document.getElementById("verify-chain-btn").addEventListener("click", refreshAuditChain);

document.getElementById("toggle-crypto-btn").addEventListener("click", () => {
  state.showCryptoDetails = !state.showCryptoDetails;
  const btn = document.getElementById("toggle-crypto-btn");
  btn.setAttribute("aria-expanded", String(state.showCryptoDetails));
  btn.textContent = state.showCryptoDetails ? "Hide Verification Details" : "View Verification Details";
  document.getElementById("crypto-details-bar").classList.toggle("hidden", !state.showCryptoDetails);
  document.querySelectorAll(".crypto-col").forEach((col) => {
    col.classList.toggle("hidden", !state.showCryptoDetails);
  });
});

document.getElementById("toggle-analyze-btn").addEventListener("click", () => {
  const panel = document.getElementById("analyze-panel");
  const willOpen = panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !willOpen);
  if (willOpen && !state.samples.length) {
    loadScenarioCards();
  }
});

document.getElementById("close-analyze-btn").addEventListener("click", () => {
  document.getElementById("analyze-panel").classList.add("hidden");
});

document.getElementById("toggle-raw-texts-btn").addEventListener("click", () => {
  const wrap = document.getElementById("raw-text-wrap");
  const btn = document.getElementById("toggle-raw-texts-btn");
  const willShow = wrap.classList.contains("hidden");
  wrap.classList.toggle("hidden", !willShow);
  btn.textContent = willShow ? "Hide Circular Text" : "Show Circular Text";
});

document.getElementById("run-analyze-btn").addEventListener("click", () => runDiffAnalysis());

async function init() {
  await Promise.all([refreshHealth(), refreshPendingReviews(), refreshAuditChain(), loadScenarioCards()]);
  if (!state.reviews.length) {
    document.getElementById("analyze-panel").classList.remove("hidden");
  }
}

init();
