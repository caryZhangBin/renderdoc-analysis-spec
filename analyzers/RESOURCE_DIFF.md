# 资源 Diff 对比器 (resource_diff)

## 概述

对比两帧 (开启 **Ref All Resources**) 的 GPU 资源差异，检测显存泄漏、资源残留和闲置资源。
与单帧分析器不同，此模块属于 **comparators/** 层，输入为两个资源快照，执行纯集合运算。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `resource_diff` |
| 类名 | `ResourceSnapshotCollector` + `ResourceDiffComparator` |
| 分析类型 | 多帧对比 (需要两个 RDC 快照) |
| 源文件 | `comparators/resource_diff.py` |
| 入口脚本 | `android/run_resource_diff.py` |

---

## 设计动机

在 RenderDoc 中开启 **Ref All Resources** 后抓帧，会将当前 GPU 上所有存活的资源（即使当帧未被引用）全部记录下来。通过在不同时间点分别抓取两帧，对比两帧的资源集合差异，可以检测：

| 检测项 | 说明 |
|--------|------|
| **新增资源 (B-A)** | 帧B 存在但帧A 不存在的资源，可能是泄漏 |
| **消失资源 (A-B)** | 帧A 存在但帧B 不存在的资源，已被正确释放 |
| **大小变化** | 共有资源中大小发生变化，可能是动态 buffer resize |
| **闲置资源** | 存活在显存中但当帧未被任何 Draw/Dispatch 引用 |
| **泄漏嫌疑** | 新增 且 闲置 = 高概率泄漏 |

---

## 核心概念

### Ref All Resources

RenderDoc Launch Application 界面中开启此选项后，抓帧时会记录 GPU 上所有存活的资源对象，而不仅仅是当帧 Draw 引用到的资源。这使得"显存全量快照"成为可能。

### 资源快照 (Snapshot)

从 `ReplayController` 中提取的可序列化 Python 字典，包含：

```python
{
    'textures':       {int_id: {info_dict}},      # 纹理列表
    'buffers':        {int_id: {info_dict}},       # 缓冲区列表
    'referenced_ids': set(int),                     # 当帧实际引用的资源 ID
    'texture_count':  int,
    'buffer_count':   int,
    'texture_size':   int,                          # 字节
    'buffer_size':    int,                          # 字节
    'total_size':     int,                          # 字节
}
```

### 闲置资源 (Idle Resource)

存活在显存中但当帧未被任何 Action (Draw/Dispatch/Clear) 引用的资源。通过遍历 Action 树，收集每个 Draw/Dispatch 的 SRV/UAV/CBV/RT/VB/IB 引用，构建 `referenced_ids` 集合。不在此集合中的资源即为闲置。

### 泄漏嫌疑 (Leaked Suspect)

```
泄漏嫌疑 = 新增资源 (B-A) ∩ 闲置资源 (帧B)
         = added_ids - referenced_ids_b
```

即：帧B 新增的资源中，又不被帧B 的 Draw 引用的部分 → 高概率为泄漏。

---

## 架构设计

### 两层分离

```
┌─────────────────────────────────────────────────┐
│ ResourceSnapshotCollector                        │
│ ├── 输入: ReplayController + renderdoc 模块       │
│ ├── 职责: 提取资源快照 (含引用分析)                │
│ └── 输出: snapshot dict                           │
├─────────────────────────────────────────────────┤
│ ResourceDiffComparator                           │
│ ├── 输入: snapshot_a, snapshot_b                  │
│ ├── 职责: 集合运算 + 分类汇总 + 报告格式化         │
│ └── 输出: diff dict → 报告文本                    │
└─────────────────────────────────────────────────┘
```

**关键设计**：`ResourceDiffComparator` 是纯数据操作，不依赖 RenderDoc API，可单元测试。

### 串行快照模式

为避免移动设备 OOM（两个大 RDC 同时打开），采用串行模式：

```
打开帧A → 提取快照A → 关闭帧A → 打开帧B → 提取快照B → 关闭帧B → Diff 对比
```

---

## 输出指标

### 总览表

| 指标 | 说明 |
|------|------|
| 资源总数 (A/B) | 纹理 + 缓冲区总数 |
| 纹理数量 (A/B) | 纹理资源数 |
| 缓冲区数量 (A/B) | 缓冲区资源数 |
| 总显存 (A/B) | 纹理 + 缓冲区字节总和 |
| 闲置资源数 (A/B) | 存活但未被引用的资源数 |
| 闲置显存 (A/B) | 闲置资源的字节总和 |

### 集合运算结果

| 指标 | 说明 |
|------|------|
| `common_count` | 共有资源数 (A∩B) |
| `added_count` | 新增资源数 (B-A) |
| `removed_count` | 消失资源数 (A-B) |
| `added_total_size` | 新增资源总大小 |
| `removed_total_size` | 消失资源总大小 |

### 泄漏检测结果

| 指标 | 说明 |
|------|------|
| `leaked_suspects` | 泄漏嫌疑列表 (新增 + 闲置) |
| `leaked_total_size` | 泄漏嫌疑总大小 |

### 分类统计

| 指标 | 说明 |
|------|------|
| `added_by_type` | 新增资源按类型 (texture/buffer) 分类 |
| `added_tex_by_format` | 新增纹理按格式 (R8G8B8A8_UNORM 等) 分类 |
| `size_changed` | 共有资源中大小发生变化的列表 |

---

## 报告示例

```
======================================================================
  🔍 资源 Diff 对比 (Ref All Resources)
======================================================================

  ┌─────────────────────┬────────────────┬────────────────┬──────────────┐
  │ 指标                │ 帧A (基准)     │ 帧B (对比)     │ 变化         │
  ├─────────────────────┼────────────────┼────────────────┼──────────────┤
  │ 资源总数            │           1234 │           1567 │       +333 ⚠️│
  │ 纹理数量            │            456 │            678 │       +222 ⚠️│
  │ 缓冲区数量          │            778 │            889 │       +111 ⚠️│
  │ 总显存              │      512.00 MB │      743.02 MB │ +231.02 MB ⚠️│
  │ 闲置资源数          │            120 │            453 │       +333 ⚠️│
  │ 闲置显存            │       80.00 MB │      311.02 MB │ +231.02 MB ⚠️│
  └─────────────────────┴────────────────┴────────────────┴──────────────┘

  📊 集合运算:
    共有资源 (A∩B):    1234
    新增资源 (B-A):     333  (231.02 MB)
    消失资源 (A-B):       0  (0 B)

  📦 新增资源按类型:
       texture:  222 个     200.00 MB
        buffer:  111 个      31.02 MB

  🎨 新增纹理按格式:
    R8G8B8A8_UNORM                   100 个     120.00 MB
    R16G16B16A16_FLOAT                50 个      60.00 MB
    ...

----------------------------------------------------------------------
  🚨 泄漏嫌疑: 333 个资源  (231.02 MB)
     (帧B新增 且 当帧未被任何 Draw 引用)

      1. Tex 2048x2048 R8G8B8A8_UNORM Mip:11    16.00 MB
      2. Tex 1024x1024 R16G16B16A16_FLOAT Mip:1   8.00 MB
      ...

======================================================================
  📈 净显存增长: 231.02 MB
  🚨 其中泄漏嫌疑占: 231.02 MB (100.0%)
======================================================================
```

---

## ResourceSnapshotCollector 详细设计

### 引用资源收集

遍历所有 Draw/Dispatch Action，回放到每个事件点 (`SetFrameEvent`)，收集以下绑定资源：

| 资源类型 | API | 说明 |
|----------|-----|------|
| SRV | `pipe.GetReadOnlyResources(stage)` | 各 Shader 阶段的只读纹理/缓冲区 |
| UAV | `pipe.GetReadWriteResources(stage)` | 各 Shader 阶段的读写资源 |
| CBV | `pipe.GetConstantBlocks(stage, False)` | Constant Buffer |
| Render Target | `pipe.GetOutputTargets()` | 输出颜色目标 |
| Depth Target | `pipe.GetDepthTarget()` | 深度/模板目标 |
| Vertex Buffer | `pipe.GetVBuffers()` | 顶点缓冲区 |
| Index Buffer | `pipe.GetIBuffer()` | 索引缓冲区 |

### 检测的 Shader 阶段

```python
_STAGES = [
    ShaderStage.Vertex,
    ShaderStage.Fragment,
    ShaderStage.Geometry,
    ShaderStage.Hull,
    ShaderStage.Domain,
    ShaderStage.Compute,
]
```

### 纹理信息字段

| 字段 | 说明 |
|------|------|
| `id` | 资源 ID (int) |
| `type` | `'texture'` |
| `name` | 资源名称 |
| `width`, `height`, `depth` | 尺寸 |
| `format` | 格式名称 (如 `R8G8B8A8_UNORM`) |
| `mips` | Mipmap 层数 |
| `array_size` | 数组大小 |
| `size` | 字节大小 |
| `dims` | 格式化尺寸字符串 (如 `2048x2048`) |
| `is_cubemap` | 是否 CubeMap |
| `msaa` | MSAA 采样数 |

### 缓冲区信息字段

| 字段 | 说明 |
|------|------|
| `id` | 资源 ID (int) |
| `type` | `'buffer'` |
| `name` | 资源名称 |
| `size` | 字节大小 |

---

## ResourceDiffComparator 详细设计

### 集合运算

```python
ids_a = set(all_a.keys())    # 帧A 所有资源 ID
ids_b = set(all_b.keys())    # 帧B 所有资源 ID

common_ids  = ids_a & ids_b  # 共有
added_ids   = ids_b - ids_a  # 新增 (B 有 A 没有)
removed_ids = ids_a - ids_b  # 消失 (A 有 B 没有)
```

### 泄漏检测

```python
ref_b = snapshot_b['referenced_ids']            # 帧B 引用的资源
leaked_suspect_ids = added_ids - ref_b           # 新增 且 未引用
leaked_suspects = [all_b[rid] for rid in leaked_suspect_ids]
```

### 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| TOP_N | 15 | 报告中每类列表的最大显示条目数 |

---

## 执行流程 (Android)

```
┌──────────────────────┐
│ 1. 解析命令行参数     │  rdc_a, rdc_b, --port
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 2. 连接 Remote Server │  localhost:{port}
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 3. 上传帧A → 回放     │  CopyCaptureToRemote + OpenCapture
│    提取快照A          │  ResourceSnapshotCollector.collect()
│    关闭帧A 回放       │  controller.Shutdown()
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 4. 上传帧B → 回放     │  同上
│    提取快照B          │
│    关闭帧B 回放       │
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 5. Diff 对比          │  ResourceDiffComparator.compare()
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 6. 格式化报告         │  comparator.format_report(report, diff)
│    保存到 reports/    │
└──────────────────────┘
```

---

## 使用方式

### 命令行

```bash
# Android 远程分析
python run_resource_diff.py <rdc_a> <rdc_b>
python run_resource_diff.py <rdc_a> <rdc_b> --port 39920
```

### 运行前置条件

1. Android 设备上 RenderDoc Remote Server 已启动
2. ADB 端口转发已设置:
   ```bash
   adb forward tcp:39920 localabstract:renderdoc_39920
   ```
3. 两个 RDC 均在 Launch 时开启了 **Ref All Resources**
4. PC 上的 RenderDoc GUI **已关闭**（避免连接冲突）

### 常见错误与修复

| 错误 | 原因 | 修复 |
|------|------|------|
| `Remote side of network connection is busy` | RenderDoc GUI 占用连接 | 关闭 GUI，`adb forward --remove-all`，重新设置转发 |
| OOM 崩溃 | 两个大 RDC 同时打开 | 已通过串行模式解决（打开A→快照→关闭→打开B） |
| `OpenCapture` 返回 None | RDC 文件损坏或设备不兼容 | 检查 RDC 完整性 |

---

## 优化建议

| 问题 | 建议 |
|------|------|
| 大量泄漏嫌疑资源 | 检查资源池/缓存的释放逻辑 |
| 新增纹理集中在某一格式 | 可能是渲染管线某环节的缓存未清理 |
| 净显存持续增长 | 排查 Texture/Buffer 的生命周期管理 |
| 闲置资源过多 | 检查资源预加载策略是否过于激进 |

---

## 局限性

| 局限 | 说明 |
|------|------|
| 依赖 Ref All Resources | 不开启此选项则只记录当帧引用的资源，无法检测闲置 |
| 资源 ID 跨帧不稳定 | RenderDoc 的 ResourceId 在不同抓帧中是独立分配的，共有资源依赖 ID 碰撞检测 |
| 不检测 CPU 侧泄漏 | 仅分析 GPU 可见资源，不涉及 CPU 内存 |
| 假阳性 | 某些资源可能是合法的预分配/缓存（如 Pipeline Cache） |

---

## 相关 API

| API | 说明 |
|-----|------|
| `controller.GetTextures()` | 获取所有纹理资源 |
| `controller.GetBuffers()` | 获取所有缓冲区资源 |
| `controller.GetRootActions()` | 获取根 Action 列表 |
| `controller.SetFrameEvent(eid, True)` | 回放到指定事件 |
| `controller.GetPipelineState()` | 获取当前管线状态 |
| `pipe.GetReadOnlyResources(stage)` | SRV 绑定 |
| `pipe.GetReadWriteResources(stage)` | UAV 绑定 |
| `pipe.GetConstantBlocks(stage, False)` | CBV 绑定 |
| `pipe.GetOutputTargets()` | 渲染目标 |
| `pipe.GetDepthTarget()` | 深度目标 |
| `pipe.GetVBuffers()` | 顶点缓冲区 |
| `pipe.GetIBuffer()` | 索引缓冲区 |
| `rd.CreateRemoteServerConnection()` | 连接远程服务器 |
| `remote.CopyCaptureToRemote()` | 上传 RDC 到设备 |
| `remote.OpenCapture()` | 打开远程回放 |

---

## 相关文档

- [架构设计](../ARCHITECTURE.md) — 系统整体架构
- [内存分析](MEMORY.md) — 单帧内存统计
- [进度指示](PROGRESS_HEARTBEAT.md) — 心跳线程机制
- [报告保存](REPORT_SAVE.md) — 报告归档机制
