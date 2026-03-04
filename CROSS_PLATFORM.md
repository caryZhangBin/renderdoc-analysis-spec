# 跨平台支持设计 (Cross-Platform Support)

## 概述

RenderDoc Analyzer 需要支持来自不同平台的 RDC 抓帧文件：
- **PC 平台**: D3D11, D3D12, OpenGL, Vulkan (Windows/Linux)
- **移动平台**: Vulkan, OpenGL ES (Android)

本文档描述了**分离模块**的架构设计，PC 和 Android 使用各自独立的处理逻辑。

---

## 架构设计

### 模块分离结构

```
scripts/
├── unified/                    # 通用模块 (共享逻辑)
│   ├── analyzers/              # 平台无关的分析器基类
│   │   ├── base.py             # BaseAnalyzer 抽象类
│   │   └── ...
│   └── core/                   # 核心工具
│       ├── resource_utils.py   # 资源处理工具
│       └── report_utils.py     # 报告生成工具
│
├── pc/                         # PC 专用模块
│   ├── __init__.py
│   ├── scheduler_pc.py         # PC 分析调度器
│   ├── adapters/
│   │   ├── d3d11_adapter.py    # D3D11 适配器
│   │   ├── d3d12_adapter.py    # D3D12 适配器
│   │   └── vulkan_pc_adapter.py# PC Vulkan 适配器
│   └── analyzers/              # PC 特定分析器扩展
│       └── dx_shader_analyzer.py
│
├── android/                    # Android 专用模块
│   ├── __init__.py
│   ├── scheduler_android.py    # Android 分析调度器
│   ├── adapters/
│   │   ├── vulkan_adapter.py   # Vulkan 适配器
│   │   └── gles_adapter.py     # OpenGL ES 适配器
│   ├── analyzers/              # Android 特定分析器扩展
│   │   └── mobile_bandwidth.py # 移动端带宽分析
│   └── remote/                 # 远程连接模块
│       ├── adb_utils.py        # ADB 工具封装
│       └── remote_server.py    # RenderDoc Remote Server
│
└── analyze.py                  # 统一入口脚本
```

---

## 核心组件

### 1. 统一入口 (analyze.py)

```python
#!/usr/bin/env python3
"""
RenderDoc Analyzer 统一入口

用法:
    python analyze.py <rdc_file>              # 自动检测平台
    python analyze.py --platform pc <file>    # 强制使用 PC 模式
    python analyze.py --platform android <file>  # 强制使用 Android 模式
    python analyze.py --remote <device_ip>    # Android 远程分析
"""

import argparse
from enum import Enum

class Platform(Enum):
    PC = "pc"
    ANDROID = "android"
    AUTO = "auto"

def detect_platform(rdc_path: str, controller) -> Platform:
    """
    根据 RDC 文件内容自动检测平台
    
    检测逻辑:
    1. 通过 API 类型判断 (Vulkan/GLES -> 可能是 Android)
    2. 通过 GPU 厂商判断 (Mali/Adreno/PowerVR -> Android)
    3. 通过分辨率判断 (移动端典型分辨率)
    """
    api = controller.GetAPIProperties()
    
    # 检查 API 类型
    if api.pipelineType in [rd.GraphicsAPI.D3D11, rd.GraphicsAPI.D3D12]:
        return Platform.PC
    
    # 检查 GPU 厂商
    gpu_info = controller.GetDriverInfo()
    mobile_vendors = ["ARM", "Mali", "Qualcomm", "Adreno", "PowerVR", "Imagination"]
    
    for vendor in mobile_vendors:
        if vendor.lower() in gpu_info.vendor.lower():
            return Platform.ANDROID
    
    # 默认 PC
    return Platform.PC

def main():
    parser = argparse.ArgumentParser(description='RenderDoc 跨平台分析工具')
    parser.add_argument('rdc_path', nargs='?', help='RDC 文件路径')
    parser.add_argument('--platform', '-p', choices=['pc', 'android', 'auto'],
                        default='auto', help='指定平台 (默认自动检测)')
    parser.add_argument('--remote', '-r', metavar='IP', 
                        help='Android 远程设备 IP')
    parser.add_argument('--output', '-o', help='输出报告路径')
    
    args = parser.parse_args()
    
    if args.remote:
        # Android 远程分析模式
        from android.scheduler_android import AndroidScheduler
        scheduler = AndroidScheduler.from_remote(args.remote)
    elif args.platform == 'android':
        from android.scheduler_android import AndroidScheduler
        scheduler = AndroidScheduler(args.rdc_path)
    elif args.platform == 'pc':
        from pc.scheduler_pc import PCScheduler
        scheduler = PCScheduler(args.rdc_path)
    else:
        # 自动检测
        scheduler = create_scheduler_auto(args.rdc_path)
    
    report = scheduler.run()
    print(report)

if __name__ == "__main__":
    main()
```

---

### 2. 平台调度器基类

```python
# unified/core/scheduler_base.py

from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional

class SchedulerBase(ABC):
    """分析调度器基类"""
    
    def __init__(self, rdc_path: str):
        self.rdc_path = rdc_path
        self.rd = None
        self.controller = None
        self.results: Dict[str, Any] = {}
        self.errors: Dict[str, str] = {}
    
    @property
    @abstractmethod
    def platform_name(self) -> str:
        """平台名称"""
        pass
    
    @abstractmethod
    def get_adapter(self):
        """获取平台适配器"""
        pass
    
    @abstractmethod
    def get_platform_analyzers(self) -> List:
        """获取平台特定的分析器列表"""
        pass
    
    def run(self, enabled_modules: Optional[List[str]] = None) -> str:
        """运行分析流程"""
        self.init_renderdoc()
        self.open_capture()
        
        adapter = self.get_adapter()
        analyzers = self.create_analyzers(adapter, enabled_modules)
        
        # 静态分析
        self.run_static_analyzers(analyzers)
        
        # 遍历分析
        self.run_iteration_analyzers(analyzers)
        
        return self.generate_report()
```

---

### 3. PC 调度器

```python
# pc/scheduler_pc.py

from unified.core.scheduler_base import SchedulerBase
from pc.adapters.d3d11_adapter import D3D11Adapter
from pc.adapters.d3d12_adapter import D3D12Adapter
from pc.adapters.vulkan_pc_adapter import VulkanPCAdapter

class PCScheduler(SchedulerBase):
    """PC 平台分析调度器"""
    
    @property
    def platform_name(self) -> str:
        return "PC"
    
    def get_adapter(self):
        """根据 API 类型选择适配器"""
        api = self.controller.GetAPIProperties().pipelineType
        
        if api == self.rd.GraphicsAPI.D3D11:
            return D3D11Adapter(self.rd, self.controller)
        elif api == self.rd.GraphicsAPI.D3D12:
            return D3D12Adapter(self.rd, self.controller)
        elif api == self.rd.GraphicsAPI.Vulkan:
            return VulkanPCAdapter(self.rd, self.controller)
        else:
            raise ValueError(f"不支持的 PC API: {api}")
    
    def get_platform_analyzers(self) -> List:
        """PC 平台分析器"""
        from unified.analyzers import ALL_ANALYZERS
        from pc.analyzers.dx_shader_analyzer import DXShaderAnalyzer
        
        # 基础分析器 + PC 特有分析器
        analyzers = list(ALL_ANALYZERS)
        analyzers.append(("dx_shader", "DX Shader 分析", DXShaderAnalyzer, True))
        
        return analyzers
```

---

### 4. Android 调度器

```python
# android/scheduler_android.py

from unified.core.scheduler_base import SchedulerBase
from android.adapters.vulkan_adapter import VulkanAdapter
from android.adapters.gles_adapter import GLESAdapter
from android.remote.adb_utils import ADBConnection

class AndroidScheduler(SchedulerBase):
    """Android 平台分析调度器"""
    
    def __init__(self, rdc_path: str, device_ip: str = None):
        super().__init__(rdc_path)
        self.device_ip = device_ip
        self.adb = None
    
    @classmethod
    def from_remote(cls, device_ip: str):
        """从远程设备创建调度器"""
        scheduler = cls(rdc_path=None, device_ip=device_ip)
        scheduler.setup_remote()
        return scheduler
    
    def setup_remote(self):
        """配置远程连接"""
        from android.remote.remote_server import RemoteServerManager
        
        self.adb = ADBConnection(self.device_ip)
        self.adb.connect()
        
        # 启动 RenderDoc Remote Server
        self.remote_server = RemoteServerManager(self.adb)
        self.remote_server.start()
    
    @property
    def platform_name(self) -> str:
        return "Android"
    
    def get_adapter(self):
        """根据 API 类型选择适配器"""
        api = self.controller.GetAPIProperties().pipelineType
        
        if api == self.rd.GraphicsAPI.Vulkan:
            return VulkanAdapter(self.rd, self.controller)
        elif api == self.rd.GraphicsAPI.OpenGL:
            return GLESAdapter(self.rd, self.controller)
        else:
            raise ValueError(f"不支持的 Android API: {api}")
    
    def get_platform_analyzers(self) -> List:
        """Android 平台分析器"""
        from unified.analyzers import ALL_ANALYZERS
        from android.analyzers.mobile_bandwidth import MobileBandwidthAnalyzer
        from android.analyzers.tile_based_analyzer import TileBasedAnalyzer
        
        # 基础分析器 + Android 特有分析器
        analyzers = list(ALL_ANALYZERS)
        analyzers.extend([
            ("mobile_bandwidth", "移动端带宽", MobileBandwidthAnalyzer, True),
            ("tile_based", "Tile-Based 分析", TileBasedAnalyzer, True),
        ])
        
        return analyzers
```

---

## 平台适配器接口

### 适配器基类

```python
# unified/core/adapter_base.py

from abc import ABC, abstractmethod
from typing import List, Set, Optional
from dataclasses import dataclass

@dataclass
class ResourceBinding:
    """统一的资源绑定表示"""
    resource_id: int
    resource_type: str      # "Texture", "Buffer", "Sampler"
    bind_point: int
    stage: str              # "VS", "PS", "CS", etc.
    is_used: bool           # 是否被 Shader 实际使用

@dataclass
class RenderTarget:
    """统一的渲染目标表示"""
    resource_id: int
    format: str
    width: int
    height: int
    array_size: int = 1
    mip_level: int = 0

class PipelineAdapter(ABC):
    """管线状态适配器基类"""
    
    def __init__(self, rd, controller):
        self.rd = rd
        self.controller = controller
    
    @property
    @abstractmethod
    def api_name(self) -> str:
        """API 名称"""
        pass
    
    @abstractmethod
    def get_render_targets(self, pipe) -> List[RenderTarget]:
        """获取当前渲染目标"""
        pass
    
    @abstractmethod
    def get_depth_target(self, pipe) -> Optional[RenderTarget]:
        """获取深度目标"""
        pass
    
    @abstractmethod
    def get_shader_resources(self, pipe, stage: str) -> List[ResourceBinding]:
        """获取着色器资源绑定"""
        pass
    
    @abstractmethod
    def get_uav_resources(self, pipe, stage: str) -> List[ResourceBinding]:
        """获取 UAV 绑定"""
        pass
    
    @abstractmethod
    def get_vertex_attributes(self, pipe) -> List[dict]:
        """获取顶点输入属性"""
        pass
    
    @abstractmethod
    def get_shader_reflection(self, pipe, stage: str):
        """获取着色器反射信息"""
        pass
```

---

### D3D11 适配器

```python
# pc/adapters/d3d11_adapter.py

from unified.core.adapter_base import PipelineAdapter, RenderTarget, ResourceBinding

class D3D11Adapter(PipelineAdapter):
    """D3D11 管线状态适配器"""
    
    @property
    def api_name(self) -> str:
        return "D3D11"
    
    def get_render_targets(self, pipe) -> List[RenderTarget]:
        d3d11 = pipe.GetD3D11()
        om = d3d11.outputMerger
        
        targets = []
        for rt in om.renderTargets:
            if rt.resourceId != self.rd.ResourceId.Null():
                res = self.controller.GetResource(rt.resourceId)
                targets.append(RenderTarget(
                    resource_id=int(rt.resourceId),
                    format=str(rt.format),
                    width=res.width if hasattr(res, 'width') else 0,
                    height=res.height if hasattr(res, 'height') else 0,
                ))
        return targets
    
    def get_shader_resources(self, pipe, stage: str) -> List[ResourceBinding]:
        d3d11 = pipe.GetD3D11()
        stage_map = {
            "VS": d3d11.vertexShader,
            "PS": d3d11.pixelShader,
            "GS": d3d11.geometryShader,
            "HS": d3d11.hullShader,
            "DS": d3d11.domainShader,
            "CS": d3d11.computeShader,
        }
        
        shader = stage_map.get(stage)
        if not shader:
            return []
        
        bindings = []
        for i, srv in enumerate(shader.srvs):
            if srv.resourceId != self.rd.ResourceId.Null():
                bindings.append(ResourceBinding(
                    resource_id=int(srv.resourceId),
                    resource_type="SRV",
                    bind_point=i,
                    stage=stage,
                    is_used=True,  # 需要通过反射进一步验证
                ))
        return bindings
    
    def get_vertex_attributes(self, pipe) -> List[dict]:
        d3d11 = pipe.GetD3D11()
        ia = d3d11.inputAssembly
        
        attrs = []
        for layout in ia.layouts:
            attrs.append({
                'semantic': layout.semanticName,
                'index': layout.semanticIndex,
                'format': str(layout.format),
                'slot': layout.inputSlot,
                'offset': layout.byteOffset,
            })
        return attrs
```

---

### Vulkan 适配器 (Android)

```python
# android/adapters/vulkan_adapter.py

from unified.core.adapter_base import PipelineAdapter, RenderTarget, ResourceBinding

class VulkanAdapter(PipelineAdapter):
    """Vulkan 管线状态适配器 (Android)"""
    
    @property
    def api_name(self) -> str:
        return "Vulkan"
    
    def get_render_targets(self, pipe) -> List[RenderTarget]:
        vk = pipe.GetVulkan()
        pass_info = vk.currentPass
        
        targets = []
        for attach in pass_info.colorAttachments:
            if attach.imageResourceId != self.rd.ResourceId.Null():
                targets.append(RenderTarget(
                    resource_id=int(attach.imageResourceId),
                    format=str(attach.viewFormat),
                    width=0,  # 需要从资源描述获取
                    height=0,
                ))
        return targets
    
    def get_shader_resources(self, pipe, stage: str) -> List[ResourceBinding]:
        vk = pipe.GetVulkan()
        stage_map = {
            "VS": self.rd.ShaderStage.Vertex,
            "PS": self.rd.ShaderStage.Fragment,
            "CS": self.rd.ShaderStage.Compute,
        }
        
        rd_stage = stage_map.get(stage)
        if not rd_stage:
            return []
        
        bindings = []
        # Vulkan 使用 descriptor sets
        for desc_set in vk.descriptorSets:
            for binding in desc_set.bindings:
                for res in binding.binds:
                    if res.resourceResourceId != self.rd.ResourceId.Null():
                        bindings.append(ResourceBinding(
                            resource_id=int(res.resourceResourceId),
                            resource_type=self._get_binding_type(binding.type),
                            bind_point=binding.descriptorBinding,
                            stage=stage,
                            is_used=True,
                        ))
        return bindings
    
    def _get_binding_type(self, vk_type) -> str:
        """转换 Vulkan 描述符类型"""
        type_map = {
            "VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE": "Texture",
            "VK_DESCRIPTOR_TYPE_STORAGE_IMAGE": "UAV",
            "VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER": "CBV",
            "VK_DESCRIPTOR_TYPE_STORAGE_BUFFER": "SSBO",
        }
        return type_map.get(str(vk_type), "Unknown")
    
    def get_vertex_attributes(self, pipe) -> List[dict]:
        vk = pipe.GetVulkan()
        vi = vk.vertexInput
        
        attrs = []
        for attr in vi.attributes:
            attrs.append({
                'location': attr.location,
                'binding': attr.binding,
                'format': str(attr.format),
                'offset': attr.byteOffset,
            })
        return attrs
```

---

## Android 特有功能

### 1. ADB 远程连接

```python
# android/remote/adb_utils.py

import subprocess
from typing import Optional

class ADBConnection:
    """ADB 连接管理"""
    
    def __init__(self, device_ip: str, port: int = 5555):
        self.device_ip = device_ip
        self.port = port
        self.device_id = f"{device_ip}:{port}"
    
    def connect(self) -> bool:
        """连接到设备"""
        result = subprocess.run(
            ["adb", "connect", self.device_id],
            capture_output=True, text=True
        )
        return "connected" in result.stdout.lower()
    
    def forward_port(self, local: int, remote: int):
        """端口转发"""
        subprocess.run([
            "adb", "-s", self.device_id,
            "forward", f"tcp:{local}", f"tcp:{remote}"
        ])
    
    def pull_file(self, remote_path: str, local_path: str):
        """从设备拉取文件"""
        subprocess.run([
            "adb", "-s", self.device_id,
            "pull", remote_path, local_path
        ])
    
    def start_activity(self, package: str, activity: str):
        """启动 Activity"""
        subprocess.run([
            "adb", "-s", self.device_id,
            "shell", "am", "start",
            f"{package}/{activity}"
        ])
```

### 2. 移动端带宽分析器

```python
# android/analyzers/mobile_bandwidth.py

from unified.analyzers.base import BaseAnalyzer
from typing import Dict, Any

class MobileBandwidthAnalyzer(BaseAnalyzer):
    """
    移动端带宽分析器
    
    针对 Tile-Based GPU (Mali, Adreno, PowerVR) 的特殊分析:
    - 检测全屏 Resolve 带宽消耗
    - 分析 Attachment Load/Store 操作
    - 识别不必要的 MSAA Resolve
    """
    
    @property
    def name(self) -> str:
        return "移动端带宽分析"
    
    @property
    def requires_action_iteration(self) -> bool:
        return True
    
    def analyze(self) -> Dict[str, Any]:
        return {
            'full_screen_resolves': self.full_screen_resolves,
            'unnecessary_loads': self.unnecessary_loads,
            'unnecessary_stores': self.unnecessary_stores,
            'estimated_bandwidth_mb': self.estimate_bandwidth(),
        }
    
    def estimate_bandwidth(self) -> float:
        """估算带宽消耗 (MB)"""
        # 基于 RenderPass attachment load/store 计算
        pass
```

---

## 平台差异对照表

| 特性 | PC (D3D11/12) | Android (Vulkan/GLES) |
|------|---------------|----------------------|
| **渲染目标获取** | `OM.renderTargets` | `currentPass.colorAttachments` |
| **深度缓冲** | `OM.depthTarget` | `currentPass.depthStencilAttachment` |
| **着色器资源** | `shader.srvs[]` | `descriptorSets[].bindings[]` |
| **顶点属性** | Semantic Name | Location 编号 |
| **Shader 格式** | DXBC / DXIL | SPIR-V |
| **特有分析** | DX Shader 调试 | Tile-Based 带宽分析 |
| **连接方式** | 本地文件 | ADB + Remote Server |

---

## 使用示例

### PC 分析

```bash
# 分析本地 D3D12 抓帧
python analyze.py --platform pc "C:\captures\dx12_frame.rdc"

# 输出报告
python analyze.py -p pc -o report.txt "frame.rdc"
```

### Android 分析

```bash
# 分析本地 Android RDC 文件
python analyze.py --platform android "vulkan_frame.rdc"

# 远程分析 (连接设备后抓帧)
python analyze.py --remote 192.168.1.100
```

---

## 扩展指南

### 添加新的 PC 分析器

1. 在 `pc/analyzers/` 创建新文件
2. 继承 `BaseAnalyzer`
3. 在 `PCScheduler.get_platform_analyzers()` 中注册

### 添加新的 Android 分析器

1. 在 `android/analyzers/` 创建新文件
2. 继承 `BaseAnalyzer`
3. 可使用 `VulkanAdapter` / `GLESAdapter` 的统一接口
4. 在 `AndroidScheduler.get_platform_analyzers()` 中注册

---

## 相关文档

- [架构设计](ARCHITECTURE.md) - 整体框架
- [基础统计](analyzers/BASIC_STATS.md) - 通用统计模块
- [内存分析](analyzers/MEMORY.md) - 资源内存统计
