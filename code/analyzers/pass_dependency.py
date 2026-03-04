"""
Pass 依赖分析器 (PassDependencyAnalyzer)

对应 spec 文档: spec/analyzers/PASS_DEPENDENCY.md

检测和分析 RenderPass 之间的资源依赖关系。
通过追踪每个 Pass 的资源读写行为，构建依赖图，
发现潜在的同步问题和优化机会。

需要遍历每个 DrawCall 并获取管线状态中的资源绑定。
"""

from collections import defaultdict
from enum import Enum


class DependencyType(Enum):
    """Pass 间依赖类型。"""
    RAW = "Read-After-Write"   # 真依赖
    WAR = "Write-After-Read"   # 反依赖
    WAW = "Write-After-Write"  # 输出依赖


class PassInfo:
    """单个 Pass 的资源访问信息。"""

    def __init__(self, pass_id, pass_name, first_eid=0, last_eid=0):
        self.pass_id = pass_id
        self.pass_name = pass_name
        self.first_eid = first_eid
        self.last_eid = last_eid
        self.reads = set()   # 读取的资源 ID 集合
        self.writes = set()  # 写入的资源 ID 集合
        self.draw_count = 0

    def __repr__(self):
        return (
            f"Pass[{self.pass_id}] '{self.pass_name}' "
            f"R:{len(self.reads)} W:{len(self.writes)} D:{self.draw_count}"
        )


class Dependency:
    """Pass 间的依赖关系。"""

    def __init__(self, source_id, target_id, resource_id, dep_type):
        self.source_id = source_id
        self.target_id = target_id
        self.resource_id = resource_id
        self.dep_type = dep_type

    def __repr__(self):
        return (
            f"{self.source_id} -> {self.target_id} "
            f"({self.dep_type.name}, res={self.resource_id})"
        )


class PassDependencyAnalyzer:
    """
    Pass 依赖分析器。

    通过 PushMarker / PopMarker 识别 Pass 边界，
    遍历每个 DrawCall 收集资源读写信息，
    然后构建 Pass 间的依赖图。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # 配置
    LONG_LIFETIME_THRESHOLD = 4  # Pass 数 >= 此值视为长生命周期
    TOP_N_LIFETIME = 10          # 资源生命周期报告条目数

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module

    def _identify_passes(self):
        """
        从 Root Actions 中识别 Pass。

        策略：顶层 PushMarker 作为 Pass 边界。
        如果顶层 action 没有 PushMarker，则每个顶层 action 作为一个 Pass。

        Returns:
            list of PassInfo
        """
        passes = []
        root_actions = self.controller.GetRootActions()
        pass_id = 0

        for action in root_actions:
            flags = int(action.flags)

            if flags & int(self.rd.ActionFlags.PushMarker):
                # 有标记的 Pass
                name = action.customName if hasattr(action, 'customName') and action.customName else f"Pass_{pass_id}"
                pi = PassInfo(pass_id, str(name), action.eventId, action.eventId)
                # 收集子 action 的 EID 范围
                self._collect_eid_range(action, pi)
                passes.append(pi)
                pass_id += 1
            elif flags & int(self.rd.ActionFlags.Drawcall):
                # 无标记的独立 Draw
                pi = PassInfo(pass_id, f"Draw_{action.eventId}", action.eventId, action.eventId)
                pi.draw_count = 1
                passes.append(pi)
                pass_id += 1

        return passes

    def _collect_eid_range(self, action, pass_info):
        """递归收集 Pass 内所有 action 的 EID 范围和 draw 数。"""
        flags = int(action.flags)
        if flags & int(self.rd.ActionFlags.Drawcall):
            pass_info.draw_count += 1
        pass_info.last_eid = max(pass_info.last_eid, action.eventId)
        for child in action.children:
            self._collect_eid_range(child, pass_info)

    def _collect_draw_eids(self, action, eid_list):
        """递归收集所有 DrawCall 的 EID。"""
        flags = int(action.flags)
        if flags & int(self.rd.ActionFlags.Drawcall):
            eid_list.append(action.eventId)
        for child in action.children:
            self._collect_draw_eids(child, eid_list)

    def _collect_resources_for_pass(self, pass_info, root_actions, on_progress=None, counter=None):
        """
        为一个 Pass 收集资源读写信息。

        遍历 Pass 内的所有 DrawCall，跳转到每个 EID 并读取管线状态。
        """
        # 收集该 Pass 内所有 DrawCall 的 EID
        draw_eids = []
        for action in root_actions:
            if action.eventId == pass_info.first_eid:
                self._collect_draw_eids(action, draw_eids)
                break
            # 如果第一个 EID 在子树中
            flags = int(action.flags)
            if flags & int(self.rd.ActionFlags.PushMarker):
                # 检查 EID 范围是否匹配
                if action.eventId == pass_info.first_eid:
                    self._collect_draw_eids(action, draw_eids)
                    break

        if not draw_eids and pass_info.draw_count > 0:
            # fallback: 使用 first_eid
            draw_eids = [pass_info.first_eid]

        for eid in draw_eids:
            self.controller.SetFrameEvent(eid, True)
            pipe = self.controller.GetPipelineState()

            # 收集写入 (RTV / DSV)
            try:
                om = pipe.GetOutputMerger()
                for rt in om.renderTargets:
                    if rt.resourceId != self.rd.ResourceId.Null():
                        pass_info.writes.add(int(rt.resourceId))
                if om.depthTarget.resourceId != self.rd.ResourceId.Null():
                    pass_info.writes.add(int(om.depthTarget.resourceId))
            except Exception:
                pass

            # 收集读取 (SRV)
            for stage in [self.rd.ShaderStage.Vertex, self.rd.ShaderStage.Fragment]:
                try:
                    ro = pipe.GetReadOnlyResources(stage)
                    for binding in ro:
                        for res in binding.resources:
                            if res.resourceId != self.rd.ResourceId.Null():
                                pass_info.reads.add(int(res.resourceId))
                except Exception:
                    pass

            # 收集 UAV (Read + Write)
            for stage in [self.rd.ShaderStage.Fragment, self.rd.ShaderStage.Compute]:
                try:
                    rw = pipe.GetReadWriteResources(stage)
                    for binding in rw:
                        for res in binding.resources:
                            if res.resourceId != self.rd.ResourceId.Null():
                                pass_info.reads.add(int(res.resourceId))
                                pass_info.writes.add(int(res.resourceId))
                except Exception:
                    pass

            if counter is not None and on_progress:
                counter[0] += 1
                if counter[0] % 50 == 0:
                    on_progress(counter[0])

    def _build_dependency_graph(self, passes):
        """
        构建 Pass 间的依赖图。

        对比 passes[i].writes 与 passes[j].reads (j > i) 找出 RAW 依赖。
        对比 passes[i].reads 与 passes[j].writes (j > i) 找出 WAR 依赖。
        对比 passes[i].writes 与 passes[j].writes (j > i) 找出 WAW 依赖。

        Returns:
            list of Dependency
        """
        dependencies = []

        for i in range(len(passes)):
            for j in range(i + 1, len(passes)):
                pi = passes[i]
                pj = passes[j]

                # RAW: j reads what i wrote
                raw_resources = pi.writes & pj.reads
                for res_id in raw_resources:
                    dependencies.append(Dependency(
                        pi.pass_id, pj.pass_id, res_id, DependencyType.RAW
                    ))

                # WAR: j writes what i read
                war_resources = pi.reads & pj.writes
                for res_id in war_resources:
                    dependencies.append(Dependency(
                        pi.pass_id, pj.pass_id, res_id, DependencyType.WAR
                    ))

                # WAW: j writes what i wrote
                waw_resources = pi.writes & pj.writes
                for res_id in waw_resources:
                    dependencies.append(Dependency(
                        pi.pass_id, pj.pass_id, res_id, DependencyType.WAW
                    ))

        return dependencies

    def _compute_resource_lifetimes(self, passes):
        """
        计算资源的生命周期 (首次写入 Pass → 最后读取 Pass)。

        Returns:
            dict: {resource_id: {'first_write': pass_id, 'last_read': pass_id, 'lifetime': int}}
        """
        lifetimes = {}

        for pi in passes:
            for res_id in pi.writes:
                if res_id not in lifetimes:
                    lifetimes[res_id] = {
                        'first_write': pi.pass_id,
                        'last_read': None,
                        'lifetime': 0,
                    }
                # 更新 first_write (取最小)
                if pi.pass_id < lifetimes[res_id]['first_write']:
                    lifetimes[res_id]['first_write'] = pi.pass_id

            for res_id in pi.reads:
                if res_id not in lifetimes:
                    lifetimes[res_id] = {
                        'first_write': None,
                        'last_read': pi.pass_id,
                        'lifetime': 0,
                    }
                # 更新 last_read (取最大)
                if (lifetimes[res_id]['last_read'] is None or
                        pi.pass_id > lifetimes[res_id]['last_read']):
                    lifetimes[res_id]['last_read'] = pi.pass_id

        # 计算生命周期
        for res_id, info in lifetimes.items():
            fw = info['first_write']
            lr = info['last_read']
            if fw is not None and lr is not None and lr >= fw:
                info['lifetime'] = lr - fw
            else:
                info['lifetime'] = 0

        return lifetimes

    def _find_critical_path(self, passes, dependencies):
        """
        找出关键路径 (最长依赖链)。使用 RAW 依赖进行拓扑排序。

        Returns:
            list of pass_id: 关键路径上的 Pass ID 列表
        """
        # 只使用 RAW 依赖
        raw_deps = [d for d in dependencies if d.dep_type == DependencyType.RAW]

        # 构建邻接表
        adj = defaultdict(set)
        in_degree = defaultdict(int)
        all_ids = set(p.pass_id for p in passes)

        for d in raw_deps:
            if d.target_id not in adj[d.source_id]:
                adj[d.source_id].add(d.target_id)

        # 简单的最长路径 (DAG 上的 DP)
        # dist[v] = 从某个起点到 v 的最长路径长度
        dist = {pid: 0 for pid in all_ids}
        prev = {pid: None for pid in all_ids}

        # 拓扑排序
        visited = set()
        topo_order = []

        def dfs(v):
            visited.add(v)
            for u in adj[v]:
                if u not in visited:
                    dfs(u)
            topo_order.append(v)

        for pid in sorted(all_ids):
            if pid not in visited:
                dfs(pid)

        topo_order.reverse()

        # DP
        for v in topo_order:
            for u in adj[v]:
                if dist[v] + 1 > dist[u]:
                    dist[u] = dist[v] + 1
                    prev[u] = v

        # 找终点
        if not dist:
            return []

        end_node = max(dist, key=dist.get)
        if dist[end_node] == 0:
            return []

        # 回溯路径
        path = []
        node = end_node
        while node is not None:
            path.append(node)
            node = prev[node]
        path.reverse()

        return path

    def _find_isolated_passes(self, passes, dependencies):
        """
        找出没有任何依赖关系的独立 Pass (可并行执行)。

        Returns:
            list of pass_id
        """
        involved = set()
        for d in dependencies:
            involved.add(d.source_id)
            involved.add(d.target_id)

        return [p.pass_id for p in passes if p.pass_id not in involved]

    def analyze(self, on_progress=None):
        """
        执行 Pass 依赖分析。

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 分析结果
        """
        # 1. 识别 Pass
        passes = self._identify_passes()
        if not passes:
            return {
                'pass_count': 0,
                'passes': [],
                'dependencies': [],
                'dep_stats': {'RAW': 0, 'WAR': 0, 'WAW': 0, 'total': 0},
                'isolated_passes': [],
                'critical_path': [],
                'resource_lifetimes': {},
                'long_lifetime_resources': [],
            }

        # 2. 为每个 Pass 收集资源读写
        root_actions = self.controller.GetRootActions()
        counter = [0]

        for i, pi in enumerate(passes):
            if on_progress:
                on_progress(f"Pass {i+1}/{len(passes)}: {pi.pass_name}")

            # 匹配顶层 action
            for action in root_actions:
                if action.eventId == pi.first_eid:
                    draw_eids = []
                    self._collect_draw_eids(action, draw_eids)
                    for eid in draw_eids:
                        self.controller.SetFrameEvent(eid, True)
                        pipe = self.controller.GetPipelineState()

                        # 写入: RTV / DSV
                        try:
                            om = pipe.GetOutputMerger()
                            for rt in om.renderTargets:
                                if rt.resourceId != self.rd.ResourceId.Null():
                                    pi.writes.add(int(rt.resourceId))
                            if om.depthTarget.resourceId != self.rd.ResourceId.Null():
                                pi.writes.add(int(om.depthTarget.resourceId))
                        except Exception:
                            pass

                        # 读取: SRV
                        for stage in [self.rd.ShaderStage.Vertex, self.rd.ShaderStage.Fragment]:
                            try:
                                ro = pipe.GetReadOnlyResources(stage)
                                for binding in ro:
                                    for res in binding.resources:
                                        if res.resourceId != self.rd.ResourceId.Null():
                                            pi.reads.add(int(res.resourceId))
                            except Exception:
                                pass

                        # UAV: Read + Write
                        for stage in [self.rd.ShaderStage.Fragment, self.rd.ShaderStage.Compute]:
                            try:
                                rw = pipe.GetReadWriteResources(stage)
                                for binding in rw:
                                    for res in binding.resources:
                                        if res.resourceId != self.rd.ResourceId.Null():
                                            pi.reads.add(int(res.resourceId))
                                            pi.writes.add(int(res.resourceId))
                            except Exception:
                                pass

                        counter[0] += 1
                        if on_progress and counter[0] % 50 == 0:
                            on_progress(counter[0])
                    break

        # 3. 构建依赖图
        dependencies = self._build_dependency_graph(passes)

        # 4. 统计
        dep_stats = {'RAW': 0, 'WAR': 0, 'WAW': 0, 'total': 0}
        for d in dependencies:
            dep_stats[d.dep_type.name] += 1
            dep_stats['total'] += 1

        # 5. 独立 Pass
        isolated = self._find_isolated_passes(passes, dependencies)

        # 6. 关键路径
        critical_path = self._find_critical_path(passes, dependencies)

        # 7. 资源生命周期
        lifetimes = self._compute_resource_lifetimes(passes)
        long_lifetime = [
            {'resource_id': rid, **info}
            for rid, info in lifetimes.items()
            if info['lifetime'] >= self.LONG_LIFETIME_THRESHOLD
        ]
        long_lifetime.sort(key=lambda x: x['lifetime'], reverse=True)

        # 序列化 passes 和 dependencies
        passes_data = []
        for p in passes:
            passes_data.append({
                'pass_id': p.pass_id,
                'pass_name': p.pass_name,
                'draw_count': p.draw_count,
                'reads': len(p.reads),
                'writes': len(p.writes),
            })

        deps_data = []
        for d in dependencies:
            deps_data.append({
                'source': d.source_id,
                'target': d.target_id,
                'resource_id': d.resource_id,
                'type': d.dep_type.name,
            })

        return {
            'pass_count': len(passes),
            'passes': passes_data,
            'dependencies': deps_data,
            'dep_stats': dep_stats,
            'isolated_passes': isolated,
            'critical_path': critical_path,
            'critical_path_names': [
                passes[pid].pass_name for pid in critical_path
                if pid < len(passes)
            ],
            'resource_lifetimes': lifetimes,
            'long_lifetime_resources': long_lifetime[:self.TOP_N_LIFETIME],
            '_passes_objects': passes,  # 内部用
        }

    def format_report(self, report, results=None):
        """将分析结果格式化并写入 ReportBuilder。"""
        r = results or self.analyze()

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🔗 Pass 依赖分析")
        report.add_line("=" * 60)

        total_passes = r['pass_count']
        isolated_count = len(r['isolated_passes'])
        dependent_count = total_passes - isolated_count

        report.add_line(
            f"    总 Pass 数:          {total_passes:>8}"
        )
        report.add_line(
            f"    有依赖的 Pass:       {dependent_count:>8}"
        )
        report.add_line(
            f"    独立 Pass:           {isolated_count:>8} (可并行)"
        )

        # 依赖统计
        ds = r['dep_stats']
        report.add_line("")
        report.add_line("    📊 依赖统计:")
        report.add_line(f"      RAW 依赖:          {ds['RAW']:>8}")
        report.add_line(f"      WAR 依赖:          {ds['WAR']:>8}")
        report.add_line(f"      WAW 依赖:          {ds['WAW']:>8}")
        report.add_line(f"      总依赖边数:        {ds['total']:>8}")

        # 关键路径
        cp_names = r.get('critical_path_names', [])
        if cp_names:
            report.add_line("")
            report.add_line("    🔥 关键路径 (最长依赖链):")
            path_str = " → ".join(cp_names)
            # 如果路径太长，换行
            if len(path_str) > 50:
                report.add_line(f"      长度: {len(cp_names)} Passes")
                for name in cp_names:
                    report.add_line(f"        → {name}")
            else:
                report.add_line(f"      {path_str}")
                report.add_line(f"      长度: {len(cp_names)} Passes")

        # Pass 列表 (摘要)
        passes = r['passes']
        if passes:
            report.add_line("")
            report.add_line("    📑 Pass 列表:")
            for p in passes[:20]:
                marker = "🔵" if p['pass_id'] in r['isolated_passes'] else "🟢"
                report.add_line(
                    f"      {marker} [{p['pass_id']:>2}] {p['pass_name']:<25s} "
                    f"Draw:{p['draw_count']:>4}  "
                    f"R:{p['reads']:>3}  W:{p['writes']:>3}"
                )
            if len(passes) > 20:
                report.add_line(
                    f"      ... 共 {len(passes)} 个 Pass"
                )

        # 长生命周期资源
        long_lt = r['long_lifetime_resources']
        if long_lt:
            report.add_line("")
            report.add_line(
                f"    ⚠️ 长生命周期资源 (>={self.LONG_LIFETIME_THRESHOLD} Passes):"
            )
            for res in long_lt[:5]:
                fw = res.get('first_write', '?')
                lr = res.get('last_read', '?')
                report.add_line(
                    f"      Resource {res['resource_id']}: "
                    f"Pass {fw} → Pass {lr} "
                    f"(跨 {res['lifetime']} Passes)"
                )

        report.add_line("=" * 60)
