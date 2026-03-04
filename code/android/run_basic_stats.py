"""
Android Basic Stats 分析入口脚本

使用方式:
    python run_basic_stats.py [rdc_path] [--port PORT]

默认值:
    rdc_path: C:\\Users\\zhangbin24\\Downloads\\h74-android\\1.rdc
    port:     39920

运行前确保:
    1. ADB 端口转发已设置 (abstract socket 方式):
       adb forward tcp:39920 localabstract:renderdoc_39920
       (注意: renderdoc_XXXXX 后缀需与 Remote Server 实际 socket 名一致,
        可通过 adb shell cat /proc/<pid>/net/unix | grep renderdoc 查看)
    2. Android 设备上 RenderDoc Remote Server 已启动
"""

import sys
import os
import time
import traceback
import argparse

# ── RenderDoc 模块路径 ──
# 根据实际编译输出路径调整
RENDERDOC_PYMODULE = (
    r'E:\code build\renderdoc-1.x\renderdoc-1.x'
    r'\x64\Development\pymodules'
)
sys.path.insert(0, RENDERDOC_PYMODULE)

# 将 spec/code 加入 sys.path，以支持包导入
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_CODE_DIR = os.path.dirname(_SCRIPT_DIR)  # spec/code/
sys.path.insert(0, _CODE_DIR)

import renderdoc as rd

# 现在可以使用包内导入
from core.progress import ProgressHeartbeat
from core.report import ReportBuilder
from analyzers.basic_stats import BasicStatsAnalyzer
from android.remote_connection import AndroidRemoteConnection


# ── 默认配置 ──
DEFAULT_RDC = r'C:\Users\zhangbin24\Downloads\h74-android\1.rdc'
DEFAULT_PORT = 39920


def parse_args():
    parser = argparse.ArgumentParser(
        description='RenderDoc Android 远程基础统计分析'
    )
    parser.add_argument(
        'rdc_path', nargs='?', default=DEFAULT_RDC,
        help=f'RDC 文件路径 (默认: {DEFAULT_RDC})'
    )
    parser.add_argument(
        '--port', type=int, default=DEFAULT_PORT,
        help=f'Remote Server 端口 (默认: {DEFAULT_PORT})'
    )
    return parser.parse_args()


def main():
    args = parse_args()
    rdc_path = args.rdc_path
    port = args.port

    total_start = time.time()

    # ── 初始化报告 ──
    report = ReportBuilder(rdc_path, analyzer_name="basic_stats")

    report.add_line("=" * 60)
    report.add_line("  RenderDoc Android 远程回放 - 基础统计分析")
    report.add_line(f"  时间: {report.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
    report.add_line("=" * 60)

    # ── 连接 & 打开回放 ──
    conn = AndroidRemoteConnection(rd, rdc_path, port=port)
    controller = None

    try:
        controller = conn.connect_and_open(report)

        # ── 执行分析 ──
        print(f"\n[4/4] 执行基础统计分析...", flush=True)

        analyzer = BasicStatsAnalyzer(controller, rd)

        def on_progress(count):
            print(f"  📊 已分析 {count} 个 Action...", flush=True)

        with ProgressHeartbeat("基础统计分析", interval=5):
            t0 = time.time()
            results = analyzer.analyze(on_progress=on_progress)
            elapsed = time.time() - t0
        report.add_timing("基础统计分析", elapsed)

        report.add_line(
            f"  ✅ 分析完成! "
            f"共 {results['total_actions']} 个 Action, "
            f"耗时: {elapsed:.3f}s"
        )

        # ── 格式化报告 ──
        analyzer.format_report(report, results)

        # ── 耗时汇总 (控制台输出) ──
        total_elapsed = time.time() - total_start
        report.add_line("")
        report.add_line("  ⏱️ 各阶段耗时汇总")
        report.add_line("-" * 60)
        for phase, t in report.timings.items():
            report.add_line(f"    {phase:<30s} {t:>8.2f}s")
        report.add_line(
            f"    {'总计 (含脚本开销)':<30s} {total_elapsed:>8.2f}s"
        )
        report.add_line("=" * 60)

        # ── 保存报告 ──
        filepath = report.save()
        print(f"\n📁 报告已保存: {filepath}", flush=True)
        print("  分析完成!", flush=True)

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
