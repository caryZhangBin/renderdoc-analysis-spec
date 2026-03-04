"""
Overdraw 估算分析器 (OverdrawAnalyzer)

对应 spec 文档: spec/analyzers/OVERDRAW.md

估算屏幕过度绘制情况，统计三角形数量并检测高 Overdraw 的 DrawCall。
基于三角形数量和假设的平均覆盖像素进行估算。
"""

from collections import defaultdict


class OverdrawAnalyzer:
    """
    Overdraw 估算分析器。

    遍历所有 DrawCall，统计三角形/顶点/实例数，
    估算每个 Draw 和全局的 Overdraw 倍数。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # 配置参数
    AVG_PIXEL_PER_TRIANGLE = 100   # 假设每个三角形平均覆盖 100 像素
    HIGH_OVERDRAW_THRESHOLD = 3.0  # 高 Overdraw 阈值
    TOP_N_MAX = 50                 # 内部记录最大条目
    TOP_N_DISPLAY = 5              # 报告显示条目数

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module

    def _detect_main_resolution(self):
        """
        遍历所有纹理，检测主屏幕分辨率。

        返回 (width, height) 或 None。
        选择最常见的非正方形 ColorTarget 分辨率。
        """
        rt_resolutions = defaultdict(int)
        textures = self.controller.GetTextures()

        for tex in textures:
            flags = int(tex.creationFlags)
            if flags & int(self.rd.TextureCategory.ColorTarget):
                # 排除正方形 (可能是 CubeMap/探针)
                if tex.width != tex.height and tex.width >= 64:
                    rt_resolutions[(tex.width, tex.height)] += 1

        if not rt_resolutions:
            # fallback: 包含正方形
            for tex in textures:
                flags = int(tex.creationFlags)
                if flags & int(self.rd.TextureCategory.ColorTarget):
                    if tex.width >= 64:
                        rt_resolutions[(tex.width, tex.height)] += 1

        if not rt_resolutions:
            return None

        # 选择出现次数最多的分辨率
        best = max(rt_resolutions.items(), key=lambda x: x[1])
        return best[0]

    def analyze(self, on_progress=None):
        """
        执行 Overdraw 估算分析。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果
        """
        resolution = self._detect_main_resolution()
        if resolution:
            screen_pixels = resolution[0] * resolution[1]
        else:
            screen_pixels = 1920 * 1080  # fallback

        total_triangles = 0
        total_vertices = 0
        total_instances = 0
        high_overdraw_draws = []
        draw_count = 0
        progress_counter = [0]

        def process_actions(action, depth=0):
            nonlocal total_triangles, total_vertices, total_instances
            nonlocal draw_count

            flags = int(action.flags)

            if flags & int(self.rd.ActionFlags.Drawcall):
                draw_count += 1
                num_verts = action.numIndices
                num_inst = max(action.numInstances, 1)

                # Triangle List 假设
                triangles = (num_verts // 3) * num_inst
                total_triangles += triangles
                total_vertices += num_verts * num_inst
                total_instances += num_inst

                # 单 Draw 的 Overdraw 贡献
                if screen_pixels > 0 and triangles > 0:
                    draw_overdraw = (
                        triangles * self.AVG_PIXEL_PER_TRIANGLE
                    ) / screen_pixels

                    if draw_overdraw > self.HIGH_OVERDRAW_THRESHOLD:
                        high_overdraw_draws.append({
                            'eid': action.eventId,
                            'overdraw': draw_overdraw,
                            'triangles': triangles,
                            'vertices': num_verts,
                            'instances': num_inst,
                        })

            progress_counter[0] += 1
            if on_progress and progress_counter[0] % 500 == 0:
                on_progress(progress_counter[0])

            for child in action.children:
                process_actions(child, depth + 1)

        root_actions = self.controller.GetRootActions()
        for action in root_actions:
            process_actions(action)

        # 计算平均 Overdraw
        if screen_pixels > 0:
            avg_overdraw = (
                total_triangles * self.AVG_PIXEL_PER_TRIANGLE
            ) / screen_pixels
        else:
            avg_overdraw = 0.0

        # 排序: 按 Overdraw 降序
        high_overdraw_draws.sort(
            key=lambda x: x['overdraw'], reverse=True
        )

        return {
            'total_triangles': total_triangles,
            'total_vertices': total_vertices,
            'total_instances': total_instances,
            'draw_count': draw_count,
            'main_screen_resolution': resolution,
            'main_screen_pixels': screen_pixels,
            'avg_overdraw': avg_overdraw,
            'high_overdraw_draws': high_overdraw_draws[:self.TOP_N_MAX],
        }

    def _rate_overdraw(self, avg):
        """根据平均 Overdraw 给出评级。"""
        if avg < 2.0:
            return "✅ 优秀"
        elif avg < 3.0:
            return "✅ 良好"
        elif avg < 5.0:
            return "⚠️ 一般"
        else:
            return "❌ 较高"

    def format_report(self, report, results=None):
        """将分析结果格式化并写入 ReportBuilder。"""
        r = results or self.analyze()

        res = r['main_screen_resolution']
        res_str = f"{res[0]}x{res[1]}" if res else "未检测到"

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🎨 Overdraw 估算")
        report.add_line("=" * 60)
        report.add_line(
            f"    总三角形数:        {r['total_triangles']:>12,}"
        )
        report.add_line(
            f"    总顶点数:          {r['total_vertices']:>12,}"
        )
        report.add_line(
            f"    总实例数:          {r['total_instances']:>12,}"
        )
        report.add_line(
            f"    Draw 数:           {r['draw_count']:>12,}"
        )
        report.add_line(
            f"    主屏幕分辨率:      {res_str:>12s}"
        )
        report.add_line(
            f"    主屏幕像素:        {r['main_screen_pixels']:>12,}"
        )
        report.add_line(
            f"    估算平均 Overdraw: {r['avg_overdraw']:>11.1f}x"
        )
        report.add_line(
            f"    评级:              {self._rate_overdraw(r['avg_overdraw']):>12s}"
        )

        # 高 Overdraw DrawCall
        draws = r['high_overdraw_draws']
        if draws:
            report.add_line("")
            report.add_line(
                f"    高 Overdraw Draw (>{self.HIGH_OVERDRAW_THRESHOLD}x):"
            )
            for d in draws[:self.TOP_N_DISPLAY]:
                report.add_line(
                    f"      EID {d['eid']}: {d['overdraw']:.1f}x "
                    f"({d['triangles']:,} 三角形, "
                    f"{d['instances']} 实例)"
                )
            if len(draws) > self.TOP_N_DISPLAY:
                report.add_line(
                    f"      ... 共 {len(draws)} 个高 Overdraw Draw"
                )
        else:
            report.add_line("")
            report.add_line(
                f"    ✅ 无高 Overdraw Draw (>{self.HIGH_OVERDRAW_THRESHOLD}x)"
            )

        report.add_line("=" * 60)
