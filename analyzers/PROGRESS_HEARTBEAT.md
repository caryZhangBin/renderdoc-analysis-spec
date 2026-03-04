# 分析进度指示 (progress_heartbeat)

## 概述

在长时间分析过程中，提供多层级的进度反馈机制，让用户明确知道分析是"正在执行"还是"已经挂了"。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `progress_heartbeat` |
| 类名 | `ProgressHeartbeat` |
| 模块类型 | 基础设施 (Infrastructure) |
| 源文件 | 各平台脚本内嵌 / 未来可抽取为 `unified/core/progress.py` |

---

## 设计动机

RenderDoc 远程分析包含多个耗时阶段：

| 阶段 | 典型耗时 | 特点 |
|------|----------|------|
| RDC 文件上传 | 5~60s (取决于文件大小) | 完全阻塞，无回调 |
| 创建回放控制器 | 5~30s (取决于帧复杂度) | 完全阻塞，无回调 |
| Action 遍历分析 | 0.01~10s (取决于 Action 数量) | 可插入进度输出 |

**问题**：当某个阶段超过 10 秒没有输出时，用户无法区分"在分析"和"进程崩了"。

---

## 功能规格

### 三层进度反馈机制

```
┌──────────────────────────────────────────────────────┐
│  Layer 1: 心跳线程 (ProgressHeartbeat)                │
│  ├── 适用: 阻塞式 API 调用 (上传、回放初始化)          │
│  ├── 机制: 后台守护线程，每 N 秒输出一行心跳            │
│  └── 输出: ⏳ [上传 RDC 文件] 仍在执行中... (已用时 6s)  │
├──────────────────────────────────────────────────────┤
│  Layer 2: Action 计数器                               │
│  ├── 适用: Action 遍历阶段                             │
│  ├── 机制: 每 N 个 Action 打印一次进度                  │
│  └── 输出: 📊 已分析 2000 个 Action...                 │
├──────────────────────────────────────────────────────┤
│  Layer 3: 阶段耗时汇总                                │
│  ├── 适用: 分析完成后                                  │
│  ├── 机制: 每个阶段记录起止时间，最终汇总               │
│  └── 输出: 连接 0.02s / 上传 6.82s / 分析 0.02s        │
└──────────────────────────────────────────────────────┘
```

---

## Layer 1: 心跳线程 (ProgressHeartbeat)

### 设计

使用 Python `threading.Thread` + `threading.Event` 实现非侵入式心跳。

### 接口

```python
class ProgressHeartbeat:
    def __init__(self, task_name: str, interval: int = 5):
        """
        Args:
            task_name: 当前任务名称，显示在心跳中
            interval:  心跳间隔秒数，默认 5 秒
        """

    def __enter__(self):
        """启动心跳线程"""

    def __exit__(self, *args):
        """停止心跳线程"""
```

### 使用方式 (Context Manager)

```python
with ProgressHeartbeat("上传 RDC 文件", interval=5):
    remote_path = remote.CopyCaptureToRemote(rdc_path, None)

with ProgressHeartbeat("创建回放控制器", interval=5):
    result = remote.OpenCapture(0, remote_path, opts, None)
```

### 输出示例

```
[2/5] 上传 RDC 文件到 Android 设备...
  文件: C:\...\1.rdc
  大小: 269.0 MB
  ⏳ [上传 RDC 文件] 仍在执行中. (已用时 5.0s)
  ⏳ [上传 RDC 文件] 仍在执行中.. (已用时 10.0s)
  ⏳ [上传 RDC 文件] 仍在执行中... (已用时 15.0s)
  ✅ 上传完成! 耗时: 16.2s
```

### 实现原理

```python
class ProgressHeartbeat:
    def __init__(self, task_name, interval=5):
        self.task_name = task_name
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread = None
        self._start_time = None

    def _heartbeat_loop(self):
        count = 0
        while not self._stop_event.is_set():
            self._stop_event.wait(self.interval)
            if not self._stop_event.is_set():
                count += 1
                elapsed = time.time() - self._start_time
                dots = '.' * (count % 4)
                print(f"  ⏳ [{self.task_name}] 仍在执行中{dots} "
                      f"(已用时 {elapsed:.1f}s)", flush=True)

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
        self._thread.join(timeout=2)
```

### 关键设计

| 设计点 | 说明 |
|--------|------|
| **守护线程** | `daemon=True`，主线程退出时自动终止，不会阻塞进程 |
| **Event.wait** | 用 `Event.wait(interval)` 替代 `time.sleep()`，可被 `set()` 立即唤醒 |
| **动态省略号** | `'.' * (count % 4)` 产生 `.` `..` `...` `` 循环动画 |
| **flush=True** | 确保输出立即刷新到终端，不被缓冲 |

---

## Layer 2: Action 计数器

### 设计

在 Action 遍历循环中，每处理 N 个 Action 打印一次进度。

### 实现

```python
progress_counter = [0]  # mutable for closure

def count_actions(action, depth=0):
    # ... 统计逻辑 ...

    progress_counter[0] += 1
    if progress_counter[0] % 500 == 0:
        print(f"  📊 已分析 {progress_counter[0]} 个 Action...",
              flush=True)

    for child in action.children:
        count_actions(child, depth + 1)
```

### 输出示例

```
[4/5] 执行基础统计分析...
  获取到 130 个顶层 Action, 开始遍历...
  📊 已分析 500 个 Action...
  📊 已分析 1000 个 Action...
  📊 已分析 1500 个 Action...
  📊 已分析 2000 个 Action...
  📊 已分析 2500 个 Action...
  📊 已分析 3000 个 Action...
  📊 已分析 3500 个 Action...
  📊 已分析 4000 个 Action...
  ✅ 分析完成! 共 4100 个 Action, 耗时: 0.018s
```

### 参数建议

| 参数 | 建议值 | 说明 |
|------|--------|------|
| 打印间隔 | 500 | 4000+ Action 的帧约输出 8 行，不会刷屏 |
| 顶层 Action 计数 | 始终输出 | `获取到 130 个顶层 Action` 让用户立即知道帧规模 |

---

## Layer 3: 阶段耗时汇总

### 设计

通过 `ReportBuilder.add_timing()` 记录每个阶段的耗时，分析完成后统一输出。

### 输出示例

```
  ⏱️ 各阶段耗时汇总
------------------------------------------------------------
    连接远程服务器                            0.02s
    上传 RDC 文件                          6.82s
    创建回放控制器                            6.75s
    基础统计分析                             0.02s
    总计 (含脚本开销)                        13.61s
============================================================
```

### 作用

- 快速定位性能瓶颈（哪个阶段最慢）
- 对比多次运行的耗时差异
- 同时保存到报告文件中

---

## 各阶段适用的进度机制

| 阶段 | Layer 1 (心跳) | Layer 2 (计数) | Layer 3 (耗时) |
|------|:-:|:-:|:-:|
| 连接远程服务器 | ✅ | - | ✅ |
| 上传 RDC 文件 | ✅ | - | ✅ |
| 创建回放控制器 | ✅ | - | ✅ |
| Action 遍历分析 | ✅ (兜底) | ✅ | ✅ |
| 报告生成 | - | - | ✅ |

---

## 使用场景

- **大 RDC 文件上传** (>200MB): 心跳线程每 5 秒提示一次，用户不会以为卡死
- **复杂帧回放** (>10000 Action): 计数器持续输出进度
- **网络不稳定**: 上传阶段心跳让用户知道进程还活着
- **性能分析**: 耗时汇总帮助定位瓶颈

---

## 配置参数

| 参数 | 默认值 | 可调整 | 说明 |
|------|--------|--------|------|
| 心跳间隔 | 5s | ✅ | `ProgressHeartbeat(interval=5)` |
| Action 打印间隔 | 每 500 个 | ✅ | `if count % 500 == 0` |
| 线程超时 | 2s | ✅ | `join(timeout=2)` 防止线程泄漏 |

---

## 注意事项

| 事项 | 说明 |
|------|------|
| 线程安全 | 心跳线程只做 `print`，不访问 RenderDoc API (RenderDoc API 非线程安全) |
| 不影响性能 | 心跳输出开销极小（微秒级），不影响分析性能 |
| 自动清理 | Context Manager 保证 `__exit__` 一定被调用 |
| 异常安全 | 即使分析过程抛异常，心跳线程也会被正确停止 |
