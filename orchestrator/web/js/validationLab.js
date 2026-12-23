import { esc } from "./inspector.js";

function fmtKrw(n) {
  return `₩${Math.round(Number(n || 0)).toLocaleString("ko-KR")}`;
}

export class ValidationLabUI {
  constructor(container, notify, getGeminiInfo) {
    this.container = container;
    this.notify = notify || (() => {});
    this.getGeminiInfo = getGeminiInfo || (() => ({ hasKey: false, model: "gemini-3.5-flash-lite" }));
    this.projects = [];
    this.activeProjectId = null;
    this.activeTab = "meta"; // "meta" | "reviews" | "hypotheses"
    this.loaded = false;
  }

  get activeProject() {
    return this.projects.find((p) => p.project_id === this.activeProjectId) || null;
  }

  async load(force = false) {
    if (this.loaded && !force) {
      this.render();
      return;
    }
    const res = await fetch("/api/validation/projects");
    if (!res.ok) {
      this.container.innerHTML = `<div class="vlab-wrap"><div class="hint-note warn">Validation Lab 데이터를 불러오지 못했습니다.</div></div>`;
      return;
    }
    const data = await res.json();
    this.projects = data.projects || [];
    if (!this.activeProjectId || !this.projects.some((p) => p.project_id === this.activeProjectId)) {
      this.activeProjectId = this.projects[0]?.project_id || null;
    }
    this.loaded = true;
    this.render();
  }

  _replaceProject(updated) {
    const idx = this.projects.findIndex((p) => p.project_id === updated.project_id);
    if (idx >= 0) this.projects[idx] = updated;
    else this.projects.unshift(updated);
    this.activeProjectId = updated.project_id;
  }

  async createProject(name, keyword, seedSample = false) {
    const res = await fetch("/api/validation/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, category_keyword: keyword, seed_sample: seedSample }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return this.notify(err.detail || "프로젝트 생성 실패");
    }
    const proj = await res.json();
    this._replaceProject(proj);
    this.notify(seedSample ? "예시 템플릿 프로젝트를 불러왔습니다." : `새 검증 프로젝트 '${proj.name}' 생성 완료`);
    this.render();
  }

  async saveProject(patch) {
    const p = this.activeProject;
    if (!p) return;
    const res = await fetch(`/api/validation/projects/${encodeURIComponent(p.project_id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return this.notify(err.detail || "저장 실패");
    }
    const updated = await res.json();
    this._replaceProject(updated);
    this.notify("저장되었습니다.");
    this.render();
  }

  async deleteActiveProject() {
    const p = this.activeProject;
    if (!p) return;
    if (!confirm(`'${p.name}' 검증 프로젝트를 삭제할까요?`)) return;
    const res = await fetch(`/api/validation/projects/${encodeURIComponent(p.project_id)}`, {
      method: "DELETE",
    });
    if (!res.ok) return this.notify("삭제 실패");
    this.projects = this.projects.filter((x) => x.project_id !== p.project_id);
    this.activeProjectId = this.projects[0]?.project_id || null;
    this.notify("프로젝트를 삭제했습니다.");
    this.render();
  }

  async bulkImportReviews(rawText, platform, productName, rating) {
    const p = this.activeProject;
    if (!p) return;
    const res = await fetch(`/api/validation/projects/${encodeURIComponent(p.project_id)}/reviews/bulk`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_text: rawText,
        default_platform: platform,
        default_product: productName,
        default_rating: Number(rating || 2),
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return this.notify(err.detail || "리뷰 붙여넣기 실패");
    }
    const data = await res.json();
    this._replaceProject(data.project);
    this.notify(`리뷰 원문 ${data.added_count}건 추가 완료`);
    this.render();
  }

  async analyze(useLlm, generateHypotheses = true) {
    const p = this.activeProject;
    if (!p) return;
    const ginfo = this.getGeminiInfo();
    const res = await fetch(`/api/validation/projects/${encodeURIComponent(p.project_id)}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        use_llm: !!useLlm,
        gemini_model: ginfo.model || "gemini-3.5-flash-lite",
        generate_hypotheses: !!generateHypotheses,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return this.notify(err.detail || "분석 실패");
    }
    const data = await res.json();
    this._replaceProject(data.project);
    this.notify(`분석 완료 (${data.engine_used}) — 최종 가설 ${data.project.hypotheses.length}건 생성`);
    if (generateHypotheses) this.activeTab = "hypotheses";
    this.render();
  }

  render() {
    const p = this.activeProject;
    const projOpts = this.projects
      .map((x) => `<option value="${esc(x.project_id)}" ${x.project_id === this.activeProjectId ? "selected" : ""}>${esc(x.name)}</option>`)
      .join("");

    const headerHtml = `
      <div class="vlab-topbar">
        <div>
          <h2 class="section-title" style="font-size:17px;margin:0;">Validation Lab · 별도 제품 검증 모듈</h2>
          <p class="section-desc" style="margin-top:2px;">영상 크롤링과 완전히 독립 실행됩니다 (<code>validation_lab.db</code> / <code>run_validation_lab.py</code>). Meta 30일+ 광고 → 1~3점 리뷰 30건 → 3~5만 원대 번들/OEM 3 SKU 가설 압축.</p>
        </div>
        <div class="vlab-controls">
          ${this.projects.length ? `<select id="vlabProjectSelect" class="compact-select" style="min-width:220px;">${projOpts}</select>` : ""}
          <button class="btn btn-secondary btn-sm" id="btnVlabSeedSample">예시 템플릿 불러오기</button>
          <button class="btn btn-primary btn-sm" id="btnVlabNewProject">+ 새 프로젝트</button>
          ${p ? `<button class="btn btn-rose btn-sm" id="btnVlabDelete">삭제</button>` : ""}
        </div>
      </div>
    `;

    if (!p) {
      this.container.innerHTML = `
        <div class="vlab-wrap">
          ${headerHtml}
          <div class="ops-card" style="margin-top:14px;max-width:680px;">
            <h3 style="margin-top:0;">검증 프로젝트를 시작하세요</h3>
            <p style="font-size:12.5px;color:var(--ink-secondary);line-height:1.55;">
              감으로 상품을 고르거나 발주/개발부터 시작하지 않고,
              <strong>① 살아남은 Meta 자사몰 광고(30일+)</strong>와 <strong>② 네이버·쿠팡 1위 상품의 별점 1~3점 리뷰 원문 30건</strong>이 겹치는 지점만 추려
              <strong>③ 3~5만 원대 번들·자체 제작(OEM) 가설 3개</strong>로 압축합니다.
            </p>
            <div class="field-grid" style="margin-top:10px;">
              <label>프로젝트명<input id="vlabEmptyName" class="text-input" placeholder="예: 욕실 비누 그라인더 검증" /></label>
              <label>카테고리 검색어<input id="vlabEmptyKw" class="text-input" placeholder="예: 비누 그라인더" /></label>
            </div>
            <div class="action-row" style="margin-top:10px;">
              <button class="btn btn-primary" id="btnVlabCreateEmpty">프로젝트 만들기</button>
              <button class="btn btn-secondary" id="btnVlabLoadSampleEmpty">예시 템플릿으로 바로 체험하기</button>
            </div>
          </div>
        </div>
      `;
      this._bindHeaderEvents();
      this.container.querySelector("#btnVlabCreateEmpty")?.addEventListener("click", () => {
        const name = this.container.querySelector("#vlabEmptyName").value.trim();
        const kw = this.container.querySelector("#vlabEmptyKw").value.trim();
        if (!name) return this.notify("프로젝트명을 입력해 주세요.");
        this.createProject(name, kw || name, false);
      });
      this.container.querySelector("#btnVlabLoadSampleEmpty")?.addEventListener("click", () => {
        this.createProject("", "", true);
      });
      return;
    }

    const qualAds = (p.meta_ads || []).filter((a) => a.qualified_30d_d2c).length;
    const painSum = p.pain_summary || { total_reviews: 0, shipping_noise_excluded: 0, valid_product_reviews: 0, top_pains: [] };

    const kpiHtml = `
      <div class="kpi-row" style="grid-template-columns:repeat(4, minmax(0, 1fr));margin:12px 0;">
        <div class="kpi-box"><div class="kpi-label">Meta 광고 (자격 30일+)</div><div class="kpi-val">${(p.meta_ads || []).length} <span style="font-size:12px;color:var(--emerald);">/ ${qualAds}통과</span></div></div>
        <div class="kpi-box"><div class="kpi-label">리뷰 원문 (제품 이슈)</div><div class="kpi-val">${painSum.total_reviews} <span style="font-size:12px;color:var(--accent);">/ ${painSum.valid_product_reviews}건</span></div></div>
        <div class="kpi-box"><div class="kpi-label">배송/변심 제외</div><div class="kpi-val">${painSum.shipping_noise_excluded}건</div></div>
        <div class="kpi-box"><div class="kpi-label">최종 가설 SKU</div><div class="kpi-val">${(p.hypotheses || []).length} / 3</div></div>
      </div>
      <div class="vlab-subbar">
        <div class="segmented">
          <button class="seg-btn ${this.activeTab === "meta" ? "active" : ""}" data-vtab="meta">탭 1 · Meta 참고 광고 (${(p.meta_ads || []).length})</button>
          <button class="seg-btn ${this.activeTab === "reviews" ? "active" : ""}" data-vtab="reviews">탭 2 · 리뷰 불만 원문 (${(p.reviews || []).length})</button>
          <button class="seg-btn ${this.activeTab === "hypotheses" ? "active" : ""}" data-vtab="hypotheses">탭 3 · 최종 가설 &amp; 손익 (${(p.hypotheses || []).length})</button>
        </div>
        <div class="vlab-export-row">
          <a class="btn btn-ghost btn-sm" href="/api/validation/projects/${encodeURIComponent(p.project_id)}/export/meta_ads">Meta CSV ↗</a>
          <a class="btn btn-ghost btn-sm" href="/api/validation/projects/${encodeURIComponent(p.project_id)}/export/reviews">리뷰 CSV ↗</a>
          <a class="btn btn-ghost btn-sm" href="/api/validation/projects/${encodeURIComponent(p.project_id)}/export/hypotheses">가설 CSV ↗</a>
        </div>
      </div>
    `;

    let bodyHtml = "";
    if (this.activeTab === "meta") bodyHtml = this._renderMetaTab(p);
    if (this.activeTab === "reviews") bodyHtml = this._renderReviewsTab(p, painSum);
    if (this.activeTab === "hypotheses") bodyHtml = this._renderHypothesesTab(p);

    this.container.innerHTML = `<div class="vlab-wrap">${headerHtml}${kpiHtml}${bodyHtml}</div>`;
    this._bindHeaderEvents();
    this.container.querySelectorAll("[data-vtab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.activeTab = btn.getAttribute("data-vtab");
        this.render();
      });
    });
    if (this.activeTab === "meta") this._bindMetaEvents(p);
    if (this.activeTab === "reviews") this._bindReviewEvents(p);
    if (this.activeTab === "hypotheses") this._bindHypothesisEvents(p);
  }

  _bindHeaderEvents() {
    this.container.querySelector("#vlabProjectSelect")?.addEventListener("change", (e) => {
      this.activeProjectId = e.target.value;
      this.render();
    });
    this.container.querySelector("#btnVlabSeedSample")?.addEventListener("click", () => {
      this.createProject("", "", true);
    });
    this.container.querySelector("#btnVlabNewProject")?.addEventListener("click", () => {
      const name = prompt("새 검증 프로젝트 이름 (예: 실리콘 미술매트 번들):");
      if (!name || !name.trim()) return;
      const kw = prompt("Meta 광고 검색용 키워드 (예: 미술매트):", name.trim());
      this.createProject(name.trim(), (kw || name).trim(), false);
    });
    this.container.querySelector("#btnVlabDelete")?.addEventListener("click", () => {
      this.deleteActiveProject();
    });
  }

  _renderMetaTab(p) {
    const linksHtml = (p.meta_links || [])
      .map((l) => `<a class="btn btn-ghost btn-sm" href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)} ↗</a>`)
      .join("");
    const rows = (p.meta_ads || [])
      .map(
        (a, idx) => `
      <tr>
        <td><strong>${esc(a.brand || "-")}</strong><div style="font-size:10px;color:var(--ink-muted);">${esc(a.library_id || "")}</div></td>
        <td>${a.ad_url ? `<a href="${esc(a.ad_url)}" target="_blank" rel="noopener">광고↗</a>` : "-"}</td>
        <td>${esc(a.start_date || "-")}<div style="font-size:10px;color:var(--ink-muted);">${a.days_active}일 경과</div></td>
        <td><span class="tag ${a.multi_version ? "tag-ok" : ""}">${a.multi_version ? "O" : "X"}</span></td>
        <td>${esc(a.landing_domain || "-")}<div style="font-size:10px;">${a.is_d2c_domain ? `<span class="tag tag-ok">자사몰</span>` : `<span class="tag tag-warn">외부몰/미입력</span>`}</div></td>
        <td><span class="tag ${a.qualified_30d_d2c ? "tag-ok" : "tag-warn"}">${a.qualified_30d_d2c ? "3교집합 통과" : "확인 필요"}</span></td>
        <td style="max-width:170px;">${esc(a.price_offer || "-")}</td>
        <td style="max-width:240px;">${esc(a.hook_text || "-")}</td>
        <td><button class="btn btn-rose btn-sm" data-del-ad="${idx}">삭제</button></td>
      </tr>`
      )
      .join("");

    return `
      <div class="ops-card" style="margin-bottom:12px;">
        <div class="panel-label">1단계 · Meta Ad Library 빠른 검색 (대한민국 · 활성 동영상)</div>
        <div class="action-row" style="flex-wrap:wrap;margin-top:6px;">${linksHtml}</div>
        <div class="hint-note" style="margin-top:8px;font-size:11px;">
          한국 상업 광고는 종료되면 사라지고 지출·ROAS가 비공개입니다. <strong>① 자체 브랜드 도메인 + ② 게재 30일 이상 + ③ 여러 버전(A/B 테스트)</strong> 3조건이 겹치는 중소 자사몰 광고만 발견 즉시 기록하세요.
        </div>
      </div>

      <div class="ops-card" style="margin-bottom:12px;">
        <div class="panel-label">참고 광고 추가</div>
        <div class="vlab-form-grid">
          <label>브랜드<input id="adBrand" class="text-input" placeholder="예: 클린홈" /></label>
          <label>라이브러리 ID<input id="adLibId" class="text-input" placeholder="1234567890" /></label>
          <label>게재 시작일<input id="adStart" type="date" class="text-input" /></label>
          <label>랜딩 도메인 (자사몰)<input id="adDomain" class="text-input" placeholder="예: cleanhome.kr" /></label>
          <label>원본 광고 링크<input id="adUrl" class="text-input" placeholder="https://www.facebook.com/ads/library/?id=..." /></label>
          <label>가격 / 번들 구성<input id="adOffer" class="text-input" placeholder="예: 본품+리필 39,900원 무배" /></label>
          <label style="grid-column:span 2;">핵심 훅 문구 (첫 3초 카피)<input id="adHook" class="text-input" placeholder="예: 아직도 물러터진 비누 쓰세요?" /></label>
          <label style="display:flex;flex-direction:row;align-items:center;gap:6px;padding-top:18px;cursor:pointer;">
            <input type="checkbox" id="adMulti" style="width:auto;margin:0;" />
            <span>다중 버전(O)</span>
          </label>
        </div>
        <div class="action-row" style="margin-top:8px;">
          <button class="btn btn-primary btn-sm" id="btnAddMetaAd">+ 광고 기록 추가</button>
        </div>
      </div>

      <div class="ops-card" style="overflow-x:auto;">
        <div class="panel-label">아카이브된 Meta 참고 광고 (${(p.meta_ads || []).length}행 · 권장 5~10행)</div>
        ${
          rows
            ? `<table class="query-table" style="min-width:900px;">
                <thead><tr><th>브랜드/ID</th><th>링크</th><th>시작일</th><th>다중버전</th><th>랜딩 도메인</th><th>자격 판정</th><th>가격/번들</th><th>핵심 훅</th><th></th></tr></thead>
                <tbody>${rows}</tbody>
              </table>`
            : `<div class="hint-note">아직 기록된 광고가 없습니다. 위 링크로 Meta Ad Library를 열어 30일+ 살아남은 자사몰 광고를 추가하세요.</div>`
        }
      </div>
    `;
  }

  _bindMetaEvents(p) {
    this.container.querySelector("#btnAddMetaAd")?.addEventListener("click", () => {
      const ad = {
        brand: this.container.querySelector("#adBrand").value.trim(),
        library_id: this.container.querySelector("#adLibId").value.trim(),
        start_date: this.container.querySelector("#adStart").value,
        landing_domain: this.container.querySelector("#adDomain").value.trim(),
        ad_url: this.container.querySelector("#adUrl").value.trim(),
        price_offer: this.container.querySelector("#adOffer").value.trim(),
        hook_text: this.container.querySelector("#adHook").value.trim(),
        multi_version: !!this.container.querySelector("#adMulti").checked,
      };
      if (!ad.brand && !ad.hook_text && !ad.landing_domain) return this.notify("브랜드, 도메인 또는 훅 문구를 입력하세요.");
      this.saveProject({ meta_ads: [...(p.meta_ads || []), ad] });
    });
    this.container.querySelectorAll("[data-del-ad]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-del-ad"));
        const next = (p.meta_ads || []).filter((_, i) => i !== idx);
        this.saveProject({ meta_ads: next });
      });
    });
  }

  _renderReviewsTab(p, painSum) {
    const ginfo = this.getGeminiInfo();
    const maxCnt = Math.max(1, ...(painSum.top_pains || []).map((x) => x.count));
    const painBars = (painSum.top_pains || [])
      .map(
        (x) => `
      <div class="vlab-bar-row">
        <div class="vlab-bar-head">
          <span><strong>${esc(x.pain_tag)}</strong> (${x.count}건) ${x.cross_platform ? `<span class="tag tag-ok">네이버+쿠팡 공통</span>` : ""}</span>
          <span style="font-size:11px;color:var(--ink-secondary);">번들해결 ${x.solvable_pct}% · 시각화 ${x.visual_pct}% · 우선점수 ${x.priority_score}</span>
        </div>
        <div class="vlab-bar-track"><div class="vlab-bar-fill" style="width:${Math.round((x.count / maxCnt) * 100)}%;"></div></div>
        <div style="font-size:10.5px;color:var(--ink-muted);margin-top:2px;">원문 예: ${(x.sample_quotes || []).map(esc).join(" / ")}</div>
      </div>`
      )
      .join("");

    const revRows = (p.reviews || [])
      .map(
        (r, idx) => `
      <tr>
        <td><span class="tag">${esc(r.platform)}</span></td>
        <td>★${r.rating}</td>
        <td style="max-width:340px;">${esc(r.raw_text)}</td>
        <td><span class="tag ${r.is_shipping_noise ? "" : "tag-ko"}">${esc(r.pain_tag)}</span></td>
        <td>${r.bundle_solvable ? "O" : "X"} / ${r.visual_demo ? "O" : "X"}</td>
        <td style="max-width:220px;font-size:11px;color:var(--ink-secondary);">${esc(r.oem_idea || "")}</td>
        <td><button class="btn btn-rose btn-sm" data-del-rv="${idx}">삭제</button></td>
      </tr>`
      )
      .join("");

    return `
      <div class="ops-card" style="margin-bottom:12px;">
        <div class="panel-label">2단계 · 네이버·쿠팡 1위 상품 별점 1~3점 리뷰 원문 붙여넣기 (권장 30건)</div>
        <div class="vlab-form-grid" style="grid-template-columns:repeat(5, minmax(0, 1fr));margin-bottom:8px;">
          <label>기본 플랫폼
            <select id="rvPlatform" class="compact-select">
              <option value="naver">네이버 쇼핑</option>
              <option value="coupang">쿠팡</option>
              <option value="other">기타</option>
            </select>
          </label>
          <label>상품명<input id="rvProduct" class="text-input" placeholder="예: 1위 비누 디스펜서" /></label>
          <label>기본 별점
            <select id="rvRating" class="compact-select"><option value="1">1점</option><option value="2" selected>2점</option><option value="3">3점</option></select>
          </label>
          <label>표본 편향 체크: 전체 리뷰 수<input id="rvTotalChecked" type="number" class="text-input" value="${p.total_reviews_checked || 0}" /></label>
          <label>1~3점 비중(%)<input id="rvLowRatio" type="number" step="0.1" class="text-input" value="${p.low_star_ratio_pct || 0}" /></label>
        </div>
        <textarea id="rvBulkText" class="text-input" rows="5" style="width:100%;" placeholder="한 줄에 하나씩 원문을 복사해 붙여넣으세요.&#10;예시 1) 1	물고임이 심해서 일주일만에 곰팡이가 껴요&#10;예시 2) [2점] 뚜껑이 헛돌고 새요&#10;예시 3) 세척하려고 분리하기가 너무 불편합니다"></textarea>
        <div class="action-row" style="margin-top:8px;flex-wrap:wrap;align-items:center;">
          <button class="btn btn-secondary btn-sm" id="btnAddBulkReviews">+ 원문 붙여넣기 추가</button>
          <button class="btn btn-ghost btn-sm" id="btnSaveBiasMeta">표본 비율 저장</button>
          <label style="display:flex;align-items:center;gap:6px;font-size:11.5px;margin-left:auto;">
            <input type="checkbox" id="chkValUseLlm" ${ginfo.hasKey ? "" : "disabled"} />
            Gemini 원인 태깅 사용 ${ginfo.hasKey ? `(${esc(ginfo.model)})` : "(키 미설정 — 무료 규칙 분류)"}
          </label>
          <button class="btn btn-primary btn-sm" id="btnAnalyzeReviews">원인 태그 분석 + 가설 3개 초안 생성</button>
        </div>
      </div>

      ${
        painSum.top_pains?.length
          ? `<div class="ops-card" style="margin-bottom:12px;">
              <div class="panel-label">3단계 · 반복 불만 TOP 순위 (배송/단순변심 ${painSum.shipping_noise_excluded}건 자동 제외)</div>
              <div style="display:flex;flex-direction:column;gap:8px;margin-top:6px;">${painBars}</div>
            </div>`
          : ""
      }

      <div class="ops-card" style="overflow-x:auto;">
        <div class="panel-label">저장된 리뷰 원문 (${(p.reviews || []).length}행) — 원문은 AI 분석 후에도 그대로 보존됩니다</div>
        ${
          revRows
            ? `<table class="query-table" style="min-width:900px;">
                <thead><tr><th>플랫폼</th><th>별점</th><th>소비자 원문 (보존)</th><th>불만 태그</th><th>번들/시각</th><th>개선/OEM 포인트</th><th></th></tr></thead>
                <tbody>${revRows}</tbody>
              </table>`
            : `<div class="hint-note">리뷰 원문을 붙여넣고 <strong>원인 태그 분석</strong>을 눌러보세요.</div>`
        }
      </div>
    `;
  }

  _bindReviewEvents(p) {
    this.container.querySelector("#btnAddBulkReviews")?.addEventListener("click", () => {
      const txt = this.container.querySelector("#rvBulkText").value.trim();
      if (!txt) return this.notify("붙여넣을 리뷰 원문을 입력하세요.");
      const plat = this.container.querySelector("#rvPlatform").value;
      const prod = this.container.querySelector("#rvProduct").value.trim();
      const rating = this.container.querySelector("#rvRating").value;
      this.bulkImportReviews(txt, plat, prod, rating);
    });
    this.container.querySelector("#btnSaveBiasMeta")?.addEventListener("click", () => {
      this.saveProject({
        total_reviews_checked: Number(this.container.querySelector("#rvTotalChecked").value || 0),
        low_star_ratio_pct: Number(this.container.querySelector("#rvLowRatio").value || 0),
      });
    });
    this.container.querySelector("#btnAnalyzeReviews")?.addEventListener("click", () => {
      const useLlm = !!this.container.querySelector("#chkValUseLlm")?.checked;
      this.analyze(useLlm, true);
    });
    this.container.querySelectorAll("[data-del-rv]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-del-rv"));
        this.saveProject({ reviews: (p.reviews || []).filter((_, i) => i !== idx) });
      });
    });
  }

  _renderHypothesesTab(p) {
    const econBadge = (st) => {
      if (st === "healthy") return `<span class="tag tag-ok">마진 양호</span>`;
      if (st === "low_aov") return `<span class="tag tag-warn">객단가 낮음(&lt;2.9만)</span>`;
      if (st === "tight") return `<span class="tag tag-warn">ROAS 압박(&gt;3.0x)</span>`;
      return `<span class="tag tag-risk">적자 구조</span>`;
    };

    const cards = (p.hypotheses || [])
      .map(
        (h, i) => `
      <div class="ops-card" data-sku-idx="${i}" style="margin-bottom:12px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;">
            <strong style="font-size:14px;">후보 SKU #${i + 1}</strong>
            ${econBadge(h.econ_status)}
            <span class="tag tag-ko">${esc(h.target_pain || "불만 미입력")}</span>
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            <select class="compact-select" data-f="path_strategy">
              <option value="resell_bundle" ${h.path_strategy === "resell_bundle" ? "selected" : ""}>사입·번들 판매</option>
              <option value="private_label_oem" ${h.path_strategy === "private_label_oem" ? "selected" : ""}>자체 기획·제조(OEM)</option>
              <option value="dropship_test" ${h.path_strategy === "dropship_test" ? "selected" : ""}>소량 위탁 테스트</option>
            </select>
            <button class="btn btn-rose btn-sm" data-del-sku="${i}">삭제</button>
          </div>
        </div>
        <div class="hint-note" style="margin-bottom:8px;font-size:12px;"><strong>한 줄 가설:</strong> ${esc(h.one_line_hypothesis)}</div>
        <div class="vlab-form-grid">
          <label>타깃 불만(건수)<input class="text-input" data-f="target_pain" value="${esc(h.target_pain)}" /></label>
          <label>번들·대안 구성<input class="text-input" data-f="bundle_solution" value="${esc(h.bundle_solution)}" /></label>
          <label style="grid-column:span 2;">광고 훅 · 오퍼 (리뷰 원문 기반)<input class="text-input" data-f="hook_offer" value="${esc(h.hook_offer)}" /></label>
          <label>목표 판매가(원)<input type="number" class="text-input" data-f="target_price_krw" value="${h.target_price_krw}" /></label>
          <label>예상 원가(원)<input type="number" class="text-input" data-f="cogs_krw" value="${h.cogs_krw}" /></label>
          <label>포장·택배비(원)<input type="number" class="text-input" data-f="shipping_pack_krw" value="${h.shipping_pack_krw}" /></label>
          <label>수수료(%)<input type="number" step="0.1" class="text-input" data-f="platform_fee_pct" value="${h.platform_fee_pct}" /></label>
          <label>인증·금형 총액(원)<input type="number" class="text-input" data-f="cert_mold_total_krw" value="${h.cert_mold_total_krw}" /></label>
          <label>회수 기준 수량(개)<input type="number" class="text-input" data-f="cert_amortize_units" value="${h.cert_amortize_units}" /></label>
          <label style="grid-column:span 2;">핵심 리스크 (KC·식약처·MOQ·마진)<input class="text-input" data-f="risk_note" value="${esc(h.risk_note)}" /></label>
        </div>
        <div class="kpi-row" style="grid-template-columns:repeat(4, minmax(0, 1fr));margin-top:10px;">
          <div class="kpi-box"><div class="kpi-label">공헌이익</div><div class="kpi-val" style="font-size:16px;">${fmtKrw(h.contribution_margin_krw)}</div></div>
          <div class="kpi-box"><div class="kpi-label">공헌이익률</div><div class="kpi-val" style="font-size:16px;">${h.margin_pct}%</div></div>
          <div class="kpi-box"><div class="kpi-label">허용 최대 CAC</div><div class="kpi-val" style="font-size:16px;color:var(--emerald);">${fmtKrw(h.max_cac_krw)}</div></div>
          <div class="kpi-box"><div class="kpi-label">손익분기 ROAS</div><div class="kpi-val" style="font-size:16px;color:${h.breakeven_roas > 3 ? "var(--amber)" : "var(--ink)"};">${h.breakeven_roas}x</div></div>
        </div>
      </div>`
      )
      .join("");

    return `
      <div class="action-row" style="margin-bottom:10px;justify-content:space-between;flex-wrap:wrap;">
        <div style="font-size:12px;color:var(--ink-secondary);">발주/공장 계약 전에 <strong>3~5만 원대 무료배송 · 허용 CAC · 손익분기 ROAS · 인증/금형 분담비</strong>를 반드시 확인하세요.</div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-secondary btn-sm" id="btnAddSku">+ SKU 직접 추가</button>
          <button class="btn btn-secondary btn-sm" id="btnRegenHypotheses">리뷰 TOP 3로 자동 초안</button>
          <button class="btn btn-primary btn-sm" id="btnSaveHypotheses">가설 · 손익 저장</button>
        </div>
      </div>
      ${cards || `<div class="hint-note">아직 최종 가설 SKU가 없습니다. <strong>탭 2</strong>에서 리뷰를 분석하거나 위 <strong>+ SKU 직접 추가</strong>를 눌러보세요.</div>`}
    `;
  }

  _bindHypothesisEvents(p) {
    this.container.querySelector("#btnAddSku")?.addEventListener("click", () => {
      const next = [
        ...(p.hypotheses || []),
        {
          target_pain: "",
          pain_count: 0,
          bundle_solution: "",
          hook_offer: "",
          target_price_krw: 39900,
          cogs_krw: 10000,
          shipping_pack_krw: 3500,
          platform_fee_pct: 6.0,
          cert_mold_total_krw: 0,
          cert_amortize_units: 300,
          risk_note: "",
          path_strategy: "resell_bundle",
          one_line_hypothesis: "",
        },
      ];
      this.saveProject({ hypotheses: next });
    });
    this.container.querySelector("#btnRegenHypotheses")?.addEventListener("click", () => {
      this.analyze(false, true);
    });
    this.container.querySelectorAll("[data-del-sku]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-del-sku"));
        this.saveProject({ hypotheses: (p.hypotheses || []).filter((_, i) => i !== idx) });
      });
    });
    this.container.querySelector("#btnSaveHypotheses")?.addEventListener("click", () => {
      const updated = [...this.container.querySelectorAll("[data-sku-idx]")].map((card) => {
        const idx = Number(card.getAttribute("data-sku-idx"));
        const base = { ...(p.hypotheses[idx] || {}) };
        card.querySelectorAll("[data-f]").forEach((input) => {
          const field = input.getAttribute("data-f");
          base[field] = input.type === "number" ? Number(input.value || 0) : input.value;
        });
        // Clear auto-generated sentence so backend recomputes with updated fields
        base.one_line_hypothesis = "";
        return base;
      });
      this.saveProject({ hypotheses: updated });
    });
  }
}
