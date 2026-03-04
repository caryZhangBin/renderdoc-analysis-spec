"""
Overdraw 精确分析器 (OverdrawAnalyzer)

基于 RenderDoc PixelHistory API 的像素级精确 Overdraw 分析。
在屏幕上均匀布置采样点，对每个采样点调用 PixelHistory 获取完整的
Fragment 写入/剔除记录，统计真实的 Overdraw 倍数和剔除原因。

对应 spec 文档: spec/analyzers/OVERDRAW.md

主要产出:
  - 精确的平均 Overdraw 倍数 (基于实际像素写入)
  - 各种剔除机制的统计 (Early-Z / Backface / Stencil / Scissor / Discard)
  - 屏幕空间 Overdraw 热力图数据
  - per-Draw 的 Overdraw 贡献度排行
  - 同时保留快速三角形估算作为对比参考

防护机制:
  - 每次 PixelHistory 调用有独立超时保护 (默认 30s)
  - 连续失败达阈值时提前终止采样 (Early Abort)
  - 每个采样点输出细粒度进度，外层可配合 ProgressHeartbeat
  - 异常时优雅降级，返回已采样部分的结果
"""

import time
import threading
from collections import defaultdict


class OverdrawAnalyzer:
    """
    Overdraw 精确分析器。

    使用 PixelHistory 采样法精确测量 Overdraw，同时保留
    基于三角形计数的快速估算作为对比参考。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    # ── 采样配置 ──
    SAMPLE_GRID_SIZE = 16           # 16x16 = 256 个采样点
    HIGH_OVERDRAW_THRESHOLD = 3.0   # 高 Overdraw 阈值

    # ── 超时 & 容错配置 ──
    PIXEL_HISTORY_TIMEOUT = 30      # 单次 PixelHistory 超时秒数
    CONSECUTIVE_FAIL_LIMIT = 8      # 连续失败达此数则 Early Abort
    PROGRESS_EVERY_N = 1            # 每 N 个采样点报告一次进度 (1=每个都报)

    # ── 快速估算配置 (保留用于对比) ──
    AVG_PIXEL_PER_TRIANGLE = 100
    TOP_N_MAX = 50
    TOP_N_DISPLAY = 5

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

    # ──────────────────────────────────────────────
    #  辅助: 定位主渲染目标
    # ──────────────────────────────────────────────

    def _find_last_draw_eid(self):
        """在 Action 树中找到最后一个 DrawCall 的 EID。"""
        last_eid = None

        def walk(action):
            nonlocal last_eid
            if int(action.flags) & int(self.rd.ActionFlags.Drawcall):
                last_eid = action.eventId
            for child in action.children:
                walk(child)

        for action in self.controller.GetRootActions():
            walk(action)
        return last_eid

    def _find_main_render_target(self):
        """
        定位主渲染目标的 ResourceId。
        跳到最后一个 DrawCall，读取当前绑定的 Color Output。
        """
        last_eid = self._find_last_draw_eid()
        if last_eid is None:
            return None

        self.controller.SetFrameEvent(last_eid, False)
        pipe = self.controller.GetPipelineState()

        try:
            for t in pipe.GetOutputTargets():
                res = getattr(t, 'resource', None) or \
                      getattr(t, 'resourceId', None)
                if res and res != self.rd.ResourceId.Null():
                    return res
        except Exception:
            pass
        return None

    def _get_render_target_size(self, target_id):
        """获取渲染目标的宽高。"""
        for tex in self.controller.GetTextures():
            if tex.resourceId == target_id:
                return tex.width, tex.height
        return None, None

    # ──────────────────────────────────────────────
    #  快速三角形估算 (保留，用于对比)
    # ──────────────────────────────────────────────

    def _quick_estimate(self, screen_pixels, on_progress=None):
        """基于三角形计数的快速 Overdraw 估算 (原方案)。"""
        total_triangles = 0
        total_vertices = 0
        total_instances = 0
        draw_count = 0
        progress_counter = [0]

        def process_actions(action):
            nonlocal total_triangles, total_vertices, total_instances
            nonlocal draw_count

            if int(action.flags) & int(self.rd.ActionFlags.Drawcall):
                draw_count += 1
                num_verts = action.numIndices
                num_inst = max(action.numInstances, 1)
                triangles = (num_verts // 3) * num_inst
                total_triangles += triangles
                total_vertices += num_verts * num_inst
                total_instances += num_inst

            progress_counter[0] += 1
            if on_progress and progress_counter[0] % 500 == 0:
                on_progress(progress_counter[0])

            for child in action.children:
                process_actions(child)

        for action in self.controller.GetRootActions():
            process_actions(action)

        avg_overdraw = (
            (total_triangles * self.AVG_PIXEL_PER_TRIANGLE) / screen_pixels
            if screen_pixels > 0 else 0.0
        )
        return {
            'total_triangles': total_triangles,
            'total_vertices': total_vertices,
            'total_instances': total_instances,
            'draw_count': draw_count,
            'avg_overdraw': avg_overdraw,
        }

    # ──────────────────────────────────────────────
    #  PixelHistory 精确采样 (方案 C 核心)
    # ──────────────────────────────────────────────

    def _check_passed(self, mod):
        """检查 PixelModification 是否通过所有测试。"""
        if hasattr(mod, 'Passed'):
            return mod.Passed()
        if hasattr(mod, 'passed'):
            return mod.passed
        fail_flags = [
            'sampleMasked', 'backfaceCulled', 'depthClipped',
            'depthBoundsFailed', 'viewClipped', 'scissorClipped',
            'shaderDiscarded', 'depthTestFailed', 'stencilTestFailed',
            'predicationSkipped',
        ]
        for flag in fail_flags:
            if getattr(mod, flag, False):
                return False
        return True

    def _accumulate_reject_reason(self, mod, reasons):
        """将被拒 Fragment 的原因累加到统计字典。"""
        flag_map = {
            'backfaceCulled': 'backface_culled',
            'depthTestFailed': 'depth_test_failed',
            'stencilTestFailed': 'stencil_test_failed',
            'shaderDiscarded': 'shader_discarded',
            'scissorClipped': 'scissor_clipped',
            'viewClipped': 'view_clipped',
            'depthClipped': 'depth_clipped',
            'depthBoundsFailed': 'depth_bounds_failed',
            'sampleMasked': 'sample_masked',
            'predicationSkipped': 'predication_skipped',
        }
        for attr, key in flag_map.items():
            if getattr(mod, attr, False):
                reasons[key] += 1

    def _call_pixel_history_with_timeout(self, target_id, x, y):
        """
        带超时保护的 PixelHistory 调用。

        使用后台线程执行实际 API 调用，主线程等待指定时间。
        超时则放弃此采样点（返回 None），避免单次调用卡死整个脚本。

        Args:
            target_id: 渲染目标 ResourceId
            x, y:      像素坐标

        Returns:
            list | None: PixelModification 列表，超时/异常返回 None
        """
        result_holder = [None]
        error_holder = [None]

        def _worker():
            try:
                result_holder[0] = self.controller.PixelHistory(
                    target_id, x, y,
                    self.rd.Subresource(0, 0, 0),
                    self.rd.CompType.Float
                )
            except Exception as e:
                error_holder[0] = e

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        t.join(timeout=self.PIXEL_HISTORY_TIMEOUT)

        if t.is_alive():
            # 线程仍在运行 → 超时
            print(
                f"    ⏰ PixelHistory({x},{y}) 超时 "
                f"(>{self.PIXEL_HISTORY_TIMEOUT}s), 跳过",
                flush=True
            )
            return None

        if error_holder[0] is not None:
            return None

        return result_holder[0]

    def _pixel_history_sample(self, target_id, width, height,
                              on_progress=None):
        """
        使用 PixelHistory API 在屏幕上均匀采样，精确测量 Overdraw。

        防护机制:
          - 每次 PixelHistory 调用有超时保护 (PIXEL_HISTORY_TIMEOUT)
          - 连续失败达 CONSECUTIVE_FAIL_LIMIT 次则 Early Abort
          - 每个采样点输出进度信息

        Returns:
            dict: 精确采样结果
        """
        grid = self.SAMPLE_GRID_SIZE
        total_samples = grid * grid
        step_x = max(width // grid, 1)
        step_y = max(height // grid, 1)

        total_passed = 0
        total_failed = 0
        total_modifications = 0
        sampled_count = 0
        failed_samples = 0
        timeout_samples = 0
        consecutive_fails = 0
        early_aborted = False

        reject_reasons = {
            'backface_culled': 0, 'depth_test_failed': 0,
            'stencil_test_failed': 0, 'shader_discarded': 0,
            'scissor_clipped': 0, 'view_clipped': 0,
            'depth_clipped': 0, 'depth_bounds_failed': 0,
            'sample_masked': 0, 'predication_skipped': 0,
        }
        eid_stats = defaultdict(lambda: {'passed': 0, 'failed': 0})
        heatmap_data = []
        max_overdraw = 0
        max_overdraw_pos = (0, 0)
        max_overdraw_eids = []

        sample_start_time = time.time()
        sample_idx = 0

        for gi in range(grid):
            for gj in range(grid):
                sample_idx += 1
                x = min(step_x // 2 + gi * step_x, width - 1)
                y = min(step_y // 2 + gj * step_y, height - 1)

                # ── 细粒度进度输出 ──
                if sample_idx % self.PROGRESS_EVERY_N == 0 or sample_idx == 1:
                    elapsed = time.time() - sample_start_time
                    # 估算剩余时间
                    if sampled_count > 0:
                        avg_per_sample = elapsed / sample_idx
                        eta = avg_per_sample * (total_samples - sample_idx)
                        eta_str = f"ETA {eta:.0f}s"
                    else:
                        eta_str = "计算中..."
                    print(
                        f"    🔍 PixelHistory 采样 "
                        f"[{sample_idx}/{total_samples}] "
                        f"({x},{y}) "
                        f"已用 {elapsed:.1f}s, {eta_str}",
                        flush=True
                    )

                # ── 带超时的 PixelHistory 调用 ──
                t0 = time.time()
                history = self._call_pixel_history_with_timeout(
                    target_id, x, y
                )
                call_time = time.time() - t0

                if history is None:
                    failed_samples += 1
                    consecutive_fails += 1
                    if call_time >= self.PIXEL_HISTORY_TIMEOUT:
                        timeout_samples += 1
                    heatmap_data.append((gi, gj, 0))

                    # ── Early Abort 检查 ──
                    if consecutive_fails >= self.CONSECUTIVE_FAIL_LIMIT:
                        print(
                            f"    ❌ 连续 {consecutive_fails} 次失败, "
                            f"提前终止采样 (Early Abort)",
                            flush=True
                        )
                        early_aborted = True
                        break
                    continue

                # 成功 → 重置连续失败计数
                consecutive_fails = 0

                pixel_passed = 0
                pixel_eids = []

                for mod in history:
                    total_modifications += 1
                    eid = mod.eventId
                    if self._check_passed(mod):
                        pixel_passed += 1
                        total_passed += 1
                        eid_stats[eid]['passed'] += 1
                        pixel_eids.append(eid)
                    else:
                        total_failed += 1
                        eid_stats[eid]['failed'] += 1
                        self._accumulate_reject_reason(mod, reject_reasons)

                sampled_count += 1
                heatmap_data.append((gi, gj, pixel_passed))

                if pixel_passed > max_overdraw:
                    max_overdraw = pixel_passed
                    max_overdraw_pos = (x, y)
                    max_overdraw_eids = pixel_eids

                if on_progress:
                    on_progress(sampled_count)

            if early_aborted:
                break

        total_elapsed = time.time() - sample_start_time

        avg_overdraw = (
            total_passed / sampled_count if sampled_count > 0 else 0.0
        )
        eid_ranking = sorted(
            eid_stats.items(),
            key=lambda x: x[1]['passed'], reverse=True
        )
        hotspots = [
            (gx, gy, val) for gx, gy, val in heatmap_data
            if val > self.HIGH_OVERDRAW_THRESHOLD
        ]

        # 采样完成汇总
        print(
            f"    ✅ 采样完成: {sampled_count} 成功 / "
            f"{failed_samples} 失败 ({timeout_samples} 超时) / "
            f"总耗时 {total_elapsed:.1f}s"
            + (" [Early Abort]" if early_aborted else ""),
            flush=True
        )

        return {
            'avg_overdraw': avg_overdraw,
            'max_overdraw': max_overdraw,
            'max_overdraw_pos': max_overdraw_pos,
            'max_overdraw_eids': max_overdraw_eids,
            'total_passed': total_passed,
            'total_failed': total_failed,
            'total_modifications': total_modifications,
            'sampled_count': sampled_count,
            'failed_samples': failed_samples,
            'timeout_samples': timeout_samples,
            'early_aborted': early_aborted,
            'grid_size': grid,
            'total_elapsed': total_elapsed,
            'reject_reasons': dict(reject_reasons),
            'eid_ranking': eid_ranking[:self.TOP_N_MAX],
            'heatmap_data': heatmap_data,
            'hotspot_count': len(hotspots),
        }

    # ──────────────────────────────────────────────
    #  公共接口 (保持与其他 Analyzer 一致)
    # ──────────────────────────────────────────────

    def analyze(self, on_progress=None):
        """
        执行 Overdraw 分析。

        包含两部分:
        1. 快速三角形估算 (用于对比参考)
        2. PixelHistory 精确采样 (方案 C，主要结果)

        Args:
            on_progress: 可选回调 on_progress(count)

        Returns:
            dict: 完整分析结果
        """
        resolution = self._detect_main_resolution()
        screen_pixels = (
            resolution[0] * resolution[1] if resolution
            else 1920 * 1080
        )

        # 快速估算 (保留对比)
        quick = self._quick_estimate(screen_pixels, on_progress)

        # PixelHistory 精确采样
        precise = None
        target_id = self._find_main_render_target()
        if target_id is not None:
            rt_w, rt_h = self._get_render_target_size(target_id)
            if rt_w and rt_h:
                precise = self._pixel_history_sample(
                    target_id, rt_w, rt_h, on_progress
                )

        return {
            'main_screen_resolution': resolution,
            'main_screen_pixels': screen_pixels,
            'quick_estimate': quick,
            'precise': precise,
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
        q = r['quick_estimate']
        p = r.get('precise')

        # ── 标题 ──
        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🎨 Overdraw 分析")
        report.add_line("=" * 60)

        # ── 精确采样结果 (方案 C 主要输出) ──
        if p:
            avg = p['avg_overdraw']
            report.add_line(
                f"    [精确] 平均 Overdraw:  {avg:>9.2f}x  "
                f"{self._rate_overdraw(avg)}"
            )
            report.add_line(
                f"    [精确] 最大单像素写入: {p['max_overdraw']:>9d}x  "
                f"@ ({p['max_overdraw_pos'][0]}, "
                f"{p['max_overdraw_pos'][1]})"
            )
            report.add_line(
                f"    采样网格:              "
                f"{p['grid_size']}x{p['grid_size']} "
                f"({p['sampled_count']} 有效 / "
                f"{p['failed_samples']} 失败)"
            )
            report.add_line(
                f"    总 Fragment 写入:      {p['total_passed']:>12,}"
            )
            report.add_line(
                f"    总 Fragment 拒绝:      {p['total_failed']:>12,}"
            )
            report.add_line(
                f"    热点区域:              "
                f"{p['hotspot_count']} 个 (>{self.HIGH_OVERDRAW_THRESHOLD}x)"
            )
            report.add_line(
                f"    采样耗时:              {p['total_elapsed']:>9.1f}s"
            )
            if p.get('timeout_samples', 0) > 0:
                report.add_line(
                    f"    ⏰ 超时采样点:          {p['timeout_samples']:>9d}"
                )
            if p.get('early_aborted'):
                report.add_line(
                    f"    ⚠️ Early Abort: 连续失败过多, 结果基于部分采样"
                )

            # 拒绝原因分布
            rr = p['reject_reasons']
            active_reasons = {
                k: v for k, v in rr.items() if v > 0
            }
            if active_reasons:
                report.add_line("")
                report.add_line("    剔除原因分布:")
                label_map = {
                    'depth_test_failed': 'Depth 测试失败',
                    'backface_culled': '背面剔除',
                    'stencil_test_failed': 'Stencil 测试失败',
                    'shader_discarded': 'Shader Discard',
                    'scissor_clipped': 'Scissor 裁剪',
                    'view_clipped': '视口裁剪',
                    'depth_clipped': '深度裁剪',
                    'depth_bounds_failed': '深度范围失败',
                    'sample_masked': '采样遮罩',
                    'predication_skipped': 'Predication 跳过',
                }
                for key, count in sorted(
                    active_reasons.items(),
                    key=lambda x: x[1], reverse=True
                ):
                    label = label_map.get(key, key)
                    report.add_line(
                        f"      {label:<20s} {count:>10,}"
                    )

            # Overdraw 贡献 Top N
            ranking = p['eid_ranking']
            if ranking:
                report.add_line("")
                report.add_line(
                    "    Overdraw 贡献 Top DrawCall:"
                )
                for eid, stats in ranking[:self.TOP_N_DISPLAY]:
                    report.add_line(
                        f"      EID {eid}: "
                        f"写入 {stats['passed']:,} / "
                        f"拒绝 {stats['failed']:,}"
                    )
                if len(ranking) > self.TOP_N_DISPLAY:
                    report.add_line(
                        f"      ... 共 {len(ranking)} 个 Draw 有贡献"
                    )
        else:
            report.add_line(
                "    ⚠️ PixelHistory 采样不可用，仅显示估算结果"
            )

        # ── 快速估算 (对比参考) ──
        report.add_line("")
        report.add_line("  ── 三角形估算 (对比参考) ──")
        report.add_line(
            f"    总三角形数:        {q['total_triangles']:>12,}"
        )
        report.add_line(
            f"    总顶点数:          {q['total_vertices']:>12,}"
        )
        report.add_line(
            f"    Draw 数:           {q['draw_count']:>12,}"
        )
        report.add_line(
            f"    主屏幕分辨率:      {res_str:>12s}"
        )
        report.add_line(
            f"    估算平均 Overdraw: {q['avg_overdraw']:>11.1f}x"
        )

        report.add_line("=" * 60)
