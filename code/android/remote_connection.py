"""
Android 远程连接管理器

封装 RenderDoc Remote Server 的连接、上传、打开回放等操作。
每个操作均集成 ProgressHeartbeat 和耗时记录。

用法:
    conn = AndroidRemoteConnection(rd, rdc_path, port=38969)
    controller = conn.connect_and_open(report)
    # ... 执行分析 ...
    conn.shutdown(controller)
"""

import os
import time

try:
    from ..core.progress import ProgressHeartbeat
except (ImportError, ValueError):
    from core.progress import ProgressHeartbeat


class AndroidRemoteConnection:
    """
    Android 远程连接管理器。

    管理完整的连接生命周期:
    1. 连接 Remote Server
    2. 上传 RDC 文件
    3. 打开回放控制器
    4. 关闭回放控制器和连接

    Attributes:
        rd:        renderdoc 模块引用
        rdc_path:  本地 RDC 文件路径
        port:      Remote Server 端口 (ADB 转发)
        host:      远程主机地址
    """

    def __init__(self, rd_module, rdc_path, port=38969, host='localhost',
                 auto_adb=True):
        """
        Args:
            rd_module: renderdoc 模块
            rdc_path:  本地 RDC 文件路径
            port:      Remote Server 端口 (仅在 auto_adb=False 时使用)
            host:      远程主机地址 (仅在 auto_adb=False 时使用)
            auto_adb:  是否使用 ADB 自动发现 (推荐，传空字符串触发枚举)
        """
        self.rd = rd_module
        self.rdc_path = rdc_path
        self.port = port
        self.host = host
        self.auto_adb = auto_adb
        self._remote = None
        self._remote_path = None

    def connect_and_open(self, report):
        """
        执行完整的连接 -> 上传 -> 打开回放流程。

        Args:
            report: ReportBuilder 实例 (用于记录日志和耗时)

        Returns:
            controller: ReplayController 实例，失败时返回 None

        Raises:
            ConnectionError: 连接 Remote Server 失败
            RuntimeError:    打开回放控制器失败
        """
        controller = None

        # ── 1. 连接远程服务器 ──
        print("\n[1/4] 连接 Android Remote Server...", flush=True)
        with ProgressHeartbeat("连接远程服务器", interval=5):
            t0 = time.time()
            if self.auto_adb:
                # 传空字符串触发 ADB 自动枚举，自动发现已连接的 Android 设备
                print("  使用 ADB 自动发现模式...", flush=True)
                status, remote = self.rd.CreateRemoteServerConnection("")
            else:
                addr = f'{self.host}:{self.port}'
                print(f"  连接到 {addr}...", flush=True)
                status, remote = self.rd.CreateRemoteServerConnection(addr)
            elapsed = time.time() - t0
        report.add_timing("连接远程服务器", elapsed)

        if status != self.rd.ResultCode.Succeeded:
            report.add_line(f"  ❌ 连接失败: {status}")
            raise ConnectionError(f"Remote Server 连接失败: {status}")

        self._remote = remote
        report.add_line(f"  ✅ 连接成功! (耗时 {elapsed:.1f}s)")

        # ── 2. 上传 RDC 文件 ──
        file_size_mb = os.path.getsize(self.rdc_path) / (1024 * 1024)
        print(f"\n[2/4] 上传 RDC 文件到 Android 设备...", flush=True)
        print(f"  文件: {self.rdc_path}", flush=True)
        print(f"  大小: {file_size_mb:.1f} MB", flush=True)

        with ProgressHeartbeat("上传 RDC 文件", interval=5):
            t0 = time.time()
            self._remote_path = remote.CopyCaptureToRemote(
                self.rdc_path, None
            )
            elapsed = time.time() - t0
        report.add_timing("上传 RDC 文件", elapsed)
        report.add_line(f"  ✅ 上传完成! 耗时: {elapsed:.1f}s")
        report.add_line(f"  远程路径: {self._remote_path}")

        # ── 3. 打开回放控制器 ──
        print(f"\n[3/4] 在 Android 设备上创建回放控制器...", flush=True)

        with ProgressHeartbeat("创建回放控制器", interval=5):
            t0 = time.time()
            opts = self.rd.ReplayOptions()
            result = remote.OpenCapture(0, self._remote_path, opts, None)
            elapsed = time.time() - t0
        report.add_timing("创建回放控制器", elapsed)

        # 兼容不同版本的返回值格式
        if isinstance(result, tuple):
            res_status, controller = result
        else:
            controller = result
            res_status = (
                self.rd.ResultCode.Succeeded if controller else None
            )

        if controller is None:
            report.add_line(f"  ❌ 回放失败: {res_status}")
            raise RuntimeError(f"打开回放控制器失败: {res_status}")

        report.add_line(f"  ✅ 回放控制器创建成功! 耗时: {elapsed:.1f}s")
        return controller

    def shutdown(self, controller=None):
        """
        安全关闭回放控制器和远程连接。

        Args:
            controller: ReplayController (可选)
        """
        if controller is not None:
            try:
                controller.Shutdown()
            except Exception:
                pass

        if self._remote is not None:
            try:
                self._remote.ShutdownConnection()
            except Exception:
                pass
            self._remote = None
