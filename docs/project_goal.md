# BioFrame Project Goal

## North Star

BioFrame 要成为面向 cell-level spatial multi-omics analysis and training
的下一代统一格式与统一表示。

它的长期目标不是只做一个更快的矩阵读取器，而是提供一种能够同时表达
single-cell omics、spatial transcriptomics、spatial proteomics、H&E、
mIF、segmentation、geometry、image patches、provenance 与 training
artifacts 的 future common representation。

## Current Positioning

BioFrame 现阶段不应被表述为要替代、淘汰或取代 AnnData / SpatialData。

更准确的定位是：

- 尊重 AnnData / SpatialData 作为当前生态接口。
- 与既有 h5ad、AnnData、SpatialData 工作流互操作。
- generalize beyond matrix-centered and object-container-centered workflows。
- 探索未来 cell-level spatial multi-omics 的统一表示。

我们优先把 BioFrame 做成：

- 面向单细胞级空间多组学的统一 schema / logical IR。
- 面向高级分析与在线分析的 workload-aware physical layout。
- 统一训练底座。
- 透明加速层。
- 面向生态互操作的 reversible exchange bridge。

换句话说，BioFrame 应该让现有生态里的数据可以无痛进入更快的分析路径和更稳定的模型训练路径，同时保留回到原生态格式的能力。

论文与对外表达建议使用：

- `generalize beyond`
- `interoperable`
- `future common representation`
- `unified representation`
- `workload-aware representation`

避免使用：

- `replace`
- `obsolete`
- `supersede`
- `AnnData/SpatialData is insufficient`
- `canonical store` 作为近期产品承诺

## Ecological Friendliness

BioFrame 必须生态友好，不能制造新的数据孤岛。

核心要求：

- 能无损读入 h5ad。
- 能无损导出 h5ad。
- 尽可能兼容 AnnData / SpatialData 工作流。
- 对用户来说，BioFrame 应该像一个透明的加速与训练底座，而不是强迫所有人立刻迁移到一个全新的 canonical store。
- 与现有工具链的互操作能力是产品可信度的一部分，不是附属功能。

## Unified Schema / Unified Representation

BioFrame 使用同一套 schema 表达单细胞多组学与单细胞级空间多组学数据。

这套 schema 需要覆盖：

- dissociated single-cell omics。
- spatial transcriptomics。
- spatial proteomics。
- H&E histology。
- multiplex immunofluorescence / mIF。
- cell / nucleus segmentation。
- geometry、regions、boundaries、neighborhoods。
- image tiles / image patches / media references。
- 单细胞表达矩阵与多组学 assay。
- 空间坐标、geometry、segmentation、image/media 引用。
- metadata hierarchy，例如 donor、sample、batch、cell 等层级。
- provenance 与 source map。
- analysis view。
- training view。
- 面向 AI 训练的数据 split、shard、token、label 与 leakage audit。

逻辑 schema 可以保持统一、清晰、可追踪；物理 layout 可以为了分析和训练吞吐而高度优化、按需物化。

## Delivery Principle

BioFrame 的交付路径应该按需分层，而不是默认强迫用户承担所有派生布局成本。

当前 profile 边界：

- `minimal`: 低成本、可逆、lossless receiver。
- `analysis`: 为 metadata query、matrix slice、spatial query、AnnData view 等高级分析加速。
- `training`: 为模型预训练和 DataLoader 提供高吞吐训练分片。
- `full`: 用于压力测试、release evidence 和完整能力验收。

## Online Analysis

BioFrame 也应该成为单细胞与空间组学在线分析服务的数据后端。

在线分析指的是：用户不需要先把整个 AnnData / SpatialData 对象加载到内存中，而是通过服务端 API 或交互式前端，对大型 atlas 执行低延迟查询、切片、聚合、可视化和训练样本抽取。

在线分析需要支持：

- metadata filter，例如按 cell type、donor、sample、batch、disease state 查询细胞集合。
- metadata point lookup，例如按 cell ID 批量取标签、QC 指标或层级 metadata。
- matrix cell slice，例如取一批细胞的表达向量。
- matrix feature slice，例如取 marker gene 或 gene panel 在所有细胞中的表达。
- embedding / UMAP / scVI 坐标读取。
- spatial window query 和 radius query。
- geometry / segmentation / image patch 的按需读取。
- AnnData-like view，用于让既有分析代码在 BioFrame 后端上工作。
- online-to-training handoff，即从在线筛选结果直接生成训练 batch 或 training shard 采样计划。

在线分析的核心产品目标：

- 大型数据集不需要整体读入内存。
- 常见交互查询应在毫秒到百毫秒级返回。
- 查询路径应可被审计、复现，并与 training split / provenance 兼容。
- 同一份 BioFrame 数据可以同时服务分析前端和模型训练，不需要维护两套割裂的数据副本。

## Working Definition Of Success

BioFrame 被证明可行，不是因为它拥有最大的单个数据集，而是因为它能在真实大规模单细胞和空间数据上同时证明：

- 可以接住现有生态数据。
- 可以保持可逆。
- 可以提供高性能 metadata 查询。
- 可以提供高性能 matrix slice。
- 可以提供空间查询能力。
- 可以提供训练/DataLoader 友好的物理布局。
- 可以被打包、验证、审计和复现。

## Acceptance Criteria

BioFrame 的验收标准必须量化，并且按 profile 与 workload 分层。

### Dataset Scale Gates

当前可行性验收至少覆盖：

- 单细胞真实数据：>= 500k cells，>= 10k genes。
- 空间组学压力数据：>= 1M observations，包含空间坐标或空间 query workload。
- 当前已验收对象：
  - CELLxGENE real 815k: 815,769 cells x 35,477 genes。
  - Xenium replicated 1M: 1,000,000 observations x 543 features。

true CELLxGENE 1M 是未来 scale-extension gate，不是当前 feasibility gate。

### Interop Gates

`minimal` profile 必须满足：

- h5ad import 成功。
- manifest validation 成功。
- source map / provenance 可追踪。
- h5ad round-trip export 对 h5ad 数据集通过结构与抽样数值一致性检查。
- 对无空间 h5ad，spatial gates 可以跳过，但不能失败。

目标阈值：

- round-trip: pass。
- import / export: 不丢失 obs、var、X、raw、obsm、uns 的已支持字段。
- category order: 保持 pandas categorical dictionary / order。

### Storage Gates

Storage gate 应按 delivery profile 解释，不能只看 full artifact 总大小。

当前建议阈值：

- `minimal` delivery profile storage amplification: <= 1.0x 到 1.3x。
- broad scRNA `analysis` profile storage amplification: <= 1.6x。
- broad scRNA `training` profile storage amplification: <= 2.0x。
- `full` profile 可以更大，因为它同时携带 minimal + analysis + training 派生布局；full 主要用于 pressure test 与 release evidence，不应作为用户默认落盘成本。

当前证据：

- CELLxGENE real 815k minimal profile: 0.819x。
- CELLxGENE real 815k analysis profile: 1.533x。
- CELLxGENE real 815k training profile: 1.660x。
- CELLxGENE real 815k full artifact: 4.012x。

### Online Analysis Latency Gates

`analysis` profile 必须证明在线分析路径可用。

当前建议阈值：

- metadata filter p95: <= 10 ms。
- metadata point lookup p95: <= 10 ms。
- matrix cell slice p95 for interactive-sized batches: <= 50 ms。
- AnnData-like view p95 for capped views: <= 100 ms。
- spatial window query p95: <= 50 ms。
- spatial radius query p95: <= 50 ms。

当前证据：

- CELLxGENE real 815k:
  - metadata query p95: 3.865 ms。
  - matrix slice p95: 12.852 ms。
  - AnnData view p95: 36.748 ms。
- Xenium replicated 1M:
  - metadata query p95: 1.395 ms。
  - matrix slice p95: 34.918 ms。
  - AnnData view p95: 40.207 ms。
  - spatial window p95: 47.210 ms。
  - spatial radius p95: 13.130 ms。

### Training Gates

`training` profile 必须证明 DataLoader-friendly 训练路径可用。

当前建议阈值：

- training shard read throughput: >= 50,000 samples/sec。
- training span-to-payload ratio: <= 4.0x。
- training benchmark errors: none。
- split leakage violations: none。
- training risk flags: none for release-quality biological datasets; documented/allowed for synthetic or replicated pressure designs.

当前证据：

- CELLxGENE real 815k:
  - training throughput: 103,823 samples/sec。
  - span-to-payload ratio: 3.909x。
  - split leakage: none。
  - training errors: none。
- Xenium replicated 1M:
  - training throughput: 140,432 samples/sec。
  - span-to-payload ratio: 3.905x。
  - split leakage: none。
  - risk flag: `metadata_imbalance:segmentation_method`, documented as replicated pressure-test design warning。

### Delivery And Release Gates

Release-quality evidence must include:

- delivery dashboard pass。
- delivery package verification pass。
- source identity checks。
- no failed gates。
- warnings explicitly classified as acceptable or future work。

Current package evidence:

- `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit.tar.gz`
- verification status: pass。

## Current Evidence Baseline

当前可行性证据包括：

- CELLxGENE real 815k: 815,769 cells x 35,477 genes。
- Xenium replicated 1M: 1,000,000 observations x 543 features。
- h5ad round-trip export pass。
- delivery dashboard pass。
- delivery package verification pass。

## Paper Experiment Tracking

BIBM 2026 full paper 准备相关实验统一记录在：

- `docs/bibm_2026_experiment_log.md`

后续 AnnData backed baseline、BioFrame analysis-layout 对比、feature slice
baseline、delivery profile storage amplification、round-trip h5ad
verification、training shard throughput 与 split leakage audit 的实验过程、
命令、输出路径和结论，都应追加到该日志中，避免散落在论文撰写线程。

顶会级系统论文还需要更宽的 baseline 矩阵，而不只是 backed AnnData：

- AnnData backed。
- AnnData in-memory / CSR。
- SpatialData / Zarr。
- TileDB-SOMA 或 CELLxGENE Census。
- 普通 Zarr + Parquet + SQLite 组合。
- OME-Zarr / image stack 相关路径。

详细实验矩阵、不可比原因代码和 claim 降级规则记录在：

- `docs/system_paper_baseline_matrix.md`

true CELLxGENE 1M 是未来 scale-extension 补测目标，不是当前可行性证明的阻塞项。

## Update Policy

这个文件是 BioFrame 的项目北极星文档。

当我们改变阶段目标、产品定位、schema 边界、profile 定义或可行性证据时，应同步更新本文档。
