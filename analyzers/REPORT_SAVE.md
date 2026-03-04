# 报告保存 (report_save)

## 概述

将每次分析生成的报告自动保存到固定目录，文件名包含时间戳，支持历史追溯与多次分析结果对比。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `report_save` |
| 类名 | `ReportBuilder` |
| 模块类型 | 基础设施 (Infrastructure) |
| 源文件 | 各平台脚本内嵌 / 未来可抽取为 `unified/core/report_builder.py` |

---

## 设计动机

- 分析结果仅输出到控制台，关闭终端后丢失
- 多次分析同一 RDC 时，无法对比前后结果
- 需要将报告归档，方便团队共享和历史回溯

---

## 功能规格

### 保存目录

| 项目 | 值 |
|------|------|
| 固定目录 | `scripts/reports/` |
| 自动创建 | ✅ 目录不存在时自动 `os.makedirs` |

### 文件命名规则

```
{分析类型}_{rdc文件名}_{时间戳}.txt
```

| 字段 | 说明 | 示例 |
|------|------|------|
| 分析类型 | 分析器名称 | `basic_stats`, `memory`, `overdraw` |
| rdc文件名 | RDC 文件名（不含扩展名） | `1`, `frame_capture` |
| 时间戳 | `YYYYMMDD_HHMMSS` 格式 | `20260303_200600` |

**完整示例**：
```
basic_stats_1_20260303_200600.txt
memory_frame_capture_20260303_201530.txt
overdraw_1_20260303_202000.txt
```

### 报告文件内容结构

```
生成时间: 2026-03-03 20:06:00
RDC 文件: C:\Users\zhangbin24\Downloads\h74-android\1.rdc
RDC 大小: 269.0 MB

<分析报告正文 - 与控制台输出一致>

============================================================
  ⏱️ 各阶段耗时汇总
============================================================
    连接远程服务器                            0.02s
    上传 RDC 文件                          6.82s
    创建回放控制器                            6.75s
    基础统计分析                             0.02s
    总计                                13.60s
============================================================
```

---

## 实现原理

### ReportBuilder 类

```python
class ReportBuilder:
    """收集分析结果，同时输出到控制台和缓存到文件。"""

    def __init__(self, rdc_path):
        self.rdc_path = rdc_path
        self.rdc_name = os.path.basename(rdc_path)
        self.timestamp = datetime.now()
        self.lines = []         # 缓存所有输出行
        self.timings = {}       # 各阶段耗时

    def add_line(self, text=""):
        """同时输出到控制台和缓存到报告。"""
        print(text, flush=True)
        self.lines.append(text)

    def add_timing(self, phase, elapsed):
        """记录各阶段耗时。"""
        self.timings[phase] = elapsed

    def save(self):
        """将报告保存到 reports/ 目录。"""
        os.makedirs(REPORTS_DIR, exist_ok=True)
        ts = self.timestamp.strftime('%Y%m%d_%H%M%S')
        rdc_stem = os.path.splitext(self.rdc_name)[0]
        filename = f"basic_stats_{rdc_stem}_{ts}.txt"
        filepath = os.path.join(REPORTS_DIR, filename)

        with open(filepath, 'w', encoding='utf-8') as f:
            # 写入文件头
            f.write(f"生成时间: {self.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"RDC 文件: {self.rdc_path}\n")
            f.write(f"RDC 大小: {file_size_mb:.1f} MB\n\n")
            # 写入正文
            for line in self.lines:
                f.write(line + "\n")
            # 写入耗时汇总
            ...

        return filepath
```

### 关键设计

| 设计点 | 说明 |
|--------|------|
| **双输出** | `add_line()` 同时 print 到控制台 + 缓存到列表，保证一致性 |
| **错误也保存** | `except` 块中也调用 `save()`，即使分析出错也有记录可查 |
| **时间戳在初始化时确定** | `__init__` 中 `datetime.now()`，文件名和内容中的时间一致 |
| **UTF-8 编码** | 支持中文字符和 Emoji 表情 |

---

## 报告示例

文件：`reports/basic_stats_1_20260303_200600.txt`

```
生成时间: 2026-03-03 20:06:00
RDC 文件: C:\Users\zhangbin24\Downloads\h74-android\1.rdc
RDC 大小: 269.0 MB

============================================================
  RenderDoc Android 远程回放 - 基础统计分析
  时间: 2026-03-03 20:06:00
============================================================
  ✅ 连接成功! (耗时 0.0s)
  ✅ 上传完成! 耗时: 6.8s
  ✅ 回放控制器创建成功! 耗时: 6.7s
  API: GraphicsAPI.Vulkan
  ✅ 分析完成! 共 4100 个 Action, 耗时: 0.018s

[5/5] 分析报告
============================================================
  📊 基础统计 [Android]
============================================================
    Draw 调用数:          1177
    Dispatch 调用数:        58
    Clear 调用数:            0
    Copy 调用数:            10
    Marker 数量:          1347
    总 Action 数:         4100
    最大嵌套深度:            3
============================================================

  📱 移动端性能评估
------------------------------------------------------------
  ✅ Draw 调用数 (1177) 在移动端建议范围内 (< 2000)
  ✅ Dispatch 调用数 (58) 正常
============================================================

  ⏱️ 各阶段耗时汇总
------------------------------------------------------------
    连接远程服务器                            0.02s
    上传 RDC 文件                          6.82s
    创建回放控制器                            6.75s
    基础统计分析                             0.02s
    总计 (含脚本开销)                        13.61s
============================================================
```

---

## 使用场景

- 每次分析后自动归档，无需手动复制控制台输出
- 多次分析同一 RDC，对比不同版本优化效果
- 团队共享分析报告
- 错误追溯：分析失败时也有完整日志

---

## 扩展方向

| 方向 | 说明 |
|------|------|
| JSON 格式输出 | 供自动化工具解析 |
| HTML 报告 | 含图表、可视化 |
| 报告合并 | 多个分析器结果合并到一份报告 |
| 报告清理 | 自动清理超过 N 天的历史报告 |

---

## 相关 API

| API / 模块 | 说明 |
|-------------|------|
| `os.makedirs(path, exist_ok=True)` | 自动创建报告目录 |
| `datetime.now().strftime()` | 生成时间戳 |
| `open(filepath, 'w', encoding='utf-8')` | 写入 UTF-8 报告文件 |
