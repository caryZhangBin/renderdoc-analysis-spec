"""
资源 Diff 对比器 (ResourceDiffComparator)

对比两帧 (Ref All Resources) 的 GPU 资源差异，检测:
  1. 新增资源 (帧B有，帧A没有) → 泄漏/残留嫌疑
  2. 消失资源 (帧A有，帧B没有) → 已正确释放
  3. 共有资源大小变化          → 动态 buffer resize
  4. 闲置资源 (存活但当帧未被 Draw 引用) → 显存浪费
  5. 按类型/格式分类的显存增长归因

设计:
  - 不依赖 controller，输入是两个 snapshot dict
  - snapshot 由 ResourceSnapshotCollector 从 controller 中提取
  - 对比逻辑是纯数据操作，可单元测试

用法:
    collector = ResourceSnapshotCollector(controller, rd)
    snapshot_a = collector.collect(on_progress=...)

    # ... 关闭 A, 打开 B ...

    collector_b = ResourceSnapshotCollector(controller_b, rd)
    snapshot_b = collector_b.collect(on_progress=...)

    comparator = ResourceDiffComparator()
    diff = comparator.compare(snapshot_a, snapshot_b)
    comparator.format_report(report, diff)
"""

from collections import defaultdict


class ResourceSnapshotCollector:
    """
    从 ReplayController 提取资源快照。

    快照包含:
      - textures: {resource_id: {info_dict}}
      - buffers:  {resource_id: {info_dict}}
      - referenced_ids: set(resource_id)  — 当帧 Draw 实际引用的资源

    Attributes:
        controller: RenderDoc ReplayController
        rd:         renderdoc 模块引用
    """

    # 检测的 Shader 阶段 (用于收集引用的资源)
    _STAGES = None

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module
        self._STAGES = [
            rd_module.ShaderStage.Vertex,
            rd_module.ShaderStage.Fragment,
            rd_module.ShaderStage.Geometry,
            rd_module.ShaderStage.Hull,
            rd_module.ShaderStage.Domain,
            rd_module.ShaderStage.Compute,
        ]

    def collect(self, on_progress=None):
        """
        提取完整资源快照。

        Args:
            on_progress: 可选回调 on_progress(phase, count)
                         phase: 'textures' | 'buffers' | 'draws'

        Returns:
            dict: {
                'textures': {int_id: {...}},
                'buffers':  {int_id: {...}},
                'referenced_ids': set(int),
                'texture_count': int,
                'buffer_count': int,
                'texture_size': int,
                'buffer_size': int,
                'total_size': int,
            }
        """
        # ── 1. 纹理列表 ──
        textures = {}
        texture_size = 0
        for i, tex in enumerate(self.controller.GetTextures()):
            rid = int(tex.resourceId)
            size = tex.byteSize
            texture_size += size
            textures[rid] = {
                'id': rid,
                'type': 'texture',
                'name': str(tex.name) if hasattr(tex, 'name') else '',
                'width': tex.width,
                'height': tex.height,
                'depth': tex.depth,
                'format': str(tex.format.Name()),
                'mips': tex.mips,
                'array_size': tex.arraysize,
                'size': size,
                'dims': f"{tex.width}x{tex.height}",
                'is_cubemap': tex.cubemap if hasattr(tex, 'cubemap') else False,
                'msaa': tex.msSamp if hasattr(tex, 'msSamp') else 1,
            }
            if on_progress and (i + 1) % 200 == 0:
                on_progress('textures', i + 1)

        # ── 2. 缓冲区列表 ──
        buffers = {}
        buffer_size = 0
        for i, buf in enumerate(self.controller.GetBuffers()):
            rid = int(buf.resourceId)
            size = buf.length
            buffer_size += size
            buffers[rid] = {
                'id': rid,
                'type': 'buffer',
                'name': str(buf.name) if hasattr(buf, 'name') else '',
                'size': size,
            }
            if on_progress and (i + 1) % 200 == 0:
                on_progress('buffers', i + 1)

        # ── 3. 收集当帧实际引用的资源 ID ──
        referenced_ids = self._collect_referenced_resources(on_progress)

        return {
            'textures': textures,
            'buffers': buffers,
            'referenced_ids': referenced_ids,
            'texture_count': len(textures),
            'buffer_count': len(buffers),
            'texture_size': texture_size,
            'buffer_size': buffer_size,
            'total_size': texture_size + buffer_size,
        }

    def _collect_referenced_resources(self, on_progress=None):
        """
        遍历所有 Draw/Dispatch，收集实际引用的资源 ID 集合。

        包括:
          - 各 Shader 阶段绑定的 SRV / UAV / CBV
          - Render Target (Output Merger 的 color/depth target)
          - Vertex/Index Buffer
        """
        referenced = set()
        counter = [0]
        null_id = self.rd.ResourceId.Null()

        def walk(action):
            flags = int(action.flags)

            is_draw = flags & int(self.rd.ActionFlags.Drawcall)
            is_dispatch = flags & int(self.rd.ActionFlags.Dispatch)

            if is_draw or is_dispatch:
                self.controller.SetFrameEvent(action.eventId, True)
                pipe = self.controller.GetPipelineState()

                # Shader 绑定的资源
                for stage in self._STAGES:
                    shader = pipe.GetShader(stage)
                    if shader == null_id:
                        continue

                    # SRV
                    try:
                        for binding in pipe.GetReadOnlyResources(stage):
                            for res in binding.resources:
                                if res.resourceId != null_id:
                                    referenced.add(int(res.resourceId))
                    except Exception:
                        pass

                    # UAV
                    try:
                        for binding in pipe.GetReadWriteResources(stage):
                            for res in binding.resources:
                                if res.resourceId != null_id:
                                    referenced.add(int(res.resourceId))
                    except Exception:
                        pass

                    # CBV (Constant Buffer)
                    try:
                        for binding in pipe.GetConstantBlocks(stage, False):
                            for res in binding.resources:
                                if res.resourceId != null_id:
                                    referenced.add(int(res.resourceId))
                    except Exception:
                        pass

                # Render Targets (color + depth)
                if is_draw:
                    try:
                        om_targets = pipe.GetOutputTargets()
                        for rt in om_targets:
                            if rt.resourceId != null_id:
                                referenced.add(int(rt.resourceId))
                    except Exception:
                        pass

                    try:
                        depth_target = pipe.GetDepthTarget()
                        if depth_target.resourceId != null_id:
                            referenced.add(int(depth_target.resourceId))
                    except Exception:
                        pass

                    # Vertex / Index Buffer
                    try:
                        vbs = pipe.GetVBuffers()
                        for vb in vbs:
                            if vb.resourceId != null_id:
                                referenced.add(int(vb.resourceId))
                    except Exception:
                        pass

                    try:
                        ib = pipe.GetIBuffer()
                        if ib.resourceId != null_id:
                            referenced.add(int(ib.resourceId))
                    except Exception:
                        pass

            counter[0] += 1
            if on_progress and counter[0] % 100 == 0:
                on_progress('draws', counter[0])

            for child in action.children:
                walk(child)

        root_actions = self.controller.GetRootActions()
        for action in root_actions:
            walk(action)

        return referenced


class ResourceDiffComparator:
    """
    资源 Diff 对比器。

    输入两个 ResourceSnapshotCollector.collect() 的结果，
    执行集合运算 (交/差/增/删)，输出分类汇总。

    纯数据操作，不依赖 RenderDoc API。
    """

    TOP_N = 15  # 报告中显示的 Top N 项目数

    def compare(self, snapshot_a, snapshot_b):
        """
        对比两个资源快照。

        Args:
            snapshot_a: 帧A 的快照 (早期)
            snapshot_b: 帧B 的快照 (后期)

        Returns:
            dict: 对比结果
        """
        # ── 合并所有资源到统一视图 ──
        all_a = {}
        all_a.update(snapshot_a['textures'])
        all_a.update(snapshot_a['buffers'])

        all_b = {}
        all_b.update(snapshot_b['textures'])
        all_b.update(snapshot_b['buffers'])

        ids_a = set(all_a.keys())
        ids_b = set(all_b.keys())

        # ── 集合运算 ──
        common_ids = ids_a & ids_b       # 共有资源
        added_ids = ids_b - ids_a        # 新增 (B有A没有)
        removed_ids = ids_a - ids_b      # 消失 (A有B没有)

        # ── 新增资源详情 ──
        added_resources = [all_b[rid] for rid in added_ids]
        added_resources.sort(key=lambda x: x['size'], reverse=True)
        added_total_size = sum(r['size'] for r in added_resources)

        # ── 消失资源详情 ──
        removed_resources = [all_a[rid] for rid in removed_ids]
        removed_resources.sort(key=lambda x: x['size'], reverse=True)
        removed_total_size = sum(r['size'] for r in removed_resources)

        # ── 共有资源中大小变化的 ──
        size_changed = []
        for rid in common_ids:
            sa = all_a[rid]['size']
            sb = all_b[rid]['size']
            if sa != sb:
                size_changed.append({
                    **all_b[rid],
                    'size_a': sa,
                    'size_b': sb,
                    'size_delta': sb - sa,
                })
        size_changed.sort(key=lambda x: abs(x['size_delta']), reverse=True)

        # ── 新增资源按类型分类 ──
        added_by_type = defaultdict(lambda: {'count': 0, 'size': 0, 'items': []})
        for r in added_resources:
            rtype = r['type']
            added_by_type[rtype]['count'] += 1
            added_by_type[rtype]['size'] += r['size']
            added_by_type[rtype]['items'].append(r)

        # ── 新增纹理按格式分类 ──
        added_tex_by_format = defaultdict(lambda: {'count': 0, 'size': 0})
        for r in added_resources:
            if r['type'] == 'texture':
                fmt = r['format']
                added_tex_by_format[fmt]['count'] += 1
                added_tex_by_format[fmt]['size'] += r['size']

        # ── 闲置资源分析 (帧B 中存活但未被当帧引用) ──
        ref_b = snapshot_b.get('referenced_ids', set())
        idle_resources = []
        idle_size = 0
        for rid, info in all_b.items():
            if rid not in ref_b:
                idle_resources.append(info)
                idle_size += info['size']
        idle_resources.sort(key=lambda x: x['size'], reverse=True)

        # 新增 且 闲置 = 泄漏高嫌疑
        leaked_suspect_ids = added_ids - ref_b
        leaked_suspects = [all_b[rid] for rid in leaked_suspect_ids]
        leaked_suspects.sort(key=lambda x: x['size'], reverse=True)
        leaked_total_size = sum(r['size'] for r in leaked_suspects)

        # ── 闲置资源对比: 帧A vs 帧B ──
        ref_a = snapshot_a.get('referenced_ids', set())
        idle_a_count = sum(1 for rid in all_a if rid not in ref_a)
        idle_a_size = sum(all_a[rid]['size'] for rid in all_a if rid not in ref_a)

        return {
            # 总览
            'summary': {
                'frame_a': {
                    'texture_count': snapshot_a['texture_count'],
                    'buffer_count': snapshot_a['buffer_count'],
                    'texture_size': snapshot_a['texture_size'],
                    'buffer_size': snapshot_a['buffer_size'],
                    'total_size': snapshot_a['total_size'],
                    'total_resources': len(all_a),
                    'idle_count': idle_a_count,
                    'idle_size': idle_a_size,
                },
                'frame_b': {
                    'texture_count': snapshot_b['texture_count'],
                    'buffer_count': snapshot_b['buffer_count'],
                    'texture_size': snapshot_b['texture_size'],
                    'buffer_size': snapshot_b['buffer_size'],
                    'total_size': snapshot_b['total_size'],
                    'total_resources': len(all_b),
                    'idle_count': len(idle_resources),
                    'idle_size': idle_size,
                },
            },

            # 集合运算结果
            'common_count': len(common_ids),
            'added_count': len(added_ids),
            'removed_count': len(removed_ids),

            # 新增资源
            'added_resources': added_resources,
            'added_total_size': added_total_size,
            'added_by_type': dict(added_by_type),
            'added_tex_by_format': dict(added_tex_by_format),

            # 消失资源
            'removed_resources': removed_resources,
            'removed_total_size': removed_total_size,

            # 大小变化
            'size_changed': size_changed,

            # 闲置资源 (帧B)
            'idle_resources': idle_resources,
            'idle_size': idle_size,

            # 泄漏嫌疑 (新增 + 闲置)
            'leaked_suspects': leaked_suspects,
            'leaked_total_size': leaked_total_size,
        }

    def format_report(self, report, diff):
        """
        将对比结果格式化并写入 ReportBuilder。

        Args:
            report: ReportBuilder 实例
            diff:   compare() 返回的 dict
        """
        s = diff['summary']
        fa = s['frame_a']
        fb = s['frame_b']

        def fmt_size(b):
            if b >= 1024 * 1024 * 1024:
                return f"{b / (1024**3):.2f} GB"
            elif b >= 1024 * 1024:
                return f"{b / (1024**2):.2f} MB"
            elif b >= 1024:
                return f"{b / 1024:.2f} KB"
            return f"{b} B"

        def delta_str(a_val, b_val, is_size=False):
            d = b_val - a_val
            fmt = fmt_size if is_size else str
            if d > 0:
                return f"+{fmt(d) if is_size else d} ⚠️"
            elif d < 0:
                return f"{fmt(d) if is_size else d}"
            return "±0"

        # ══════════════════════════════════════════
        # 标题
        # ══════════════════════════════════════════
        report.add_line("")
        report.add_line("=" * 70)
        report.add_line("  🔍 资源 Diff 对比 (Ref All Resources)")
        report.add_line("=" * 70)

        # ══════════════════════════════════════════
        # 总览表
        # ══════════════════════════════════════════
        report.add_line("")
        report.add_line("  ┌─────────────────────┬────────────────┬────────────────┬──────────────┐")
        report.add_line("  │ 指标                │ 帧A (基准)     │ 帧B (对比)     │ 变化         │")
        report.add_line("  ├─────────────────────┼────────────────┼────────────────┼──────────────┤")

        rows = [
            ("资源总数",
             str(fa['total_resources']),
             str(fb['total_resources']),
             delta_str(fa['total_resources'], fb['total_resources'])),
            ("纹理数量",
             str(fa['texture_count']),
             str(fb['texture_count']),
             delta_str(fa['texture_count'], fb['texture_count'])),
            ("缓冲区数量",
             str(fa['buffer_count']),
             str(fb['buffer_count']),
             delta_str(fa['buffer_count'], fb['buffer_count'])),
            ("总显存",
             fmt_size(fa['total_size']),
             fmt_size(fb['total_size']),
             delta_str(fa['total_size'], fb['total_size'], True)),
            ("纹理显存",
             fmt_size(fa['texture_size']),
             fmt_size(fb['texture_size']),
             delta_str(fa['texture_size'], fb['texture_size'], True)),
            ("缓冲区显存",
             fmt_size(fa['buffer_size']),
             fmt_size(fb['buffer_size']),
             delta_str(fa['buffer_size'], fb['buffer_size'], True)),
            ("闲置资源数",
             str(fa['idle_count']),
             str(fb['idle_count']),
             delta_str(fa['idle_count'], fb['idle_count'])),
            ("闲置显存",
             fmt_size(fa['idle_size']),
             fmt_size(fb['idle_size']),
             delta_str(fa['idle_size'], fb['idle_size'], True)),
        ]

        for label, va, vb, delta in rows:
            report.add_line(
                f"  │ {label:<19s} │ {va:>14s} │ {vb:>14s} │ {delta:>12s} │"
            )

        report.add_line("  └─────────────────────┴────────────────┴────────────────┴──────────────┘")

        # ══════════════════════════════════════════
        # 集合运算摘要
        # ══════════════════════════════════════════
        report.add_line("")
        report.add_line("  📊 集合运算:")
        report.add_line(f"    共有资源 (A∩B):  {diff['common_count']:>6d}")
        report.add_line(f"    新增资源 (B-A):  {diff['added_count']:>6d}  "
                        f"({fmt_size(diff['added_total_size'])})")
        report.add_line(f"    消失资源 (A-B):  {diff['removed_count']:>6d}  "
                        f"({fmt_size(diff['removed_total_size'])})")

        # ══════════════════════════════════════════
        # 新增资源按类型分类
        # ══════════════════════════════════════════
        if diff['added_by_type']:
            report.add_line("")
            report.add_line("  📦 新增资源按类型:")
            for rtype, info in sorted(diff['added_by_type'].items(),
                                       key=lambda x: x[1]['size'],
                                       reverse=True):
                report.add_line(
                    f"    {rtype:>10s}: {info['count']:>4d} 个  "
                    f"{fmt_size(info['size']):>12s}"
                )

        # ══════════════════════════════════════════
        # 新增纹理按格式分类
        # ══════════════════════════════════════════
        if diff['added_tex_by_format']:
            report.add_line("")
            report.add_line("  🎨 新增纹理按格式:")
            sorted_fmts = sorted(diff['added_tex_by_format'].items(),
                                  key=lambda x: x[1]['size'], reverse=True)
            for fmt, info in sorted_fmts[:10]:
                report.add_line(
                    f"    {fmt:<30s} {info['count']:>4d} 个  "
                    f"{fmt_size(info['size']):>12s}"
                )

        # ══════════════════════════════════════════
        # 🚨 泄漏嫌疑 (新增 + 闲置)
        # ══════════════════════════════════════════
        report.add_line("")
        report.add_line("-" * 70)

        if diff['leaked_suspects']:
            report.add_line(
                f"  🚨 泄漏嫌疑: {len(diff['leaked_suspects'])} 个资源  "
                f"({fmt_size(diff['leaked_total_size'])})"
            )
            report.add_line("     (帧B新增 且 当帧未被任何 Draw 引用)")
            report.add_line("")

            for i, r in enumerate(diff['leaked_suspects'][:self.TOP_N]):
                if r['type'] == 'texture':
                    detail = (f"Tex {r['dims']} {r['format']} "
                              f"Mip:{r['mips']}")
                else:
                    detail = "Buffer"

                name_str = f" [{r['name']}]" if r.get('name') else ""
                report.add_line(
                    f"    {i+1:>3d}. {detail:<40s} "
                    f"{fmt_size(r['size']):>10s}{name_str}"
                )

            if len(diff['leaked_suspects']) > self.TOP_N:
                report.add_line(
                    f"    ... 共 {len(diff['leaked_suspects'])} 个"
                )
        else:
            report.add_line("  ✅ 未发现泄漏嫌疑 (无新增闲置资源)")

        # ══════════════════════════════════════════
        # 新增资源 Top N (包含被引用的)
        # ══════════════════════════════════════════
        if diff['added_resources']:
            ref_b = set()
            # 从 summary 外部无法直接拿到 ref set, 用 leaked_suspects 反推
            leaked_ids = set(r['id'] for r in diff['leaked_suspects'])

            report.add_line("")
            report.add_line(
                f"  📋 新增资源 Top {min(self.TOP_N, len(diff['added_resources']))} "
                f"(按大小):"
            )
            for i, r in enumerate(diff['added_resources'][:self.TOP_N]):
                if r['type'] == 'texture':
                    detail = (f"Tex {r['dims']} {r['format']} "
                              f"Mip:{r['mips']}")
                else:
                    detail = "Buffer"

                is_idle = r['id'] in leaked_ids
                tag = " 🚨闲置" if is_idle else " ✅引用"
                name_str = f" [{r['name']}]" if r.get('name') else ""

                report.add_line(
                    f"    {i+1:>3d}. {detail:<40s} "
                    f"{fmt_size(r['size']):>10s}{tag}{name_str}"
                )

            if len(diff['added_resources']) > self.TOP_N:
                report.add_line(
                    f"    ... 共 {len(diff['added_resources'])} 个新增资源"
                )

        # ══════════════════════════════════════════
        # 大小变化资源
        # ══════════════════════════════════════════
        if diff['size_changed']:
            report.add_line("")
            report.add_line(
                f"  📐 大小变化的资源 ({len(diff['size_changed'])} 个):"
            )
            for i, r in enumerate(diff['size_changed'][:10]):
                if r['type'] == 'texture':
                    detail = f"Tex {r['dims']} {r['format']}"
                else:
                    detail = "Buffer"
                d = r['size_delta']
                sign = "+" if d > 0 else ""
                name_str = f" [{r['name']}]" if r.get('name') else ""
                report.add_line(
                    f"    {detail:<35s} "
                    f"{fmt_size(r['size_a'])} → {fmt_size(r['size_b'])} "
                    f"({sign}{fmt_size(d)}){name_str}"
                )

        # ══════════════════════════════════════════
        # 消失资源 Top N
        # ══════════════════════════════════════════
        if diff['removed_resources']:
            report.add_line("")
            report.add_line(
                f"  🗑️ 消失资源 Top {min(10, len(diff['removed_resources']))} "
                f"(帧A有，帧B没有):"
            )
            for i, r in enumerate(diff['removed_resources'][:10]):
                if r['type'] == 'texture':
                    detail = (f"Tex {r['dims']} {r['format']} "
                              f"Mip:{r['mips']}")
                else:
                    detail = "Buffer"
                name_str = f" [{r['name']}]" if r.get('name') else ""
                report.add_line(
                    f"    {i+1:>3d}. {detail:<40s} "
                    f"{fmt_size(r['size']):>10s}{name_str}"
                )

        # ══════════════════════════════════════════
        # 结论
        # ══════════════════════════════════════════
        report.add_line("")
        report.add_line("=" * 70)
        net_growth = fb['total_size'] - fa['total_size']
        if net_growth > 0:
            report.add_line(
                f"  📈 净显存增长: {fmt_size(net_growth)}"
            )
            if diff['leaked_total_size'] > 0:
                leak_pct = diff['leaked_total_size'] / net_growth * 100 \
                    if net_growth > 0 else 0
                report.add_line(
                    f"  🚨 其中泄漏嫌疑占: {fmt_size(diff['leaked_total_size'])} "
                    f"({leak_pct:.1f}%)"
                )
        elif net_growth < 0:
            report.add_line(
                f"  📉 显存减少: {fmt_size(abs(net_growth))} (资源被回收)"
            )
        else:
            report.add_line("  ✅ 显存总量无变化")

        report.add_line("=" * 70)
