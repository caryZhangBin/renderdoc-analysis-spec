"""
Android Overdraw 精确分析入口脚本

使用方式:
    python run_overdraw.py [rdc_path] [--port PORT]

默认值:
    rdc_path: C:\\Users\\zhangbin24\\Downloads\\h74-android\\10.rdc
    port:     39920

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
from analyzers.overdraw import OverdrawAnalyzer
from android.remote_connection import AndroidRemoteConnection


# ── 默认配置 ──
DEFAULT_RDC = r'C:\Users\zhangbin24\Downloads\h74-android\10.rdc'
DEFAULT_PORT = 39920


def parse_args():
    parser = argparse.ArgumentParser(
        description='RenderDoc Android 远程 Overdraw 精确分析'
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
    report = ReportBuilder(rdc_path, analyzer_name="overdraw")

    report.add_line("=" * 60)
    report.add_line("  RenderDoc Android 远程回放 - Overdraw 精确分析")
    report.add_line(f"  时间: {report.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
    report.add_line(f"  RDC:  {os.path.basename(rdc_path)}")
    report.add_line("=" * 60)

    # ── 连接 & 打开回放 ──
    conn = AndroidRemoteConnection(rd, rdc_path, port=port, auto_adb=True)
    controller = None

    try:
        controller = conn.connect_and_open(report)

        # ── 执行分析 ──
        print(f"\n[分析] 🎨 Overdraw 精确分析...", flush=True)

        analyzer = OverdrawAnalyzer(controller, rd)

        def on_progress(count):
            print(f"  📊 [Overdraw] 已处理 {count}...", flush=True)

        with ProgressHeartbeat("Overdraw 精确分析", interval=10):
            t0 = time.time()
            results = analyzer.analyze(on_progress=on_progress)
            elapsed = time.time() - t0
        report.add_timing("Overdraw 精确分析", elapsed)

        print(f"  ✅ Overdraw 分析完成, 耗时: {elapsed:.3f}s", flush=True)

        # ── 格式化报告 ──
        analyzer.format_report(report, results)

        # ── 耗时汇总 ──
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
