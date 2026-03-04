"""
基础统计分析器 (BasicStatsAnalyzer)

对应 spec 文档: spec/analyzers/BASIC_STATS.md

从 RenderDoc ReplayController 中提取 Draw/Dispatch/Clear/Copy/Marker
等基础统计信息，并给出移动端性能评估。

纯分析逻辑，不涉及连接管理和平台细节。
"""


class BasicStatsAnalyzer:
    """
    基础统计分析器。

    从 ReplayController 获取 Action 树并递归遍历，
    统计各类 GPU 调用的数量。

    Attributes:
        controller: RenderDoc ReplayController 实例
        results:    分析结果字典
    """

    # 移动端性能评估阈值
    MOBILE_MAX_DRAW = 2000
    MOBILE_MAX_DISPATCH = 200

    def __init__(self, controller, rd_module):
        """
        Args:
            controller: RenderDoc ReplayController (已打开)
            rd_module:  renderdoc 模块引用 (用于读取 ActionFlags)
        """
        self.controller = controller
        self.rd = rd_module
        self.results = {
            'draw_count': 0,
            'dispatch_count': 0,
            'clear_count': 0,
            'copy_count': 0,
            'marker_count': 0,
            'total_actions': 0,
            'max_depth': 0,
        }
        self._progress_counter = 0
        self._on_progress = None

    def analyze(self, on_progress=None):
        """
        执行基础统计分析。

        Args:
            on_progress: 可选回调 on_progress(count) ，
                         每处理 500 个 action 调用一次。

        Returns:
            dict: 分析结果
        """
        self._on_progress = on_progress
        self._progress_counter = 0

        # 重置结果
        for key in self.results:
            self.results[key] = 0

        root_actions = self.controller.GetRootActions()
        root_count = len(root_actions)

        for action in root_actions:
            self._count_actions(action, depth=0)

        return {
            'root_action_count': root_count,
            **self.results,
        }

    def _count_actions(self, action, depth):
        """递归遍历 Action 树，统计各类调用。"""
        self.results['total_actions'] += 1
        self.results['max_depth'] = max(self.results['max_depth'], depth)

        flags = int(action.flags)

        if flags & int(self.rd.ActionFlags.Drawcall):
            self.results['draw_count'] += 1
        if flags & int(self.rd.ActionFlags.Dispatch):
            self.results['dispatch_count'] += 1
        if flags & int(self.rd.ActionFlags.Clear):
            self.results['clear_count'] += 1
        if flags & int(self.rd.ActionFlags.Copy):
            self.results['copy_count'] += 1
        if flags & int(self.rd.ActionFlags.PushMarker):
            self.results['marker_count'] += 1

        # 进度回调
        self._progress_counter += 1
        if self._on_progress and self._progress_counter % 500 == 0:
            self._on_progress(self._progress_counter)

        for child in action.children:
            self._count_actions(child, depth + 1)

    def format_report(self, report, results=None):
        """
        将分析结果格式化并写入 ReportBuilder。

        Args:
            report:  ReportBuilder 实例
            results: 分析结果字典 (默认使用 self.results)
        """
        r = results or self.results
        root_count = r.get('root_action_count', '?')

        # API 信息
        api_props = self.controller.GetAPIProperties()
        api_name = str(api_props.pipelineType)
        report.add_line(f"  API: {api_name}")

        # 基础统计
        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  📊 基础统计 [Android]")
        report.add_line("=" * 60)
        report.add_line(f"    顶层 Action 数:   {root_count:>8}")
        report.add_line(f"    Draw 调用数:      {r['draw_count']:>8}")
        report.add_line(f"    Dispatch 调用数:  {r['dispatch_count']:>8}")
        report.add_line(f"    Clear 调用数:     {r['clear_count']:>8}")
        report.add_line(f"    Copy 调用数:      {r['copy_count']:>8}")
        report.add_line(f"    Marker 数量:      {r['marker_count']:>8}")
        report.add_line(f"    总 Action 数:     {r['total_actions']:>8}")
        report.add_line(f"    最大嵌套深度:     {r['max_depth']:>8}")
        report.add_line("=" * 60)

        # 移动端性能评估
        report.add_line("")
        report.add_line("  📱 移动端性能评估")
        report.add_line("-" * 60)

        if r['draw_count'] > self.MOBILE_MAX_DRAW:
            report.add_line(
                f"  ⚠️ Draw 调用数 ({r['draw_count']}) "
                f"超过移动端建议上限 ({self.MOBILE_MAX_DRAW})"
            )
            report.add_line("     建议通过合批/实例化优化")
        else:
            report.add_line(
                f"  ✅ Draw 调用数 ({r['draw_count']}) "
                f"在移动端建议范围内 (< {self.MOBILE_MAX_DRAW})"
            )

        if r['dispatch_count'] > self.MOBILE_MAX_DISPATCH:
            report.add_line(
                f"  ⚠️ Dispatch 调用数 ({r['dispatch_count']}) 较高"
            )
        else:
            report.add_line(
                f"  ✅ Dispatch 调用数 ({r['dispatch_count']}) 正常"
            )

        report.add_line("=" * 60)
