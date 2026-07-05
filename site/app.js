const scenarios = [
  {
    id: "single_h5ad_100k",
    title: "单样本 AnnData 100K",
    subtitle: "单细胞分析报告：聚类、注释、marker、pathway、communication",
    samples: 1,
    cells: "100K",
    reports: 1,
    domain: "single-cell",
    required: ["h5ad import", "materialization", "clustering", "cell type annotation", "marker visualization", "pathway visualization", "communication report"],
    metrics: {
      bioframe: { open: "ms 级", memory: "低", featureSlice: "强", reportLatency: "可缓存", storage: "1.3-1.7x", reversible: "是" },
      baseline: { open: "秒-分钟", memory: "高", featureSlice: "弱", reportLatency: "依赖全量 adata", storage: "1.0x", reversible: "原生" }
    }
  },
  {
    id: "cohort_h5ad_10x100k",
    title: "10 样本 AnnData 整合",
    subtitle: "两组比较分析：整合、组间比较、聚类、注释、marker、pathway、communication",
    samples: 10,
    cells: "100K",
    reports: 1,
    domain: "single-cell cohort",
    required: ["sample registry", "group labels", "batch-aware materialization", "integration view", "group comparison", "shared reports", "round-trip export"],
    metrics: {
      bioframe: { open: "ms 级/样本", memory: "按需", featureSlice: "强", reportLatency: "增量复用", storage: "1.4-2.2x", reversible: "是" },
      baseline: { open: "累积变慢", memory: "极高", featureSlice: "弱", reportLatency: "常需重算", storage: "1.0x+", reversible: "部分" }
    }
  },
  {
    id: "single_spatial_100k",
    title: "单样本 SpatialData 100K",
    subtitle: "单细胞报告 + 空间报告：生态位、image overlay、marker、pathway、communication",
    samples: 1,
    cells: "100K",
    reports: 2,
    domain: "spatial",
    required: ["SpatialData import", "coordinate index", "image view", "cell segmentation", "single-cell report", "spatial niche report", "overlay rendering"],
    metrics: {
      bioframe: { open: "ms 级", memory: "低", featureSlice: "强", reportLatency: "空间索引加速", storage: "1.5-2.5x", reversible: "目标支持" },
      baseline: { open: "秒-分钟", memory: "高", featureSlice: "弱", reportLatency: "视图割裂", storage: "1.0x+", reversible: "生态内" }
    }
  },
  {
    id: "cohort_spatial_10x100k",
    title: "10 样本 SpatialData 整合",
    subtitle: "两组空间整合：单细胞报告 + 空间报告 + 多图像叠加视图",
    samples: 10,
    cells: "100K",
    reports: 2,
    domain: "spatial cohort",
    required: ["multi-sample spatial registry", "image pyramid", "coordinate harmonization", "niche comparison", "group-level communication", "interactive overlays", "provenance"],
    metrics: {
      bioframe: { open: "ms 级/样本", memory: "按需", featureSlice: "强", reportLatency: "索引/缓存复用", storage: "1.8-3.0x", reversible: "目标支持" },
      baseline: { open: "累积变慢", memory: "极高", featureSlice: "弱", reportLatency: "重、难复用", storage: "1.0x+", reversible: "部分" }
    }
  }
];

const acceptanceItems = [
  ["IO", "导入/物化时间、打开延迟、matrix cell/feature slice p50/p95、metadata query p95"],
  ["Memory", "峰值 RSS、是否需要全量载入、在线查询是否能在固定内存内完成"],
  ["Storage", "最终 layout 总大小、analysis/training/image profile 放大率、可选择 profile"],
  ["Analysis", "聚类、注释、marker、pathway、communication 输出对象必须结构化登记"],
  ["Spatial", "坐标索引、image pyramid、segmentation、niche 标签、结果叠加视图延迟"],
  ["Interop", "h5ad/SpatialData 无损读入、AnnData view、round-trip export、source map"],
  ["Training", "training shard 写入时间、samples/sec、shuffle 质量、metadata balance"],
  ["Report", "HTML/PDF/JSON 三件套，所有图、表、参数、版本和 provenance 可追踪"]
];

const palette = ["#226c5b", "#cb5c46", "#3f6ea8", "#a5792b", "#218391", "#725ca0", "#a04e6a", "#4b7a42"];
const state = {
  activeScenario: scenarios[0],
  route: "bioframe",
  view: "umap",
  overlay: "cell_type",
  density: 1800,
  points: [],
  apiAvailable: false,
  datasets: []
};

const els = {
  scenarioList: document.querySelector("#scenarioList"),
  activeTitle: document.querySelector("#activeTitle"),
  activeSubtitle: document.querySelector("#activeSubtitle"),
  sampleCount: document.querySelector("#sampleCount"),
  cellCount: document.querySelector("#cellCount"),
  reportCount: document.querySelector("#reportCount"),
  metricGrid: document.querySelector("#metricGrid"),
  acceptanceGrid: document.querySelector("#acceptanceGrid"),
  canvas: document.querySelector("#atlasCanvas"),
  legend: document.querySelector("#legend"),
  overlaySelect: document.querySelector("#overlaySelect"),
  densityRange: document.querySelector("#densityRange"),
  form: document.querySelector("#runForm"),
  scaleSelect: document.querySelector("#scaleSelect"),
  moduleSelect: document.querySelector("#moduleSelect"),
  datasetSelect: document.querySelector("#datasetSelect"),
  materializeToggle: document.querySelector("#materializeToggle"),
  uploadForm: document.querySelector("#uploadForm"),
  analysisType: document.querySelector("#analysisType"),
  datasetId: document.querySelector("#datasetId"),
  dataFile: document.querySelector("#dataFile"),
  uploadOutput: document.querySelector("#uploadOutput"),
  refreshJobs: document.querySelector("#refreshJobs"),
  jobList: document.querySelector("#jobList"),
  selectedJobTitle: document.querySelector("#selectedJobTitle"),
  openReportLink: document.querySelector("#openReportLink"),
  reportFrame: document.querySelector("#reportFrame"),
  resultJson: document.querySelector("#resultJson"),
  jobState: document.querySelector("#jobState"),
  jobRuntime: document.querySelector("#jobRuntime"),
  jobProgress: document.querySelector("#jobProgress"),
  jobOutput: document.querySelector("#jobOutput")
};

const ctx = els.canvas.getContext("2d");

function renderScenarios() {
  els.scenarioList.innerHTML = "";
  scenarios.forEach((scenario, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `scenario-card${scenario.id === state.activeScenario.id ? " active" : ""}`;
    button.innerHTML = `
      <div class="scenario-title">
        <span>${index + 1}. ${scenario.title}</span>
        <span class="pill">${scenario.domain}</span>
      </div>
      <p>${scenario.subtitle}</p>
      <div class="scenario-meta">
        <span>${scenario.samples} sample${scenario.samples > 1 ? "s" : ""}</span>
        <span>${scenario.cells}/sample</span>
        <span>${scenario.reports} report${scenario.reports > 1 ? "s" : ""}</span>
      </div>
    `;
    button.addEventListener("click", () => selectScenario(scenario));
    els.scenarioList.append(button);
  });
}

function selectScenario(scenario) {
  state.activeScenario = scenario;
  els.activeTitle.textContent = scenario.title;
  els.activeSubtitle.textContent = scenario.subtitle;
  els.sampleCount.textContent = scenario.samples;
  els.cellCount.textContent = scenario.cells;
  els.reportCount.textContent = scenario.reports;
  renderScenarios();
  renderMetrics();
  seedPoints();
  drawView();
}

function renderMetrics() {
  const metrics = state.activeScenario.metrics[state.route];
  const rows = [
    ["打开", metrics.open],
    ["内存", metrics.memory],
    ["基因切片", metrics.featureSlice],
    ["报告延迟", metrics.reportLatency],
    ["存储", metrics.storage],
    ["可逆", metrics.reversible]
  ];
  els.metricGrid.innerHTML = rows.map(([label, value]) => `
    <article class="metric-card">
      <span>${label}</span>
      <strong>${value}</strong>
    </article>
  `).join("");
}

function renderAcceptance() {
  els.acceptanceGrid.innerHTML = acceptanceItems.map(([title, body]) => `
    <article>
      <h3>${title}</h3>
      <p>${body}</p>
    </article>
  `).join("");
}

async function refreshDatasets() {
  try {
    const response = await fetch("/api/datasets", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    state.apiAvailable = true;
    state.datasets = payload.datasets || [];
  } catch (error) {
    state.apiAvailable = false;
    state.datasets = [];
  }
  renderDatasetOptions();
}

async function refreshJobs({ selectLatest = false } = {}) {
  if (!state.apiAvailable && location.protocol === "file:") {
    renderOfflineJobs();
    return;
  }
  try {
    const response = await fetch("/api/jobs", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    renderJobs(payload.jobs || []);
    if (selectLatest && payload.jobs?.length) {
      await selectJob(payload.jobs[0].job_id);
    }
  } catch (error) {
    els.jobList.innerHTML = `<p class="empty-note">无法读取任务列表：${escapeHtml(error.message)}</p>`;
  }
}

function renderOfflineJobs() {
  els.jobList.innerHTML = `<p class="empty-note">当前是 file:// 离线模式。启动本地 server 后，上传数据和任务结果会出现在这里。</p>`;
}

function renderJobs(jobs) {
  if (!jobs.length) {
    els.jobList.innerHTML = `<p class="empty-note">还没有任务。上传数据并提交验收任务后，结果会自动出现在这里。</p>`;
    return;
  }
  els.jobList.innerHTML = jobs.map((job) => `
    <button class="job-row" type="button" data-job-id="${escapeHtml(job.job_id)}">
      <span class="job-row-title">${escapeHtml(job.dataset_id || "dataset")} · ${escapeHtml(job.route || "route")}</span>
      <span>${escapeHtml(job.scenario_id || "scenario")}</span>
      <span>${escapeHtml(job.status || "unknown")} · ${Number(job.seconds || 0).toFixed(3)}s</span>
    </button>
  `).join("");
  els.jobList.querySelectorAll(".job-row").forEach((button) => {
    button.addEventListener("click", () => selectJob(button.dataset.jobId));
  });
}

async function selectJob(jobId) {
  if (!jobId) return;
  const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { cache: "no-store" });
  const job = await response.json();
  if (!response.ok) throw new Error(job.error || `HTTP ${response.status}`);
  els.selectedJobTitle.textContent = `${job.job_id} · ${job.dataset_id} · ${job.route}`;
  const reportUrl = job.artifacts?.report_html_url || "#";
  els.openReportLink.href = reportUrl;
  els.reportFrame.src = reportUrl;
  els.resultJson.textContent = JSON.stringify(job, null, 2);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#039;");
}

function renderDatasetOptions() {
  const rows = state.datasets.length
    ? state.datasets
    : [{ dataset_id: "demo_dataset", summary: { shape: ["simulated", "simulated"] }, source_format: "demo" }];
  els.datasetSelect.innerHTML = rows.map((dataset) => {
    const shape = dataset.summary?.shape ? ` (${dataset.summary.shape.join(" x ")})` : "";
    return `<option value="${dataset.dataset_id}">${dataset.dataset_id}${shape}</option>`;
  }).join("");
}

function seededRandom(seed) {
  let value = seed % 2147483647;
  return () => {
    value = (value * 16807) % 2147483647;
    return (value - 1) / 2147483646;
  };
}

function seedPoints() {
  const seedText = `${state.activeScenario.id}:${state.view}:${state.overlay}`;
  const seed = [...seedText].reduce((sum, ch) => sum + ch.charCodeAt(0), 0);
  const rand = seededRandom(seed);
  const clusters = state.overlay === "niche" ? 7 : state.overlay === "communication" ? 5 : 9;
  const centers = Array.from({ length: clusters }, (_, i) => ({
    x: 0.16 + 0.7 * rand(),
    y: 0.16 + 0.68 * rand(),
    label: `${state.overlay}_${String(i + 1).padStart(2, "0")}`
  }));
  state.points = Array.from({ length: Number(state.density) }, (_, i) => {
    const center = centers[i % centers.length];
    const angle = rand() * Math.PI * 2;
    const radius = Math.pow(rand(), 1.65) * (0.045 + rand() * 0.08);
    return {
      x: Math.min(0.97, Math.max(0.03, center.x + Math.cos(angle) * radius)),
      y: Math.min(0.95, Math.max(0.05, center.y + Math.sin(angle) * radius)),
      value: rand(),
      label: center.label,
      color: palette[i % palette.length]
    };
  });
}

function resizeCanvas() {
  const rect = els.canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  els.canvas.width = Math.max(1, Math.floor(rect.width * ratio));
  els.canvas.height = Math.max(1, Math.floor(rect.height * ratio));
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
}

function drawTissue(width, height) {
  const gradient = ctx.createLinearGradient(0, 0, width, height);
  gradient.addColorStop(0, "#f7f3e8");
  gradient.addColorStop(0.45, "#e8f1ed");
  gradient.addColorStop(1, "#f3e5df");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = "rgba(170, 92, 68, 0.14)";
  for (let i = 0; i < 7; i += 1) {
    ctx.beginPath();
    ctx.ellipse(width * (0.18 + i * 0.11), height * (0.32 + (i % 3) * 0.14), width * 0.1, height * 0.05, i * 0.3, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.fillStyle = "rgba(34, 108, 91, 0.12)";
  ctx.beginPath();
  ctx.ellipse(width * 0.57, height * 0.56, width * 0.36, height * 0.28, -0.2, 0, Math.PI * 2);
  ctx.fill();
}

function drawView() {
  resizeCanvas();
  const width = els.canvas.clientWidth;
  const height = els.canvas.clientHeight;
  ctx.clearRect(0, 0, width, height);

  if (state.view === "image" || state.view === "spatial") {
    drawTissue(width, height);
  } else {
    ctx.fillStyle = "#fbfcfa";
    ctx.fillRect(0, 0, width, height);
  }

  if (state.view === "report") {
    drawReportPreview(width, height);
    return;
  }

  state.points.forEach((point) => {
    ctx.beginPath();
    const color = state.overlay === "marker" || state.overlay === "pathway"
      ? intensityColor(point.value)
      : point.color;
    ctx.fillStyle = color;
    ctx.globalAlpha = state.view === "image" ? 0.62 : 0.82;
    ctx.arc(point.x * width, point.y * height, state.view === "umap" ? 2.4 : 2.0, 0, Math.PI * 2);
    ctx.fill();
  });
  ctx.globalAlpha = 1;

  if (state.overlay === "communication") {
    drawCommunicationEdges(width, height);
  }

  const labels = [...new Set(state.points.slice(0, 120).map((point) => point.label))].slice(0, 8);
  els.legend.innerHTML = labels.map((label, i) => `
    <div class="legend-item">
      <span class="swatch" style="background:${state.overlay === "marker" || state.overlay === "pathway" ? intensityColor(i / 7) : palette[i % palette.length]}"></span>
      <span>${label}</span>
    </div>
  `).join("");
}

function intensityColor(value) {
  const r = Math.round(230 - value * 40);
  const g = Math.round(221 - value * 130);
  const b = Math.round(198 - value * 150);
  return `rgb(${r}, ${g}, ${b})`;
}

function drawCommunicationEdges(width, height) {
  ctx.strokeStyle = "rgba(32, 96, 86, 0.24)";
  ctx.lineWidth = 1.4;
  for (let i = 0; i < 18; i += 1) {
    const a = state.points[i * 9];
    const b = state.points[state.points.length - 1 - i * 11];
    if (!a || !b) continue;
    ctx.beginPath();
    ctx.moveTo(a.x * width, a.y * height);
    ctx.quadraticCurveTo(width * 0.5, height * 0.45, b.x * width, b.y * height);
    ctx.stroke();
  }
}

function drawReportPreview(width, height) {
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(width * 0.06, height * 0.08, width * 0.88, height * 0.82);
  ctx.strokeStyle = "#d7ded9";
  ctx.strokeRect(width * 0.06, height * 0.08, width * 0.88, height * 0.82);
  const blocks = [
    ["Analysis Summary", 0.1, 0.14, 0.42, 0.09],
    ["Cluster / Annotation", 0.1, 0.28, 0.36, 0.2],
    ["Marker / Pathway", 0.53, 0.28, 0.32, 0.2],
    ["Communication", 0.1, 0.56, 0.36, 0.22],
    ["Spatial Overlay", 0.53, 0.56, 0.32, 0.22]
  ];
  blocks.forEach(([label, x, y, w, h], index) => {
    ctx.fillStyle = index === 0 ? "#edf6f2" : "#f8faf7";
    ctx.fillRect(width * x, height * y, width * w, height * h);
    ctx.strokeStyle = "#d7ded9";
    ctx.strokeRect(width * x, height * y, width * w, height * h);
    ctx.fillStyle = "#18211f";
    ctx.font = "700 15px system-ui";
    ctx.fillText(label, width * x + 16, height * y + 28);
  });
  els.legend.innerHTML = `
    <div class="legend-item"><span class="swatch" style="background:#226c5b"></span><span>HTML report</span></div>
    <div class="legend-item"><span class="swatch" style="background:#3f6ea8"></span><span>JSON provenance</span></div>
    <div class="legend-item"><span class="swatch" style="background:#cb5c46"></span><span>PDF export</span></div>
  `;
}

async function uploadDataset(event) {
  event.preventDefault();
  if (!state.apiAvailable && location.protocol === "file:") {
    els.uploadOutput.textContent = "当前是 file:// 离线模式。请用本地 server 打开：PYTHONPATH=src .venv/bin/python -m bioframe.webapp --port 8899";
    return;
  }
  const files = Array.from(els.dataFile.files || []);
  if (!files.length) {
    els.uploadOutput.textContent = "请选择至少一个文件。单细胞分析通常上传 `.h5ad`；空间分析可以上传 SpatialData 相关文件或 bundle。";
    return;
  }
  const data = new FormData();
  data.append("analysis_type", els.analysisType.value);
  data.append("dataset_id", els.datasetId.value);
  data.append("scenario_id", state.activeScenario.id);
  files.forEach((file) => data.append("files", file, file.name));
  els.uploadOutput.textContent = "上传中...";
  try {
    const response = await fetch("/api/upload", { method: "POST", body: data });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
    const dataset = payload.dataset;
    els.uploadOutput.textContent = [
      `status: ${payload.status}`,
      `dataset_id: ${dataset.dataset_id}`,
      `source_format: ${dataset.source_format}`,
      dataset.summary?.shape ? `shape: ${dataset.summary.shape.join(" x ")}` : `files: ${dataset.files.length}`,
      `source_path: ${dataset.source_path}`
    ].join("\n");
    await refreshDatasets();
    els.datasetSelect.value = dataset.dataset_id;
  } catch (error) {
    els.uploadOutput.textContent = `upload failed: ${error.message}`;
  }
}

async function runEvaluation(event) {
  event.preventDefault();
  if (state.apiAvailable) {
    await runServerEvaluation();
    return;
  }
  let progress = 0;
  const startedAt = performance.now();
  els.jobState.textContent = "Running";
  els.jobProgress.style.width = "0%";
  els.jobOutput.textContent = [
    "创建 evaluation job...",
    `scenario: ${state.activeScenario.id}`,
    `route: ${state.route}`,
    `dataset: ${els.datasetSelect.value}`,
    `scale: ${els.scaleSelect.value}`,
    `module: ${els.moduleSelect.value}`
  ].join("\n");

  const timer = setInterval(() => {
    progress += 11 + Math.random() * 17;
    const elapsed = (performance.now() - startedAt) / 1000;
    els.jobRuntime.textContent = `${elapsed.toFixed(1)}s`;
    els.jobProgress.style.width = `${Math.min(100, progress)}%`;
    if (progress >= 100) {
      clearInterval(timer);
      els.jobState.textContent = "Complete";
      els.jobOutput.textContent = buildJobOutput(elapsed);
    }
  }, 220);
}

async function runServerEvaluation() {
  const startedAt = performance.now();
  els.jobState.textContent = "Running";
  els.jobProgress.style.width = "25%";
  els.jobOutput.textContent = "提交到本地 BioFrame API...";
  const payload = {
    scenario_id: state.activeScenario.id,
    route: state.route,
    dataset_id: els.datasetSelect.value,
    scale: els.scaleSelect.value,
    module: els.moduleSelect.value,
    materialize: els.materializeToggle.checked
  };
  try {
    const response = await fetch("/api/eval-run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const job = await response.json();
    if (!response.ok) throw new Error(job.error || `HTTP ${response.status}`);
    const elapsed = (performance.now() - startedAt) / 1000;
    els.jobState.textContent = "Complete";
    els.jobRuntime.textContent = `${elapsed.toFixed(1)}s`;
    els.jobProgress.style.width = "100%";
    els.jobOutput.textContent = [
      `status: ${job.status}`,
      `job_id: ${job.job_id}`,
      `dataset_id: ${job.dataset_id}`,
      `scenario: ${job.scenario_id}`,
      `route: ${job.route}`,
      `server_seconds: ${job.seconds.toFixed(3)}`,
      "",
      "artifacts:",
      `- job_json: ${job.artifacts.job_json}`,
      `- report_html: ${job.artifacts.report_html}`,
      "",
      "metrics:",
      JSON.stringify(job.metrics, null, 2)
    ].join("\n");
    await refreshJobs({ selectLatest: true });
  } catch (error) {
    els.jobState.textContent = "Failed";
    els.jobProgress.style.width = "100%";
    els.jobOutput.textContent = `eval-run failed: ${error.message}`;
  }
}

function buildJobOutput(elapsed) {
  const scenario = state.activeScenario;
  const route = state.route === "bioframe" ? "BioFrame manifest + layouts" : "AnnData/SpatialData native objects";
  return [
    `status: complete`,
    `elapsed_ui_simulation: ${elapsed.toFixed(2)}s`,
    `scenario: ${scenario.title}`,
    `execution_route: ${route}`,
    `scale_target: ${scenario.samples} x ${scenario.cells}`,
    "",
    "planned_outputs:",
    "- benchmark.json",
    "- analysis_report.html",
    "- analysis_report.pdf",
    scenario.domain.includes("spatial") ? "- spatial_report.html" : "- spatial_report.html: skipped for non-spatial scenario",
    "- provenance.json",
    "- exported_view.h5ad or spatialdata-compatible package",
    "",
    "modules:",
    ...scenario.required.map((item) => `- ${item}`),
    "",
    "next_engine_hook:",
    "bioframe eval-run --scenario " + scenario.id + " --route " + state.route
  ].join("\n");
}

document.querySelectorAll(".route").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".route").forEach((item) => item.classList.remove("active"));
    button.classList.add("active");
    state.route = button.dataset.route;
    renderMetrics();
  });
});

document.querySelectorAll(".tab").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
    button.classList.add("active");
    state.view = button.dataset.view;
    seedPoints();
    drawView();
  });
});

els.overlaySelect.addEventListener("change", () => {
  state.overlay = els.overlaySelect.value;
  seedPoints();
  drawView();
});
els.densityRange.addEventListener("input", () => {
  state.density = els.densityRange.value;
  seedPoints();
  drawView();
});
document.querySelector("#resetView").addEventListener("click", drawView);
document.querySelector("#exportView").addEventListener("click", () => {
  const link = document.createElement("a");
  link.download = `${state.activeScenario.id}-${state.view}-${state.overlay}.png`;
  link.href = els.canvas.toDataURL("image/png");
  link.click();
});
els.uploadForm.addEventListener("submit", uploadDataset);
els.form.addEventListener("submit", runEvaluation);
els.refreshJobs.addEventListener("click", () => refreshJobs());
window.addEventListener("resize", drawView);

renderScenarios();
renderAcceptance();
selectScenario(scenarios[0]);
refreshDatasets();
refreshJobs();
