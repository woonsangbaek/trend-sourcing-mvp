export function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString("ko-KR");
}

function riskBadgeHtml(ext) {
  if (!ext || !ext.risk_flags) return "";
  const lvl = ext.risk_flags.level || "low";
  if (lvl === "high") return `<span class="tag tag-risk">고위험(IP/브랜드)</span>`;
  if (lvl === "medium") return `<span class="tag tag-warn">KC/식약처 확인</span>`;
  return `<span class="tag tag-ok">저위험</span>`;
}

export function intentBadgesHtml(v) {
  if (!v) return "";
  const tags = [];
  if (v.agency_blocked) {
    tags.push(`<span class="tag tag-risk">기획사차단</span>`);
  } else if (Number(v.purchase_intent_score || 0) > 0) {
    const cls = v.purchase_intent_score >= 55 ? "tag-ok" : v.purchase_intent_score >= 28 ? "tag-ko" : "";
    tags.push(`<span class="tag ${cls}">구매의도 ${Number(v.purchase_intent_score).toFixed(0)}점</span>`);
  }
  if (Number(v.views_to_subs_ratio || 0) >= 3) {
    tags.push(`<span class="tag tag-ok">구독자대비 ${Math.round(v.views_to_subs_ratio).toLocaleString("ko-KR")}배</span>`);
  }
  if (v.has_commerce_link) {
    tags.push(`<span class="tag tag-ko">구매링크</span>`);
  }
  if (Number(v.buyer_comment_hits || 0) > 0) {
    tags.push(`<span class="tag tag-ko">댓글질문 ${v.buyer_comment_hits}</span>`);
  }
  if (v.ai_slop_warning) {
    tags.push(`<span class="tag tag-warn">AI영상주의</span>`);
  }
  for (const age of (v.age_cohort_tags || []).slice(0, 3)) {
    tags.push(`<span class="tag tag-en">${esc(age)}</span>`);
  }
  return tags.join("");
}

export function renderFrameStrip(capture, onOpenLightbox) {
  if (!capture || !capture.frames || capture.frames.length === 0) {
    return `<div class="hint-note">추출된 키프레임이 아직 없습니다. <strong>실시간 실행</strong> 또는 <strong>재분석</strong>을 돌려보세요.</div>`;
  }
  const items = capture.frames
    .map(
      (f) => `
      <div class="frame-thumb" data-img="${esc(f.rel_url)}" data-cap="${esc(capture.item_id)} · ${f.timestamp_sec.toFixed(2)}s (${f.source.toUpperCase()} / blur ${f.blur_score})">
        <img src="${esc(f.rel_url)}" alt="${f.timestamp_sec.toFixed(2)}s frame" loading="lazy" />
        <div class="frame-cap">
          <span>${f.timestamp_sec.toFixed(1)}s</span>
          <span>${f.source === "hook" ? "HOOK" : "CUT"}</span>
        </div>
      </div>
    `
    )
    .join("");
  return `<div class="filmstrip">${items}</div>`;
}

export function bindLightboxClicks(container, onOpenLightbox) {
  container.querySelectorAll(".frame-thumb").forEach((el) => {
    el.addEventListener("click", () => {
      onOpenLightbox(el.getAttribute("data-img"), el.getAttribute("data-cap"));
    });
  });
}

export function renderNodeInspector(container, nodeId, state, actions) {
  const node = (state.dag?.nodes || []).find((n) => n.id === nodeId);
  if (!node) {
    container.innerHTML = `<div class="inspector-empty">노드를 선택하면 상세 데이터가 표시됩니다.</div>`;
    return;
  }

  const headHtml = `
    <div class="inspector-head">
      <div class="inspector-kicker">STAGE ${String(node.stage).padStart(2, "0")} · ${esc(node.group)}</div>
      <h2 class="inspector-title">${esc(node.label)}</h2>
      <p class="inspector-desc">${esc(node.last_message || node.subtitle)}</p>
    </div>
    <div class="kpi-row">
      <div class="kpi-box"><div class="kpi-label">IN</div><div class="kpi-val">${node.in_count}</div></div>
      <div class="kpi-box"><div class="kpi-label">OUT</div><div class="kpi-val">${node.out_count}</div></div>
      <div class="kpi-box"><div class="kpi-label">COST</div><div class="kpi-val">$${Number(node.cost_usd || 0).toFixed(4)}</div></div>
    </div>
  `;

  if (nodeId === "query_hub") {
    const plan = state.latest_query_plan;
    const defaultSeeds = (plan?.user_inputs || state.workflow_config?.default_user_queries || []).join("\n");
    const rows = (plan?.queries || [])
      .map(
        (q) => `
        <tr>
          <td><strong>${esc(q.query)}</strong></td>
          <td><span class="tag">${esc(q.platform)}</span></td>
          <td><span class="tag ${q.strategy === "user_seed" ? "tag-ko" : ""}">${esc(q.strategy)}</span></td>
        </tr>
      `
      )
      .join("");
    container.innerHTML = `
      ${headHtml}
      <div class="panel-block">
        <div class="panel-label">사용자 텍스트 시드 (한 줄에 하나씩)</div>
        <div class="form-stack">
          <textarea id="inpUserQueries" class="text-input" rows="4" placeholder="예: 자취 주방 정리템&#10;desk magnetic gadget&#10;강아지 목욕 꿀템">${esc(defaultSeeds)}</textarea>
          <label style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--ink-secondary);">
            <input type="checkbox" id="chkUseLlmExpand" ${state.env_status?.gemini_key ? "" : "disabled"} />
            Gemini AI 추가 증강 사용 ${state.env_status?.gemini_key ? "(연동됨)" : "(GEMINI_API_KEY 미설정 — 규칙 기반 동의어/번역/해시태그 증강 작동)"}
          </label>
          <div class="action-row">
            <button class="btn btn-secondary" id="btnAugmentPreview">쿼리 증강 미리보기</button>
            <button class="btn btn-primary" id="btnRunWithQueries">이 쿼리로 실시간 수집</button>
          </div>
        </div>
      </div>
      <div class="panel-block">
        <div class="panel-label">증강된 검색 쿼리 플랜 <span>${(plan?.queries || []).length}개</span></div>
        ${
          rows
            ? `<table class="query-table"><thead><tr><th>쿼리</th><th>플랫폼</th><th>전략</th></tr></thead><tbody>${rows}</tbody></table>`
            : `<div class="hint-note">위 버튼을 눌러 한국어/영어/해시태그/트렌드 쿼리 증강 결과를 확인하세요.</div>`
        }
      </div>
    `;
    container.querySelector("#btnAugmentPreview")?.addEventListener("click", () => {
      const lines = container.querySelector("#inpUserQueries").value.split("\n").map((s) => s.trim()).filter(Boolean);
      const useLlm = !!container.querySelector("#chkUseLlmExpand")?.checked;
      actions.augmentQueries(lines, useLlm);
    });
    container.querySelector("#btnRunWithQueries")?.addEventListener("click", () => {
      const lines = container.querySelector("#inpUserQueries").value.split("\n").map((s) => s.trim()).filter(Boolean);
      const useLlm = !!container.querySelector("#chkUseLlmExpand")?.checked;
      actions.runPipeline("full", { user_queries: lines, use_llm_expander: useLlm });
    });
    return;
  }

  if (nodeId === "collect_yt" || nodeId === "collect_tt" || nodeId === "collect_ig") {
    const plat = nodeId === "collect_yt" ? "youtube" : nodeId === "collect_tt" ? "tiktok" : "instagram";
    const items = (state.candidates || []).filter((c) => c.video.platform === plat).slice(0, 12);
    const tokenNotice =
      plat !== "youtube" && !state.env_status?.apify_token
        ? `<div class="hint-note warn" style="margin-bottom:12px;">현재 <code>APIFY_TOKEN</code>이 설정되지 않아 유료 크레딧 소모 없이($0.00) 건너뛴 상태입니다.</div>`
        : "";

    const musePrompt = `최근 본 인스타 릴스/내 계정 인사이트에서 실물 상품 가능성이 있는 릴스 최대 5개를 아래 JSON 형식으로만 출력해줘.\n{"items":[{"url":"https://www.instagram.com/reel/...","author":"계정명","title":"상품 한줄요약","caption":"원본 캡션","views":10000,"likes":500,"comments":30,"saves":120}]}`;
    const museBlock =
      plat === "instagram"
        ? `
      <div class="panel-block">
        <div class="panel-label">Meta Muse (뮤즈앱) 연동 브릿지 <span class="tag tag-ko">API 대체</span></div>
        <div class="hint-note" style="margin-bottom:8px;">
          Meta Muse 앱은 외부 서버가 직접 호출하는 API는 없지만, <strong>① MCP 커넥터</strong>(양방향) 또는 <strong>② JSON 붙여넣기</strong>로 바로 연동됩니다.<br/>
          · MCP 엔드포인트: <code>POST /api/muse/mcp</code> ${state.env_status?.muse_bridge_token ? "(토큰 보호됨)" : "(로컬 테스트 모드)"}<br/>
          · 외부 접속 시 HTTPS 터널(ngrok / Cloudflare Tunnel) + <code>MUSE_BRIDGE_TOKEN</code> 권장
        </div>
        <div class="form-stack">
          <div class="action-row">
            <button class="btn btn-ghost btn-sm" id="btnCopyMusePrompt">Muse용 질문 프롬프트 복사</button>
          </div>
          <textarea id="inpMuseJson" class="text-input" rows="5" placeholder='{"items":[{"url":"https://www.instagram.com/reel/EXAMPLE123/","author":"creator","title":"자석 케이블 정리함","views":45000,"likes":1800,"comments":65}]}'></textarea>
          <button class="btn btn-primary btn-sm" id="btnImportMuse">뮤즈 JSON → 인스타 릴스 가져오기</button>
        </div>
      </div>`
        : "";

    const listHtml = items.length
      ? items
          .map(
            (c) => `
          <div class="mini-card">
            <div class="mini-card-head">
              <a class="mini-title" href="${esc(c.video.url)}" target="_blank" rel="noopener">${esc(c.video.title || c.video.item_id)} ↗</a>
              <span class="tag">${esc(c.video.stream)}</span>
            </div>
            <div class="mini-meta">
              <span>@${esc(c.video.author)}</span>
              ${c.video.channel_subs > 0 ? `<span>구독 ${fmtNum(c.video.channel_subs)}</span>` : ""}
              <span>조회 ${fmtNum(c.video.views)}</span>
              <span>${fmtNum(Math.round(c.video.velocity_per_hr))}/h</span>
            </div>
            <div class="tag-row">
              ${intentBadgesHtml(c.video)}
              ${c.video.matched_query ? `<span class="tag">쿼리: ${esc(c.video.matched_query)}</span>` : ""}
            </div>
          </div>`
          )
          .join("")
      : `<div class="hint-note">아직 이 플랫폼에서 수집된 영상이 없습니다.</div>`;

    container.innerHTML = `${headHtml}${tokenNotice}${museBlock}<div class="panel-block"><div class="panel-label">최근 수집 영상 (${items.length}건)</div>${listHtml}</div>`;

    container.querySelector("#btnCopyMusePrompt")?.addEventListener("click", async () => {
      await navigator.clipboard.writeText(musePrompt);
      actions.notify("Meta Muse용 질문 프롬프트를 복사했습니다.");
    });
    container.querySelector("#btnImportMuse")?.addEventListener("click", () => {
      const raw = container.querySelector("#inpMuseJson").value.trim();
      actions.importMuseJson(raw);
    });
    return;
  }

  if (nodeId === "collect_commerce") {
    const launchpad = state.commerce_launchpad || [];
    const comItems = (state.candidates || []).filter((c) => c.video.platform === "commerce").slice(0, 12);
    const dl = state.datalabResult;
    const dlHtml = dl
      ? dl.status === "ok"
        ? `<div class="mini-card" style="margin-top:8px;">
            <div class="mini-card-head"><strong class="mini-title">네이버 DataLab (20·30·40대)</strong><span class="tag tag-ok">연동됨</span></div>
            <table class="query-table"><thead><tr><th>카테고리</th><th>최근 지수</th><th>전주 대비</th></tr></thead><tbody>
              ${(dl.results || [])
                .map(
                  (r) =>
                    `<tr><td>${esc(r.category)}</td><td>${r.latest_ratio}</td><td><span class="tag ${r.wow_change_pct >= 0 ? "tag-ok" : "tag-warn"}">${r.wow_change_pct >= 0 ? "+" : ""}${r.wow_change_pct}%</span></td></tr>`
                )
                .join("")}
            </tbody></table>
          </div>`
        : `<div class="hint-note warn" style="margin-top:8px;">${esc(dl.message || dl.status)}</div>`
      : "";

    const launchHtml = launchpad
      .map(
        (s) => `
        <div class="mini-card">
          <div class="mini-card-head">
            <a class="mini-title" href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)} ↗</a>
            <span class="tag tag-ko">${esc(s.layer)}</span>
          </div>
          <div style="font-size:11px;color:var(--ink-secondary);margin-top:3px;">${esc(s.signal)}</div>
          <div class="tag-row">${(s.cohorts || []).map((a) => `<span class="tag tag-en">${esc(a)}</span>`).join("")}</div>
        </div>`
      )
      .join("");

    const importedHtml = comItems.length
      ? comItems
          .map(
            (c) => `
          <div class="mini-card">
            <div class="mini-card-head">
              <a class="mini-title" href="${esc(c.video.url)}" target="_blank" rel="noopener">${esc(c.video.title)} ↗</a>
              <span class="tag tag-ok">${esc(c.video.author)}</span>
            </div>
            <div style="font-size:11px;color:var(--ink-secondary);margin-top:2px;">${esc(c.video.description)}</div>
            <div class="tag-row">${intentBadgesHtml(c.video)}</div>
          </div>`
          )
          .join("")
      : `<div class="hint-note">아직 붙여넣은 커머스 시그널 상품이 없습니다. 아래 런치패드에서 발견한 아이템을 JSON으로 바로 등록하세요.</div>`;

    container.innerHTML = `
      ${headHtml}
      <div class="panel-block">
        <div class="panel-label">공식 쇼핑 클릭 지수 <span class="tag">${state.env_status?.naver_search_api ? "API 설정됨" : "미설정"}</span></div>
        <div class="action-row">
          <button class="btn btn-secondary btn-sm" id="btnLoadDatalab">Naver DataLab 20·30·40대 클릭 지수 조회</button>
        </div>
        ${dlHtml}
      </div>
      <div class="panel-block">
        <div class="panel-label">커머스 상품 JSON 가져오기 (아마존·와디즈·Meta광고·오늘의집)</div>
        <div class="form-stack">
          <textarea id="inpCommerceJson" class="text-input" rows="5" placeholder='[{"source":"amazon_movers","title":"Magnetic Cable Organizer","url":"https://www.amazon.com/dp/EXAMPLE","price":"$14.99","note":"24h 판매 +320%"}]'></textarea>
          <button class="btn btn-primary btn-sm" id="btnImportCommerce">커머스 JSON → 파이프라인 유입</button>
        </div>
      </div>
      <div class="panel-block">
        <div class="panel-label">유입된 커머스 시그널 상품 (${comItems.length}건)</div>
        ${importedHtml}
      </div>
      <div class="panel-block">
        <div class="panel-label">검증된 20~40대 소싱 런치패드 (${launchpad.length}개 채널)</div>
        <div class="hint-note" style="margin-bottom:8px;">봇 차단/Cloudflare 우회 없이 공식 필터가 걸린 화면을 1클릭으로 열어 실제 구매 검증 상품을 탐색합니다.</div>
        ${launchHtml}
      </div>
    `;
    container.querySelector("#btnLoadDatalab")?.addEventListener("click", () => actions.loadDatalab());
    container.querySelector("#btnImportCommerce")?.addEventListener("click", () => {
      const raw = container.querySelector("#inpCommerceJson").value.trim();
      actions.importCommerceJson(raw);
    });
    return;
  }

  if (nodeId === "viral_filter") {
    const fcfg = state.workflow_config?.filter || {};
    const top = (state.candidates || []).slice(0, 15);
    container.innerHTML = `
      ${headHtml}
      <div class="panel-block">
        <div class="panel-label">구매의도 필터 기준 (재크롤링 없이 $0 재실행)</div>
        <div class="field-grid">
          <label>최소 조회수<input type="number" id="fMinViews" class="text-input" value="${fcfg.min_views ?? 10000}" /></label>
          <label>최대 구독자(기획사 차단)<input type="number" id="fMaxSubs" class="text-input" value="${fcfg.max_channel_subs ?? 500000}" /></label>
          <label>최소 구매의도 점수<input type="number" id="fMinIntent" class="text-input" value="${fcfg.min_purchase_intent_score ?? 28}" /></label>
          <label>최대 경과 시간(h)<input type="number" id="fMaxAge" class="text-input" value="${fcfg.max_age_hours ?? 4320}" /></label>
          <label>캡처 대상 최대 수<input type="number" id="fMaxCap" class="text-input" value="${fcfg.max_capture_items ?? 8}" /></label>
          <label style="display:flex;flex-direction:row;align-items:center;gap:7px;font-size:11.5px;padding-top:16px;cursor:pointer;">
            <input type="checkbox" id="fFetchComments" style="width:auto;margin:0;" ${fcfg.fetch_buyer_comments !== false ? "checked" : ""} />
            <span>상위 후보 댓글 구매질문 스캔</span>
          </label>
        </div>
        <div class="action-row" style="margin-top:8px;">
          <button class="btn btn-primary" id="btnApplyReanalyze">이 기준으로 DB 재분석 ($0)</button>
        </div>
      </div>
      <div class="panel-block">
        <div class="panel-label">구매의도 스코어링 결과 (상위 ${top.length}건)</div>
        ${top
          .map(
            (c) => `
          <div class="mini-card">
            <div class="mini-card-head">
              <a class="mini-title" href="${esc(c.video.url)}" target="_blank" rel="noopener">${esc(c.video.title)}</a>
              <span class="tag ${c.video.agency_blocked ? "tag-risk" : c.video.passed_filter ? "tag-ok" : ""}">${c.video.agency_blocked ? "차단됨" : c.video.passed_filter ? "통과" : "제외"}</span>
            </div>
            <div class="mini-meta">
              <span>@${esc(c.video.author)}</span>
              ${c.video.channel_subs > 0 ? `<span>구독 ${fmtNum(c.video.channel_subs)}</span>` : ""}
              <span>조회 ${fmtNum(c.video.views)}</span>
              <span>${fmtNum(Math.round(c.video.velocity_per_hr))}/h</span>
            </div>
            <div class="tag-row">${intentBadgesHtml(c.video)}</div>
            ${
              c.video.commerce_links?.length
                ? `<div style="font-size:10.5px;margin-top:4px;">링크: ${c.video.commerce_links.map((u) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u.slice(0, 42))} ↗</a>`).join(" · ")}</div>`
                : ""
            }
            ${
              c.video.buyer_comment_samples?.length
                ? `<div class="hint-note" style="margin-top:4px;font-size:10.5px;">구매댓글: ${c.video.buyer_comment_samples.slice(0, 2).map(esc).join(" / ")}</div>`
                : ""
            }
            <div style="font-size:11px;color:var(--ink-muted);margin-top:4px;">${esc(c.video.filter_reason)}</div>
          </div>`
          )
          .join("")}
      </div>
    `;
    container.querySelector("#btnApplyReanalyze")?.addEventListener("click", () => {
      actions.runPipeline("reanalyze", {
        min_views: Number(container.querySelector("#fMinViews").value || 0),
        max_channel_subs: Number(container.querySelector("#fMaxSubs").value || 500000),
        min_purchase_intent_score: Number(container.querySelector("#fMinIntent").value || 0),
        max_age_hours: Number(container.querySelector("#fMaxAge").value || 4320),
        max_capture_items: Number(container.querySelector("#fMaxCap").value || 8),
        fetch_buyer_comments: !!container.querySelector("#fFetchComments")?.checked,
      });
    });
    return;
  }

  if (nodeId === "capture") {
    const captured = (state.candidates || []).filter((c) => c.capture && c.capture.frames && c.capture.frames.length > 0);
    const body = captured.length
      ? captured
          .map(
            (c) => `
          <div class="mini-card">
            <div class="mini-card-head">
              <a class="mini-title" href="${esc(c.video.url)}" target="_blank" rel="noopener">${esc(c.video.title)} ↗</a>
              <span class="tag tag-ko">${esc(c.capture.capture_mode)}</span>
            </div>
            ${
              c.video.embed_url
                ? `<div class="embed-wrap"><iframe src="${esc(c.video.embed_url)}" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen loading="lazy"></iframe></div>`
                : `<a class="btn btn-ghost btn-sm" href="${esc(c.video.url)}" target="_blank">원본 영상 열기 ↗</a>`
            }
            <div class="mini-meta" style="margin-top:6px;">
              <span>@${esc(c.video.author)}</span>
              <span>조회 ${fmtNum(c.video.views)}</span>
              <span>${c.capture.frames.length}장 추출</span>
            </div>
            ${c.capture.note ? `<div style="font-size:10.5px;color:var(--ink-muted);margin-top:3px;">${esc(c.capture.note)}</div>` : ""}
            ${renderFrameStrip(c.capture, actions.openLightbox)}
          </div>`
          )
          .join("")
      : `<div class="hint-note">캡처된 영상이 없습니다. 상단의 <strong>재분석 ($0)</strong> 또는 <strong>실시간 실행</strong> 버튼을 눌러보세요.</div>`;

    container.innerHTML = `${headHtml}<div class="panel-block"><div class="panel-label">재생 영상 + 실제 추출 키프레임 (${captured.length}건)</div>${body}</div>`;
    bindLightboxClicks(container, actions.openLightbox);
    return;
  }

  if (nodeId === "extract") {
    const analyzed = (state.candidates || []).filter((c) => c.extraction).slice(0, 12);
    const jobs = state.research_jobs || [];
    const activeModelInfo = (state.gemini_models || []).find((m) => m.id === state.selectedGeminiModel);
    const drModels = (state.gemini_models || []).filter((m) => m.kind === "agent_deep_research");
    const defaultTopic = analyzed[0]?.extraction?.product_name_ko || analyzed[0]?.video?.title || "자취 주방 정리템";

    container.innerHTML = `
      ${headHtml}
      <div class="hint-note" style="margin-bottom:12px;">
        <strong>Gemini 연동:</strong> ${state.env_status?.gemini_key ? "API 키 연결됨" : "미설정 (Heuristic $0 폴백)"}<br/>
        <strong>현재 선택 엔진:</strong> <code>${esc(state.selectedTaggerMode)}</code> · <code>${esc(state.selectedGeminiModel)}</code>
        ${activeModelInfo ? `<br/><span style="color:var(--ink-muted);">${esc(activeModelInfo.note)} (예상 ~$${activeModelInfo.est_cost_usd}/건)</span>` : ""}
      </div>

      <div class="panel-block">
        <div class="panel-label">Gemini Deep Research (비동기 시장·소싱 실사) <span class="tag tag-warn">Interactions API</span></div>
        <div class="form-stack">
          <input type="text" id="inpDeepTopic" class="text-input" value="${esc(defaultTopic)}" placeholder="예: 자동 계량 쌀통 스마트스토어 소싱 분석" />
          <div class="field-grid">
            <label>에이전트 선택
              <select id="selDeepAgent" class="compact-select" style="width:100%;">
                ${drModels
                  .map(
                    (m) =>
                      `<option value="${esc(m.id)}">${esc(m.label)} (~$${m.est_cost_usd})</option>`
                  )
                  .join("")}
              </select>
            </label>
            <div style="display:flex;align-items:flex-end;">
              <button class="btn btn-primary" id="btnStartDeepResearch" style="width:100%;" ${state.env_status?.gemini_key ? "" : "disabled"}>심층 리서치 실행</button>
            </div>
          </div>
          <div style="font-size:10.5px;color:var(--ink-muted);">
            Deep Research는 웹검색 80~160회를 자율 실행해 몇 분 소요되며 비용이 높으므로 영상별 자동 실행이 아닌 선별 상품 단건 실행으로 보호됩니다.
          </div>
        </div>
        ${
          jobs.length
            ? `<div style="margin-top:10px;">
                ${jobs
                  .slice(0, 5)
                  .map(
                    (j) => `
                  <div class="mini-card">
                    <div class="mini-card-head">
                      <strong class="mini-title">${esc(j.topic)}</strong>
                      <span class="tag ${j.status === "completed" ? "tag-ok" : j.status === "failed" ? "tag-risk" : "tag-warn"}">${esc(j.status)}</span>
                    </div>
                    <div class="mini-meta">
                      <span>${esc(j.agent_id)}</span>
                      <span>~$${Number(j.estimated_cost_usd || 0).toFixed(2)}</span>
                    </div>
                    <div class="action-row" style="margin-top:6px;">
                      ${j.status !== "completed" && j.status !== "failed" && j.status !== "cancelled" ? `<button class="btn btn-ghost btn-sm" data-dr-poll="${esc(j.interaction_id)}">상태 조회</button><button class="btn btn-rose btn-sm" data-dr-cancel="${esc(j.interaction_id)}">취소</button>` : ""}
                    </div>
                    ${j.error ? `<div class="hint-note warn" style="margin-top:6px;">${esc(j.error)}</div>` : ""}
                    ${j.report_markdown ? `<pre class="json-pre" style="max-height:260px;">${esc(j.report_markdown)}</pre>` : ""}
                  </div>`
                  )
                  .join("")}
              </div>`
            : ""
        }
      </div>

      <div class="panel-label">추출된 상품·키워드 (${analyzed.length}건)</div>
      ${
        analyzed.length
          ? analyzed
              .map((c) => {
                const e = c.extraction;
                return `
              <div class="mini-card">
                <div class="mini-card-head">
                  <a class="mini-title" href="${esc(c.video.url)}" target="_blank" rel="noopener">${esc(e.product_name_ko || c.video.title)}</a>
                  <span class="tag ${e.is_physical_product ? "tag-ok" : ""}">${e.is_physical_product ? "실물 상품" : "비실물"}</span>
                </div>
                <div class="mini-meta">
                  <span>모델: ${esc(e.model_name)}</span>
                  <span>훅: ${esc(e.hook_type)}</span>
                  <span>2030 적합: ${e.target_fit_2030}/5</span>
                  ${riskBadgeHtml(e)}
                </div>
                <div style="font-size:11.5px;margin-top:5px;">${esc(e.why_viral_one_line)}</div>
                <div class="tag-row">
                  ${(e.keywords_ko || []).map((k) => `<span class="tag tag-ko">${esc(k)}</span>`).join("")}
                  ${(e.keywords_en || []).map((k) => `<span class="tag tag-en">${esc(k)}</span>`).join("")}
                </div>
                ${
                  e.risk_flags?.reasons?.length
                    ? `<div class="hint-note warn" style="margin-top:6px;">${e.risk_flags.reasons.map(esc).join("<br/>")}</div>`
                    : ""
                }
              </div>`;
              })
              .join("")
          : `<div class="hint-note">추출 결과가 아직 없습니다.</div>`
      }
    `;

    container.querySelector("#btnStartDeepResearch")?.addEventListener("click", () => {
      const topic = container.querySelector("#inpDeepTopic").value.trim();
      const agentId = container.querySelector("#selDeepAgent").value;
      if (!topic) return;
      actions.startDeepResearch(topic, agentId);
    });
    container.querySelectorAll("[data-dr-poll]").forEach((btn) => {
      btn.addEventListener("click", () => actions.pollDeepResearch(btn.getAttribute("data-dr-poll")));
    });
    container.querySelectorAll("[data-dr-cancel]").forEach((btn) => {
      btn.addEventListener("click", () => actions.cancelDeepResearch(btn.getAttribute("data-dr-cancel")));
    });
    return;
  }

  if (nodeId === "market_match") {
    const checked = (state.candidates || []).filter((c) => c.market).slice(0, 12);
    container.innerHTML = `
      ${headHtml}
      <div class="hint-note ${state.env_status?.naver_search_api ? "" : "warn"}" style="margin-bottom:12px;">
        ${
          state.env_status?.naver_search_api
            ? "네이버 Shopping API가 연동되어 실제 등록 상품 수와 가격대를 반영 중입니다."
            : "NAVER_CLIENT_ID / SECRET 미설정 상태 — 카테고리 기준가 기반 마진 상한선(heuristic_estimate)과 1클릭 네이버/알리 검증 링크를 제공합니다."
        }
      </div>
      ${checked
        .map((c) => {
          const m = c.market;
          return `
          <div class="mini-card">
            <div class="mini-card-head">
              <strong class="mini-title">${esc(m.primary_keyword)}</strong>
              <span class="tag ${m.price_floor_passed ? "tag-ok" : "tag-warn"}">점수 ${m.recommendation_score}</span>
            </div>
            <div class="mini-meta">
              <span>기준가 ₩${fmtNum(m.median_price_krw)}</span>
              <span>원가상한 ₩${fmtNum(m.max_sourcing_cost_krw)}</span>
              <span>모드: ${esc(m.source_mode)}</span>
            </div>
            <div class="action-row" style="margin-top:7px;">
              <a class="btn btn-ghost btn-sm" href="${esc(m.naver_search_url)}" target="_blank" rel="noopener">네이버 검색 ↗</a>
              <a class="btn btn-ghost btn-sm" href="${esc(m.aliexpress_search_url)}" target="_blank" rel="noopener">알리익스프레스 ↗</a>
              <button class="btn btn-emerald btn-sm" data-dec-key="${esc(c.candidate_key)}" data-dec="approved">승인</button>
              <button class="btn btn-amber btn-sm" data-dec-key="${esc(c.candidate_key)}" data-dec="hold">보류</button>
              <button class="btn btn-rose btn-sm" data-dec-key="${esc(c.candidate_key)}" data-dec="rejected">탈락</button>
            </div>
          </div>`;
        })
        .join("")}
    `;
    container.querySelectorAll("[data-dec-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        actions.setDecision(btn.getAttribute("data-dec-key"), btn.getAttribute("data-dec"));
      });
    });
    return;
  }

  if (nodeId === "draft_shopify" || nodeId === "draft_smartstore") {
    const storeKey = nodeId === "draft_shopify" ? "shopify" : "smartstore";
    const drafts = (state.drafts || []).filter((d) => d.store === storeKey).slice(0, 6);
    container.innerHTML = `
      ${headHtml}
      <div class="hint-note warn" style="margin-bottom:12px;">
        안전 모드(<strong>DRY-RUN</strong>): ${
          storeKey === "shopify"
            ? "Shopify Admin API (<code>status: draft</code>)"
            : "Naver Commerce API (<code>statusType: WAIT</code>)"
        } 규격 JSON 초안만 생성합니다. 실제 API 키를 연결하고 승인한 상품만 추후 업로드됩니다.
      </div>
      ${
        drafts.length
          ? drafts
              .map(
                (d) => `
            <div class="mini-card">
              <div class="mini-card-head">
                <strong class="mini-title">${esc(d.title)}</strong>
                <span class="tag ${d.status === "blocked_risk" ? "tag-risk" : d.status === "draft_ready" ? "tag-ok" : "tag-warn"}">${esc(d.status)}</span>
              </div>
              <div class="mini-meta">
                <span>${esc(d.price_display)}</span>
                <span>${esc(d.api_endpoint)}</span>
              </div>
              <pre class="json-pre">${esc(JSON.stringify(d.payload, null, 2))}</pre>
            </div>`
              )
              .join("")
          : `<div class="hint-note">실물 상품 후보가 아직 없어 생성된 초안이 없습니다. Query Hub에서 <code>자취 주방 정리템</code>, <code>desk gadget</code> 등으로 실시간 실행해 보세요.</div>`
      }
    `;
    return;
  }

  container.innerHTML = headHtml;
}
