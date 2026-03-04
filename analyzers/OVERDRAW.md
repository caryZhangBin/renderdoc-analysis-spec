# Overdraw 估算分析器 (overdraw)

## 概述

估算屏幕过度绘制情况，统计三角形数量并检测高 Overdraw 的 DrawCall。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `overdraw` |
| 类名 | `OverdrawAnalyzer` |
| 分析类型 | 遍历分析 (需要遍历每个 DrawCall) |
| 源文件 | `analyzers/overdraw.py` |

---

## 输出指标

### 基础统计

| 指标 | 类型 | 说明 |
|------|------|------|
| `total_triangles` | int | 总三角形数 |
| `total_vertices` | int | 总顶点数 |
| `total_instances` | int | 总实例数 |
| `main_screen_pixels` | int | 检测到的主屏幕像素数 |
| `avg_overdraw` | float | 估算平均 Overdraw 倍数 |

### Top N 列表

| 指标 | 阈值 | 排序 | 字段 |
|------|------|------|------|
| `high_overdraw_draws` | > 3.0x | 按 Overdraw 降序 | eid, overdraw, triangles, instances |

---

## Overdraw 评级标准

| 评级 | 范围 | 说明 |
|------|------|------|
| ✅ 优秀 | < 2.0x | 几乎无过度绘制 |
| ✅ 良好 | 2.0x ~ 3.0x | 可接受范围 |
| ⚠️ 一般 | 3.0x ~ 5.0x | 需要关注 |
| ❌ 较高 | > 5.0x | 需要优化 |

---

## 报告示例

```
============================================================
  🎨 Overdraw 估算
============================================================
    总三角形数:        1,234,567
    总顶点数:          3,456,789
    总实例数:              2,345
    主屏幕像素:        2,073,600
    估算平均 Overdraw:      3.2x
    评级:                ⚠️ 一般

    高 Overdraw Draw (>3x):
      EID 5678: 8.5x (234,567 三角形)
      EID 6789: 6.2x (156,789 三角形)
      EID 7890: 5.1x (98,765 三角形)
```

---

## 估算原理

### 主屏幕分辨率检测

```python
def _detect_main_resolution(self):
    # 遍历所有纹理，找到 ColorTarget 类型
    textures = controller.GetTextures()
    for tex in textures:
        if tex.creationFlags & rd.TextureCategory.ColorTarget:
            rt_resolutions[(tex.width, tex.height)] += 1
    
    # 选择最常见的非正方形分辨率 (排除 CubeMap/探针)
    # 返回 width × height
```

### Overdraw 估算公式

```
单个 Draw 的 Overdraw = (三角形数 × 平均覆盖像素) / 屏幕总像素

假设: 平均每个三角形覆盖 100 像素
```

### 三角形数计算

```python
# 假设 Triangle List 拓扑
triangles = (num_vertices // 3) * num_instances
```

---

## 检测流程

```
┌─────────────────┐
│ 1. 检测forminresolution │ ←── 初始化时执行
└────────┬────────┘
         ▼
┌─────────────────┐
│ 2. 遍历 DrawCall │
│ 统计三角形/顶点   │
└────────┬────────┘
         ▼
┌─────────────────┐
│ 3. 计算单 Draw   │
│ Overdraw 贡献    │
└────────┬────────┘
         ▼
┌─────────────────┐
│ 4. 标记高 Overdraw│ ←── > 3x 阈值
│ Draw 到 Top N   │
└────────┬────────┘
         ▼
┌─────────────────┐
│ 5. 计算总平均    │
│ Overdraw        │
└─────────────────┘
```

---

## 使用场景

- 评估场景复杂度
- 发现过度绘制严重的 DrawCall
- 辅助 Alpha 混合物体排序优化
- 分析粒子特效的性能影响

---

## 优化建议

| 问题 | 建议 |
|------|------|
| 平均 Overdraw 过高 | 检查透明物体排序 (Front-to-Back) |
| 单个 Draw Overdraw 高 | 检查是否有全屏 Quad 或大粒子 |
| 三角形数过多 | 考虑 LOD 或 Culling |
| 实例数过高 | 检查 Instancing 是否合理 |

---

## 局限性

| 局限 | 说明 |
|------|------|
| 估算值 | 基于假设的平均覆盖像素，非精确值 |
| 不考虑 Early-Z | 实际 GPU 可能通过 Early-Z 剔除 |
| 不考虑 Hi-Z | 不反映 Hi-Z 剔除效果 |
| 假设 Triangle List | 不适用于其他拓扑类型 |

---

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| 平均覆盖像素 | 100 | 假设每个三角形覆盖的像素数 |
| 高 Overdraw 阈值 | 3.0x | 超过此值标记为高 Overdraw |
| Top N 上限 | 50 | 记录的最大条目数 |
| 报告显示数 | 5 | 报告中显示的最大条目 |

---

## 相关 API

| API | 说明 |
|-----|------|
| `controller.GetTextures()` | 获取纹理列表用于检测分辨率 |
| `tex.creationFlags` | 纹理创建标志 |
| `rd.TextureCategory.ColorTarget` | RenderTarget 标志 |
| `action.numIndices` | 索引/顶点数量 |
| `action.numInstances` | 实例数量 |