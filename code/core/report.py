"""
报告保存模块 (ReportBuilder)

对应 spec 文档: spec/analyzers/REPORT_SAVE.md

收集分析结果，同时输出到控制台和缓存到文件。
报告自动保存到 reports/ 目录，文件名带时间戳。

用法:
    report = ReportBuilder(rdc_path, analyzer_name="basic_stats")
    report.add_line("分析结果...")
    report.add_timing("上传文件", 6.82)
    filepath = report.save()
"""

import os
from datetime import datetime
from collections import OrderedDict


# 报告输出目录: spec/code/reports/
_CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS_DIR = os.path.join(_CODE_DIR, 'reports')


class ReportBuilder:
    """
    分析报告构建器。

    双输出: add_line() 同时 print 到控制台 + 缓存到列表。
    错误安全: 即使分析出错也可调用 save() 保存已有内容。

    Attributes:
        rdc_path:      RDC 文件路径
        analyzer_name: 分析器名称 (用于文件命名)
        timestamp:     报告生成时间 (初始化时确定)
        timings:       各阶段耗时 (有序字典)
    """

    def __init__(self, rdc_path, analyzer_name="analysis"):
        self.rdc_path = rdc_path
        self.rdc_name = os.path.basename(rdc_path)
        self.analyzer_name = analyzer_name
        self.timestamp = datetime.now()
        self.lines = []
        self.timings = OrderedDict()

    def add_line(self, text=""):
        """同时输出到控制台和缓存到报告。"""
        print(text, flush=True)
        self.lines.append(text)

    def add_timing(self, phase, elapsed):
        """记录某阶段的耗时 (秒)。"""
        self.timings[phase] = elapsed

    def save(self, reports_dir=None):
        """
        将报告保存到固定目录，文件名带时间戳。

        Args:
            reports_dir: 自定义报告目录，默认使用 spec/code/reports/

        Returns:
            str: 保存的文件路径

        文件命名格式: {analyzer_name}_{rdc名}_{YYYYMMDD_HHMMSS}.txt
        """
        output_dir = reports_dir or REPORTS_DIR
        os.makedirs(output_dir, exist_ok=True)

        ts = self.timestamp.strftime('%Y%m%d_%H%M%S')
        rdc_stem = os.path.splitext(self.rdc_name)[0]
        filename = f"{self.analyzer_name}_{rdc_stem}_{ts}.txt"
        filepath = os.path.join(output_dir, filename)

        with open(filepath, 'w', encoding='utf-8') as f:
            # ── 文件头 ──
            f.write(f"生成时间: {self.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"分析类型: {self.analyzer_name}\n")
            f.write(f"RDC 文件: {self.rdc_path}\n")
            try:
                size_mb = os.path.getsize(self.rdc_path) / (1024 * 1024)
                f.write(f"RDC 大小: {size_mb:.1f} MB\n")
            except OSError:
                f.write("RDC 大小: (无法获取)\n")
            f.write("\n")

            # ── 报告正文 ──
            for line in self.lines:
                f.write(line + "\n")

            # ── 耗时汇总 ──
            if self.timings:
                f.write("\n")
                f.write("=" * 60 + "\n")
                f.write("  ⏱️ 各阶段耗时汇总\n")
                f.write("=" * 60 + "\n")
                total = 0.0
                for phase, elapsed in self.timings.items():
                    f.write(f"    {phase:<30s} {elapsed:>8.2f}s\n")
                    total += elapsed
                f.write(f"    {'总计':<30s} {total:>8.2f}s\n")
                f.write("=" * 60 + "\n")

        return filepath
