"""
Android 资源 Diff 对比入口脚本

对比两个 RDC 文件 (需开启 Ref All Resources) 的 GPU 资源差异，
检测显存泄漏、资源残留和闲置资源。

使用方式:
    python run_resource_diff.py <rdc_a> <rdc_b>
    python run_resource_diff.py <rdc_a> <rdc_b> --port 39920

参数:
    rdc_a: 帧A 的 RDC 文件路径 (基准帧, 较早抓取)
    rdc_b: 帧B 的 RDC 文件路径 (对比帧, 较晚抓取)

执行流程:
    1. 连接 Android Remote Server
    2. 上传 RDC_A → 打开回放 → 提取资源快照 → 关闭
    3. 上传 RDC_B → 打开回放 → 提取资源快照 → 关闭
    4. 执行资源 Diff 对比
    5. 输出报告

运行前确保:
    1. ADB 端口转发已设置:
       adb forward tcp:39920 localabstract:renderdoc_39920
    2. Android 设备上 RenderDoc Remote Server 已启动
    3. 两个 RDC 均在 Launch 时开启了 "Ref All Resources"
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
from comparators.resource_diff import ResourceSnapshotCollector, ResourceDiffComparator


# ── 默认配置 ──
DEFAULT_PORT = 39920


def parse_args():
    parser = argparse.ArgumentParser(
        description='RenderDoc 资源 Diff 对比 (需开启 Ref All Resources)'
    )
    parser.add_argument(
        'rdc_a',
        help='帧A 的 RDC 文件路径 (基准帧, 较早抓取)'
    )
    parser.add_argument(
        'rdc_b',
        help='帧B 的 RDC 文件路径 (对比帧, 较晚抓取)'
    )
    parser.add_argument(
        '--port', type=int, default=DEFAULT_PORT,
        help=f'Remote Server 端口 (默认: {DEFAULT_PORT})'
    )
    return parser.parse_args()


def connect_remote(port, report):
    """连接 Android Remote Server (通过 localhost:port)。"""
    url = f"localhost:{port}"
    print(f"\n[连接] 连接 Android Remote Server ({url})...", flush=True)
    with ProgressHeartbeat("连接远程服务器", interval=5):
        t0 = time.time()
        status, remote = rd.CreateRemoteServerConnection(url)
        elapsed = time.time() - t0
    report.add_timing("连接远程服务器", elapsed)

    if status != rd.ResultCode.Succeeded:
        raise ConnectionError(f"Remote Server 连接失败: {status}")

    print(f"  ✅ 连接成功! (耗时 {elapsed:.1f}s)", flush=True)
    return remote


def upload_and_open(remote, rdc_path, label, report):
    """上传 RDC 并打开回放控制器。"""
    file_size_mb = os.path.getsize(rdc_path) / (1024 * 1024)
    print(f"\n[{label}] 上传 {os.path.basename(rdc_path)} ({file_size_mb:.1f} MB)...",
          flush=True)

    with ProgressHeartbeat(f"上传 {label}", interval=5):
        t0 = time.time()
        remote_path = remote.CopyCaptureToRemote(rdc_path, None)
        elapsed = time.time() - t0
    report.add_timing(f"上传 {label}", elapsed)
    print(f"  ✅ 上传完成 ({elapsed:.1f}s)", flush=True)

    print(f"  创建回放控制器...", flush=True)
    with ProgressHeartbeat(f"回放 {label}", interval=5):
        t0 = time.time()
        opts = rd.ReplayOptions()
        result = remote.OpenCapture(0, remote_path, opts, None)
        elapsed = time.time() - t0
    report.add_timing(f"回放 {label}", elapsed)

    if isinstance(result, tuple):
        res_status, controller = result
    else:
        controller = result
        res_status = rd.ResultCode.Succeeded if controller else None

    if controller is None:
        raise RuntimeError(f"打开 {label} 回放失败: {res_status}")

    print(f"  ✅ 回放控制器创建成功 ({elapsed:.1f}s)", flush=True)
    return controller


def collect_snapshot(controller, label, report):
    """从 controller 中提取资源快照。"""
    print(f"\n[{label}] 提取资源快照...", flush=True)

    def on_progress(phase, count):
        print(f"  📊 [{label}/{phase}] 已处理 {count}...", flush=True)

    collector = ResourceSnapshotCollector(controller, rd)

    with ProgressHeartbeat(f"快照 {label}", interval=10):
        t0 = time.time()
        snapshot = collector.collect(on_progress=on_progress)
        elapsed = time.time() - t0

    report.add_timing(f"快照 {label}", elapsed)

    tex_count = snapshot['texture_count']
    buf_count = snapshot['buffer_count']
    ref_count = len(snapshot['referenced_ids'])
    total_mb = snapshot['total_size'] / (1024 * 1024)

    print(f"  ✅ 快照完成 ({elapsed:.1f}s)", flush=True)
    print(f"     纹理: {tex_count}  缓冲区: {buf_count}  "
          f"引用: {ref_count}  总显存: {total_mb:.1f} MB", flush=True)

    return snapshot


def main():
    args = parse_args()
    rdc_a = args.rdc_a
    rdc_b = args.rdc_b

    # 检查文件存在
    for path, label in [(rdc_a, "帧A"), (rdc_b, "帧B")]:
        if not os.path.isfile(path):
            print(f"❌ {label} 文件不存在: {path}", flush=True)
            sys.exit(1)

    total_start = time.time()

    # ── 初始化报告 ──
    report = ReportBuilder(rdc_a, analyzer_name="resource_diff")

    report.add_line("=" * 70)
    report.add_line("  🔍 RenderDoc 资源 Diff 对比报告")
    report.add_line(f"  时间: {report.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
    report.add_line(f"  帧A: {os.path.basename(rdc_a)}")
    report.add_line(f"  帧B: {os.path.basename(rdc_b)}")
    report.add_line("=" * 70)

    remote = None
    controller = None

    try:
        # ── 1. 连接 ──
        remote = connect_remote(args.port, report)

        # ── 2. 处理帧A ──
        print("\n" + "─" * 50, flush=True)
        print("  📦 处理帧A (基准帧)", flush=True)
        print("─" * 50, flush=True)

        controller = upload_and_open(remote, rdc_a, "帧A", report)
        snapshot_a = collect_snapshot(controller, "帧A", report)

        # 关闭帧A 的回放
        print("  关闭帧A 回放...", flush=True)
        controller.Shutdown()
        controller = None
        print("  ✅ 帧A 回放已关闭", flush=True)

        # ── 3. 处理帧B ──
        print("\n" + "─" * 50, flush=True)
        print("  📦 处理帧B (对比帧)", flush=True)
        print("─" * 50, flush=True)

        controller = upload_and_open(remote, rdc_b, "帧B", report)
        snapshot_b = collect_snapshot(controller, "帧B", report)

        # 关闭帧B 的回放
        print("  关闭帧B 回放...", flush=True)
        controller.Shutdown()
        controller = None
        print("  ✅ 帧B 回放已关闭", flush=True)

        # ── 4. 执行 Diff 对比 ──
        print("\n" + "─" * 50, flush=True)
        print("  🔬 执行资源 Diff 对比", flush=True)
        print("─" * 50, flush=True)

        t0 = time.time()
        comparator = ResourceDiffComparator()
        diff = comparator.compare(snapshot_a, snapshot_b)
        diff_elapsed = time.time() - t0
        report.add_timing("Diff 对比", diff_elapsed)

        # ── 5. 生成报告 ──
        comparator.format_report(report, diff)

        # ── 耗时汇总 ──
        total_elapsed = time.time() - total_start
        report.add_line("")
        report.add_line("  ⏱️ 各阶段耗时汇总")
        report.add_line("-" * 70)
        for phase, t in report.timings.items():
            report.add_line(f"    {phase:<30s} {t:>8.2f}s")
        report.add_line(
            f"    {'总计 (含脚本开销)':<30s} {total_elapsed:>8.2f}s"
        )
        report.add_line("=" * 70)

        # ── 保存报告 ──
        filepath = report.save()
        print(f"\n{'=' * 70}", flush=True)
        print(f"📁 报告已保存: {filepath}", flush=True)
        print(f"⏱️ 总耗时: {total_elapsed:.2f}s", flush=True)
        print(f"{'=' * 70}", flush=True)

    except (ConnectionError, RuntimeError) as e:
        report.add_line(f"\n❌ {e}")
        traceback.print_exc()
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
        if controller is not None:
            try:
                controller.Shutdown()
            except Exception:
                pass
        if remote is not None:
            try:
                remote.ShutdownConnection()
            except Exception:
                pass


if __name__ == "__main__":
    main()
