"""
顶点格式深度分析器 (VertexFormatAnalyzer)

第 7 个核心分析器。参照 PC 版 analyze_full.py 移植，
适配 Android 远程回放流程。

功能:
  1. Stream 分布统计 — 统计单/双/三/四 Stream 的使用情况
  2. Stride 分布统计 — 按 8 字节分桶统计 VB Stride 分布
  3. 压缩分析       — 统计 8-bit / 16-bit / 32-bit 属性比例
  4. 顶点格式 Top N — 按格式签名归类，统计使用频次
  5. Messiah EVertexFormat 引擎格式匹配
"""

from collections import defaultdict


class VertexFormatAnalyzer:
    """
    顶点格式深度分析器。

    遍历 DrawCall，分析每个 Draw 的顶点缓冲区 Stream 布局、
    Stride、属性压缩状态，以及格式签名聚合。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
        max_draws:  最大分析 Draw 数量 (0 = 不限制)
    """

    MAX_DRAWS = 0          # 0 = 分析全部
    FORMAT_TOP_N = 15      # 顶点格式排行榜显示数量
    MESSIAH_TOP_N = 10     # Messiah 格式匹配显示数量

    def __init__(self, controller, rd_module, max_draws=0):
        self.controller = controller
        self.rd = rd_module
        self.max_draws = max_draws or self.MAX_DRAWS

    # ──────────────────────────────────────────────
    # 工具函数
    # ──────────────────────────────────────────────

    @staticmethod
    def _format_to_string(fmt):
        """将 RenderDoc CompType+compByteWidth+compCount 转换为可读字符串。"""
        import renderdoc as rd
        comp_types = {
            rd.CompType.Float:   "FLOAT",
            rd.CompType.UInt:    "UINT",
            rd.CompType.SInt:    "SINT",
            rd.CompType.UNorm:   "UNORM",
            rd.CompType.SNorm:   "SNORM",
            rd.CompType.UScaled: "USCALED",
            rd.CompType.SScaled: "SSCALED",
        }
        comp_type_str = comp_types.get(fmt.compType, str(fmt.compType))
        bits = fmt.compByteWidth * 8
        comps = "RGBA"[:fmt.compCount]
        return f"{comps}{bits}_{comp_type_str}"

    # ──────────────────────────────────────────────
    # 分析入口
    # ──────────────────────────────────────────────

    def analyze(self, on_progress=None):
        """
        执行顶点格式深度分析。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果，包含以下键:
                analyzed, total_draws,
                format_stats, stream_stats, stride_stats, compression_stats
        """
        # ── 收集所有 Draw Calls ──
        all_draws = []

        def collect_draws(action_list):
            for action in action_list:
                if int(action.flags) & int(self.rd.ActionFlags.Drawcall):
                    all_draws.append(action)
                if action.children:
                    collect_draws(action.children)

        root_actions = self.controller.GetRootActions()
        for a in root_actions:
            collect_draws([a])

        limit = self.max_draws if self.max_draws > 0 else len(all_draws)
        draws_to_analyze = all_draws[:limit]

        # ── 统计容器 ──
        format_stats = defaultdict(lambda: {
            "count": 0, "vertices": 0, "stride": 0, "streams": 0,
            "examples": []
        })
        stream_stats = defaultdict(int)     # {stream_count: draw_count}
        stride_stats = defaultdict(int)     # {stride_bucket: draw_count}
        compression_stats = {"8bit": 0, "16bit": 0, "32bit": 0, "total": 0}

        analyzed = 0

        for i, draw in enumerate(draws_to_analyze):
            try:
                self.controller.SetFrameEvent(draw.eventId, False)
                state = self.controller.GetPipelineState()
                vbs = state.GetVBuffers()

                # ── 获取顶点输入属性 ──
                # Vulkan 使用 GetVIState().attributes
                # 优先使用 GetVertexInputs() (通用), 降级到 GetVIState()
                ia_attrs = None
                try:
                    ia_attrs = state.GetVertexInputs()
                except Exception:
                    pass

                use_vi_state = (ia_attrs is None)
                if use_vi_state:
                    try:
                        vi = state.GetVIState()
                        ia_attrs = vi.attributes if vi else []
                    except Exception:
                        ia_attrs = []

                # ── Stream 统计 ──
                null_id = self.rd.ResourceId.Null()
                active_streams = sum(
                    1 for vb in vbs
                    if vb.resourceId != null_id
                )
                stream_stats[active_streams] += 1

                # ── Stride 统计 ──
                total_stride = sum(
                    vb.byteStride for vb in vbs
                    if vb.resourceId != null_id
                )
                stride_bucket = (total_stride // 8) * 8  # 每 8 bytes 一个桶
                stride_stats[stride_bucket] += 1

                # ── 格式签名 & 压缩统计 ──
                attrs_sig = []
                for attr in ia_attrs:
                    # 通用接口: attr.used / attr.format / attr.name
                    # VIState 接口: 无 .used / .name，用 location
                    if use_vi_state:
                        fmt = attr.format
                        attr_name = f"loc{attr.location}"
                    else:
                        if not attr.used:
                            continue
                        fmt = attr.format
                        attr_name = attr.name if hasattr(attr, 'name') and attr.name else f"loc{attr.location if hasattr(attr, 'location') else '?'}"

                    fmt_str = self._format_to_string(fmt)
                    attrs_sig.append(f"{attr_name}:{fmt_str}")

                    # 压缩统计
                    compression_stats["total"] += 1
                    if fmt.compByteWidth == 1:
                        compression_stats["8bit"] += 1
                    elif fmt.compByteWidth == 2:
                        compression_stats["16bit"] += 1
                    else:
                        compression_stats["32bit"] += 1

                format_key = " | ".join(sorted(attrs_sig))
                if format_key:
                    stats = format_stats[format_key]
                    stats["count"] += 1
                    stats["vertices"] += draw.numIndices
                    stats["stride"] = total_stride
                    stats["streams"] = active_streams
                    if len(stats["examples"]) < 3:
                        stats["examples"].append(draw.eventId)

                analyzed += 1

            except Exception:
                pass

            # 进度回调
            if on_progress and (i + 1) % 50 == 0:
                on_progress(i + 1)

        return {
            "analyzed": analyzed,
            "total_draws": len(all_draws),
            "limit": limit,
            "format_stats": dict(format_stats),
            "stream_stats": dict(stream_stats),
            "stride_stats": dict(stride_stats),
            "compression_stats": compression_stats,
        }

    # ──────────────────────────────────────────────
    # 报告格式化
    # ──────────────────────────────────────────────

    def format_report(self, report, results=None):
        """将分析结果格式化并写入 ReportBuilder。"""
        r = results or self.analyze()

        analyzed = r["analyzed"]
        total_draws = r["total_draws"]
        limit = r["limit"]

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  📐 顶点格式深度分析")
        report.add_line("=" * 60)
        report.add_line(
            f"    总 Draw 数:          {total_draws:>8,}"
        )
        report.add_line(
            f"    分析 Draw 数:        {analyzed:>8,}"
            + (f" (限制 {limit})" if limit < total_draws else "")
        )

        # ── 1. Stream 分布 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【Stream 分布统计】")
        report.add_line("-" * 40)

        stream_names = {
            0: "无 VB 绑定 (可能 Compute/无几何)",
            1: "单 Stream (Interleaved)",
            2: "双 Stream (Geometric + Shading)",
            3: "三 Stream (Geom + Shading + Anim)",
            4: "四 Stream (含 Instancing)",
        }
        for num in sorted(r["stream_stats"].keys()):
            count = r["stream_stats"][num]
            name = stream_names.get(num, f"{num} Streams")
            pct = count / analyzed * 100 if analyzed > 0 else 0
            report.add_line(
                f"    {num} Stream(s): {count:>5} 次 ({pct:>5.1f}%) - {name}"
            )

        # ── 2. Stride 分布 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【Stride 分布统计】")
        report.add_line("-" * 40)

        for stride_bucket in sorted(r["stride_stats"].keys()):
            count = r["stride_stats"][stride_bucket]
            pct = count / analyzed * 100 if analyzed > 0 else 0
            bar_len = int(pct / 2)
            bar = "#" * bar_len  # 使用 # 替代 █ 以兼容各种终端
            report.add_line(
                f"    {stride_bucket:>3}-{stride_bucket+7:>3} bytes: "
                f"{count:>4} ({pct:>5.1f}%) {bar}"
            )

        # ── 3. 压缩分析 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【属性压缩分析】")
        report.add_line("-" * 40)

        cs = r["compression_stats"]
        total_attrs = cs["total"]
        if total_attrs > 0:
            pct_8 = cs["8bit"] / total_attrs * 100
            pct_16 = cs["16bit"] / total_attrs * 100
            pct_32 = cs["32bit"] / total_attrs * 100
            report.add_line(
                f"    8-bit  压缩属性:  {cs['8bit']:>5} "
                f"({pct_8:>5.1f}%) - Normal/Color 等"
            )
            report.add_line(
                f"    16-bit 半精度:    {cs['16bit']:>5} "
                f"({pct_16:>5.1f}%) - UV/Tangent 等"
            )
            report.add_line(
                f"    32-bit 全精度:    {cs['32bit']:>5} "
                f"({pct_32:>5.1f}%) - Position 等"
            )

            # 压缩率评估
            compressed = cs["8bit"] + cs["16bit"]
            comp_pct = compressed / total_attrs * 100
            if comp_pct >= 50:
                report.add_line(
                    f"    ✅ 压缩率 {comp_pct:.1f}%，顶点数据压缩良好"
                )
            elif comp_pct >= 20:
                report.add_line(
                    f"    ⚠️ 压缩率 {comp_pct:.1f}%，仍有优化空间"
                )
            else:
                report.add_line(
                    f"    ❌ 压缩率 {comp_pct:.1f}%，大量属性使用全精度，建议优化"
                )
        else:
            report.add_line("    (无属性数据)")

        # ── 4. 顶点格式 Top N ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line(f"  【顶点格式 Top {self.FORMAT_TOP_N}】")
        report.add_line("-" * 40)

        sorted_formats = sorted(
            r["format_stats"].items(),
            key=lambda x: x[1]["count"],
            reverse=True
        )

        for idx, (format_key, stats) in enumerate(
            sorted_formats[:self.FORMAT_TOP_N]
        ):
            report.add_line(
                f"    {idx+1}. 使用 {stats['count']} 次, "
                f"Stride={stats.get('stride', 0)} bytes, "
                f"Streams={stats.get('streams', 0)}, "
                f"顶点总数={stats.get('vertices', 0):,}"
            )
            attrs = format_key.split(" | ")
            for attr in attrs[:6]:
                compressed = ""
                if "8_" in attr:
                    compressed = " [8-bit压缩]"
                elif "16_" in attr:
                    compressed = " [16-bit半精度]"
                report.add_line(f"       - {attr}{compressed}")
            if len(attrs) > 6:
                report.add_line(
                    f"       ... 还有 {len(attrs) - 6} 个属性"
                )
            # 示例 EID
            if stats["examples"]:
                eids = ", ".join(str(e) for e in stats["examples"])
                report.add_line(f"       示例 EID: {eids}")

        # ── 5. Messiah EVertexFormat 匹配 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【Messiah EVertexFormat 匹配分析】")
        report.add_line("-" * 40)

        matched = 0
        for format_key, stats in sorted_formats[:self.MESSIAH_TOP_N]:
            stride = stats.get("stride", 0)
            fk_upper = format_key.upper()
            has_position = "POSITION" in fk_upper or "LOC0" in fk_upper
            has_normal = "NORMAL" in fk_upper
            has_color = "COLOR" in fk_upper
            has_texcoord = "TEXCOORD" in fk_upper or "UV" in fk_upper
            has_tangent = "TANGENT" in fk_upper
            has_blendweight = (
                "BLENDWEIGHT" in fk_upper or "BLENDINDICES" in fk_upper
            )
            streams = stats.get("streams", 0)

            match_label = None
            if stride == 20 and has_position and has_texcoord and not has_normal:
                match_label = "P3F_T2F (20B) - 简单 UI/2D 格式"
            elif stride == 24 and has_position and has_texcoord:
                match_label = "P4F_T2F 或 P3F_N4B_T2F (24B) - 基础静态网格"
            elif stride == 28 and has_position and has_texcoord:
                match_label = "P3F_N4B_T2F_T2F (28B) - 有 Lightmap UV"
            elif stride == 36 and has_texcoord:
                match_label = "P3F_C4B_N4B_T2F_T2F (36B) - 有顶点色+Lightmap"
            elif stride >= 48 and has_tangent:
                match_label = f"大型格式 ({stride}B) - 含 Tangent/Binormal"
            elif has_blendweight:
                match_label = f"骨骼蒙皮格式 ({stride}B) - BlendWeight/Indices"
            elif streams >= 2:
                match_label = (
                    f"多 Stream 拆分格式 "
                    f"({streams} streams, {stride}B)"
                )

            if match_label:
                report.add_line(
                    f"    ✓ {match_label} "
                    f"(使用 {stats['count']} 次)"
                )
                matched += 1

        if matched == 0:
            report.add_line("    (未匹配到已知 Messiah 格式)")

        # ── 总结评估 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【总结评估】")
        report.add_line("-" * 40)

        unique_formats = len(r["format_stats"])
        report.add_line(f"    唯一格式数:          {unique_formats}")
        report.add_line(f"    分析 Draw 数:        {analyzed}")

        if unique_formats <= 10:
            report.add_line("    ✅ 格式种类较少，缓存友好")
        elif unique_formats <= 25:
            report.add_line("    ⚠️ 格式种类中等，注意 PSO 缓存压力")
        else:
            report.add_line(
                "    ❌ 格式种类过多，可能导致 PSO 碎片化"
            )

        report.add_line("=" * 60)
