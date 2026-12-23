import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const STATUS_HEX = {
  idle: "#94a3b8",
  running: "#2563eb",
  completed: "#059669",
  skipped: "#cbd5e1",
  warning: "#d97706",
  error: "#e11d48",
};

const STATUS_KO = {
  idle: "대기",
  running: "실행 중",
  completed: "완료",
  skipped: "건너뜀",
  warning: "확인 필요",
  error: "오류",
};

function drawNodeTexture(node, isSelected) {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, 512, 256);

  // Subtle top bar accent
  ctx.fillStyle = STATUS_HEX[node.status] || "#94a3b8";
  ctx.fillRect(0, 0, 512, 16);

  // Border frame
  ctx.strokeStyle = isSelected ? "#0f172a" : "#cbd5e1";
  ctx.lineWidth = isSelected ? 10 : 4;
  ctx.strokeRect(2, 2, 508, 252);

  // Stage badge
  ctx.fillStyle = "#f1f5f9";
  ctx.fillRect(28, 38, 120, 36);
  ctx.fillStyle = "#475569";
  ctx.font = "700 20px ui-monospace, monospace";
  ctx.fillText(`STAGE ${String(node.stage).padStart(2, "0")}`, 38, 63);

  // Status pill
  const stColor = STATUS_HEX[node.status] || "#94a3b8";
  ctx.fillStyle = stColor;
  ctx.fillRect(368, 38, 116, 36);
  ctx.fillStyle = "#ffffff";
  ctx.font = "700 20px sans-serif";
  ctx.fillText(STATUS_KO[node.status] || node.status, 388, 63);

  // Title & subtitle
  ctx.fillStyle = "#0f172a";
  ctx.font = "800 34px sans-serif";
  ctx.fillText(node.label.slice(0, 22), 28, 126);

  ctx.fillStyle = "#64748b";
  ctx.font = "500 22px sans-serif";
  ctx.fillText((node.subtitle || "").slice(0, 28), 28, 164);

  // Metrics footer
  ctx.strokeStyle = "#e2e8f0";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(28, 192);
  ctx.lineTo(484, 192);
  ctx.stroke();

  ctx.fillStyle = "#334155";
  ctx.font = "700 24px ui-monospace, monospace";
  ctx.fillText(`IN ${node.in_count}  →  OUT ${node.out_count}`, 28, 230);

  const rightTxt = node.cost_usd > 0 ? `$${node.cost_usd.toFixed(4)}` : "$0.00";
  ctx.fillStyle = "#059669";
  ctx.fillText(rightTxt, 396, 230);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export class Dag3DRenderer {
  constructor(container, onSelect) {
    this.container = container;
    this.onSelect = onSelect;
    this.initialized = false;
    this.nodeMeshes = new Map();
    this.edgeTubes = [];
    this.packets = [];
    this.selectedId = null;
    this.nodes = [];
    this.edges = [];
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    this.animId = null;
  }

  init() {
    if (this.initialized) return;
    this.initialized = true;

    const w = this.container.clientWidth || 800;
    const h = this.container.clientHeight || 500;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#f1f4f8");
    this.scene.fog = new THREE.Fog("#f1f4f8", 34, 72);

    this.camera = new THREE.PerspectiveCamera(36, w / h, 0.1, 140);
    this.camera.position.set(0, 13.8, 28.5);

    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setSize(w, h);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.06;
    this.controls.target.set(0, 0.3, 0);
    this.controls.minDistance = 8;
    this.controls.maxDistance = 52;

    // Clean bright studio lighting
    const ambient = new THREE.AmbientLight("#ffffff", 0.78);
    this.scene.add(ambient);

    const keyLight = new THREE.DirectionalLight("#ffffff", 0.9);
    keyLight.position.set(8, 16, 10);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.width = 1024;
    keyLight.shadow.mapSize.height = 1024;
    this.scene.add(keyLight);

    const fill = new THREE.DirectionalLight("#dbeafe", 0.35);
    fill.position.set(-10, 6, -8);
    this.scene.add(fill);

    // Subtle matte studio plane
    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(60, 40),
      new THREE.MeshStandardMaterial({ color: "#e9eef4", roughness: 0.95, metalness: 0.0 })
    );
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = -1.6;
    floor.receiveShadow = true;
    this.scene.add(floor);

    this.graphGroup = new THREE.Group();
    this.scene.add(this.graphGroup);

    // Events
    this.renderer.domElement.addEventListener("pointerdown", (e) => {
      this._downPos = { x: e.clientX, y: e.clientY };
    });
    this.renderer.domElement.addEventListener("pointerup", (e) => {
      if (!this._downPos) return;
      const dist = Math.hypot(e.clientX - this._downPos.x, e.clientY - this._downPos.y);
      if (dist > 6) return;
      const rect = this.renderer.domElement.getBoundingClientRect();
      this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hits = this.raycaster.intersectObjects(Array.from(this.nodeMeshes.values()), false);
      if (hits.length > 0 && hits[0].object.userData.nodeId) {
        this.onSelect?.(hits[0].object.userData.nodeId);
      }
    });

    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(this.container);
    setTimeout(() => this.resize(), 0);

    const animate = () => {
      this.animId = requestAnimationFrame(animate);
      this.controls.update();
      const now = performance.now() * 0.001;
      for (const pkt of this.packets) {
        const t = (now * pkt.speed + pkt.offset) % 1;
        const pos = pkt.curve.getPointAt(t);
        pkt.mesh.position.copy(pos);
      }
      this.renderer.render(this.scene, this.camera);
    };
    animate();
  }

  resize() {
    if (!this.initialized || !this.container) return;
    const w = this.container.clientWidth;
    const h = this.container.clientHeight;
    if (w < 10 || h < 10) return;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  resetCamera() {
    if (!this.initialized) return;
    this.camera.position.set(0, 13.8, 28.5);
    this.controls.target.set(0, 0.2, 0);
    this.controls.update();
  }

  _nodePos3D(node) {
    // Map stage 0..6 evenly across X axis, z from DAG spec
    const x = (node.stage - 3) * 3.1;
    const y = node.id === "query_hub" || node.id === "viral_filter" || node.id === "capture" || node.id === "extract" || node.id === "market_match" ? 0.4 : 0.2;
    const z = Number(node.z || 0) * 1.45;
    return new THREE.Vector3(x, y, z);
  }

  render(nodes, edges, selectedId) {
    this.init();
    this.nodes = nodes || [];
    this.edges = edges || [];
    this.selectedId = selectedId;

    // Clear previous group contents
    while (this.graphGroup.children.length > 0) {
      const obj = this.graphGroup.children.pop();
      this.graphGroup.remove(obj);
    }
    this.nodeMeshes.clear();
    this.edgeTubes = [];
    this.packets = [];

    const posMap = new Map();
    const slabGeo = new THREE.BoxGeometry(2.35, 0.26, 1.3);

    for (const n of this.nodes) {
      const pos = this._nodePos3D(n);
      posMap.set(n.id, pos);
      const tex = drawNodeTexture(n, n.id === selectedId);
      const sideMat = new THREE.MeshStandardMaterial({
        color: n.id === selectedId ? "#0f172a" : "#d6dde6",
        roughness: 0.4,
        metalness: 0.1,
      });
      const topMat = new THREE.MeshStandardMaterial({
        map: tex,
        roughness: 0.35,
        metalness: 0.02,
      });
      const mesh = new THREE.Mesh(slabGeo, [sideMat, sideMat, topMat, sideMat, sideMat, sideMat]);
      mesh.position.copy(pos);
      if (n.id === selectedId) {
        mesh.position.y += 0.18;
      }
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      mesh.userData.nodeId = n.id;
      this.graphGroup.add(mesh);
      this.nodeMeshes.set(n.id, mesh);

      // Subtle vertical pillar connecting node slab to studio floor
      const pillar = new THREE.Mesh(
        new THREE.CylinderGeometry(0.035, 0.035, pos.y + 1.6, 12),
        new THREE.MeshStandardMaterial({ color: "#cbd5e1", roughness: 0.8 })
      );
      pillar.position.set(pos.x, (pos.y - 1.6) / 2, pos.z);
      this.graphGroup.add(pillar);
    }

    // Build curved 3D signal pipes + animated traveling data packets
    const pktGeo = new THREE.SphereGeometry(0.11, 14, 14);
    for (const e of this.edges) {
      const sp = posMap.get(e.source);
      const tp = posMap.get(e.target);
      if (!sp || !tp) continue;
      const start = new THREE.Vector3(sp.x + 1.18, sp.y, sp.z);
      const end = new THREE.Vector3(tp.x - 1.18, tp.y, tp.z);
      const mid1 = new THREE.Vector3((start.x + end.x) / 2, start.y + 0.05, start.z);
      const mid2 = new THREE.Vector3((start.x + end.x) / 2, end.y + 0.05, end.z);
      const curve = new THREE.CubicBezierCurve3(start, mid1, mid2, end);

      const tubeMat = new THREE.MeshStandardMaterial({
        color: e.active ? "#2563eb" : "#cbd5e1",
        roughness: 0.4,
        metalness: 0.15,
      });
      const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 24, e.active ? 0.055 : 0.035, 10, false), tubeMat);
      this.graphGroup.add(tube);
      this.edgeTubes.push(tube);

      if (e.active) {
        const pktMat = new THREE.MeshStandardMaterial({
          color: "#059669",
          emissive: "#059669",
          emissiveIntensity: 0.45,
        });
        for (let i = 0; i < 2; i++) {
          const pktMesh = new THREE.Mesh(pktGeo, pktMat);
          this.graphGroup.add(pktMesh);
          this.packets.push({ mesh: pktMesh, curve, speed: 0.42, offset: i * 0.5 });
        }
      }
    }

    this.resize();
  }
}
