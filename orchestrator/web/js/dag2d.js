const NODE_WIDTH = 196;
const NODE_HEIGHT = 104;

const STATUS_LABEL = {
  idle: "대기",
  running: "실행 중",
  completed: "완료",
  skipped: "건너뜀",
  warning: "확인 필요",
  error: "오류",
};

export class Dag2DRenderer {
  constructor(edgesSvg, nodesEl, onSelect) {
    this.edgesSvg = edgesSvg;
    this.nodesEl = nodesEl;
    this.onSelect = onSelect;
    this.selectedId = null;
    this.nodes = [];
    this.edges = [];
  }

  render(nodes, edges, selectedId) {
    this.nodes = nodes || [];
    this.edges = edges || [];
    this.selectedId = selectedId;

    const map = new Map(this.nodes.map((n) => [n.id, n]));

    // Render SVG Bezier edges
    const edgeSvgParts = [];
    for (const e of this.edges) {
      const s = map.get(e.source);
      const t = map.get(e.target);
      if (!s || !t) continue;
      const x1 = s.x + NODE_WIDTH;
      const y1 = s.y + NODE_HEIGHT / 2;
      const x2 = t.x;
      const y2 = t.y + NODE_HEIGHT / 2;
      const dx = Math.max((x2 - x1) * 0.5, 48);
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      const cls = e.active ? "dag-edge-path active" : "dag-edge-path";
      edgeSvgParts.push(`<path class="${cls}" d="${d}" />`);
      if (e.label) {
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - 14;
        const pw = Math.max(e.label.length * 7.2 + 12, 42);
        edgeSvgParts.push(
          `<rect x="${mx - pw / 2}" y="${my - 10}" width="${pw}" height="15" rx="7" fill="#ffffff" stroke="#e2e8f0" stroke-width="1" />`
        );
        edgeSvgParts.push(`<text class="dag-edge-label" x="${mx}" y="${my + 1}" text-anchor="middle">${escapeXml(e.label)}</text>`);
      }
    }
    this.edgesSvg.innerHTML = edgeSvgParts.join("");

    // Render interactive HTML nodes
    this.nodesEl.innerHTML = this.nodes
      .map((n) => {
        const selectedCls = n.id === this.selectedId ? " selected" : "";
        const stLabel = STATUS_LABEL[n.status] || n.status;
        const stageNum = String(n.stage).padStart(2, "0");
        const costText = n.cost_usd > 0 ? `$${n.cost_usd.toFixed(4)}` : "$0";
        return `
          <div class="dag-node${selectedCls}" data-node-id="${escapeXml(n.id)}" style="left:${n.x}px; top:${n.y}px;">
            <div class="dag-node-top">
              <span class="stage-index">STAGE ${stageNum}</span>
              <span class="node-status-pill ${n.status}">${escapeXml(stLabel)}</span>
            </div>
            <div class="dag-node-title">${escapeXml(n.label)}</div>
            <div class="dag-node-sub">${escapeXml(n.subtitle)}</div>
            <div class="dag-node-footer">
              <span>${n.in_count} → ${n.out_count}</span>
              <span>${n.duration_ms ? `${n.duration_ms}ms` : costText}</span>
            </div>
          </div>
        `;
      })
      .join("");

    this.nodesEl.querySelectorAll(".dag-node").forEach((el) => {
      el.addEventListener("click", () => {
        const id = el.getAttribute("data-node-id");
        if (this.onSelect && id) this.onSelect(id);
      });
    });

    this.fitToViewport();
  }

  fitToViewport() {
    const world = this.nodesEl.parentElement;
    const viewport = world?.parentElement;
    if (!world || !viewport) return;
    const availW = viewport.clientWidth - 28;
    const scale = Math.max(0.45, Math.min(1.0, availW / 1840));
    world.style.transform = `scale(${scale.toFixed(3)})`;
    world.style.marginRight = `${Math.round(1840 * (scale - 1))}px`;
  }
}

function escapeXml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
