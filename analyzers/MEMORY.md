# 内存分析器 (memory)

## 概述

分析 GPU 内存占用情况，统计纹理和缓冲区资源，输出大资源 Top N 列表。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `memory` |
| 类名 | `MemoryAnalyzer` |
| 分析类型 | 静态分析 (无需遍历 DrawCall) |
| 源文件 | `analyzers/memory.py` |

---

## 输出指标

### 基础统计

| 指标 | 类型 | 说明 |
|------|------|------|
| `texture_count` | int | 纹理总数 |
| `texture_size` | int | 纹理总大小 (字节) |
| `buffer_count` | int | 缓冲区总数 |
| `buffer_size` | int | 缓冲区总大小 (字节) |
| `total_size` | int | 总 GPU 内存占用 |

### Top N 列表

| 指标 | 阈值 | 排序 | 字段 |
|------|------|------|------|
| `large_textures` | > 16MB | 按大小降序 | id, name, size, format, dimensions, mips |
| `large_buffers` | > 8MB | 按大小降序 | id, name, size |

### 格式统计

| 指标 | 说明 |
|------|------|
| `texture_formats` | 按纹理格式分类: {格式名: {count, size}} |

---

## 报告示例

```
============================================================
  💾 GPU 内存占用
============================================================
    总 GPU 内存:            512.00 MB
    ├─ 纹理:                384.00 MB (75.0%)
    │   数量:                    156 个
    └─ 缓冲区:              128.00 MB (25.0%)
        数量:                     89 个

    ⚠️ 大纹理 (>16MB):
       • 4096x4096x1 BC7_UNORM: 64.00 MB
       • 2048x2048x6 R16G16B16A16_FLOAT: 48.00 MB
       • 2048x2048x1 R32G32B32A32_FLOAT: 32.00 MB

    ⚠️ 大缓冲区 (>8MB):
       • VertexBuffer_MainScene: 24.50 MB
       • IndexBuffer_Terrain: 12.00 MB
```

---

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| 大纹理阈值 | 16 MB | 超过此值列入 Top N |
| 大缓冲区阈值 | 8 MB | 超过此值列入 Top N |
| Top N 上限 | 5 | 报告中显示的最大条目数 |

---

## 实现原理

```python
# 获取所有纹理
textures = controller.GetTextures()
for tex in textures:
    size = tex.byteSize
    fmt = tex.format.Name()
    
    # 大纹理检测
    if size > 16 * 1024 * 1024:
        large_textures.append({
            'dimensions': f"{tex.width}x{tex.height}x{tex.depth}",
            'format': fmt,
            'size': size,
            'mips': tex.mips,
        })

# 获取所有缓冲区
buffers = controller.GetBuffers()
for buf in buffers:
    size = buf.length
    
    # 大缓冲区检测
    if size > 8 * 1024 * 1024:
        large_buffers.append({...})
```

---

## 使用场景

- 分析帧的 GPU 内存占用分布
- 定位内存占用过高的纹理资源
- 发现异常大的缓冲区
- 统计纹理格式使用情况

---

## 优化建议

| 问题 | 建议 |
|------|------|
| 大纹理过多 | 考虑使用纹理压缩 (BC7/ASTC) |
| 高精度格式占比高 | 评估是否需要 R16/R32 精度 |
| 未使用 Mipmap | 检查是否缺少 Mip 生成 |
| 大 Buffer | 检查是否有冗余顶点数据 |

---

## 相关 API

| API | 说明 |
|-----|------|
| `controller.GetTextures()` | 获取所有纹理列表 |
| `controller.GetBuffers()` | 获取所有缓冲区列表 |
| `tex.byteSize` | 纹理字节大小 |
| `tex.format.Name()` | 纹理格式名称 |
| `tex.width/height/depth` | 纹理尺寸 |
| `tex.mips` | Mipmap 层数 |
| `buf.length` | 缓冲区字节长度 |
