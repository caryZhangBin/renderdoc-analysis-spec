"""
analyzers 分析器包

提供各类 GPU 帧分析器。
"""

from .basic_stats import BasicStatsAnalyzer
from .memory import MemoryAnalyzer
from .overdraw import OverdrawAnalyzer
from .shader_bindings import ShaderBindingAnalyzer
from .vertex_attrs import VertexAttributeAnalyzer
from .pass_dependency import PassDependencyAnalyzer
from .vertex_format import VertexFormatAnalyzer
from .texture_precision import TexturePrecisionAnalyzer