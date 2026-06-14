# 本地 ASR 配置化 + 短视频字幕优化方案

## Summary

第一版分两条线做：

- **本地 ASR**：不改安装流程，基于现有 WhisperX 本地后端，增加模型、设备、compute type、batch size 的运行时配置和 UI。
- **字幕优化**：不替换现有翻译流水线，新增翻译后的“短视频字幕优化”阶段，基于文件名标题 + 本地 embedding 模型 + LLM，给每句字幕打状态：`star` 星标、`pending` 待定、`discard` 丢弃。

默认只影响字幕编辑器和 FCPXML 导出，不破坏原字幕生成、配音流水线。

## Key Changes

### 1. 本地 ASR 模型与 CUDA 配置

新增 `whisper.local` 配置：

```yaml
whisper:
  local:
    model_source: "auto"          # auto | hf | local_path
    model: "large-v3"
    local_path: ""
    zh_force_belle: true
    device: "auto"                # auto | cuda | cpu
    compute_type: "auto"          # auto | float16 | int8_float16 | int8
    batch_size: 0                 # 0 = auto
```

实现规则：

- `device=auto`：有 CUDA 用 `cuda`，否则 `cpu`。
- `device=cuda` 但不可用：直接报清晰错误，不静默降级。
- `compute_type=auto`：CUDA 默认 `float16`，CPU 默认 `int8`。
- 中文默认继续使用 Belle 模型；关闭 `zh_force_belle` 后允许使用用户指定模型。
- `model_source=local_path` 时从 `whisper.local.local_path` 加载；否则按 HuggingFace/faster-whisper 模型名加载。
- Sidebar 在 `WhisperX Runtime = local` 时显示本地 ASR 高级配置和 CUDA 状态。

### 2. 字幕优化数据模型

扩展 `subtitle_master.xlsx`，新增列：

```text
status              # star | pending | discard
relevance_score     # float, 与标题/文件名的 embedding 相似度
discard_reason      # blacklist | low_relevance | llm | manual | ""
optimization_note   # LLM/规则给出的简短原因
suggested_order     # 可选，优化建议排序
```

兼容现有列：

- `is_hook=True` 等价于 `status=star`。
- 旧 master 无这些列时自动补齐，默认 `status=pending`。

### 3. 短视频字幕优化阶段

新增优化入口，放在字幕编辑器中，不进入 `_1`～`_12` 主流水线。

流程：

1. 从当前视频文件名提取标题锚点，用户可在 UI 中手动改。
2. 读取 UI/config 中的黑名单短语。
3. 命中黑名单的字幕直接标为 `discard`，原因 `blacklist`。
4. 使用本地 embedding 模型计算每句字幕与标题的相关性。
5. 相关性和上下文交给 LLM，输出：
   - 语序优化后的 `Translation`
   - `status`
   - `optimization_note`
   - 可选 `suggested_order`
6. 置信度不足或 LLM 不确定的句子标为 `pending`。
7. 用户可手动改状态，特别是手动星标金句。

默认 embedding 模型：

```text
sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

新增依赖：

```text
sentence-transformers
```

### 4. UI 与导出行为

字幕编辑器新增：

- 标题/主题输入框，默认使用视频文件名。
- 黑名单 textarea，配置持久化。
- “运行字幕优化”按钮。
- `status` 下拉列：星标 / 待定 / 丢弃。
- 星标行可手动设置。
- 丢弃行默认仍显示，但导出时排除。

FCPXML 导出规则：

- 默认排除 `status=discard` 的字幕。
- `star` 和 `pending` 都保留。
- 若用户选择 sequential 时间轴，只对保留字幕重新顺排。
- 原始 `start/end` 不覆盖。

## Test Plan

- ASR 配置：
  - mock `torch.cuda.is_available()` 测试 `auto/cuda/cpu` 选择。
  - `cuda` 不可用时确认抛出明确错误。
  - 本地路径、HF 模型名、中文 Belle 强制逻辑分别测试。
- 字幕优化：
  - 黑名单命中直接 `discard`。
  - embedding 相似度写入 `relevance_score`。
  - LLM 返回非法 status 时校验失败。
  - 旧 master 自动补齐新增列。
  - 手动星标后 `status=star` 与 `is_hook=True` 保持一致。
- UI：
  - Streamlit AppTest 确认本地 ASR 配置区只在 local runtime 显示。
  - 字幕编辑器显示标题、黑名单、优化按钮、status 列。
- 导出：
  - FCPXML 不包含 `discard` 行。
  - sequential 导出只重排保留行，且不修改原始 `start/end`。

## Assumptions

- 第一版只支持 WhisperX/faster-whisper 兼容模型，不新增其他 ASR 引擎。
- CUDA 安装流程沿用现有 `install.py`，本次只做运行时配置和诊断显示。
- 字幕优化只作用于 `subtitle_master.xlsx` 和编辑器导出，不影响配音任务。
- 文件名作为相关性标题锚点；用户可在 UI 中修改。
- 黑名单由 UI/config 维护，命中后自动丢弃，但用户仍可手动改回 `pending` 或 `star`。
