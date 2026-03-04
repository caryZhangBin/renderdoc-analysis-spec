"""
顶点属性浪费分析器 (VertexAttributeAnalyzer)

对应 spec 文档: spec/analyzers/VERTEX_ATTRS.md

检测 Input Assembly 提供了数据但 Vertex Shader 未使用的顶点属性，
统计浪费的带宽。需要遍历每个 DrawCall 并获取 IA/VS 状态。
"""

from collections import defaultdict


class VertexAttributeAnalyzer:
    """
    顶点属性浪费分析器。

    遍历所有 DrawCall，对比 Input Assembler 提供的属性
    与 Vertex Shader 实际使用的输入签名，找出未使用的属性。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # 配置参数
    WORST_DRAW_THRESHOLD = 100 * 1024  # 100 KB
    TOP_N_MAX = 50
    TOP_N_DISPLAY = 5

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module

    def _detect_api_type(self, pipe):
        """
        检测当前图形 API 类型。

        Returns:
            str: 'vulkan', 'd3d11', 'd3d12', 'opengl', 或 'unknown'
        """
        try:
            api_props = self.controller.GetAPIProperties()
            api_name = str(api_props.pipelineType).lower()
            if 'vulkan' in api_name or 'vk' in api_name:
                return 'vulkan'
            elif 'd3d12' in api_name:
                return 'd3d12'
            elif 'd3d11' in api_name:
                return 'd3d11'
            elif 'opengl' in api_name or 'gles' in api_name:
                return 'opengl'
        except Exception:
            pass
        return 'unknown'

    def _get_vs_used_info(self, pipe):
        """
        获取 Vertex Shader 实际使用的输入信息。

        同时返回 semantic 集合和 location 集合，以适配 D3D 和 Vulkan。

        Returns:
            tuple: (used_semantics: set, used_locations: set, is_vulkan_style: bool)
              - used_semantics: {'POSITION0', 'NORMAL0', ...} (D3D 语义匹配)
              - used_locations: {0, 1, 2, ...} (Vulkan location 匹配)
              - is_vulkan_style: 若所有 semanticName 为空则为 True
        """
        used_semantics = set()
        used_locations = set()
        is_vulkan_style = True

        try:
            vs_refl = pipe.GetShaderReflection(self.rd.ShaderStage.Vertex)
            if vs_refl is None:
                return used_semantics, used_locations, False

            for sig in vs_refl.inputSignature:
                # 收集 location (regIndex 代表 Vulkan 的 location)
                used_locations.add(sig.regIndex)

                # 收集 semantic
                sem_name = sig.semanticName.strip() if sig.semanticName else ""
                if sem_name:
                    is_vulkan_style = False
                    semantic = f"{sem_name}{sig.semanticIndex}"
                    used_semantics.add(semantic.upper())
        except Exception:
            pass

        return used_semantics, used_locations, is_vulkan_style

    def _get_ia_attributes(self, pipe, is_vulkan_style=False):
        """
        获取 Input Assembler 提供的顶点属性列表。

        Args:
            is_vulkan_style: 是否使用 Vulkan location 匹配模式

        Returns:
            list of dict: 每项包含 semantic, location, byte_size, format 等信息
        """
        attrs = []
        try:
            ia = pipe.GetVIState()
            for attr in ia.attributes:
                # 计算单个属性的字节大小
                fmt = attr.format
                byte_size = fmt.compByteWidth * fmt.compCount

                # 跳过 byte_size == 0 的属性 (无效/padding)
                if byte_size == 0:
                    continue

                # semantic 名称 (D3D 风格)
                sem_name = ""
                if hasattr(attr, 'semanticName') and attr.semanticName:
                    sem_name = attr.semanticName.strip()

                if sem_name:
                    semantic = f"{sem_name}{attr.semanticIndex if hasattr(attr, 'semanticIndex') else 0}"
                elif is_vulkan_style:
                    semantic = f"location{attr.location}"
                else:
                    semantic = f"attr{attr.location}"

                attrs.append({
                    'semantic': semantic.upper(),
                    'location': attr.location,
                    'byte_size': byte_size,
                    'format': str(fmt.Name()) if hasattr(fmt, 'Name') else str(fmt),
                })
        except Exception:
            pass
        return attrs

    def analyze(self, on_progress=None):
        """
        执行顶点属性浪费分析。

        遍历所有 DrawCall，对比 IA 属性与 VS 输入签名。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果
        """
        total_draws = 0
        wasted_draws = 0
        wasted_bytes = 0
        wasted_vertices = 0
        worst_draws = []
        semantic_stats = defaultdict(
            lambda: {'provided': 0, 'used': 0, 'wasted': 0}
        )
        progress_counter = [0]

        def process_actions(action):
            nonlocal total_draws, wasted_draws
            nonlocal wasted_bytes, wasted_vertices

            flags = int(action.flags)

            if flags & int(self.rd.ActionFlags.Drawcall):
                total_draws += 1

                # 跳转到该 DrawCall
                self.controller.SetFrameEvent(action.eventId, True)
                pipe = self.controller.GetPipelineState()

                # 获取 VS 使用的信息 (同时支持 D3D semantic 和 Vulkan location)
                used_semantics, used_locations, is_vulkan_style = self._get_vs_used_info(pipe)
                ia_attrs = self._get_ia_attributes(pipe, is_vulkan_style)

                num_verts = action.numIndices
                num_inst = max(action.numInstances, 1)
                draw_wasted = 0
                draw_wasted_attrs = []

                for attr in ia_attrs:
                    semantic = attr['semantic']
                    location = attr['location']
                    semantic_stats[semantic]['provided'] += 1

                    # 双模式匹配:
                    #   Vulkan: 通过 location 索引匹配
                    #   D3D:    通过 semantic 名称匹配
                    if is_vulkan_style:
                        is_used = location in used_locations
                    else:
                        is_used = semantic in used_semantics

                    if is_used:
                        semantic_stats[semantic]['used'] += 1
                    else:
                        semantic_stats[semantic]['wasted'] += 1
                        # 计算浪费带宽
                        waste = attr['byte_size'] * num_verts * num_inst
                        draw_wasted += waste
                        draw_wasted_attrs.append(semantic)

                if draw_wasted > 0:
                    wasted_draws += 1
                    wasted_bytes += draw_wasted
                    wasted_vertices += num_verts * num_inst

                    if draw_wasted >= self.WORST_DRAW_THRESHOLD:
                        worst_draws.append({
                            'eid': action.eventId,
                            'vertices': num_verts * num_inst,
                            'wasted_bytes': draw_wasted,
                            'wasted_attrs': draw_wasted_attrs,
                        })

            progress_counter[0] += 1
            if on_progress and progress_counter[0] % 100 == 0:
                on_progress(progress_counter[0])

            for child in action.children:
                process_actions(child)

        root_actions = self.controller.GetRootActions()
        for action in root_actions:
            process_actions(action)

        # 排序: 按浪费字节降序
        worst_draws.sort(
            key=lambda x: x['wasted_bytes'], reverse=True
        )

        # 语义统计排序: 按浪费次数降序
        sorted_semantics = dict(
            sorted(semantic_stats.items(),
                   key=lambda x: x[1]['wasted'], reverse=True)
        )

        return {
            'total_draws': total_draws,
            'wasted_draws': wasted_draws,
            'wasted_bytes': wasted_bytes,
            'wasted_vertices': wasted_vertices,
            'worst_draws': worst_draws[:self.TOP_N_MAX],
            'semantic_stats': sorted_semantics,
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

        total_draws = r['total_draws'] or 1
        wasted_pct = r['wasted_draws'] / total_draws * 100

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🔺 顶点属性浪费")
        report.add_line("=" * 60)
        report.add_line(
            f"    总 Draw 数:          {r['total_draws']:>8,}"
        )
        report.add_line(
            f"    存在浪费的 Draw:     {r['wasted_draws']:>8,} "
            f"({wasted_pct:.1f}%)"
        )
        report.add_line(
            f"    浪费带宽:            {fmt_size(r['wasted_bytes']):>12s}"
        )

        # 按语义统计 (Top N)
        semantics = r['semantic_stats']
        if semantics:
            report.add_line("")
            report.add_line("    按语义统计 (浪费最多):")
            shown = 0
            for sem, info in semantics.items():
                if info['wasted'] == 0:
                    continue
                report.add_line(
                    f"      {sem:<16s}: "
                    f"提供 {info['provided']:>5}, "
                    f"浪费 {info['wasted']:>5}"
                )
                shown += 1
                if shown >= 10:
                    remaining = sum(
                        1 for s in semantics.values() if s['wasted'] > 0
                    ) - shown
                    if remaining > 0:
                        report.add_line(
                            f"      ... 还有 {remaining} 个语义存在浪费"
                        )
                    break

        # 最差 Draw
        draws = r['worst_draws']
        if draws:
            report.add_line("")
            report.add_line(
                f"    浪费最多的 Draw (>{fmt_size(self.WORST_DRAW_THRESHOLD)}):"
            )
            for d in draws[:self.TOP_N_DISPLAY]:
                attrs_str = ", ".join(d['wasted_attrs'][:4])
                if len(d['wasted_attrs']) > 4:
                    attrs_str += f" +{len(d['wasted_attrs'])-4}"
                report.add_line(
                    f"      EID {d['eid']}: {fmt_size(d['wasted_bytes'])} "
                    f"({attrs_str})"
                )
            if len(draws) > self.TOP_N_DISPLAY:
                report.add_line(
                    f"      ... 共 {len(draws)} 个高浪费 Draw"
                )
        else:
            report.add_line("")
            report.add_line(
                f"    ✅ 无严重浪费的 Draw "
                f"(阈值: {fmt_size(self.WORST_DRAW_THRESHOLD)})"
            )

        report.add_line("=" * 60)
