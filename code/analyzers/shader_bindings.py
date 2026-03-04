"""
Shader 绑定浪费分析器 (ShaderBindingAnalyzer)

对应 spec 文档: spec/analyzers/SHADER_BINDINGS.md

检测绑定了资源但 Shader 编译器标记为静态未使用的资源槽位 (SRV/UAV/CBV)。
需要遍历每个 DrawCall 并在 ReplayController 上设置事件。
"""


class ShaderBindingAnalyzer:
    """
    Shader 绑定浪费分析器。

    遍历所有 DrawCall，跳转到对应 EID 并读取管线状态，
    统计 SRV/UAV/CBV 中已绑定但 Shader 标记为静态未使用的资源。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # 配置参数
    WORST_DRAW_THRESHOLD = 3   # 单 Draw 未使用绑定数 >= 此值记入 Top N
    TOP_N_MAX = 50
    TOP_N_DISPLAY = 5

    # 检测的着色器阶段
    SHADER_STAGES = None  # 延迟初始化 (需要 rd 模块)

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module
        self.SHADER_STAGES = [
            rd_module.ShaderStage.Vertex,
            rd_module.ShaderStage.Fragment,
            rd_module.ShaderStage.Geometry,
            rd_module.ShaderStage.Hull,
            rd_module.ShaderStage.Domain,
            rd_module.ShaderStage.Compute,
        ]

    def _check_bindings_for_stage(self, pipe, stage):
        """
        检查指定着色器阶段的资源绑定浪费。

        Args:
            pipe: PipelineState 对象
            stage: ShaderStage 枚举值

        Returns:
            dict: {srv: {total, unused}, uav: {total, unused}, cbv: {total, unused}}
        """
        result = {
            'srv': {'total': 0, 'unused': 0},
            'uav': {'total': 0, 'unused': 0},
            'cbv': {'total': 0, 'unused': 0},
        }

        # 检查该阶段是否有 Shader 绑定
        shader = pipe.GetShader(stage)
        if shader == self.rd.ResourceId.Null():
            return result

        # SRV (Read Only Resources)
        try:
            ro_resources = pipe.GetReadOnlyResources(stage)
            for binding in ro_resources:
                for res in binding.resources:
                    if res.resourceId != self.rd.ResourceId.Null():
                        result['srv']['total'] += 1
                        if binding.access.staticallyUnused:
                            result['srv']['unused'] += 1
        except Exception:
            pass

        # UAV (Read Write Resources)
        try:
            rw_resources = pipe.GetReadWriteResources(stage)
            for binding in rw_resources:
                for res in binding.resources:
                    if res.resourceId != self.rd.ResourceId.Null():
                        result['uav']['total'] += 1
                        if binding.access.staticallyUnused:
                            result['uav']['unused'] += 1
        except Exception:
            pass

        # CBV (Constant Blocks)
        try:
            cb_bindings = pipe.GetConstantBlocks(stage, False)
            for binding in cb_bindings:
                for res in binding.resources:
                    if res.resourceId != self.rd.ResourceId.Null():
                        result['cbv']['total'] += 1
                        if binding.access.staticallyUnused:
                            result['cbv']['unused'] += 1
        except Exception:
            pass

        return result

    def analyze(self, on_progress=None):
        """
        执行 Shader 绑定浪费分析。

        遍历所有 DrawCall，跳转到每个 EID 并分析管线状态。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果
        """
        total_bindings = 0
        unused_bindings = 0
        total_draws = 0
        draws_with_waste = 0
        binding_stats = {
            'SRV': {'total': 0, 'unused': 0},
            'UAV': {'total': 0, 'unused': 0},
            'CBV': {'total': 0, 'unused': 0},
        }
        worst_draws = []
        progress_counter = [0]

        def process_actions(action):
            nonlocal total_bindings, unused_bindings
            nonlocal total_draws, draws_with_waste

            flags = int(action.flags)

            if flags & int(self.rd.ActionFlags.Drawcall):
                total_draws += 1

                # 跳转到该 DrawCall
                self.controller.SetFrameEvent(action.eventId, True)
                pipe = self.controller.GetPipelineState()

                draw_unused = 0
                draw_total = 0

                for stage in self.SHADER_STAGES:
                    stage_result = self._check_bindings_for_stage(pipe, stage)

                    for res_type in ['srv', 'uav', 'cbv']:
                        key = res_type.upper()
                        t = stage_result[res_type]['total']
                        u = stage_result[res_type]['unused']
                        binding_stats[key]['total'] += t
                        binding_stats[key]['unused'] += u
                        draw_total += t
                        draw_unused += u

                total_bindings += draw_total
                unused_bindings += draw_unused

                if draw_unused > 0:
                    draws_with_waste += 1

                if draw_unused >= self.WORST_DRAW_THRESHOLD:
                    worst_draws.append({
                        'eid': action.eventId,
                        'unused_count': draw_unused,
                        'total_count': draw_total,
                    })

            progress_counter[0] += 1
            if on_progress and progress_counter[0] % 100 == 0:
                on_progress(progress_counter[0])

            for child in action.children:
                process_actions(child)

        root_actions = self.controller.GetRootActions()
        for action in root_actions:
            process_actions(action)

        # 排序: 按未使用数降序
        worst_draws.sort(
            key=lambda x: x['unused_count'], reverse=True
        )

        return {
            'total_bindings': total_bindings,
            'unused_bindings': unused_bindings,
            'total_draws': total_draws,
            'draws_with_waste': draws_with_waste,
            'binding_stats': binding_stats,
            'worst_draws': worst_draws[:self.TOP_N_MAX],
        }

    def format_report(self, report, results=None):
        """将分析结果格式化并写入 ReportBuilder。"""
        r = results or self.analyze()

        total = r['total_bindings'] or 1  # avoid div by zero
        total_draws = r['total_draws'] or 1

        unused_pct = r['unused_bindings'] / total * 100
        waste_draw_pct = r['draws_with_waste'] / total_draws * 100

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🔗 Shader 绑定浪费")
        report.add_line("=" * 60)
        report.add_line(
            f"    总绑定数:            {r['total_bindings']:>8,}"
        )
        report.add_line(
            f"    未使用绑定:          {r['unused_bindings']:>8,} "
            f"({unused_pct:.1f}%)"
        )
        report.add_line(
            f"    存在浪费的 Draw:     {r['draws_with_waste']:>8,} "
            f"({waste_draw_pct:.1f}%)"
        )

        # 按类型统计
        report.add_line("")
        report.add_line("    按类型统计:")
        for res_type in ['SRV', 'UAV', 'CBV']:
            s = r['binding_stats'][res_type]
            t = s['total'] or 1
            pct = s['unused'] / t * 100
            report.add_line(
                f"      {res_type}: {s['unused']}/{s['total']} ({pct:.1f}%)"
            )

        # 最差 Draw
        draws = r['worst_draws']
        if draws:
            report.add_line("")
            report.add_line(
                f"    浪费最多的 Draw (>={self.WORST_DRAW_THRESHOLD} 个未使用):"
            )
            for d in draws[:self.TOP_N_DISPLAY]:
                report.add_line(
                    f"      EID {d['eid']}: "
                    f"{d['unused_count']} 未使用 / {d['total_count']} 总绑定"
                )
            if len(draws) > self.TOP_N_DISPLAY:
                report.add_line(
                    f"      ... 共 {len(draws)} 个高浪费 Draw"
                )
        else:
            report.add_line("")
            report.add_line(
                f"    ✅ 无严重浪费的 Draw (阈值: {self.WORST_DRAW_THRESHOLD})"
            )

        report.add_line("=" * 60)
