# Pass 依赖分析 (Pass Dependency Analysis)

## 概述

Pass 依赖分析器用于检测和可视化 RenderPass 之间的资源依赖关系。通过追踪每个 Pass 的资源读写行为，构建依赖图，帮助开发者理解渲染管线的数据流向，发现潜在的同步问题和优化机会。

## 功能特性

### 1. 资源读写追踪

| 操作类型 | 资源绑定槽 | 说明 |
|---------|-----------|------|
| **写入 (Write)** | RTV (Render Target View) | 渲染目标输出 |
| **写入 (Write)** | DSV (Depth Stencil View) | 深度/模板缓冲写入 |
| **写入 (Write)** | UAV (Unordered Access View) | Compute 或 PS 写入 |
| **读取 (Read)** | SRV (Shader Resource View) | 着色器纹理/缓冲采样 |
| **读取 (Read)** | CBV (Constant Buffer View) | 常量缓冲读取 |
| **读取 (Read)** | VBV/IBV | 顶点/索引缓冲读取 |

### 2. 依赖类型

```
┌─────────────────────────────────────────────────────────────┐
│                     依赖类型分类                              │
├─────────────────────────────────────────────────────────────┤
│  RAW (Read-After-Write)   │ Pass B 读取 Pass A 写入的资源    │
│  WAR (Write-After-Read)   │ Pass B 写入 Pass A 读取的资源    │
│  WAW (Write-After-Write)  │ Pass B 覆盖 Pass A 写入的资源    │
└─────────────────────────────────────────────────────────────┘
```

### 3. 核心输出

- **依赖图 (Dependency Graph)**: 有向图展示 Pass 间的依赖关系
- **资源生命周期 (Resource Lifetime)**: 每个资源的首次写入和最后读取位置
- **关键路径 (Critical Path)**: 渲染管线中最长的依赖链
- **隔离 Pass 检测**: 发现没有依赖关系的独立 Pass（可并行执行）

---

## 技术设计

### 数据结构

```python
from dataclasses import dataclass, field
from typing import Dict, Set, List
from enum import Enum

class DependencyType(Enum):
    RAW = "Read-After-Write"   # 真依赖
    WAR = "Write-After-Read"   # 反依赖
    WAW = "Write-After-Write"  # 输出依赖

@dataclass
class PassInfo:
    """单个 Pass 的资源访问信息"""
    pass_id: int
    pass_name: str
    reads: Set[int] = field(default_factory=set)   # 读取的资源 ID 集合
    writes: Set[int] = field(default_factory=set)  # 写入的资源 ID 集合

@dataclass
class Dependency:
    """Pass 间的依赖关系"""
    source_pass: int       # 源 Pass ID
    target_pass: int       # 目标 Pass ID
    resource_id: int       # 引发依赖的资源 ID
    dep_type: DependencyType
```

### 分析器接口

```python
class PassDependencyAnalyzer(BaseAnalyzer):
    """Pass 依赖分析器"""
    
    @property
    def name(self) -> str:
        return "Pass 依赖分析"
    
    @property
    def requires_action_iteration(self) -> bool:
        return True  # 需要遍历所有 Action 收集资源绑定信息
    
    def analyze(self) -> Dict[str, Any]:
        """构建依赖图"""
        pass
    
    def analyze_action(self, action, pipe) -> None:
        """收集单个 Action 的资源读写信息"""
        pass
    
    def format_report(self) -> str:
        """输出依赖分析报告"""
        pass
```

### 分析流程

```
┌──────────────────────────────────────────────────────────────┐
│                      分析流程                                 │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  1. Pass 识别                                                │
│     └─ 通过 PushMarker/PopMarker 或 BeginPass/EndPass 划分   │
│                                                              │
│  2. 资源收集 (遍历每个 DrawCall)                              │
│     ├─ 提取 RTV/DSV 绑定 → 记录为 Write                      │
│     ├─ 提取 SRV 绑定 → 记录为 Read                           │
│     └─ 提取 UAV 绑定 → 记录为 Read+Write                     │
│                                                              │
│  3. 依赖构建                                                 │
│     └─ 对比 Pass[i].writes 与 Pass[j].reads (j > i)          │
│        如果有交集 → 建立 RAW 依赖                            │
│                                                              │
│  4. 图分析                                                   │
│     ├─ 拓扑排序验证 (检测循环依赖)                           │
│     ├─ 关键路径计算                                          │
│     └─ 并行 Pass 组识别                                      │
│                                                              │
└──────────────────────────────────────────────────────────────┘
```

---

## 资源识别方法

### 从 Pipeline State 提取绑定信息

```python
def collect_resource_bindings(self, action, pipe) -> None:
    """收集当前 DrawCall 的资源绑定"""
    
    # 1. 获取输出绑定 (Write)
    om = pipe.GetOutputMerger()
    
    # RTV (Render Targets)
    for rt in om.renderTargets:
        if rt.resourceId != rd.ResourceId.Null():
            self.current_pass.writes.add(int(rt.resourceId))
    
    # DSV (Depth Stencil)
    if om.depthTarget.resourceId != rd.ResourceId.Null():
        self.current_pass.writes.add(int(om.depthTarget.resourceId))
    
    # 2. 获取着色器资源绑定 (Read)
    for stage in [rd.ShaderStage.Vertex, rd.ShaderStage.Pixel, 
                  rd.ShaderStage.Compute]:
        ro = pipe.GetReadOnlyResources(stage)
        for binding in ro:
            for res in binding.resources:
                if res.resourceId != rd.ResourceId.Null():
                    self.current_pass.reads.add(int(res.resourceId))
    
    # 3. 获取 UAV 绑定 (Read+Write)
    for stage in [rd.ShaderStage.Pixel, rd.ShaderStage.Compute]:
        rw = pipe.GetReadWriteResources(stage)
        for binding in rw:
            for res in binding.resources:
                if res.resourceId != rd.ResourceId.Null():
                    self.current_pass.reads.add(int(res.resourceId))
                    self.current_pass.writes.add(int(res.resourceId))
```

---

## 输出报告格式

### 依赖摘要

```
================================================================================
  🔗 Pass 依赖分析
================================================================================

📋 Pass 统计:
    总 Pass 数:           12
    有依赖的 Pass:         9
    独立 Pass:             3 (可并行)

📊 依赖统计:
    RAW 依赖:             18
    WAR 依赖:              3
    WAW 依赖:              2
    总依赖边数:           23

🔥 关键路径 (最长依赖链):
    GBuffer → Lighting → SSR → Composite → PostProcess
    长度: 5 Passes
```

### 详细依赖列表

```
================================================================================
  📑 详细依赖关系
================================================================================

Pass [2] "Lighting" 依赖:
  ├─ [1] "GBuffer"
  │      └─ RAW: Texture_GBuffer_Albedo (ID: 1024)
  │      └─ RAW: Texture_GBuffer_Normal (ID: 1025)
  │      └─ RAW: Texture_GBuffer_Depth (ID: 1026)
  │
  └─ [0] "ShadowMap"
         └─ RAW: Texture_ShadowMap (ID: 1020)

Pass [3] "SSR" 依赖:
  ├─ [2] "Lighting"
  │      └─ RAW: Texture_LightingResult (ID: 1030)
  │
  └─ [1] "GBuffer"
         └─ RAW: Texture_GBuffer_Depth (ID: 1026)
```

### 资源生命周期表

```
================================================================================
  📦 资源生命周期
================================================================================

Resource ID    | Name                    | First Write | Last Read | Lifetime
---------------|-------------------------|-------------|-----------|----------
1024           | GBuffer_Albedo          | Pass 1      | Pass 2    | 1 Pass
1025           | GBuffer_Normal          | Pass 1      | Pass 3    | 2 Passes
1026           | GBuffer_Depth           | Pass 1      | Pass 5    | 4 Passes  ⚠️
1030           | LightingResult          | Pass 2      | Pass 4    | 2 Passes

⚠️ 长生命周期资源: 可能存在内存优化机会
```

---

## 应用场景

### 1. 渲染管线可视化
- 自动生成 Pass 依赖图，帮助理解复杂渲染管线
- 验证手写的 RenderGraph 是否正确

### 2. 性能优化
- **识别并行机会**: 无依赖的 Pass 可以在 GPU 上并行执行
- **减少 Barrier**: 合并不必要的资源状态转换
- **内存别名**: 生命周期不重叠的资源可以共享内存

### 3. 问题诊断
- **循环依赖检测**: 发现错误的资源绑定导致的循环
- **缺失依赖**: Pass 读取了未初始化的资源
- **冗余 Pass**: 写入的资源从未被读取

---

## 扩展点

| 扩展方向 | 说明 |
|---------|------|
| **Vulkan 子 Pass 依赖** | 支持 VkSubpassDependency 分析 |
| **异步 Compute 检测** | 识别可以移到异步队列的 Compute Pass |
| **资源别名建议** | 基于生命周期推荐内存复用方案 |
| **可视化输出** | 生成 Graphviz DOT 格式依赖图 |

---

## 相关文档

- [架构设计](../ARCHITECTURE.md) - 整体框架说明
- [内存分析](MEMORY.md) - 资源内存统计
- [Shader 绑定检测](SHADER_BINDINGS.md) - 详细的资源绑定分析
