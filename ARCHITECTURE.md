# 架构设计

## 1. 设计目标

RenderDoc Analyzer 的核心设计目标：

| 目标 | 描述 |
|------|------|
| **高效分析** | 单次 RDC 加载、单次 DrawCall 遍历，最小化 I/O 开销 |
| **模块解耦** | 分析器之间相互独立，单模块故障不影响整体流程 |
| **易于扩展** | 新增分析能力只需继承基类 + 注册，零侵入 |
| **跨平台** | 统一 API 支持 PC 本地分析与 Android 远程分析 |

---

## 2. 分层架构

```
┌─────────────────────────────────────────────────────────────┐
│                       应用层 (Application)                   │
│   run_basic_stats.py / run_full_analysis.py                 │
│   run_overdraw.py / run_resource_diff.py                    │
│              android/ 入口脚本、命令行解析                     │
├─────────────────────────────────────────────────────────────┤
│                       调度层 (Scheduler)                     │
│                     AnalysisScheduler                        │
│          RDC 加载 | 回放控制 | 分析器协调 | 报告合并           │
├─────────────────────────────────────────────────────────────┤
│                       分析层 (Analyzers)                     │
│     BaseAnalyzer (抽象基类)                                  │
│     ├── BasicStatsAnalyzer        静态分析                   │
│     ├── MemoryAnalyzer            静态分析                   │
│     ├── VertexAttributeAnalyzer   遍历分析                   │
│     ├── ShaderBindingAnalyzer     遍历分析                   │
│     ├── OverdrawAnalyzer          遍历分析                   │
│     ├── VertexFormatAnalyzer      遍历分析  [v1.1 新增]      │
│     ├── TexturePrecisionAnalyzer  遍历分析  [v1.1 新增]      │
│     └── PassDependencyAnalyzer    静态分析                   │
├─────────────────────────────────────────────────────────────┤
│                       对比层 (Comparators)  [v1.2 新增]      │
│     ResourceSnapshotCollector     资源快照提取                │
│     ResourceDiffComparator        多帧资源 Diff 对比         │
│         (检测泄漏嫌疑、闲置资源、显存增长归因)                 │
├─────────────────────────────────────────────────────────────┤
│                       基础设施层 (Infrastructure)            │
│     core/progress.py              心跳进度线程               │
│     core/report.py                报告构建与保存             │
│     RenderDoc Python API (renderdoc.pyd)                    │
│     IReplayController | CaptureFile | Reflection            │
└─────────────────────────────────────────────────────────────┘
```

### 代码目录结构

```
spec/code/
├── analyzers/                      # 单帧分析器 (平台无关)
│   ├── __init__.py
│   ├── basic_stats.py              # 基础统计
│   ├── memory.py                   # 内存分析
│   ├── overdraw.py                 # Overdraw 估算
│   ├── pass_dependency.py          # Pass 依赖分析
│   ├── shader_bindings.py          # Shader 绑定浪费
│   ├── texture_precision.py        # 纹理精度匹配
│   ├── vertex_attrs.py             # 顶点属性浪费
│   └── vertex_format.py            # 顶点格式深度分析
├── comparators/                    # 多帧对比器 [v1.2 新增]
│   ├── __init__.py
│   └── resource_diff.py            # 资源 Diff (泄漏检测)
├── core/                           # 基础设施
│   ├── __init__.py
│   ├── progress.py                 # ProgressHeartbeat 心跳线程
│   └── report.py                   # ReportBuilder 报告构建器
├── android/                        # Android 平台入口脚本
│   ├── __init__.py
│   ├── remote_connection.py        # 远程连接管理
│   ├── run_basic_stats.py          # 基础统计入口
│   ├── run_full_analysis.py        # 综合分析入口
│   ├── run_overdraw.py             # Overdraw 分析入口
│   └── run_resource_diff.py        # 资源 Diff 入口
└── reports/                        # 自动生成的报告目录
    └── *.txt
```

---

## 3. 核心组件设计

### 3.1 调度器 (AnalysisScheduler)

**职责**：协调整个分析流程的生命周期

```
┌─────────────────────────────────────────────────────────┐
│                 AnalysisScheduler                        │
├─────────────────────────────────────────────────────────┤
│  状态管理                                                │
│  ├── rdc_path: str          # 目标文件                   │
│  ├── controller: IReplayController                       │
│  ├── results: Dict          # 各模块结果                 │
│  └── errors: Dict           # 错误记录                   │
├─────────────────────────────────────────────────────────┤
│  生命周期方法                                            │
│  ├── init_renderdoc()       # 模块加载                   │
│  ├── open_capture()         # RDC 打开                   │
│  ├── create_analyzers()     # 实例化分析器               │
│  ├── run_static_analyzers() # 阶段1: 静态分析            │
│  ├── run_iteration_analyzers() # 阶段2: 遍历分析         │
│  ├── generate_report()      # 报告生成                   │
│  └── close_capture()        # 资源释放                   │
└─────────────────────────────────────────────────────────┘
```

**执行流程**：

```
    ┌─────────────┐
    │ 初始化环境   │
    └──────┬──────┘
           ▼
    ┌─────────────┐
    │ 加载 RDC    │ ←── 只执行一次
    └──────┬──────┘
           ▼
    ┌─────────────┐
    │ 创建分析器   │ ←── 按需实例化
    └──────┬──────┘
           ▼
    ┌─────────────────┐
    │ 阶段1: 静态分析  │ ←── 无需遍历的模块 (memory, basic_stats)
    └────────┬────────┘
             ▼
    ┌───────────────────┐
    │ 阶段2: 遍历分析    │ ←── 需要遍历的模块 (vertex, shader, overdraw, format, texprec)
    │  只遍历一次 Actions │      调度器统一遍历，分发给各分析器
    └────────┬──────────┘
             ▼
    ┌─────────────┐
    │ 合并报告     │
    └──────┬──────┘
           ▼
    ┌─────────────┐
    │ 释放资源     │
    └─────────────┘
```

### 3.2 分析器基类 (BaseAnalyzer)

**设计模式**：模板方法模式 + 策略模式

```python
class BaseAnalyzer(ABC):
    """
    所有分析器的抽象基类
    
    子类需实现:
    - name: 模块显示名称
    - analyze(): 返回分析结果
    - format_report(): 格式化输出
    
    可选实现:
    - requires_action_iteration: 是否需要遍历 (默认 False)
    - analyze_action(): 处理单个 DrawCall
    - finalize(): 遍历后收尾
    """
```

**分析器分类**：

| 类型 | 特点 | 示例 |
|------|------|------|
| **静态分析器** | 直接从控制器获取资源信息，无需遍历 | MemoryAnalyzer, BasicStatsAnalyzer |
| **遍历分析器** | 需要逐个检查每个 DrawCall | VertexAttributeAnalyzer, ShaderBindingAnalyzer |

### 3.3 模块注册机制

采用声明式注册，解耦分析器定义与调度器：

```python
# analyzers/__init__.py
ALL_ANALYZERS = [
    # (模块ID, 显示名称, 类, 是否需遍历)
    ("basic_stats", "基础统计", BasicStatsAnalyzer, False),
    ("memory", "内存分析", MemoryAnalyzer, False),
    ("vertex_attrs", "顶点属性", VertexAttributeAnalyzer, True),
    ...
]
```

**扩展方式**：新增分析器只需添加一行注册信息。

---

## 4. 关键设计决策

### 4.1 单次遍历优化

**问题**：多个分析器都需要遍历 DrawCall 树，多次遍历效率低

**方案**：调度器统一遍历，每个 Action 分发给所有需要的分析器

```
Controller.GetRootActions()
        │
        ├──► Action 1 ──► [Analyzer A] [Analyzer B] [Analyzer C]
        │
        ├──► Action 2 ──► [Analyzer A] [Analyzer B] [Analyzer C]
        │
        └──► Action N ──► [Analyzer A] [Analyzer B] [Analyzer C]
```

### 4.2 错误隔离

**原则**：单个分析器的异常不应中断整个分析流程

```python
for mod_id, analyzer in analyzers:
    try:
        result = analyzer.analyze()
        self.results[mod_id] = {'status': 'success', 'data': result}
    except Exception as e:
        self.errors[mod_id] = str(e)
        self.results[mod_id] = {'status': 'error', 'error': str(e)}
        # 继续执行下一个分析器
```

### 4.3 内存管理

**策略**：
- 周期性 GC: 每 300 个 DrawCall 执行一次 `gc.collect()`
- 限制详细记录: `MAX_DETAIL_RECORDS = 50`，避免大帧内存爆炸
- 及时释放: 分析完成后立即 Shutdown 控制器

### 4.4 超时控制

**实现**：守护线程 + 标志位

```python
self.timeout_timer = threading.Timer(timeout, on_timeout)
self.timeout_timer.daemon = True  # 不阻止程序退出

def on_timeout():
    self.timed_out = True  # 设置标志

# 遍历中检查
if self.timed_out:
    return  # 优雅退出
```

---

## 5. 数据流

```
┌────────────┐
│ .rdc 文件   │
└─────┬──────┘
      │ OpenFile()
      ▼
┌────────────┐
│CaptureFile │
└─────┬──────┘
      │ OpenCapture()
      ▼
┌──────────────────┐
│ ReplayController │ ◄─── 核心状态机
└─────┬────────────┘
      │
      ├── GetRootActions()     → Action 树
      ├── SetFrameEvent(eid)   → 回放到指定事件
      ├── GetPipelineState()   → 当前管线状态
      │     ├── GetShaderReflection() → Shader 反射
      │     ├── GetIAState()          → 顶点输入
      │     └── GetBindpointMapping() → 资源绑定
      │
      └── GetResources()       → 资源列表 (纹理、Buffer)
```

---

## 6. 扩展点

| 扩展点 | 方式 | 说明 |
|--------|------|------|
| 新增分析器 | 继承 `BaseAnalyzer` + 注册 | 零侵入扩展 |
| 新增输出格式 | 实现新的 Reporter 类 | JSON/HTML/CSV |
| 新增平台支持 | 实现连接适配器 | iOS/Console |
| 自定义回放选项 | 修改 `ReplayOptions` | 软件渲染/GPU选择 |

---

## 7. 分析器模块文档

各分析器的详细功能说明请参考独立文档：

| 模块 | 文档 | 说明 |
|------|------|------|
| basic_stats | [基础统计](./analyzers/BASIC_STATS.md) | Draw/Dispatch/Clear 计数 |
| memory | [内存分析](./analyzers/MEMORY.md) | Texture/Buffer Top N |
| vertex_attrs | [顶点属性浪费](./analyzers/VERTEX_ATTRS.md) | 语义浪费检测 |
| shader_bindings | [Shader 绑定浪费](./analyzers/SHADER_BINDINGS.md) | SRV/UAV/CBV 浪费 |
| overdraw | [Overdraw 估算](./analyzers/OVERDRAW.md) | 过度绘制分析 |
| pass_dependency | [Pass 依赖分析](./analyzers/PASS_DEPENDENCY.md) | RenderPass 资源依赖图 |
| vertex_format | [顶点格式深度分析](./analyzers/VERTEX_FORMAT.md) | Stream/Stride 分布、PSO 碎片化 |
| texture_precision | [纹理精度匹配](./analyzers/TEXTURE_PRECISION.md) | 小纹理 UV float32→u16 优化 |

### 基础设施模块文档

| 模块 | 文档 | 说明 |
|------|------|------|
| report_save | [报告保存](./analyzers/REPORT_SAVE.md) | 分析报告自动保存到固定目录，带时间戳归档 |
| progress_heartbeat | [进度指示](./analyzers/PROGRESS_HEARTBEAT.md) | 三层进度反馈：心跳线程 / Action 计数 / 耗时汇总 |

> **扩展方式**: 新增分析器时，在 `analyzers/` 目录下创建对应的 `MODULE_NAME.md` 文档即可。

---

## 8. 功能总览

### 分析功能

| 功能 | 模块 | Top 列表 | 说明 |
|------|------|----------|------|
| Texture Top N | memory | ✅ | 大纹理排序 |
| Buffer Top N | memory | ✅ | 大缓冲区排序 |
| 顶点浪费 Top N | vertex_attrs | ✅ | 浪费带宽排序 |
| 绑定浪费 Top N | shader_bindings | ✅ | 未使用绑定排序 |
| Overdraw Top N | overdraw | ✅ | 高 Overdraw 排序 |
| Draw 统计 | basic_stats | ❌ | 调用计数 |
| Pass 依赖图 | pass_dependency | ❌ | RenderPass 资源依赖分析 |
| 格式签名统计 | vertex_format | ✅ | Top N 胖布局 + 签名去重 |
| UV 精度浪费 | texture_precision | ✅ | Top N 浪费 Draw + 带宽节省 |

### 基础设施功能

| 功能 | 模块 | 说明 |
|------|------|------|
| 报告保存 | report_save | 自动保存到 `reports/` 目录，带时间戳命名 |
| 进度心跳 | progress_heartbeat | 后台线程定期输出心跳，防止长时间无响应 |
| Action 计数 | progress_heartbeat | 遍历时每 500 个 Action 打印进度 |
| 耗时汇总 | report_save | 各阶段耗时记录，完成后统一输出 |

---

## 9. 约束与限制

| 约束 | 原因 |
|------|------|
| Python 3.8+ | RenderDoc Python API 要求 |
| 单线程分析 | RenderDoc API 非线程安全 |
| 内存受限于 RDC 大小 | 大帧可能需要软件回放模式 |
| 仅支持 D3D11/D3D12/Vulkan/OpenGL | RenderDoc API 限制 |
| Top N 默认限制 50 条 | 避免大帧内存爆炸 |
