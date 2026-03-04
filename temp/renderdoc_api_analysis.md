# RenderDoc 功能全景与新增分析模块提案

> 日期: 2026-03-04
> 状态: 探索阶段 (Explore)
> 来源: 通过对 RenderDoc 源码 (`util/test/rdtest`) 及现有工具脚本的 API Mining 归纳

---

## 一、RenderDoc 核心功能清单

### 1. 帧捕获与回放
| 功能 | API / 入口 | 说明 |
|------|-----------|------|
| 帧捕获 | `rd.OpenCaptureFile()` | 支持 D3D11/D3D12/Vulkan/OpenGL |
| 远程捕获 | ADB + Remote Server | Android 设备远程抓帧 |
| 帧回放控制 | `controller.SetFrameEvent(eventId)` | 跳转到指定 Draw Call 进行状态检查 |
| 获取根 Action 列表 | `controller.GetRootActions()` | 获取帧内所有顶层 Action (Draw/Dispatch/Copy 等) |

### 2. Pipeline 状态检查
| 功能 | API | 说明 |
|------|-----|------|
| 完整管线状态 | `controller.GetPipelineState()` | 返回 `PipeState`，包含 IA/VS/HS/DS/GS/PS/CS/OM/RS 等全部阶段 |
| IA 输入布局 | `pipe.GetIAState()` → `.attributes` / `.layouts` | 获取顶点属性绑定与布局 |
| Shader 反射 | `pipe.GetShaderReflection(stage)` | 获取 `ShaderReflection`：输入输出签名、资源绑定、CBuffer 布局 |
| Shader 入口点 | `pipe.GetShaderEntryPoint(stage)` | 获取 Shader 入口函数名 |
| 资源绑定 | `pipe.GetReadOnlyResources(stage)` / `pipe.GetReadWriteResources(stage)` | SRV/UAV 绑定列表 |
| 采样器 | `pipe.GetSamplers(stage)` | 获取绑定的采样器状态 |
| 渲染目标 | `pipe.GetOutputTargets()` / `pipe.GetDepthTarget()` | 当前绑定的 RT 和深度缓冲 |
| 视口/裁剪 | `pipe.GetViewport(idx)` / `pipe.GetScissor(idx)` | 视口和裁剪矩形 |
| 混合状态 | `pipe.GetBlendState()` | 混合因子、操作等 |
| 深度/模板状态 | `pipe.GetDepthState()` | 深度测试、模板测试配置 |
| 光栅化状态 | `pipe.GetRasterState()` | Cull Mode、Fill Mode、Front Face 等 |
| Index Buffer | `pipe.GetIBuffer()` | 索引缓冲绑定信息 |
| Strip Restart | `pipe.IsRestartEnabled()` / `pipe.GetRestartIndex()` | 图元重启索引 |

### 3. Shader 调试
| 功能 | API | 说明 |
|------|-----|------|
| 顶点调试 | `controller.DebugVertex(vtx, inst, idx, view)` | 单步调试指定顶点的 VS 执行 |
| 像素调试 | `controller.DebugPixel(x, y, inputs)` | 单步调试指定像素的 PS 执行 |
| 计算线程调试 | `controller.DebugThread(groupId, threadId)` | 单步调试 Compute Shader 线程 |
| 释放调试追踪 | `controller.FreeTrace(trace)` | 释放调试 trace 资源 |
| 继续调试 | `controller.ContinueDebug(debugger)` | 步进到下一个断点/指令 |

### 4. 几何数据读取
| 功能 | API | 说明 |
|------|-----|------|
| Post-VS Mesh | `controller.GetPostVSData(instance, view, stage)` | 获取 VS/GS/Task 输出后的几何数据 |
| Buffer 数据读取 | `controller.GetBufferData(resourceId, offset, size)` | 读取任意 Buffer 的原始字节数据 |
| Stream Output | 通过 `pipe.GetSOTargets()` + `GetBufferData` | 读取 SO 阶段输出 |

### 5. 纹理与像素分析
| 功能 | API | 说明 |
|------|-----|------|
| 拾取像素 | `controller.PickPixel(tex, x, y, sub, cast)` | 读取指定纹理坐标的像素值 |
| 像素历史 | `controller.PixelHistory(tex, x, y, sub, comp)` | 追踪像素在整帧中被每个 Draw Call 修改的完整历史 |
| 保存纹理 | `controller.SaveTexture(saveData, path)` | 导出纹理为 HDR/JPG/DDS/PNG |
| 获取纹理列表 | `controller.GetTextures()` | 列出帧中所有纹理资源及其元数据 |
| 获取资源列表 | `controller.GetResources()` | 列出帧中所有资源 |

### 6. Overlay 叠加可视化
| 功能 | API | 说明 |
|------|-----|------|
| 创建输出 | `controller.CreateOutput(windowData, type)` | 创建渲染输出窗口 |
| Overlay 类型 | `rd.DebugOverlay.Wireframe` / `QuadOverdrawPass` / `TriangleSizePass` / `Depth` / `Stencil` / `BackfaceCull` 等 | 多种可视化叠加模式 |

### 7. 性能计数器
| 功能 | API | 说明 |
|------|-----|------|
| 获取计数器 | `controller.FetchCounters(counterList)` | 批量查询 GPU 计数器结果 |
| 可用计数器 | `rd.GPUCounter.RasterizedPrimitives` / `VSInvocations` / `FSInvocations` 等 | 内建计数器枚举 |

### 8. 资源使用追踪
| 功能 | API | 说明 |
|------|-----|------|
| 资源使用历史 | `controller.GetUsage(resourceId)` | 追踪资源在整帧中的所有 Read/Write/Copy 操作 |

### 9. Constant Buffer 内省
| 功能 | API | 说明 |
|------|-----|------|
| CBuffer 变量值 | `controller.GetCBufferVariableContents(pipelineObj, shader, stage, entry, cbufSlot, resourceId, offset, length)` | 读取 CBuffer 中每个变量的实际值 |

### 10. 结构化数据 / API 调用日志
| 功能 | API | 说明 |
|------|-----|------|
| 结构化文件 | `controller.GetStructuredFile()` | 获取完整的 API 调用序列（结构化格式） |
| API 属性 | `controller.GetAPIProperties()` | 查询图形 API 类型、是否支持 Shader 调试等 |

---

## 二、已实现的分析模块 (8个)

| # | 模块名 | 文件 | 描述 |
|---|--------|------|------|
| 1 | Vertex Attribute Waste | `vertex_attrs.py` | 检测 IA 下发但 VS 未使用的顶点属性 |
| 2 | SRV/UAV/CBV Binding Waste | `resource_binding.py` | 检测绑定但 Shader 未引用的资源 |
| 3 | Texture Precision Waste | `texture_precision.py` | 检测精度过高的纹理格式（如 RGBA32F 用于 LDR 数据） |
| 4 | Draw Call Bandwidth | `draw_bandwidth.py` | 估算每个 Draw Call 的顶点/索引带宽消耗 |
| 5 | Render Pass Dependencies | `analyze_pass_deps.py` | 构建 Pass 间资源依赖 DAG，检测 Dead Render |
| 6 | Overdraw Analysis | `overdraw.py` | 基于 QuadOverdraw Overlay 的过度绘制检测 |
| 7 | Empty/Redundant Draw | `empty_draw.py` | 检测空 Draw Call 和完全被覆盖的冗余 Draw |
| 8 | Memory Statistics | `memory_stats.py` | 按类型统计显存资源占用 |

---

## 三、建议新增的分析模块

### 🔴 Tier 1 — 高性价比，可直接基于现有 API 实现

#### 模块 A: Constant Buffer 填充率分析 (CBuffer Packing)

```
┌─────────────────────────────────────────────────┐
│             CBuffer Layout Inspector            │
├─────────────────────────────────────────────────┤
│                                                 │
│  CBuffer Slot 0 (256 bytes):                    │
│  ┌────┬────┬────┬────┬────┬────┬────┬────┐      │
│  │USED│USED│USED│    │USED│    │    │    │      │
│  └────┴────┴────┴────┴────┴────┴────┴────┘      │
│  填充率: 50%   浪费: 128 bytes/draw             │
│                                                 │
│  核心 API:                                      │
│  - pipe.GetShaderReflection(stage).constantBlocks│
│  - controller.GetCBufferVariableContents(...)   │
│                                                 │
│  检测项:                                        │
│  1. CBuffer 中声明但值始终为 0 的变量            │
│  2. CBuffer 内存对齐造成的 padding 空洞          │
│  3. 多个 Draw 共享同一 CBuffer 但只用了少量变量   │
│                                                 │
│  优化建议: 重排变量 / 合并 CBuffer / 使用 Push  │
│  Constant                                       │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★★** — `GetCBufferVariableContents` 已在多个测试用例中验证可用

---

#### 模块 B: 采样器冗余检测 (Sampler Redundancy)

```
┌─────────────────────────────────────────────────┐
│           Sampler Deduplication                  │
├─────────────────────────────────────────────────┤
│                                                 │
│  发现 12 个采样器绑定，实际仅 3 种不同配置:      │
│                                                 │
│  Config A (Linear/Clamp):                       │
│    └── Draw 1 slot 0, Draw 3 slot 0,            │
│        Draw 5 slot 0, Draw 7 slot 0             │
│                                                 │
│  Config B (Point/Wrap):                         │
│    └── Draw 2 slot 1, Draw 4 slot 1             │
│                                                 │
│  Config C (Aniso16/Clamp):                      │
│    └── 其余全部                                  │
│                                                 │
│  核心 API:                                      │
│  - pipe.GetSamplers(stage) → 采样器状态列表      │
│  - 对比 addressU/V/W, filter, maxAniso 等字段    │
│                                                 │
│  检测项:                                        │
│  1. 完全相同配置的采样器重复绑定                  │
│  2. Anisotropy 16x 用于 UI/2D 纹理（浪费）      │
│  3. 未使用 Mipmap 但 filter 设为 Trilinear       │
│                                                 │
│  优化建议: 使用 Static Sampler / 共享采样器      │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★★** — `GetSamplers()` 直接可用

---

#### 模块 C: 像素历史/Overdraw 归因 (Pixel Overdraw Attribution)

```
┌─────────────────────────────────────────────────┐
│        Pixel Overdraw Deep Analysis             │
├─────────────────────────────────────────────────┤
│                                                 │
│  采样点 (512, 384) - 屏幕中心:                   │
│                                                 │
│  Write #1: Draw 42 (Shadow Map)     — 被覆盖 ✗  │
│  Write #2: Draw 67 (Terrain)        — 被覆盖 ✗  │
│  Write #3: Draw 89 (Character)      — 被覆盖 ✗  │
│  Write #4: Draw 102 (VFX Particle)  — 最终可见 ✓ │
│                                                 │
│  Overdraw = 4x (3 次无效写入)                    │
│                                                 │
│  核心 API:                                      │
│  - controller.PixelHistory(tex, x, y, sub, comp)│
│  - 返回 List[rd.PixelModification]              │
│    每项含 eventId, preMod, postMod, passed 等   │
│                                                 │
│  检测项:                                        │
│  1. 高 overdraw 区域的 Draw Call 归因             │
│  2. Alpha Test/Blend 导致的无效深度写入           │
│  3. 排序不当导致的 overdraw（远→近 vs 近→远）     │
│                                                 │
│  优化建议: 调整绘制顺序 / 启用 Early-Z /        │
│  使用 Hi-Z 遮挡剔除                             │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★☆** — `PixelHistory` 功能强大但开销较高，需选择采样点

---

### 🟡 Tier 2 — 中等复杂度，需组合多个 API

#### 模块 D: 资源生命周期分析 (Resource Lifetime)

```
┌─────────────────────────────────────────────────┐
│          Resource Lifetime Analyzer             │
├─────────────────────────────────────────────────┤
│                                                 │
│  帧时间线 (Event 0 ──────────────── Event 500)  │
│                                                 │
│  RT_Color0:  ████░░░░████░░░░░░░░░░░░░░░░░░     │
│              W    R   W    (Dead after E:200)   │
│                                                 │
│  RT_Shadow:  ░░████████████████████████████░     │
│                W         R    R    R    R       │
│              (长生命周期，跨多 Pass 读取)         │
│                                                 │
│  Tex_Temp:   ░░░░░░████░░░░░░░░░░░░░░░░░░░     │
│                    W  R  (可 aliasing 候选)      │
│                                                 │
│  核心 API:                                      │
│  - controller.GetUsage(resourceId)              │
│  - 返回 List[rd.EventUsage]                     │
│    每项含 eventId, usage (Read/Write/Copy/...)   │
│                                                 │
│  检测项:                                        │
│  1. "Write-Only" 资源 — 写入但从未被读取         │
│  2. 短生命周期资源 — 可以做内存 aliasing          │
│  3. 资源复用间隔 — 识别可以用 transient memory   │
│     的 RT                                       │
│                                                 │
│  输出: 资源时间线甘特图 + Aliasing 建议          │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★☆** — `GetUsage` 已在 `analyze_pass_deps.py` 中使用

---

#### 模块 E: Copy/Blit/Resolve 带宽统计

```
┌─────────────────────────────────────────────────┐
│        Copy/Blit/Resolve Bandwidth              │
├─────────────────────────────────────────────────┤
│                                                 │
│  帧内 Copy 操作统计:                             │
│  ┌──────────────┬──────┬───────────┬──────────┐ │
│  │ 操作类型      │ 次数  │ 总带宽     │ 占比     │ │
│  ├──────────────┼──────┼───────────┼──────────┤ │
│  │ CopyTexture   │  8   │ 64 MB     │  42%    │ │
│  │ ResolveMS     │  4   │ 32 MB     │  21%    │ │
│  │ CopyBuffer    │ 12   │ 8 MB      │   5%    │ │
│  │ Blit/Stretch  │  2   │ 48 MB     │  32%    │ │
│  └──────────────┴──────┴───────────┴──────────┘ │
│                                                 │
│  核心 API:                                      │
│  - 遍历 GetRootActions()                        │
│  - 识别 action.flags 中的 Copy/Resolve 标志      │
│  - 结合 GetTextures() 查询资源尺寸/格式          │
│                                                 │
│  检测项:                                        │
│  1. 全分辨率 Resolve 是否可以降采样替代           │
│  2. CopyTexture 是否可以用 SRV 直接读取替代       │
│  3. 连续 Copy 操作是否可以合批                    │
│                                                 │
│  优化建议: 使用 subpass / 减少 full-RT copy      │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★☆** — Action flags 中包含 Copy/Resolve 类型信息

---

#### 模块 F: Render State 冗余切换检测 (State Change Redundancy)

```
┌─────────────────────────────────────────────────┐
│       Redundant State Change Detector           │
├─────────────────────────────────────────────────┤
│                                                 │
│  连续 Draw Call 间的状态差异分析:                 │
│                                                 │
│  Draw 42 → Draw 43:                             │
│    Pipeline: 相同 ✓                              │
│    VB/IB: 不同 (正常)                            │
│    CBuffer 0: 相同 ✗ (冗余绑定)                  │
│    SRV 0-3: 相同 ✗ (冗余绑定)                    │
│    Sampler: 相同 ✗ (冗余绑定)                    │
│    Blend: 相同 ✓                                 │
│                                                 │
│  统计: 帧内 35% 的状态绑定是冗余的               │
│                                                 │
│  核心 API:                                      │
│  - 逐 Draw 对比 GetPipelineState() 各字段        │
│  - 比较 resourceId / descriptor 值               │
│                                                 │
│  检测项:                                        │
│  1. 连续 Draw 间未变化的资源绑定                  │
│  2. 相同 Pipeline 对象的重复设置                  │
│  3. Viewport/Scissor 未变化的重复设置             │
│                                                 │
│  优化建议: 批量排序 / 使用 Bindless /            │
│  引擎层缓存 state                               │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★★☆** — 纯状态对比，但需遍历每对连续 Draw

---

### 🟢 Tier 3 — 高级分析，需更深入的数据处理

#### 模块 G: Shader 指令复杂度估算

```
┌─────────────────────────────────────────────────┐
│        Shader Complexity Estimator               │
├─────────────────────────────────────────────────┤
│                                                 │
│  基于 ShaderReflection 的静态分析:               │
│                                                 │
│  PS "MainLit.hlsl":                             │
│    Resources:  8 SRV + 3 Sampler + 2 CBV        │
│    Inputs:     6 interpolants                    │
│    Outputs:    3 RT                              │
│    估算 TEX:ALU 比 = 高 (纹理密集型)             │
│                                                 │
│  核心 API:                                      │
│  - pipe.GetShaderReflection(stage)              │
│    → .readOnlyResources (SRV 数量)              │
│    → .readWriteResources (UAV 数量)             │
│    → .constantBlocks (CBuffer 数量)             │
│    → .inputSignature / .outputSignature         │
│                                                 │
│  检测项:                                        │
│  1. 资源绑定数量异常多的 Shader (> 16 SRV)       │
│  2. 输出 RT 数量过多 (MRT > 4)                   │
│  3. 高复杂度 Shader 用于低频/小面积物体（浪费）   │
│                                                 │
│  注: 无法获取真正的指令数，仅能做绑定数量级估算   │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★☆☆** — 只能做绑定复杂度估算，无法获取真正的 ALU 指令数

---

#### 模块 H: 结构化 API 调用分析 (Structured File Analysis)

```
┌─────────────────────────────────────────────────┐
│      API Call Pattern Analyzer                   │
├─────────────────────────────────────────────────┤
│                                                 │
│  基于 GetStructuredFile() 的调用模式挖掘:        │
│                                                 │
│  API 调用频率 Top 10:                            │
│  1. SetConstantBuffer      × 342                │
│  2. SetShaderResource      × 287                │
│  3. DrawIndexed            × 156                │
│  4. SetPipeline            × 148                │
│  5. CopyResource           ×  23                │
│  ...                                            │
│                                                 │
│  核心 API:                                      │
│  - controller.GetStructuredFile()               │
│  - 遍历 chunks，统计 API 调用类型与参数          │
│                                                 │
│  检测项:                                        │
│  1. Set* 调用与 Draw 调用的比率（越高越低效）     │
│  2. Map/Unmap 频率（频繁映射暗示 CPU→GPU 瓶颈）  │
│  3. 创建/销毁操作（帧内创建资源是反模式）         │
│                                                 │
│  优化建议: 减少 API 调用开销 / 使用 Bundle      │
└─────────────────────────────────────────────────┘
```

**可行性: ★★★☆☆** — `GetStructuredFile` 返回结构复杂，解析工作量较大

---

## 四、模块优先级矩阵

```
                    实现难度
              低 ◄──────────► 高
          ┌───────────────────────┐
     高   │  A: CBuffer Pack  │ D: Lifetime │
     ▲    │  B: Sampler Dedup │ F: State    │
  性  │    │                   │    Redund.  │
  能  │    ├───────────────────┼─────────────┤
  收  │    │  E: Copy BW      │ G: Shader   │
  益  │    │  C: Pixel Attrib │    Complex  │
     ▼    │                   │ H: API Call │
     低   │                   │    Pattern  │
          └───────────────────────────────────┘
```

**推荐实现顺序:**

1. **模块 A: CBuffer 填充率分析** — 投入产出比最高，API 成熟
2. **模块 B: 采样器冗余检测** — 实现简单，直接对比状态字段
3. **模块 D: 资源生命周期分析** — 复用 `GetUsage` 已有逻辑
4. **模块 E: Copy/Blit 带宽统计** — 补全带宽分析的盲区
5. **模块 F: State 冗余切换检测** — 帮助引擎层优化排序
6. **模块 C: Overdraw 归因** — PixelHistory 开销大但信息量大
7. **模块 G: Shader 复杂度估算** — 信息有限但聊胜于无
8. **模块 H: API 调用模式分析** — 调试价值 > 性能优化价值

---

## 五、关键 API 覆盖图

```
┌──────────────────────────────────────────────────────────────────┐
│                    RenderDoc Python API 覆盖情况                 │
├──────────────────────┬──────────────┬────────────────────────────┤
│       API 方法        │  已使用模块   │    待使用模块              │
├──────────────────────┼──────────────┼────────────────────────────┤
│ GetPipelineState()   │ 1,2,3,4,6,7  │ A,B,F,G                   │
│ GetShaderReflection()│ 1,2,3        │ A,G                        │
│ GetIAState()         │ 1,4          │ —                          │
│ GetReadOnlyResources │ 2,3          │ B (关联 Sampler)           │
│ GetSamplers()        │ —            │ B ⭐                       │
│ GetCBufferVarContents│ —            │ A ⭐                       │
│ GetUsage()           │ 5            │ D ⭐                       │
│ PixelHistory()       │ —            │ C ⭐                       │
│ FetchCounters()      │ —            │ (考虑中)                   │
│ GetStructuredFile()  │ —            │ H ⭐                       │
│ GetPostVSData()      │ —            │ (几何分析扩展)              │
│ DebugPixel()         │ —            │ (交互式调试，非批处理)      │
│ GetTextures()        │ 3,8          │ E                          │
│ GetResources()       │ 8            │ D,E                        │
│ GetOutputTargets()   │ 6            │ C,D                        │
│ GetBlendState()      │ —            │ F                          │
│ GetDepthState()      │ —            │ F                          │
│ GetBufferData()      │ 4            │ A (验证 CBuffer 实际值)     │
└──────────────────────┴──────────────┴────────────────────────────┘

⭐ = 该模块的核心新 API 依赖
```

---

## 六、注意事项与约束

1. **跨 API 兼容性**: 所有新模块必须同时支持 D3D11/D3D12/Vulkan/OpenGL，注意 Descriptor Set (Vulkan) vs Root Signature (D3D12) 的差异
2. **性能考量**: `PixelHistory` 和 `DebugPixel` 开销较大，需做采样而非全屏扫描
3. **GetCBufferVariableContents 需要 Pipeline Object**: Vulkan 需 `pipe.GetGraphicsPipelineObject()`，OpenGL 需 `pipe.GetShader(stage)`
4. **FetchCounters 可用性**: GPU 计数器因厂商/驱动差异较大，不宜作为核心分析依据
5. **Structured File 大小**: 大型帧的 API 调用日志可能非常庞大，需做流式处理
