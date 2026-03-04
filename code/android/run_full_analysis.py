"""
Android 全量分析入口脚本

使用方式:
    python run_full_analysis.py [rdc_path] [--port PORT]

集成所有分析器:
  1. BasicStats   - 基础统计 (Draw/Dispatch/Clear/Copy/Marker)
  2. Memory       - GPU 内存占用 (纹理/缓冲区/大资源)
  3. Overdraw     - 过度绘制估算 (三角形/Overdraw 倍数)
  4. ShaderBinding - Shader 绑定浪费 (SRV/UAV/CBV 未使用)
  5. VertexAttr   - 顶点属性浪费 (IA→VS 语义对比)
  6. PassDependency - Pass 依赖分析 (RAW/WAR/WAW/关键路径)
  7. VertexFormat - 顶点格式深度分析 (Stream/Stride/压缩/格式签名/引擎匹配)
  8. TexturePrecision - 纹理精度匹配 (小纹理+高精度UV检测/带宽节省评估)

运行前确保:
    1. ADB 端口转发已设置:
       adb forward tcp:39920 localabstract:renderdoc_39920
    2. Android 设备上 RenderDoc Remote Server 已启动
"""

import sys
import os
import time
import traceback
import argparse

# ── RenderDoc 模块路径 ──
RENDERDOC_PYMODULE = (
    r'E:\code build\renderdoc-1.x\renderdoc-1.x'
    r'\x64\Development\pymodules'
)
sys.path.insert(0, RENDERDOC_PYMODULE)

# 将 spec/code 加入 sys.path
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_CODE_DIR = os.path.dirname(_SCRIPT_DIR)  # spec/code/
sys.path.insert(0, _CODE_DIR)

import renderdoc as rd

from core.progress import ProgressHeartbeat
from core.report import ReportBuilder
from analyzers.basic_stats import BasicStatsAnalyzer
from analyzers.memory import MemoryAnalyzer
from analyzers.overdraw import OverdrawAnalyzer
from analyzers.shader_bindings import ShaderBindingAnalyzer
from analyzers.vertex_attrs import VertexAttributeAnalyzer
from analyzers.pass_dependency import PassDependencyAnalyzer
from analyzers.vertex_format import VertexFormatAnalyzer
from analyzers.texture_precision import TexturePrecisionAnalyzer
from android.remote_connection import AndroidRemoteConnection


# ── 默认配置 ──
DEFAULT_RDC = r'C:\Users\zhangbin24\Downloads\h74-android\1.rdc'
DEFAULT_PORT = 39920


def parse_args():
    parser = argparse.ArgumentParser(
        description='RenderDoc Android 远程全量分析'
    )
    parser.add_argument(
        'rdc_path', nargs='?', default=DEFAULT_RDC,
        help=f'RDC 文件路径 (默认: {DEFAULT_RDC})'
    )
    parser.add_argument(
        '--port', type=int, default=DEFAULT_PORT,
        help=f'Remote Server 端口 (默认: {DEFAULT_PORT})'
    )
    parser.add_argument(
        '--skip', nargs='*', default=[],
        choices=['basic', 'memory', 'overdraw', 'shader', 'vertex', 'pass', 'format', 'texprec'],
        help='跳过指定分析器'
    )
    return parser.parse_args()


def run_analyzer(name, emoji, analyzer, report, on_progress, heartbeat_interval=5):
    """运行单个分析器并记录耗时。"""
    print(f"\n[分析] {emoji} {name}...", flush=True)

    with ProgressHeartbeat(name, interval=heartbeat_interval):
        t0 = time.time()
        results = analyzer.analyze(on_progress=on_progress)
        elapsed = time.time() - t0

    report.add_timing(name, elapsed)
    print(f"  ✅ {name} 完成, 耗时: {elapsed:.3f}s", flush=True)

    return results, elapsed


def main():
    args = parse_args()
    rdc_path = args.rdc_path
    port = args.port
    skip_set = set(args.skip)

    total_start = time.time()

    # ── 初始化报告 ──
    report = ReportBuilder(rdc_path, analyzer_name="full_analysis")

    report.add_line("=" * 60)
    report.add_line("  RenderDoc Android 远程回放 - 全量分析报告")
    report.add_line(f"  时间: {report.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
    report.add_line(f"  RDC:  {os.path.basename(rdc_path)}")
    report.add_line("=" * 60)

    # ── 连接 & 打开回放 ──
    conn = AndroidRemoteConnection(rd, rdc_path, port=port, auto_adb=True)
    controller = None

    try:
        controller = conn.connect_and_open(report)

        def make_progress(label):
            def on_progress(count):
                print(f"  📊 [{label}] 已处理 {count}...", flush=True)
            return on_progress

        # ═══════════════════════════════════════════════
        # 1. 基础统计 (轻量, 无需 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'basic' not in skip_set:
            analyzer = BasicStatsAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "基础统计", "📊", analyzer, report,
                make_progress("基础统计")
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 2. 内存分析 (轻量, 静态查询)
        # ═══════════════════════════════════════════════
        if 'memory' not in skip_set:
            analyzer = MemoryAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "内存分析", "💾", analyzer, report,
                make_progress("内存")
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 3. Overdraw 分析 (重量, PixelHistory 精确采样
        #    + 三角形估算对比, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'overdraw' not in skip_set:
            analyzer = OverdrawAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "Overdraw 精确分析", "🎨", analyzer, report,
                make_progress("Overdraw"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 4. Shader 绑定浪费 (重量, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'shader' not in skip_set:
            analyzer = ShaderBindingAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "Shader 绑定浪费", "🔗", analyzer, report,
                make_progress("Shader"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 5. 顶点属性浪费 (重量, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'vertex' not in skip_set:
            analyzer = VertexAttributeAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "顶点属性浪费", "🔺", analyzer, report,
                make_progress("顶点"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 6. Pass 依赖分析 (重量, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'pass' not in skip_set:
            analyzer = PassDependencyAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "Pass 依赖分析", "🔗", analyzer, report,
                make_progress("Pass"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 7. 顶点格式深度分析 (重量, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'format' not in skip_set:
            analyzer = VertexFormatAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "顶点格式深度分析", "📐", analyzer, report,
                make_progress("格式"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ═══════════════════════════════════════════════
        # 8. 纹理精度匹配分析 (重量, 需要 SetFrameEvent)
        # ═══════════════════════════════════════════════
        if 'texprec' not in skip_set:
            analyzer = TexturePrecisionAnalyzer(controller, rd)
            results, elapsed = run_analyzer(
                "纹理精度匹配分析", "🔍", analyzer, report,
                make_progress("纹理精度"), heartbeat_interval=10
            )
            analyzer.format_report(report, results)

        # ── 耗时汇总 ──
        total_elapsed = time.time() - total_start
        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  ⏱️ 各阶段耗时汇总")
        report.add_line("=" * 60)
        for phase, t in report.timings.items():
            report.add_line(f"    {phase:<30s} {t:>8.2f}s")
        report.add_line(
            f"    {'总计 (含脚本开销)':<30s} {total_elapsed:>8.2f}s"
        )
        report.add_line("=" * 60)

        # ── 保存报告 ──
        filepath = report.save()
        print(f"\n{'='*60}", flush=True)
        print(f"📁 报告已保存: {filepath}", flush=True)
        print(f"⏱️ 总耗时: {total_elapsed:.2f}s", flush=True)
        print(f"{'='*60}", flush=True)

    except (ConnectionError, RuntimeError) as e:
        report.add_line(f"\n❌ {e}")
        try:
            filepath = report.save()
            print(f"\n📁 报告已保存 (含错误信息): {filepath}", flush=True)
        except Exception:
            pass

    except Exception as e:
        report.add_line(f"\n❌ 发生未预期错误: {e}")
        traceback.print_exc()
        try:
            filepath = report.save()
            print(f"\n📁 报告已保存 (含错误信息): {filepath}", flush=True)
        except Exception:
            pass

    finally:
        conn.shutdown(controller)


if __name__ == "__main__":
    main()
