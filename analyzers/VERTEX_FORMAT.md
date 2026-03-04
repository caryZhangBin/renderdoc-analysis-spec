# 顶点格式深度分析器 (vertex_format)

## 概述

分析帧内所有 Draw Call 的顶点输入格式布局，检测 PSO 碎片化风险、"胖"顶点格式、
以及格式压缩使用情况。为引擎团队提供顶点数据优化方向。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `vertex_format` |
| 类名 | `VertexFormatAnalyzer` |
| 分析类型 | 遍历分析 (需要 SetFrameEvent) |
| 源文件 | `analyzers/vertex_format.py` |

---

## 输出指标

| 指标 | 类型 | 说明 |
|------|------|------|
| `total_draws` | int | 总 Draw 数 |
| `analyzed` | int | 成功分析的 Draw 数 |
| `stream_distribution` | dict | 流数量分布 (1-stream, 2-stream, ...) |
| `stride_distribution` | dict | 各流 stride 值分布 |
| `format_compression` | dict | 8-bit/16-bit/32-bit 分量使用占比 |
| `unique_signatures` | int | 唯一顶点格式签名数量 |
| `signature_details` | list | 各签名详细信息 (流数/属性/格式) |
| `top_fat_layouts` | list | 最"胖"的布局 (按 stride 总和排序) |

---

## 报告示例

```
============================================================
  📐 顶点格式深度分析
============================================================
    分析 Draw 数:             901

  【Stream 数量分布】
    1-stream:   120 (13.3%)
    2-stream:   230 (25.5%)
    3-stream:     0 (0.0%)
    4-stream:   551 (61.2%)

  【Stride 分布 (按出现频率)】
    Stream 0:  12 bytes: 780 次
    Stream 1:  16 bytes: 550 次
    Stream 2:   8 bytes: 450 次
    Stream 3:   8 bytes: 200 次

  【属性格式压缩使用率】
    8-bit  分量:   15.2%
    16-bit 分量:    5.3%
    32-bit 分量:   79.5%  ⬅️ 可优化

  【唯一格式签名】
    共 31 种唯一签名 (PSO 碎片化风险: 高)

  【Top 5 最"胖"布局】
    Signature #1  stride=64B  使用 230 次
      Stream0: POSITION(R32G32B32_FLOAT) NORMAL(R32G32B32_FLOAT)
      Stream1: TEXCOORD0(R32G32_FLOAT) TEXCOORD1(R32G32_FLOAT)
============================================================
```

---

## 核心检测逻辑

### 1. Stream 数量分析

统计每个 Draw Call 使用多少个顶点数据流 (VBO binding)。
移动端建议 ≤ 2 个 stream 以减少带宽和 PSO 切换。

### 2. Stride 分析

统计各 stream 的 stride (每顶点字节数)。
"胖"顶点 (stride > 40B) 在移动端带宽敏感。

### 3. 格式压缩率

统计属性使用 8/16/32-bit 分量的比例：
- **32-bit float**: 最高精度但最浪费带宽
- **16-bit (half/unorm/snorm)**: 多数场景足够
- **8-bit (unorm/snorm)**: 颜色等低精度数据

### 4. PSO 碎片化检测

统计唯一的顶点格式签名数量。签名数过多 (>20) 说明
引擎未统一顶点格式，导致 PSO 创建和切换开销增大。

---

## 实现原理

```python
def analyze(self, on_progress=None):
    for draw in all_draws:
        controller.SetFrameEvent(draw.eventId, False)
        pipe = controller.GetPipelineState()
        
        # 获取顶点输入
        vi = pipe.GetVertexInputs()
        
        # 统计每个属性的 stream/stride/format
        for attr in vi:
            stream = attr.vertexBuffer
            stride = attr.perVertexStride  # 或从 VB binding 获取
            fmt = attr.format
            comp_width = fmt.compByteWidth  # 1/2/4 bytes
            
            # 构建签名字符串用于去重
            signature = build_signature(vi)
```

---

## 优化建议

| 问题 | 建议 |
|------|------|
| 签名数 > 20 | 统一顶点格式，减少 PSO 变体 |
| 4-stream 占比高 | 合并 stream，减少 VBO binding |
| 32-bit 占比 > 70% | 法线/切线用 8-bit snorm, UV 用 16-bit |
| stride > 40B | 检查是否有冗余属性可剥离 |

---

## 使用场景

- 评估引擎顶点格式标准化程度
- 定位 PSO 碎片化热点
- 识别可压缩的顶点属性
- 对比不同场景的格式复杂度

---

## 相关 API

| API | 说明 |
|-----|------|
| `pipe.GetVertexInputs()` | 获取顶点输入属性列表 |
| `attr.format` | 属性数据格式 |
| `attr.format.compByteWidth` | 分量字节宽度 (1/2/4) |
| `attr.format.compCount` | 分量数量 (1-4) |
| `attr.format.compType` | 分量类型 (Float/UNorm/SNorm/...) |
| `pipe.GetShaderReflection(VS)` | VS 反射信息 (inputSignature) |

---

## 相关文档

- [纹理精度匹配](./TEXTURE_PRECISION.md) - 互补分析器，检测 UV 精度浪费
- [顶点属性浪费](./VERTEX_ATTRS.md) - 检测未使用的属性
- [架构设计](../ARCHITECTURE.md) - 整体框架
