"""
进度心跳模块 (ProgressHeartbeat)

对应 spec 文档: spec/analyzers/PROGRESS_HEARTBEAT.md

在长时间阻塞操作期间，后台线程定期输出心跳信息，
让用户明确知道进程仍在运行。

用法:
    with ProgressHeartbeat("上传 RDC 文件", interval=5):
        remote.CopyCaptureToRemote(rdc_path, None)
"""

import time
import threading


class ProgressHeartbeat:
    """
    后台心跳线程，定期输出进度信息。

    支持 Context Manager 模式，自动启动和停止心跳线程。
    线程为 daemon 模式，主线程退出时自动终止。

    Attributes:
        task_name: 当前任务名称，显示在心跳输出中
        interval:  心跳间隔秒数，默认 5 秒
    """

    def __init__(self, task_name, interval=5):
        self.task_name = task_name
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread = None
        self._start_time = None

    def _heartbeat_loop(self):
        """心跳循环，使用 Event.wait 替代 sleep 以支持快速退出。"""
        count = 0
        while not self._stop_event.is_set():
            self._stop_event.wait(self.interval)
            if not self._stop_event.is_set():
                count += 1
                elapsed = time.time() - self._start_time
                dots = '.' * (count % 4)
                print(
                    f"  ⏳ [{self.task_name}] 仍在执行中{dots} "
                    f"(已用时 {elapsed:.1f}s)",
                    flush=True
                )

    def __enter__(self):
        self._start_time = time.time()
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2)

    @property
    def elapsed(self):
        """返回自启动以来的已用时间(秒)。"""
        if self._start_time is None:
            return 0.0
        return time.time() - self._start_time
