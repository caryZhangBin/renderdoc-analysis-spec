# 纹理精度匹配分析器 (texture_precision)

## 概述

检测 Draw Call 中绑定的小纹理 (≤512x512) 使用了过高精度的 UV 格式。
当纹理分辨率较低时，`float32` UV 提供的亚像素精度远超实际需要，
可降级为 `R16G16_UNORM` (4 bytes) 以节省约 50% 的 UV 数据带宽。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `texprec` / `texture_precision` |
| 类名 | `TexturePrecisionAnalyzer` |
| 分析类型 | 遍历分析 (需要 SetFrameEvent) |
| 源文件 | `analyzers/texture_precision.py` |
| 跨平台支持 | ✅ D3D11/D3D12 + Vulkan |

---

## 输出指标

| 指标 | 类型 | 说明 |
|------|------|------|
| `total_draws` | int | 总 Draw 数 |
| `optimizable_draws` | int | 可优化的 Draw 数 |
| `optimizable_ratio` | float | 可优化 Draw 占比 |
| `total_bandwidth_save` | float | 总可节省带宽 (MB/帧) |
| `details` | list | 每个可优化 Draw 的详细信息 |

### Detail 条目结构

```python
{
    "eid": 836,
    "num_vertices": 1024,
    "texcoord_attrs": [
        {
            "name": "TEXCOORD0",
            "format": "R32G32_FLOAT",
            "byte_size": 8,
            "optimized_size": 4,
            "save_per_vertex": 4
        }
    ],
    "bound_small_textures": [
        {
            "name": "diffuse_brick_256",
            "width": 256,
            "height": 256
        }
    ],
    "bandwidth_save": 4096  # bytes
}
```

---

## 报告示例

```
============================================================
  🔬 纹理精度匹配分析
============================================================
    分析 Draw 数:             901
    可优化 Draw 数:           754  (83.7%)
    潜在带宽节省:             29.12 MB/帧

  【Top 10 高浪费 Draw Call】
    EID  836: 1024 verts, 3x TEXCOORD(R32G32_FLOAT), save=12KB
      绑定纹理: diffuse_brick_256 (256x256)
    EID 1204: 2048 verts, 2x TEXCOORD(R32G32_FLOAT), save=16KB
      绑定纹理: grass_tile_512 (512x512)
    ...

  【优化建议】
    R32G32_FLOAT (8B) → R16G16_UNORM (4B):  节省 50%
    条件: 纹理尺寸 ≤ 512x512
    精度: 16-bit UNORM 提供 65536 级精度，
          对 512x512 纹理 = 每像素 128 个采样点，足够
============================================================
```

---

## 核心检测逻辑

### 检测条件

一个 Draw Call 被标记为"可优化"需要同时满足：

1. **存在 float32 UV 属性**: 顶点输入中有 `TEXCOORD` 语义的属性使用 `R32G32_FLOAT` (8 bytes)
2. **绑定了小纹理**: 当前 Draw Call 绑定的只读纹理中，至少有一个尺寸 ≤ 512x512
3. **UV 精度过剩**: float32 对小纹理提供了不必要的亚像素精度

### 精度分析

| 纹理尺寸 | float32 精度 | u16 unorm 精度 | u16 足够? |
|----------|-------------|---------------|----------|
| 256x256 | ~16M 级/像素 | 256 级/像素 | ✅ 足够 |
| 512x512 | ~8M 级/像素 | 128 级/像素 | ✅ 足够 |
| 1024x1024 | ~4M 级/像素 | 64 级/像素 | ⚠️ 边界 |
| 2048x2048 | ~2M 级/像素 | 32 级/像素 | ❌ 不建议 |

---

## 跨平台实现 (D3D vs Vulkan)

本分析器的核心复杂度在于跨 API 适配。以下是关键差异：

### 1. 资源绑定遍历

```python
# D3D 路径: BoundResourceArray → resources[]
for item in ro_resources:
    if hasattr(item, 'resources'):
        for res in item.resources:
            rid = res.resourceId

# Vulkan 路径: UsedDescriptor → descriptor.resource
for item in ro_resources:
    if hasattr(item, 'descriptor'):
        rid = item.descriptor.resource
```

### 2. 纹理信息获取

```python
# 通用: 使用 GetResourceDescription 获取名字
res_desc = controller.GetResourceDescription(rid)
name = res_desc.name

# 获取纹理尺寸
tex_desc = controller.GetTexture(rid)
width, height = tex_desc.width, tex_desc.height
```

> ⚠️ **注意**: Vulkan 下 `TextureDescription` 没有 `.name` 属性，
> 必须通过 `GetResourceDescription()` 获取。

### 3. UV 语义识别

```python
# D3D: inputSignature 直接包含语义名
for sig in vs_refl.inputSignature:
    if "TEXCOORD" in sig.semanticName:
        # 直接可用

# Vulkan: 无语义名，需要通过 location 映射
#   VS inputSignature 的 regIndex 对应 attribute 的 location
for sig in vs_refl.inputSignature:
    location = sig.regIndex  # 对应 layout(location=N)
    # 在顶点属性列表中找 location 匹配的属性
```

---

## 实现流程图

```
┌─────────────────────────────────────────┐
│          遍历所有 Draw Call               │
└─────────────────┬───────────────────────┘
                  ▼
┌─────────────────────────────────────────┐
│  SetFrameEvent → GetPipelineState       │
│  获取 VS Reflection + VertexInputs      │
└─────────────────┬───────────────────────┘
                  ▼
┌─────────────────────────────────────────┐
│  识别 TEXCOORD 属性                      │
│  ├─ D3D: 直接读 semanticName            │
│  └─ Vulkan: 通过 regIndex ↔ location    │
│  筛选 format == R32G32_FLOAT            │
└─────────────────┬───────────────────────┘
                  ▼
┌─────────────────────────────────────────┐
│  遍历绑定的只读资源 (SRV/Descriptor)     │
│  ├─ D3D: item.resources[].resourceId    │
│  └─ Vulkan: item.descriptor.resource    │
│  过滤: Texture2D 且 ≤ 512x512           │
└─────────────────┬───────────────────────┘
                  ▼
┌─────────────────────────────────────────┐
│  有小纹理 + 有 float32 UV?              │
│  → 标记为可优化                          │
│  → 计算节省: N_verts × (8B - 4B) × UV数 │
└─────────────────────────────────────────┘
```

---

## 优化建议

| 当前格式 | 推荐格式 | 节省 | 适用场景 |
|---------|---------|------|---------|
| R32G32_FLOAT (8B) | R16G16_UNORM (4B) | 50% | 纹理 ≤ 512x512 |
| R32G32_FLOAT (8B) | R16G16_FLOAT (4B) | 50% | 需要 >1.0 范围的 tiling UV |
| R32G32B32_FLOAT (12B) | R16G16B16_FLOAT (6B) | 50% | 3D 纹理坐标 |

### 引擎端实施建议

1. **Material 系统标记**: 为使用小纹理的材质自动选择低精度 UV 格式
2. **Mesh 导入管线**: 在资产导入时根据关联纹理尺寸自动选择 UV 精度
3. **LOD 联动**: 远处 LOD 使用更低精度的 UV，因为纹理 mip 更小

---

## 使用场景

- 移动端带宽优化 (Vulkan/GLES 帧分析)
- PC 端大规模场景优化 (D3D11/D3D12 帧分析)
- 引擎顶点格式标准制定
- 资产管线质量检查

---

## 相关 API

| API | 说明 |
|-----|------|
| `pipe.GetReadOnlyResources(stage)` | 获取只读资源绑定 (SRV / Descriptor Set) |
| `controller.GetTexture(rid)` | 获取纹理描述信息 (宽/高/格式) |
| `controller.GetResourceDescription(rid)` | 获取资源通用描述 (名称/类型) |
| `pipe.GetVertexInputs()` | 获取顶点输入属性列表 |
| `pipe.GetShaderReflection(VS)` | VS 反射 (inputSignature 含语义) |
| `rd.ResourceType.Texture2D` | 纹理类型枚举 |

---

## 已知限制

1. **Tiling UV 不适用**: 如果 UV 范围超过 [0, 1]（用于 tiling），`UNORM` 会截断。
   此时应使用 `R16G16_FLOAT` 代替 `R16G16_UNORM`。
2. **UV 动画**: 如果 UV 在 Shader 中做偏移/缩放，精度需求可能更高。
3. **Atlas 纹理**: 虽然 atlas 整体尺寸大，但子区域有效分辨率小，
   仍可能受益于低精度 UV。当前版本不做 atlas 检测。

---

## 相关文档

- [顶点格式深度分析](./VERTEX_FORMAT.md) - 互补分析器，检测格式压缩率和 PSO 碎片化
- [顶点属性浪费](./VERTEX_ATTRS.md) - 检测未使用的属性
- [跨平台兼容性](../CROSS_PLATFORM.md) - D3D/Vulkan API 差异详解
- [架构设计](../ARCHITECTURE.md) - 整体框架
