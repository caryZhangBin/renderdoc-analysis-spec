# Shader 绑定浪费分析器 (shader_bindings)

## 概述

检测绑定了资源但 Shader 编译器标记为静态未使用的资源槽位 (SRV/UAV/CBV)。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `shader_bindings` |
| 类名 | `ShaderBindingAnalyzer` |
| 分析类型 | 遍历分析 (需要遍历每个 DrawCall) |
| 源文件 | `analyzers/shader_bindings.py` |

---

## 资源类型说明

| 类型 | 全称 | 说明 |
|------|------|------|
| **SRV** | Shader Resource View | 纹理/Buffer 只读资源 |
| **UAV** | Unordered Access View | 读写资源 (Compute/RW Texture) |
| **CBV** | Constant Buffer View | 常量缓冲区 |

---

## 输出指标

### 基础统计

| 指标 | 类型 | 说明 |
|------|------|------|
| `total_bindings` | int | 总绑定数 |
| `unused_bindings` | int | 未使用的绑定数 |
| `total_draws` | int | 总 Draw 数 |
| `draws_with_waste` | int | 存在浪费的 Draw 数 |

### 分类统计

| 指标 | 类型 | 说明 |
|------|------|------|
| `binding_stats.SRV` | {total, unused} | SRV 绑定统计 |
| `binding_stats.UAV` | {total, unused} | UAV 绑定统计 |
| `binding_stats.CBV` | {total, unused} | CBV 绑定统计 |

### Top N 列表

| 指标 | 阈值 | 排序 | 字段 |
|------|------|------|------|
| `worst_draws` | >= 3 | 按未使用数降序 | eid, unused_count |

---

## 报告示例

```
============================================================
  🔗 Shader 绑定浪费
============================================================
    总绑定数:             2300
    未使用绑定:             65 (2.8%)
    存在浪费的 Draw:       234 (15.4%)

    按类型统计:
      SRV: 45/1200 (3.8%)
      UAV: 12/300 (4.0%)
      CBV: 8/800 (1.0%)
```

---

## 检测原理

### 静态未使用标记

Shader 编译器会分析代码路径，标记编译时确定不会被使用的资源绑定：

```python
# 获取资源绑定
ro_resources = pipe.GetReadOnlyResources(stage)  # SRV
rw_resources = pipe.GetReadWriteResources(stage)  # UAV
cb_bindings = pipe.GetConstantBlocks(stage, False)  # CBV

for binding in ro_resources:
    if binding.descriptor.resource != rd.ResourceId.Null():
        # 资源已绑定
        if binding.access.staticallyUnused:
            # 但编译器标记为未使用
            unused_count += 1
```

### 检测的着色器阶段

| 阶段 | 说明 |
|------|------|
| Vertex | 顶点着色器 |
| Pixel | 像素/片段着色器 |
| Geometry | 几何着色器 |
| Hull | 曲面细分控制着色器 |
| Domain | 曲面细分求值着色器 |

---

## 常见浪费原因

| 原因 | 说明 |
|------|------|
| Uber Shader | 包含多个功能分支，部分分支不使用某些资源 |
| 材质变体 | 材质系统绑定了完整槽位但 Shader 变体未使用 |
| 引擎默认绑定 | 引擎统一绑定了全局资源 |
| 调试资源 | 开发期绑定的调试纹理 |

---

## 使用场景

- 检测 Uber Shader 的资源浪费
- 验证材质系统的绑定效率
- 发现冗余的全局资源绑定
- 分析 Compute Shader 的 UAV 使用

---

## 优化建议

| 问题 | 建议 |
|------|------|
| SRV 浪费率高 | 考虑使用 Shader 变体或 Bindless |
| CBV 浪费 | 拆分 Constant Buffer 为多个小 Buffer |
| UAV 浪费 | 检查 Compute Shader 的资源依赖 |
| 单 Draw 浪费多 | 检查材质绑定逻辑 |

---

## 局限性

| 局限 | 说明 |
|------|------|
| 仅静态分析 | 不检测运行时动态未使用的资源 |
| 依赖编译器 | 需要 Shader 编译器正确标记 |
| 不计带宽 | 仅统计数量，不计算浪费带宽 |

---

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| 最差 Draw 阈值 | 3 | 未使用绑定数 >= 此值记入 Top N |
| Top N 上限 | 50 | 记录的最大条目数 |

---

## 相关 API

| API | 说明 |
|-----|------|
| `pipe.GetShader(stage)` | 获取着色器资源 ID |
| `pipe.GetReadOnlyResources(stage)` | 获取 SRV 绑定列表 |
| `pipe.GetReadWriteResources(stage)` | 获取 UAV 绑定列表 |
| `pipe.GetConstantBlocks(stage, False)` | 获取 CBV 绑定列表 |
| `binding.descriptor.resource` | 绑定的资源 ID |
| `binding.access.staticallyUnused` | 是否静态未使用 |
| `rd.ResourceId.Null()` | 空资源 ID |
