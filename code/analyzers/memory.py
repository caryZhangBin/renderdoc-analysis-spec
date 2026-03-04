"""
内存分析器 (MemoryAnalyzer)

对应 spec 文档: spec/analyzers/MEMORY.md

分析 GPU 内存占用情况，统计纹理和缓冲区资源，
输出大资源 Top N 列表和格式分布。

静态分析，无需遍历 DrawCall。
"""

from collections import defaultdict


class MemoryAnalyzer:
    """
    GPU 内存分析器。

    从 ReplayController 获取纹理和缓冲区列表，
    统计内存占用并标记大资源。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # 配置参数
    LARGE_TEXTURE_THRESHOLD = 16 * 1024 * 1024   # 16 MB
    LARGE_BUFFER_THRESHOLD = 8 * 1024 * 1024     # 8 MB
    TOP_N = 5

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module

    def analyze(self, on_progress=None):
        """
        执行内存分析。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果
        """
        textures = self.controller.GetTextures()
        buffers = self.controller.GetBuffers()

        texture_count = 0
        texture_size = 0
        large_textures = []
        texture_formats = defaultdict(lambda: {'count': 0, 'size': 0})

        for i, tex in enumerate(textures):
            size = tex.byteSize
            texture_count += 1
            texture_size += size

            # 格式统计
            fmt_name = str(tex.format.Name())
            texture_formats[fmt_name]['count'] += 1
            texture_formats[fmt_name]['size'] += size

            # 大纹理检测
            if size > self.LARGE_TEXTURE_THRESHOLD:
                large_textures.append({
                    'id': int(tex.resourceId),
                    'name': str(tex.name) if hasattr(tex, 'name') else '',
                    'dimensions': f"{tex.width}x{tex.height}x{tex.depth}",
                    'format': fmt_name,
                    'size': size,
                    'mips': tex.mips,
                })

            if on_progress and (i + 1) % 200 == 0:
                on_progress(i + 1)

        buffer_count = 0
        buffer_size = 0
        large_buffers = []

        for buf in buffers:
            size = buf.length
            buffer_count += 1
            buffer_size += size

            if size > self.LARGE_BUFFER_THRESHOLD:
                large_buffers.append({
                    'id': int(buf.resourceId),
                    'name': str(buf.name) if hasattr(buf, 'name') else '',
                    'size': size,
                })

        # 排序: 大资源降序
        large_textures.sort(key=lambda x: x['size'], reverse=True)
        large_buffers.sort(key=lambda x: x['size'], reverse=True)

        # 格式排序
        sorted_formats = dict(
            sorted(texture_formats.items(),
                   key=lambda x: x[1]['size'], reverse=True)
        )

        return {
            'texture_count': texture_count,
            'texture_size': texture_size,
            'buffer_count': buffer_count,
            'buffer_size': buffer_size,
            'total_size': texture_size + buffer_size,
            'large_textures': large_textures[:self.TOP_N],
            'large_buffers': large_buffers[:self.TOP_N],
            'texture_formats': sorted_formats,
        }

    def format_report(self, report, results=None):
        """将分析结果格式化并写入 ReportBuilder。"""
        r = results or self.analyze()

        def fmt_size(b):
            if b >= 1024 * 1024 * 1024:
                return f"{b / (1024**3):.2f} GB"
            elif b >= 1024 * 1024:
                return f"{b / (1024**2):.2f} MB"
            elif b >= 1024:
                return f"{b / 1024:.2f} KB"
            return f"{b} B"

        total = r['total_size'] or 1  # avoid div by zero

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  💾 GPU 内存占用")
        report.add_line("=" * 60)
        report.add_line(
            f"    总 GPU 内存:        {fmt_size(r['total_size']):>12s}"
        )

        tex_pct = r['texture_size'] / total * 100
        buf_pct = r['buffer_size'] / total * 100
        report.add_line(
            f"    ├─ 纹理:            {fmt_size(r['texture_size']):>12s} "
            f"({tex_pct:.1f}%)"
        )
        report.add_line(
            f"    │   数量:            {r['texture_count']:>8d} 个"
        )
        report.add_line(
            f"    └─ 缓冲区:          {fmt_size(r['buffer_size']):>12s} "
            f"({buf_pct:.1f}%)"
        )
        report.add_line(
            f"        数量:            {r['buffer_count']:>8d} 个"
        )

        # 纹理格式分布 (Top 5)
        if r['texture_formats']:
            report.add_line("")
            report.add_line("    📊 纹理格式分布 (按大小):")
            for i, (fmt, info) in enumerate(r['texture_formats'].items()):
                if i >= 5:
                    break
                report.add_line(
                    f"      {fmt:<30s} "
                    f"{info['count']:>4d} 个  {fmt_size(info['size']):>10s}"
                )

        # 大纹理
        if r['large_textures']:
            report.add_line("")
            report.add_line(
                f"    ⚠️ 大纹理 (>{fmt_size(self.LARGE_TEXTURE_THRESHOLD)}):"
            )
            for tex in r['large_textures']:
                name_str = f" [{tex['name']}]" if tex['name'] else ""
                report.add_line(
                    f"       • {tex['dimensions']} {tex['format']}: "
                    f"{fmt_size(tex['size'])}"
                    f" (Mip:{tex['mips']}){name_str}"
                )

        # 大缓冲区
        if r['large_buffers']:
            report.add_line("")
            report.add_line(
                f"    ⚠️ 大缓冲区 (>{fmt_size(self.LARGE_BUFFER_THRESHOLD)}):"
            )
            for buf in r['large_buffers']:
                name_str = f" [{buf['name']}]" if buf['name'] else ""
                report.add_line(
                    f"       • {fmt_size(buf['size'])}{name_str}"
                )

        report.add_line("=" * 60)
