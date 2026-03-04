# RenderDoc Analyzer 开发文档

> 版本: 1.2  
> 更新日期: 2025-07-28  
> 维护者: RenderDoc Tools Team

## 概述

RenderDoc Analyzer 是一套基于 RenderDoc Python API 的 GPU 帧分析与渲染优化工具集。通过分析 RDC 抓帧文件，检测渲染管线中的性能问题与资源浪费。

## 文档目录

### 核心文档

| 文档 | 说明 |
|------|------|
| [架构设计](./ARCHITECTURE.md) | 系统整体架构、模块划分、设计原则 |
| [跨平台支持](./CROSS_PLATFORM.md) | PC/Android 分离模块设计、适配器接口 |

### 分析器文档 (单帧)

| 模块 | 文档 | 功能 |
|------|------|------|
| basic_stats | [基础统计](./analyzers/BASIC_STATS.md) | Draw/Dispatch/Clear 计数 |
| memory | [内存分析](./analyzers/MEMORY.md) | Texture/Buffer Top N |
| vertex_attrs | [顶点属性浪费](./analyzers/VERTEX_ATTRS.md) | 语义浪费检测 |
| shader_bindings | [Shader 绑定浪费](./analyzers/SHADER_BINDINGS.md) | SRV/UAV/CBV 浪费 |
| overdraw | [Overdraw 估算](./analyzers/OVERDRAW.md) | 过度绘制分析 |
| pass_dependency | [Pass 依赖分析](./analyzers/PASS_DEPENDENCY.md) | RenderPass 资源依赖图 |
| vertex_format | [顶点格式深度分析](./analyzers/VERTEX_FORMAT.md) | Stream/Stride/PSO 碎片化分析 |
| texture_precision | [纹理精度匹配](./analyzers/TEXTURE_PRECISION.md) | 小纹理 UV 精度浪费检测 |

### 对比器文档 (多帧) [v1.2 新增]

| 模块 | 文档 | 功能 |
|------|------|------|
| resource_diff | [资源 Diff 对比](./analyzers/RESOURCE_DIFF.md) | 多帧资源快照 Diff，泄漏嫌疑检测 |

### 基础设施文档

| 模块 | 文档 | 功能 |
|------|------|------|
| report_save | [报告保存](./analyzers/REPORT_SAVE.md) | 分析报告自动保存，带时间戳归档 |
| progress_heartbeat | [进度指示](./analyzers/PROGRESS_HEARTBEAT.md) | 三层进度反馈 (心跳/计数/耗时) |

> **扩展方式**: 新增分析器在 `analyzers/` 目录下创建 `.md`；新增对比器在 `analyzers/` 目录下以 `RESOURCE_` 前缀创建 `.md`。

## 快速开始

### 环境要求

- Python 3.8+
- RenderDoc 1.x (包含 `renderdoc.pyd` Python 模块)
- Windows 10/11 或 Linux

### 安装配置

```bash
# 设置 RenderDoc 模块路径 (Windows)
set RENDERDOC_MODULE_PATH=E:\code build\renderdoc-1.x\renderdoc-1.x\x64\Development\pymodules
```

### 运行综合分析 (单帧)

```bash
cd spec/code/android
python run_full_analysis.py /sdcard/captures/frame.rdc

# 或单独运行某个模块
python run_basic_stats.py /sdcard/captures/frame.rdc
python run_overdraw.py /sdcard/captures/frame.rdc
```

### 运行资源 Diff (多帧泄漏检测)

```bash
cd spec/code/android
python run_resource_diff.py /sdcard/captures/frame_A.rdc /sdcard/captures/frame_B.rdc
```

> **前提**: 两帧均需在 RenderDoc 中开启 **Ref All Resources** 后抓取。

## 核心功能

### 单帧分析模块

| 模块 ID | 名称 | 功能 | 遍历模式 |
|---------|------|------|----------|
| `basic_stats` | 基础统计 | Draw/Dispatch/Clear 调用计数 | 静态 |
| `memory` | 内存分析 | GPU 内存占用、纹理/缓冲区统计 | 静态 |
| `vertex_attrs` | 顶点属性浪费 | 检测未使用的顶点属性 | 遍历 |
| `shader_bindings` | Shader 绑定浪费 | 检测绑定但未使用的资源 | 遍历 |
| `overdraw` | Overdraw 估算 | 屏幕过度绘制情况 | 遍历 |
| `pass_dependency` | Pass 依赖分析 | RenderPass 资源依赖图 | 静态 |
| `vertex_format` | 顶点格式深度分析 | Stream 分布、Stride 统计、PSO 碎片化检测 | 遍历 |
| `texture_precision` | 纹理精度匹配 | 小纹理 (≤512) 绑定 float32 UV 的带宽浪费 | 遍历 |

### 多帧对比模块 [v1.2 新增]

| 模块 ID | 名称 | 功能 | 说明 |
|---------|------|------|------|
| `resource_diff` | 资源 Diff | 两帧 GPU 资源快照对比、泄漏嫌疑检测 | 需 Ref All Resources |

### 平台支持

- **PC 本地分析**: 直接分析本地 RDC 文件 (D3D11/D3D12)
- **Android 远程分析**: 通过 ADB + Remote Server 分析设备上的 RDC (Vulkan)
- **串行快照模式**: 大 RDC (>500MB) 采用 Open→Snapshot→Close 串行处理，避免内存溢出
- **跨 API 兼容**: 分析器自动适配 D3D 和 Vulkan 的描述符差异

## 相关资源

- [RenderDoc 官方文档](https://renderdoc.org/docs/)
- [RenderDoc Python API](https://renderdoc.org/docs/python_api/index.html)