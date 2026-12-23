import { Dag2DRenderer } from "./dag2d.js";
import { bindLightboxClicks, esc, intentBadgesHtml, renderFrameStrip, renderNodeInspector } from "./inspector.js";
import { ValidationLabUI } from "./validationLab.js";

const state = {
  dag: { nodes: [], edges: [] },
  candidates: [],
  drafts: [],
  cost_today: { total_cost_usd: 0, collect_items: 0, llm_calls: 0, breakdown: {} },
  env_status: {},
  workflow_config: {},
  latest_query_plan: null,
  gemini_models: [],
  commerce_launchpad: [],
  datalabResult: null,
  platformIntel: null,
  intelVerdictFilter: "all",
  research_jobs: [],
  runs: [],
  logs: [],
  selectedNodeId: "viral_filter",
  selectedTaggerMode: "auto",
  selectedGeminiModel: "gemini-3.5-flash-lite",
  canvasMode: "2d",
  candidateFilter: "all",
  candidateSearch: "",
  draftStoreFilter: "all",
};

const edgesSvg = document.getElementById("dag2dEdges");
const nodesEl = document.getElementById("dag2dNodes");
const inspectorPane = document.getElementById("inspectorPane");

const dag2d = new Dag2DRenderer(edgesSvg, nodesEl, selectNode);
const vlab = new ValidationLabUI(
  document.getElementById("stageValidationLab"),
  (m) => toast(m),
  () => ({ hasKey: !!state.env_status?.gemini_key, model: state.selectedGeminiModel })
);

function toast(msg) {
  const stack = document.getElementById("toastStack");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function openLightbox(src, caption) {
  document.getElementById("lightboxImg").src = src;
  document.getElementById("lightboxTitle").textContent = caption || "프레임 상세";
  document.getElementById("lightboxModal").hidden = false;
}

document.getElementById("btnCloseLightbox").addEventListener("click", () => {
  document.getElementById("lightboxModal").hidden = true;
});
document.getElementById("lightboxModal").addEventListener("click", (e) => {
  if (e.target.id === "lightboxModal") document.getElementById("lightboxModal").hidden = true;
});

function selectNode(nodeId) {
  state.selectedNodeId = nodeId;
  renderDag();
  renderInspector();
}

function renderHeader() {
  const backend = state.storage_backend === "mongodb" ? "MongoDB 연결됨" : "SQLite 로컬 저장소";
  document.getElementById("storageBadge").textContent = backend;
  document.getElementById("costBadge").textContent = `오늘 비용 $${Number(state.cost_today?.total_cost_usd || 0).toFixed(4)}`;
  document.getElementById("cntCandidates").textContent = String(state.candidates.length);
  document.getElementById("cntDrafts").textContent = String(state.drafts.length);
}

function renderDag() {
  if (state.canvasMode === "2d") {
    dag2d.render(state.dag.nodes, state.dag.edges, state.selectedNodeId);
  }
}

const inspectorActions = {
  openLightbox,
  notify: toast,
  async augmentQueries(lines, useLlm) {
    const res = await fetch("/api/queries/augment", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_queries: lines,
        include_channels: true,
        use_llm: useLlm,
        gemini_model: state.selectedGeminiModel,
      }),
    });
    if (!res.ok) return toast("쿼리 증강 실패");
    state.latest_query_plan = await res.json();
    toast(`쿼리 ${state.latest_query_plan.queries.length}개로 증강 완료`);
    renderInspector();
  },
  async runPipeline(mode, extra = {}) {
    await triggerRun(mode, extra);
  },
  async setDecision(key, decision) {
    await updateDecision(key, decision);
  },
  async importMuseJson(rawText) {
    if (!rawText) return toast("가져올 JSON을 붙여넣어 주세요.");
    let parsed;
    try {
      const obj = JSON.parse(rawText);
      parsed = Array.isArray(obj) ? { items: obj } : obj;
    } catch {
      return toast("JSON 형식이 올바르지 않습니다.");
    }
    const res = await fetch("/api/instagram/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return toast(err.detail || "Meta Muse 릴스 가져오기 실패");
    }
    const data = await res.json();
    toast(`인스타 릴스 가져오기 완료 (신규 ${data.imported}건 / 갱신 ${data.updated}건)`);
    await fetchState();
  },
  async importCommerceJson(rawText) {
    if (!rawText) return toast("가져올 커머스 상품 JSON을 붙여넣어 주세요.");
    let parsed;
    try {
      const obj = JSON.parse(rawText);
      parsed = Array.isArray(obj) ? { items: obj } : obj;
    } catch {
      return toast("JSON 형식이 올바르지 않습니다.");
    }
    const res = await fetch("/api/commerce/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return toast(err.detail || "커머스 상품 가져오기 실패");
    }
    const data = await res.json();
    toast(`커머스 시그널 유입 완료 (신규 ${data.imported}건 / 갱신 ${data.updated}건)`);
    await fetchState();
  },
  async loadDatalab() {
    const res = await fetch("/api/commerce/datalab?ages=20,30,40");
    if (!res.ok) return toast("Naver DataLab 조회 실패");
    state.datalabResult = await res.json();
    toast(
      state.datalabResult.status === "ok"
        ? "네이버 DataLab 클릭 지수 조회 완료"
        : "DataLab API 키 미설정 (무료 발급 후 .env 설정 가능)"
    );
    renderInspector();
  },
  async startDeepResearch(topic, agentId) {
    const res = await fetch("/api/research/deep", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic, agent_id: agentId }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return toast(err.detail || "Deep Research 실행 실패");
    }
    const job = await res.json();
    toast(`Deep Research 시작됨: ${job.topic} (~$${Number(job.estimated_cost_usd || 0).toFixed(2)})`);
    await fetchState();
  },
  async pollDeepResearch(interactionId) {
    const res = await fetch(`/api/research/deep/${encodeURIComponent(interactionId)}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return toast(err.detail || "상태 조회 실패");
    }
    const job = await res.json();
    toast(`리서치 상태: ${job.status}`);
    await fetchState();
  },
  async cancelDeepResearch(interactionId) {
    const res = await fetch(`/api/research/deep/${encodeURIComponent(interactionId)}/cancel`, { method: "POST" });
    if (!res.ok) return toast("리서치 취소 실패");
    toast("Deep Research 작업을 취소했습니다.");
    await fetchState();
  },
};

function renderInspector() {
  renderNodeInspector(inspectorPane, state.selectedNodeId, state, inspectorActions);
}

function renderLogs() {
  const body = document.getElementById("logBody");
  const lines = (state.logs || []).slice(-40);
  body.innerHTML = lines
    .map((l) => {
      const t = (l.ts || "").slice(11, 19);
      const cls = l.level === "error" ? "log-error" : l.level === "warn" ? "log-warn" : "";
      return `<div class="log-line ${cls}"><span class="log-time">${esc(t)}</span><span class="log-node">[${esc(l.node_id)}]</span><span>${esc(l.message)}</span></div>`;
    })
    .join("");
  body.scrollTop = body.scrollHeight;
}

function renderCandidates() {
  const grid = document.getElementById("candidateGrid");
  const q = state.candidateSearch.trim().toLowerCase();
  const f = state.candidateFilter;

  const list = state.candidates.filter((c) => {
    if (f === "intent" && !(c.video.passed_filter && !c.video.agency_blocked)) return false;
    if (f === "captured" && !(c.capture && c.capture.frames?.length)) return false;
    if (f === "physical" && !(c.extraction && c.extraction.is_physical_product)) return false;
    if (f === "commerce" && c.video.platform !== "commerce") return false;
    if (f === "search" && !["keyword_search", "trend_search"].includes(c.video.stream)) return false;
    if (f === "blocked" && !c.video.agency_blocked) return false;
    if (f === "approved" && c.decision !== "approved") return false;
    if (q) {
      const hay = `${c.video.title} ${c.video.author} ${c.video.matched_query} ${(c.extraction?.keywords_ko || []).join(" ")} ${(c.extraction?.keywords_en || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!list.length) {
    grid.innerHTML = `<div class="hint-note">조건에 맞는 영상/상품 후보가 없습니다.</div>`;
    return;
  }

  grid.innerHTML = list
    .map((c) => {
      const v = c.video;
      const e = c.extraction;
      const m = c.market;
      const decLabel = { pending: "검토 대기", approved: "승인됨", hold: "보류", rejected: "탈락" }[c.decision] || c.decision;
      const decCls = c.decision === "approved" ? "tag-ok" : c.decision === "hold" ? "tag-warn" : c.decision === "rejected" ? "tag-risk" : "";
      const isCommerce = v.platform === "commerce";
      return `
        <article class="cand-card">
          <div class="cand-header">
            <div>
              <div class="mini-meta" style="margin-bottom:4px;">
                <span class="tag ${isCommerce ? "tag-ok" : ""}">${esc(v.platform.toUpperCase())}</span>
                <span class="tag ${["keyword_search", "trend_search", "commerce_import"].includes(v.stream) ? "tag-ko" : ""}">${esc(v.stream)}</span>
                <span class="tag ${decCls}">${esc(decLabel)}</span>
              </div>
              <a class="cand-title" href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.title || v.item_id)} ↗</a>
              <div class="mini-meta" style="margin-top:3px;">
                <span>@${esc(v.author)}</span>
                ${v.channel_subs > 0 ? `<span>구독 ${Number(v.channel_subs).toLocaleString()}</span>` : ""}
                ${!isCommerce ? `<span>조회 ${Number(v.views || 0).toLocaleString()}</span>` : ""}
                ${!isCommerce ? `<span>${Math.round(v.velocity_per_hr || 0).toLocaleString()}/h</span>` : ""}
                ${!isCommerce ? `<span>참여 ${(Number(v.engagement_rate || 0) * 100).toFixed(2)}%</span>` : ""}
              </div>
              <div class="tag-row" style="margin-top:5px;">
                ${intentBadgesHtml(v)}
              </div>
            </div>
          </div>

          ${
            isCommerce
              ? `<div class="hint-note" style="font-size:11.5px;">커머스 시그널 직수집 항목 (${esc(v.author)}) — ${esc(v.description)}</div>`
              : v.embed_url
                ? `<div class="embed-wrap"><iframe src="${esc(v.embed_url)}" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen loading="lazy"></iframe></div>`
                : `<a class="btn btn-ghost btn-sm" href="${esc(v.url)}" target="_blank" rel="noopener">원본 페이지에서 재생 ↗</a>`
          }

          ${
            isCommerce
              ? ""
              : c.capture?.frames?.length
                ? renderFrameStrip(c.capture, openLightbox)
                : `<div class="hint-note">${v.agency_blocked ? "대형 채널/기획사 차단 항목 (캡처 생략)" : "캡처 프레임 없음 (상위 필터 통과 시 자동 추출)"}</div>`
          }

          ${
            v.commerce_links?.length
              ? `<div style="font-size:11px;color:var(--ink-secondary);">구매/프로필 링크: ${v.commerce_links.map((u) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u.slice(0, 46))} ↗</a>`).join(" · ")}</div>`
              : ""
          }
          ${
            v.buyer_comment_samples?.length
              ? `<div class="hint-note" style="font-size:11px;"><strong>구매 의도 댓글:</strong> ${v.buyer_comment_samples.slice(0, 2).map(esc).join(" / ")}</div>`
              : ""
          }

          ${
            e
              ? `
            <div style="font-size:12px;">
              <strong>${e.is_physical_product ? "실물 상품 후보" : "비실물/유머 콘텐츠"}</strong> ·
              훅: ${esc(e.hook_type)} · 2030 적합도 ${e.target_fit_2030}/5
              <div style="color:var(--ink-secondary);margin-top:2px;">${esc(e.why_viral_one_line)}</div>
              <div class="tag-row">
                ${(e.keywords_ko || []).map((k) => `<span class="tag tag-ko">${esc(k)}</span>`).join("")}
                ${(e.keywords_en || []).map((k) => `<span class="tag tag-en">${esc(k)}</span>`).join("")}
              </div>
            </div>`
              : ""
          }

          ${
            m
              ? `<div class="mini-meta">
                <span>권장 키워드: <strong>${esc(m.primary_keyword)}</strong></span>
                <span>기준가 ₩${Number(m.median_price_krw || 0).toLocaleString()}</span>
                <span>매입 상한 ₩${Number(m.max_sourcing_cost_krw || 0).toLocaleString()}</span>
              </div>`
              : ""
          }

          <div class="cand-actions">
            <button class="btn btn-emerald btn-sm" data-c-dec="${esc(c.candidate_key)}" data-val="approved">승인 (+초안 생성)</button>
            <button class="btn btn-amber btn-sm" data-c-dec="${esc(c.candidate_key)}" data-val="hold">보류</button>
            <button class="btn btn-rose btn-sm" data-c-dec="${esc(c.candidate_key)}" data-val="rejected">탈락</button>
            <a class="btn btn-ghost btn-sm" href="${esc(v.url)}" target="_blank" rel="noopener">원본 링크 ↗</a>
            ${m ? `<a class="btn btn-ghost btn-sm" href="${esc(m.naver_search_url)}" target="_blank" rel="noopener">네이버 쇼핑 ↗</a>` : ""}
          </div>
        </article>
      `;
    })
    .join("");

  bindLightboxClicks(grid, openLightbox);
  grid.querySelectorAll("[data-c-dec]").forEach((btn) => {
    btn.addEventListener("click", () => updateDecision(btn.getAttribute("data-c-dec"), btn.getAttribute("data-val")));
  });
}

function renderDrafts() {
  const grid = document.getElementById("draftGrid");
  const filter = state.draftStoreFilter;
  const list = state.drafts.filter((d) => filter === "all" || d.store === filter);

  if (!list.length) {
    grid.innerHTML = `<div class="hint-note">생성된 스토어 초안이 아직 없습니다. <strong>Candidates</strong> 탭에서 상품을 <strong>승인</strong>하거나 키워드 검색으로 실시간 실행을 돌려주세요.</div>`;
    return;
  }

  grid.innerHTML = list
    .map(
      (d) => `
      <div class="draft-card">
        <div class="cand-header" style="margin-bottom:8px;">
          <div>
            <div class="mini-meta" style="margin-bottom:4px;">
              <span class="tag tag-ko">${esc(d.store.toUpperCase())}</span>
              <span class="tag ${d.status === "blocked_risk" ? "tag-risk" : d.status === "draft_ready" ? "tag-ok" : "tag-warn"}">${esc(d.status)}</span>
              <span class="tag">${d.credentials_configured ? "API 연결됨" : "DRY-RUN"}</span>
            </div>
            <strong style="font-size:14.5px;">${esc(d.title)}</strong>
            <div class="mini-meta">${esc(d.price_display)} · <code>${esc(d.api_endpoint)}</code></div>
          </div>
          <button class="btn btn-ghost btn-sm" data-copy-id="${esc(d.draft_id)}">JSON 복사</button>
        </div>
        ${d.compliance_notes?.length ? `<div class="hint-note warn" style="margin-bottom:8px;">${d.compliance_notes.map(esc).join("<br/>")}</div>` : ""}
        <pre class="json-pre" id="json_${esc(d.draft_id)}">${esc(JSON.stringify(d.payload, null, 2))}</pre>
      </div>`
    )
    .join("");

  grid.querySelectorAll("[data-copy-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-copy-id");
      const text = document.getElementById(`json_${id}`)?.textContent || "";
      await navigator.clipboard.writeText(text);
      toast("API payload JSON을 클립보드에 복사했습니다.");
    });
  });
}

function renderOps() {
  const el = document.getElementById("opsContainer");
  const es = state.env_status || {};
  const today = state.cost_today || {};
  const runs = state.runs || [];

  const connectorRow = (name, ok, desc) => `
    <div class="connector-row">
      <div><strong>${esc(name)}</strong><div style="font-size:11px;color:var(--ink-muted);">${esc(desc)}</div></div>
      <span class="tag ${ok ? "tag-ok" : "tag-warn"}">${ok ? "연결됨" : "미설정 (무료 폴백)"}</span>
    </div>
  `;

  el.innerHTML = `
    <div class="section-bar">
      <div>
        <h2 class="section-title">운영 비용 · 예산 차단기 · 커넥터 상태</h2>
        <p class="section-desc">실제 발생한 과금과 월간 확장 시 예상 비용을 투명하게 통제합니다.</p>
      </div>
    </div>
    <div class="ops-grid">
      <div class="ops-card">
        <h3>오늘 누적 실사용 비용 (${esc(today.date_kst || "-")})</h3>
        <div class="kpi-row" style="margin-top:10px;">
          <div class="kpi-box"><div class="kpi-label">총 비용</div><div class="kpi-val">$${Number(today.total_cost_usd || 0).toFixed(4)}</div></div>
          <div class="kpi-box"><div class="kpi-label">수집 건수</div><div class="kpi-val">${today.collect_items || 0}</div></div>
          <div class="kpi-box"><div class="kpi-label">LLM 호출</div><div class="kpi-val">${today.llm_calls || 0}</div></div>
        </div>
        <div class="hint-note">
          방금 완료한 YouTube Shorts 스모크 테스트 + 스토리보드/Playwright 캡처 + 휴리스틱 추출의 실제 누적 비용은 <strong>$0.0000</strong>입니다. (유료 API 미호출)
        </div>
      </div>

      <div class="ops-card">
        <h3>월간 운영 비용 시뮬레이터</h3>
        <div class="slider-row">
          <label><span>일일 VLM 분석 영상 수</span><strong id="simVidVal">30건/일</strong></label>
          <input type="range" id="simVideos" min="5" max="150" value="30" />
        </div>
        <div class="slider-row">
          <label><span>VLM 모델</span></label>
          <select id="simVlm" class="compact-select" style="width:100%;">
            <option value="0">Ollama 로컬 / Heuristic ($0 / 건)</option>
            <option value="0.0004" selected>Gemini 2.5 Flash-Lite (~$0.0004 / 건)</option>
            <option value="0.0012">Gemini Flash 멀티모달 (~$0.0012 / 건)</option>
          </select>
        </div>
        <div class="slider-row">
          <label><span>Apify (TikTok + IG) 일일 수집</span><strong id="simApifyVal">0건/일 (무료 MVP)</strong></label>
          <input type="range" id="simApify" min="0" max="200" step="10" value="0" />
        </div>
        <div class="kpi-box" style="display:flex;justify-content:space-between;align-items:center;">
          <span>예상 월 비용</span>
          <strong class="kpi-val" id="simMonthlyCost">$0.36 / 월</strong>
        </div>
      </div>

      <div class="ops-card">
        <h3>외부 시스템 연동 상태</h3>
        ${connectorRow("MongoDB (Phase 0)", es.mongodb_connected, "trend_scout DB (미연결 시 SQLite 자동 전환)")}
        ${connectorRow("Gemini API", es.gemini_key, "GEMINI_API_KEY (이미지 OCR + 상품 추출 + 쿼리 증강)")}
        ${connectorRow("Apify (TikTok / IG)", es.apify_token, "APIFY_TOKEN (월 $5 무료 크레딧 내 테스트 권장)")}
        ${connectorRow("Naver Shopping API", es.naver_search_api, "NAVER_CLIENT_ID / SECRET (실시간 포화도/가격대)")}
        ${connectorRow("Shopify Admin API", es.shopify_api, "SHOPIFY_STORE_DOMAIN / ACCESS_TOKEN (Draft 전용)")}
        ${connectorRow("SmartStore Commerce API", es.smartstore_api, "NAVER_COMMERCE_CLIENT_ID / SECRET (WAIT 전용)")}
      </div>
    </div>

    <div class="ops-card" style="margin-top:16px;">
      <h3>최근 파이프라인 실행 이력</h3>
      ${
        runs.length
          ? `<table class="query-table"><thead><tr><th>Run ID</th><th>모드</th><th>상태</th><th>저장소</th><th>수집→필터→캡처→초안</th><th>비용</th></tr></thead><tbody>
              ${runs
                .map(
                  (r) => `<tr>
                    <td><code>${esc(r.run_id)}</code></td>
                    <td>${esc(r.mode)}</td>
                    <td><span class="tag ${r.status === "completed" ? "tag-ok" : "tag-warn"}">${esc(r.status)}</span></td>
                    <td>${esc(r.storage_backend)}</td>
                    <td>${r.counts?.videos_collected || 0} → ${r.counts?.videos_filtered || 0} → ${r.counts?.frames_captured || 0} → ${r.counts?.drafts_created || 0}</td>
                    <td>$${Number(r.costs_usd?.total || 0).toFixed(4)}</td>
                  </tr>`
                )
                .join("")}
            </tbody></table>`
          : `<div class="hint-note">실행 이력이 아직 없습니다.</div>`
      }
    </div>
  `;

  const recalc = () => {
    const v = Number(el.querySelector("#simVideos").value);
    const vlm = Number(el.querySelector("#simVlm").value);
    const ap = Number(el.querySelector("#simApify").value);
    el.querySelector("#simVidVal").textContent = `${v}건/일`;
    el.querySelector("#simApifyVal").textContent = ap === 0 ? "0건/일 (무료 MVP)" : `${ap}건/일`;
    const monthly = v * vlm * 30 + ap * 0.0033 * 30;
    el.querySelector("#simMonthlyCost").textContent = `$${monthly.toFixed(2)} / 월`;
  };
  el.querySelector("#simVideos").addEventListener("input", recalc);
  el.querySelector("#simVlm").addEventListener("change", recalc);
  el.querySelector("#simApify").addEventListener("input", recalc);
  recalc();
}

function populateModelSelector() {
  const sel = document.getElementById("selectGeminiModel");
  if (!sel) return;
  const standardModels = (state.gemini_models || []).filter((m) => m.kind === "generate");
  const drModels = (state.gemini_models || []).filter((m) => m.kind === "agent_deep_research");
  const prev = sel.dataset.boundValue || `${state.selectedTaggerMode}:${state.selectedGeminiModel}`;

  const genOpts = standardModels
    .map((m) => `<option value="gemini:${esc(m.id)}">Gemini: ${esc(m.label)} (~$${m.est_cost_usd})</option>`)
    .join("");
  const drOpts = drModels
    .map((m) => `<option value="deep_research:${esc(m.id)}">★ ${esc(m.label)} (리서치 전용)</option>`)
    .join("");

  sel.innerHTML = `
    <optgroup label="자동 / 로컬 ($0)">
      <option value="auto:gemini-3.5-flash-lite">Auto (키 있으면 Gemini 3.5 Lite)</option>
      <option value="ollama:qwen3-vl:2b-instruct">Ollama 로컬 (qwen3-vl:2b-instruct)</option>
      <option value="heuristic:rule-based-v2">Heuristic ($0 규칙 엔진)</option>
    </optgroup>
    <optgroup label="Gemini 모델 선택">
      ${genOpts}
    </optgroup>
    <optgroup label="Deep Research 에이전트">
      ${drOpts}
    </optgroup>
  `;
  if ([...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = state.env_status?.gemini_key ? "gemini:gemini-3.5-flash-lite" : "auto:gemini-3.5-flash-lite";
  }
  if (!sel.dataset.listenerAttached) {
    sel.dataset.listenerAttached = "1";
    sel.addEventListener("change", () => {
      const [mode, ...rest] = sel.value.split(":");
      const modelId = rest.join(":");
      sel.dataset.boundValue = sel.value;
      if (mode === "deep_research") {
        // Jump straight to Stage 04 Deep Research panel without accidentally firing per-video calls
        state.selectedGeminiModel = modelId;
        state.selectedNodeId = "extract";
        renderDag();
        renderInspector();
        const drSel = document.getElementById("selDeepAgent");
        if (drSel) drSel.value = modelId;
        toast("Deep Research는 Stage 04 패널에서 선별 상품 단건으로 실행합니다.");
        return;
      }
      state.selectedTaggerMode = mode;
      state.selectedGeminiModel = modelId;
      toast(`모델 변경됨: ${mode} (${modelId})`);
      if (state.selectedNodeId === "extract") renderInspector();
    });
  }
}

async function fetchState() {
  const res = await fetch("/api/state");
  const data = await res.json();
  Object.assign(state, data);
  populateModelSelector();
  if (state.active_run && state.active_run.status === "completed") {
    const r = state.active_run;
    document.getElementById("runStatusDot").className = "status-dot completed";
    document.getElementById("runStatusText").textContent =
      `최근 완료 · 수집 ${r.counts?.videos_collected || 0} → 필터 ${r.counts?.videos_filtered || 0} → 캡처 ${r.counts?.frames_captured || 0}장 → 초안 ${r.counts?.drafts_created || 0}건 ($${Number(r.costs_usd?.total || 0).toFixed(4)})`;
  }
  renderHeader();
  renderDag();
  renderInspector();
  renderLogs();
  renderCandidates();
  renderDrafts();
  renderOps();
}

async function triggerRun(mode, extra = {}) {
  const captureMode = document.getElementById("selectCaptureMode").value;
  document.getElementById("runStatusDot").className = "status-dot running";
  document.getElementById("runStatusText").textContent = mode === "full" ? "실시간 수집/캡처/추출 파이프라인 실행 중..." : "DB 원본 기반 $0 재분석 실행 중...";
  try {
    const res = await fetch("/api/pipeline/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        capture_mode: captureMode,
        tagger_mode: state.selectedTaggerMode,
        gemini_model: state.selectedGeminiModel,
        ...extra,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      document.getElementById("runStatusDot").className = "status-dot warning";
      document.getElementById("runStatusText").textContent = `요청 실패 (HTTP ${res.status}): ${err.detail || "권한 또는 서버 상태 확인 필요"}`;
      toast(err.detail || `실행 요청 실패 (HTTP ${res.status})`);
      return;
    }
    toast(mode === "full" ? "실시간 파이프라인을 시작했습니다." : "재분석($0)을 시작했습니다.");
  } catch (e) {
    document.getElementById("runStatusDot").className = "status-dot error";
    document.getElementById("runStatusText").textContent = `네트워크 오류: ${e.message}`;
    toast("네트워크 오류로 실행 요청 실패");
  }
}

async function updateDecision(candidateKey, decision) {
  const res = await fetch(`/api/candidates/${encodeURIComponent(candidateKey)}/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision }),
  });
  if (!res.ok) return toast("상태 변경 실패");
  toast(`후보 상태를 '${decision}'(으)로 저장했습니다.`);
  await fetchState();
}

function connectSSE() {
  const es = new EventSource("/api/stream");
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "dag_reset") {
        state.dag.nodes = msg.nodes;
        state.dag.edges = msg.edges;
        renderDag();
      } else if (msg.type === "node_state") {
        const idx = state.dag.nodes.findIndex((n) => n.id === msg.node.id);
        if (idx >= 0) state.dag.nodes[idx] = msg.node;
        renderDag();
        if (msg.node.id === state.selectedNodeId) renderInspector();
      } else if (msg.type === "edge_pulse") {
        const idx = state.dag.edges.findIndex((e) => e.id === msg.edge.id);
        if (idx >= 0) state.dag.edges[idx] = msg.edge;
        renderDag();
      } else if (msg.type === "log") {
        state.logs.push(msg);
        renderLogs();
      } else if (msg.type === "run_complete") {
        const ok = msg.run?.status === "completed";
        document.getElementById("runStatusDot").className = `status-dot ${ok ? "completed" : "error"}`;
        document.getElementById("runStatusText").textContent = ok
          ? `완료 · 수집 ${msg.run.counts.videos_collected} → 캡처 ${msg.run.counts.frames_captured}장 → 초안 ${msg.run.counts.drafts_created}건 ($${Number(msg.run.costs_usd?.total || 0).toFixed(4)})`
          : `오류 발생: ${msg.run?.error_message || ""}`;
        toast(ok ? "파이프라인 실행 완료!" : "파이프라인 오류 발생");
        fetchState();
      }
    } catch {}
  };
}

async function loadPlatformIntel() {
  const res = await fetch("/api/intel/platforms");
  if (!res.ok) return toast("플랫폼 인텔리전스 조회 실패");
  state.platformIntel = await res.json();
  renderPlatformIntel();
}

function renderPlatformIntel() {
  const el = document.getElementById("intelContainer");
  if (!el) return;
  const data = state.platformIntel;
  if (!data) {
    el.innerHTML = `<div class="hint-note">플랫폼별 탑셀러 카테고리 및 현재 서버 아이템 검증 결과를 불러오는 중입니다...</div>`;
    return;
  }

  const s = data.summary || {};
  const fitBadge = (fit) => {
    if (fit === "high") return `<span class="tag tag-ok">적합(상)</span>`;
    if (fit === "medium") return `<span class="tag tag-ko">조건부(중)</span>`;
    if (fit === "avoid") return `<span class="tag tag-risk">제외</span>`;
    return `<span class="tag tag-warn">주의(하)</span>`;
  };
  const verdictBadge = (v, label) => {
    const cls =
      v === "TEST_GO" ? "tag-ok" :
      v === "BUNDLE_REQUIRED" ? "tag-ko" :
      v === "BLOCKED_IP" ? "tag-risk" :
      "tag-warn";
    return `<span class="tag ${cls}">${esc(label)}</span>`;
  };

  const benchCards = (data.benchmarks || [])
    .map(
      (b) => `
      <div class="ops-card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <h3 style="margin:0;">${esc(b.name)}</h3>
          <span class="tag tag-en">${b.categories.length}개 카테고리</span>
        </div>
        <div style="font-size:11px;color:var(--ink-muted);margin:4px 0 8px;">${esc(b.source_label)}</div>
        <div class="hint-note" style="margin-bottom:10px;font-size:11.5px;">${esc(b.market_snapshot)}</div>
        <div style="display:flex;flex-direction:column;gap:8px;">
          ${b.categories
            .map(
              (cat) => `
            <div class="mini-card">
              <div class="mini-card-head">
                <strong class="mini-title">${esc(cat.name)}</strong>
                <span class="tag tag-ok">${esc(cat.price_band)}</span>
              </div>
              <div style="font-size:11px;color:var(--ink);font-weight:600;margin-top:2px;">${esc(cat.rank_or_growth)}</div>
              <div style="font-size:11px;color:var(--ink-secondary);margin-top:3px;">타깃: ${esc(cat.fit_2040)}</div>
              <div class="tag-row" style="margin-top:4px;">
                ${(cat.product_lines || []).map((p) => `<span class="tag">${esc(p)}</span>`).join("")}
              </div>
              <div style="font-size:10.5px;color:#92400e;margin-top:4px;">주의: ${esc(cat.risk)}</div>
            </div>`
            )
            .join("")}
        </div>
      </div>`
    )
    .join("");

  const vf = state.intelVerdictFilter || "all";
  const rows = (data.items || []).filter((item) => {
    if (vf === "go") return item.verdict === "TEST_GO";
    if (vf === "bundle") return item.verdict === "BUNDLE_REQUIRED" || item.verdict === "COMPLIANCE_REQUIRED";
    if (vf === "caution") return item.verdict === "CAUTION_SATURATED" || item.verdict === "CAUTION_AI_SLOP";
    if (vf === "blocked") return item.verdict === "BLOCKED_IP";
    return true;
  });

  el.innerHTML = `
    <div class="section-bar">
      <div>
        <h2 class="section-title">플랫폼별 탑셀러 카테고리 · 현재 아이템 실판매 검증</h2>
        <p class="section-desc">서버의 고구매의도 통과 아이템이 네이버 스마트스토어·쇼피(SEA/TW)·Shopify에서 실제 수익성과 리스크를 통과하는지 점검합니다.</p>
      </div>
      <div class="chip-filters" id="intelFilters">
        <button class="chip-btn ${vf === "all" ? "active" : ""}" data-if="all">전체 (${s.evaluated_passed || 0})</button>
        <button class="chip-btn ${vf === "go" ? "active" : ""}" data-if="go">테스트 추천 (${s.test_go_count || 0})</button>
        <button class="chip-btn ${vf === "bundle" ? "active" : ""}" data-if="bundle">세트화/인증 (${(s.bundle_count || 0) + (s.compliance_count || 0)})</button>
        <button class="chip-btn ${vf === "caution" ? "active" : ""}" data-if="caution">포화/AI주의 (${s.caution_count || 0})</button>
        <button class="chip-btn ${vf === "blocked" ? "active" : ""}" data-if="blocked">IP 차단 (${s.blocked_ip_count || 0})</button>
      </div>
    </div>

    <div class="hint-note ${state.env_status?.naver_search_api ? "" : "warn"}" style="margin-bottom:14px;">
      ${esc(data.methodology_note)}
      <br/><strong>실시간 API 상태:</strong>
      Naver Shopping API ${state.env_status?.naver_search_api ? "연동됨" : "미설정(1클릭 검색 링크 제공)"} ·
      Shopee Partner API 미설정(쇼피코리아 2026 공식 리포트 + SG/MY/TW 1클릭 검색 링크 제공)
    </div>

    <div class="kpi-row" style="grid-template-columns:repeat(5, minmax(0, 1fr));margin-bottom:16px;">
      <div class="kpi-box"><div class="kpi-label">검증 대상</div><div class="kpi-val">${s.evaluated_passed || 0}건</div></div>
      <div class="kpi-box"><div class="kpi-label">테스트 추천</div><div class="kpi-val" style="color:var(--emerald);">${s.test_go_count || 0}건</div></div>
      <div class="kpi-box"><div class="kpi-label">세트화/인증</div><div class="kpi-val">${(s.bundle_count || 0) + (s.compliance_count || 0)}건</div></div>
      <div class="kpi-box"><div class="kpi-label">포화/AI주의</div><div class="kpi-val" style="color:var(--amber);">${s.caution_count || 0}건</div></div>
      <div class="kpi-box"><div class="kpi-label">IP 차단</div><div class="kpi-val" style="color:var(--rose);">${s.blocked_ip_count || 0}건</div></div>
    </div>

    <div class="ops-card" style="margin-bottom:16px;overflow-x:auto;">
      <h3 style="margin-top:0;">현재 서버 트렌딩 아이템 교차 검증 (${rows.length}건)</h3>
      ${
        rows.length
          ? `<table class="query-table" style="min-width:960px;">
              <thead>
                <tr>
                  <th>아이템 (점수 / 구독자대비)</th>
                  <th>판정</th>
                  <th>네이버</th>
                  <th>쇼피</th>
                  <th>Shopify</th>
                  <th>시장 가격대 · 검증 근거</th>
                  <th>실판매 확인</th>
                </tr>
              </thead>
              <tbody>
                ${rows
                  .map(
                    (r) => `
                  <tr>
                    <td style="max-width:250px;">
                      <a href="${esc(r.source_url)}" target="_blank" rel="noopener"><strong>${esc(r.title)}</strong> ↗</a>
                      <div style="font-size:10.5px;color:var(--ink-muted);margin-top:2px;">@${esc(r.author)} · 구매의도 ${Number(r.purchase_intent_score).toFixed(0)}점 · ${Math.round(r.views_to_subs_ratio || 0).toLocaleString()}x</div>
                    </td>
                    <td>${verdictBadge(r.verdict, r.verdict_ko)}</td>
                    <td>${fitBadge(r.naver_fit)}</td>
                    <td>${fitBadge(r.shopee_fit)}${r.shopee_markets?.length ? `<div style="font-size:10px;color:var(--ink-muted);margin-top:2px;">${esc(r.shopee_markets.join("/"))}</div>` : ""}</td>
                    <td>${fitBadge(r.shopify_fit)}</td>
                    <td style="max-width:300px;font-size:11px;">
                      <div><strong>${esc(r.price_band_krw)}</strong></div>
                      <div style="color:var(--ink-secondary);margin-top:2px;">${esc(r.evidence)}</div>
                    </td>
                    <td>
                      <div style="display:flex;flex-wrap:wrap;gap:4px;">
                        <a class="btn btn-ghost btn-sm" href="${esc(r.verification_urls.naver)}" target="_blank" rel="noopener">네이버↗</a>
                        <a class="btn btn-ghost btn-sm" href="${esc(r.verification_urls.coupang)}" target="_blank" rel="noopener">쿠팡↗</a>
                        <a class="btn btn-ghost btn-sm" href="${esc(r.verification_urls.shopee_sg)}" target="_blank" rel="noopener">Shopee SG↗</a>
                        <a class="btn btn-ghost btn-sm" href="${esc(r.verification_urls.shopee_tw)}" target="_blank" rel="noopener">Shopee TW↗</a>
                        <a class="btn btn-ghost btn-sm" href="${esc(r.verification_urls.daiso)}" target="_blank" rel="noopener">다이소↗</a>
                      </div>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>`
          : `<div class="hint-note">해당 필터 조건에 맞는 검증 아이템이 없습니다.</div>`
      }
    </div>

    <h3 style="margin:0 0 10px;">플랫폼별 탑셀러 카테고리 · 제품군 벤치마크 (2026)</h3>
    <div class="ops-grid">
      ${benchCards}
    </div>
  `;

  el.querySelectorAll("#intelFilters .chip-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.intelVerdictFilter = b.getAttribute("data-if");
      renderPlatformIntel();
    });
  });
}

// Navigation tabs
document.querySelectorAll(".nav-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".nav-tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const target = tab.getAttribute("data-view");
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    if (target === "workflow") document.getElementById("viewWorkflow").classList.add("active");
    if (target === "candidates") {
      document.getElementById("viewCandidates").classList.add("active");
      renderCandidates();
    }
    if (target === "drafts") {
      document.getElementById("viewDrafts").classList.add("active");
      renderDrafts();
    }
    if (target === "intel") {
      document.getElementById("viewIntel").classList.add("active");
      renderPlatformIntel();
      loadPlatformIntel();
    }
    if (target === "ops") {
      document.getElementById("viewOps").classList.add("active");
      renderOps();
    }
  });
});

// 2D Flow / Validation Lab Switcher (replaces removed 3D Three.js tab)
document.getElementById("btnCanvas2D").addEventListener("click", () => {
  state.canvasMode = "2d";
  document.getElementById("btnCanvas2D").classList.add("active");
  document.getElementById("btnValidationLab").classList.remove("active");
  document.getElementById("stage2D").classList.add("active");
  document.getElementById("stageValidationLab").classList.remove("active");
  document.getElementById("workflowSplit").classList.remove("vlab-full");
  renderDag();
});
document.getElementById("btnValidationLab").addEventListener("click", () => {
  state.canvasMode = "validation";
  document.getElementById("btnValidationLab").classList.add("active");
  document.getElementById("btnCanvas2D").classList.remove("active");
  document.getElementById("stageValidationLab").classList.add("active");
  document.getElementById("stage2D").classList.remove("active");
  document.getElementById("workflowSplit").classList.add("vlab-full");
  vlab.load();
});
document.getElementById("btnResetView").addEventListener("click", () => {
  if (state.canvasMode === "validation") {
    vlab.load(true);
  } else {
    document.getElementById("dag2dViewport").scrollTo({ left: 0, behavior: "smooth" });
  }
});
document.getElementById("btnToggleLog").addEventListener("click", (e) => {
  const strip = document.getElementById("logStrip");
  strip.classList.toggle("collapsed");
  e.target.textContent = strip.classList.contains("collapsed") ? "펼치기" : "접기";
});

// Topbar triggers
document.getElementById("btnReanalyze").addEventListener("click", () => triggerRun("reanalyze"));
document.getElementById("btnRunLive").addEventListener("click", () => triggerRun("full"));

// Candidate & draft filters
document.getElementById("candidateSearch").addEventListener("input", (e) => {
  state.candidateSearch = e.target.value;
  renderCandidates();
});
document.getElementById("candidateFilters").querySelectorAll(".chip-btn").forEach((b) => {
  b.addEventListener("click", () => {
    document.getElementById("candidateFilters").querySelectorAll(".chip-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.candidateFilter = b.getAttribute("data-filter");
    renderCandidates();
  });
});
document.getElementById("draftFilters").querySelectorAll(".chip-btn").forEach((b) => {
  b.addEventListener("click", () => {
    document.getElementById("draftFilters").querySelectorAll(".chip-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.draftStoreFilter = b.getAttribute("data-store");
    renderDrafts();
  });
});

// Boot
fetchState().then(connectSSE);
