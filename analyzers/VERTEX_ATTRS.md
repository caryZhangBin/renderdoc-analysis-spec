# 顶点属性浪费分析器 (vertex_attrs)

## 概述

检测 Input Assembly 提供了数据但 Vertex Shader 未使用的顶点属性，统计浪费的带宽。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `vertex_attrs` |
| 类名 | `VertexAttributeAnalyzer` |
| 分析类型 | 遍历分析 (需要遍历每个 DrawCall) |
| 源文件 | `analyzers/vertex_attrs.py` |

---

## 输出指标

### 基础统计

| 指标 | 类型 | 说明 |
|------|------|------|
| `total_draws` | int | 总 Draw 数 |
| `wasted_draws` | int | 存在浪费的 Draw 数 |
| `wasted_bytes` | int | 总浪费带宽 (字节) |
| `wasted_vertices` | int | 总浪费顶点数 |

### Top N 列表

| 指标 | 阈值 | 排序 | 字段 |
|------|------|------|------|
| `worst_draws` | > 100KB | 按浪费字节降序 | eid, vertices, wasted_bytes, wasted_attrs |
| `semantic_stats` | 任意 | 按浪费次数降序 | semantic: {provided, used, wasted} |

---

## 常见浪费语义

| 语义 | 典型场景 | 原因 |
|------|----------|------|
| `TANGENT` | 切线空间 | 未使用法线贴图 |
| `BINORMAL` | 副切线 | 未使用法线贴图或在 Shader 中计算 |
| `TEXCOORD6~7` | 高索引 UV | 多层 UV 未使用 |
| `COLOR1` | 额外顶点色 | 第二顶点颜色未使用 |
| `BLENDWEIGHTS` | 骨骼权重 | 静态物体包含骨骼数据 |

---

## 报告示例

```
============================================================
  🔺 顶点属性浪费
============================================================
    总 Draw 数:           1523
    存在浪费的 Draw:       987 (64.8%)
    浪费带宽:           45.67 MB

    按语义统计 (浪费最多):
      TANGENT     : 提供  1523, 浪费   987
      BINORMAL    : 提供  1523, 浪费   987
      TEXCOORD7   : 提供   342, 浪费   342

    浪费最多的 Draw:
      EID 1234: 2.50 MB (TANGENT, BINORMAL)
      EID 2345: 1.80 MB (TEXCOORD7)
      EID 3456: 1.20 MB (TANGENT, COLOR1)
```

---

## 检测原理

### 对比 IA 输入与 VS 输入

```python
def analyze_action(self, action, pipe):
    # 1. 获取 VS 反射，提取实际使用的语义
    vs_refl = pipe.GetShaderReflection(rd.ShaderStage.Vertex)
    used_semantics = set()
    for sig in vs_refl.inputSignature:
        used_semantics.add(f"{sig.semanticName}{sig.semanticIndex}")
    
    # 2. 获取 IA 提供的属性
    ia = pipe.GetIAState()
    
    # 3. 对比：IA 提供但 VS 未使用的即为浪费
    for attr in ia.attributes:
        full_name = f"{attr.semanticName}{attr.semanticIndex}"
        if full_name not in used_semantics:
            # 计算浪费带宽
            byte_size = attr.format.compByteWidth * attr.format.compCount
            wasted = byte_size * action.numIndices * action.numInstances
            self.wasted_bytes += wasted
```

### 带宽计算公式

```
浪费带宽 = 属性字节大小 × 顶点数 × 实例数
```

---

## 使用场景

- 发现冗余的顶点数据传输
- 优化 Vertex Buffer 布局
- 检测美术资源的多余属性
- 分析不同 LOD 级别的属性使用差异

---

## 优化建议

| 问题 | 建议 |
|------|------|
| TANGENT/BINORMAL 浪费 | 检查是否需要法线贴图，或在 Shader 中计算 Binormal |
| 高 UV 通道浪费 | 清理模型中未使用的 UV 通道 |
| COLOR1 浪费 | 移除多余的顶点颜色通道 |
| 骨骼数据浪费 | 静态物体使用单独的 Mesh 格式 |
| 大量 Draw 存在浪费 | 考虑使用多个 InputLayout / VAO |

---

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| 最差 Draw 记录阈值 | 100 KB | 浪费超过此值记入 Top N |
| Top N 上限 | 50 | 记录的最大条目数 |
| 报告显示数 | 5 | 报告中显示的最大条目 |

---

## 相关 API

| API | 说明 |
|-----|------|
| `pipe.GetShaderReflection(rd.ShaderStage.Vertex)` | 获取 VS 反射 |
| `vs_refl.inputSignature` | VS 输入签名列表 |
| `sig.semanticName` | 语义名称 |
| `sig.semanticIndex` | 语义索引 |
| `pipe.GetIAState()` | 获取 Input Assembler 状态 |
| `ia.attributes` | 顶点属性列表 |
| `attr.format` | 属性格式 |
| `attr.format.compByteWidth` | 每分量字节数 |
| `attr.format.compCount` | 分量数量 |
