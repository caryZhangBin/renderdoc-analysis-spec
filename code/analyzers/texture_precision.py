"""
纹理精度匹配分析器 (TexturePrecisionAnalyzer)

第 8 个核心分析器。

检测 Draw Call 中绑定的小尺寸纹理 (≤512×512)，并关联
分析其对应 TEXCOORD 顶点属性的格式精度 (float32 vs u16 unorm)。

核心逻辑:
  对于小纹理，使用高精度 float32 UV 是带宽浪费。
  512×512 的纹理只需 ~9 bit 精度，u16 unorm 提供 16 bit 已绑绑有余。
  将 float32 UV (8 bytes/vertex) 降为 u16 unorm (4 bytes/vertex)
  可节省 50% 的 UV 带宽。

输出:
  1. 各 Draw 中绑定的小纹理列表及尺寸
  2. 对应 TEXCOORD 属性的格式精度
  3. 可优化的 Draw 数量及预估带宽节省
"""

from collections import defaultdict


class TexturePrecisionAnalyzer:
    """
    纹理精度匹配分析器。

    遍历 DrawCall，获取 Fragment Shader 绑定的纹理尺寸，
    筛选 ≤ SIZE_THRESHOLD 的小纹理，关联 TEXCOORD 属性格式。

    Attributes:
        controller: RenderDoc ReplayController 实例
        rd:         renderdoc 模块引用
    """

    SIZE_THRESHOLD = 512       # 纹理宽/高阈值 (像素)
    TOP_N_DISPLAY = 20         # 报告中显示的 Top N 条目
    TOP_N_MAX = 100            # 内部保留的最大条目

    def __init__(self, controller, rd_module):
        self.controller = controller
        self.rd = rd_module
        # 预建纹理尺寸查找表: resourceId -> (width, height, name, format)
        self._tex_info = {}
        self._build_texture_lookup()

    def _build_texture_lookup(self):
        """从 ReplayController 获取所有纹理，建立 resourceId -> 尺寸映射。"""
        try:
            textures = self.controller.GetTextures()
            for tex in textures:
                rid = tex.resourceId
                # Vulkan 下 TextureDescription 没有 .name 属性
                # 通过 GetResourceDescription 获取名称
                tex_name = ''
                try:
                    res_desc = self.controller.GetResourceDescription(rid)
                    tex_name = res_desc.name if hasattr(res_desc, 'name') else ''
                except Exception:
                    pass
                self._tex_info[rid] = {
                    'width': tex.width,
                    'height': tex.height,
                    'name': str(tex_name),
                    'format': str(tex.format.Name()) if hasattr(tex.format, 'Name') else str(tex.format),
                }
        except Exception:
            pass

    def _classify_uv_precision(self, fmt):
        """
        将顶点属性格式分类为精度类型。

        Returns:
            str: 'float32', 'float16', 'u16_unorm', 'u8_unorm', 'other'
        """
        try:
            comp_type = fmt.compType
            byte_width = fmt.compByteWidth

            rd = self.rd
            if comp_type == rd.CompType.Float:
                if byte_width == 4:
                    return 'float32'
                elif byte_width == 2:
                    return 'float16'
            elif comp_type == rd.CompType.UNorm:
                if byte_width == 2:
                    return 'u16_unorm'
                elif byte_width == 1:
                    return 'u8_unorm'
            elif comp_type == rd.CompType.SNorm:
                if byte_width == 2:
                    return 's16_snorm'
        except Exception:
            pass
        return 'other'

    def _fmt_to_string(self, fmt):
        """格式转可读字符串。"""
        rd = self.rd
        comp_types = {
            rd.CompType.Float: "FLOAT",
            rd.CompType.UInt: "UINT",
            rd.CompType.SInt: "SINT",
            rd.CompType.UNorm: "UNORM",
            rd.CompType.SNorm: "SNORM",
        }
        comp_type_str = comp_types.get(fmt.compType, str(fmt.compType))
        bits = fmt.compByteWidth * 8
        comps = "RGBA"[:fmt.compCount]
        return f"{comps}{bits}_{comp_type_str}"

    def _get_texcoord_attrs(self, pipe):
        """
        获取当前 Draw 的 TEXCOORD 属性列表。

        Vulkan 下顶点属性没有语义名 (TEXCOORD)，需通过 VS
        reflection 的 inputSignature 将 location 映射到语义名。

        Returns:
            list of dict: [{name, precision, fmt_str, comp_count, byte_size}, ...]
        """
        texcoords = []
        try:
            # ── 1. 构建 location -> 语义名 映射 (来自 VS reflection) ──
            loc_to_semantic = {}
            try:
                vs_refl = pipe.GetShaderReflection(self.rd.ShaderStage.Vertex)
                if vs_refl:
                    for sig in vs_refl.inputSignature:
                        semantic = ''
                        if hasattr(sig, 'semanticName') and sig.semanticName:
                            semantic = sig.semanticName.strip().upper()
                            if hasattr(sig, 'semanticIndex'):
                                semantic = f"{semantic}{sig.semanticIndex}"
                        elif hasattr(sig, 'varName') and sig.varName:
                            semantic = sig.varName.strip().upper()

                        if hasattr(sig, 'regIndex'):
                            loc_to_semantic[sig.regIndex] = semantic
            except Exception:
                pass

            # ── 2. 获取顶点输入属性列表 ──
            ia_attrs = None
            try:
                ia_attrs = pipe.GetVertexInputs()
            except Exception:
                pass

            if ia_attrs is None:
                try:
                    vi = pipe.GetVIState()
                    ia_attrs = vi.attributes if vi else []
                except Exception:
                    ia_attrs = []

            for attr in ia_attrs:
                # 判断属性名
                attr_name = ''
                if hasattr(attr, 'name') and attr.name:
                    attr_name = attr.name.strip().upper()
                elif hasattr(attr, 'semanticName') and attr.semanticName:
                    attr_name = attr.semanticName.strip().upper()

                # Vulkan: 如果没有语义名，通过 location 从 VS reflection 查
                if not attr_name:
                    location = getattr(attr, 'location', None)
                    if location is not None and location in loc_to_semantic:
                        attr_name = loc_to_semantic[location]

                is_texcoord = ('TEXCOORD' in attr_name or 'UV' in attr_name)

                if not attr_name or not is_texcoord:
                    continue

                # 跳过未使用的属性
                if hasattr(attr, 'used') and not attr.used:
                    continue

                fmt = attr.format
                precision = self._classify_uv_precision(fmt)
                fmt_str = self._fmt_to_string(fmt)
                byte_size = fmt.compByteWidth * fmt.compCount

                texcoords.append({
                    'name': attr_name if attr_name else f'loc{getattr(attr, "location", "?")}',
                    'precision': precision,
                    'fmt_str': fmt_str,
                    'comp_count': fmt.compCount,
                    'byte_size': byte_size,
                })

        except Exception:
            pass

        return texcoords

    def _get_bound_small_textures(self, pipe):
        """
        获取 Fragment Shader 绑定的小纹理 (≤ SIZE_THRESHOLD)。

        兼容 Vulkan 和 D3D 两种 API 的资源绑定模型:
        - Vulkan: GetReadOnlyResources 返回 UsedDescriptor 数组,
                  每个 ud.descriptor.resource 就是 ResourceId
        - D3D:    返回 BoundResourceArray, 每个 binding.resources[i].resourceId

        Returns:
            list of dict: [{width, height, name, tex_format, stage}, ...]
        """
        small_textures = []
        seen_rids = set()  # 去重
        try:
            for stage in [self.rd.ShaderStage.Fragment, self.rd.ShaderStage.Vertex]:
                shader = pipe.GetShader(stage)
                if shader == self.rd.ResourceId.Null():
                    continue

                try:
                    ro_resources = pipe.GetReadOnlyResources(stage)
                except Exception:
                    continue

                for item in ro_resources:
                    rid = None

                    # ── 方式 1: Vulkan UsedDescriptor ──
                    # item.descriptor.resource 是 ResourceId
                    if hasattr(item, 'descriptor'):
                        desc = item.descriptor
                        if hasattr(desc, 'resource'):
                            rid = desc.resource

                    # ── 方式 2: D3D BoundResourceArray ──
                    # item.resources 是数组, 每个元素有 .resourceId
                    if rid is None and hasattr(item, 'resources'):
                        for res in item.resources:
                            res_rid = getattr(res, 'resourceId', None)
                            if res_rid and res_rid != self.rd.ResourceId.Null():
                                rid = res_rid
                                break

                    if rid is None or rid == self.rd.ResourceId.Null():
                        continue

                    # 去重
                    rid_key = int(rid)
                    if rid_key in seen_rids:
                        continue
                    seen_rids.add(rid_key)

                    tex_info = self._tex_info.get(rid)
                    if tex_info is None:
                        continue

                    w = tex_info['width']
                    h = tex_info['height']

                    if w <= self.SIZE_THRESHOLD and h <= self.SIZE_THRESHOLD:
                        small_textures.append({
                            'width': w,
                            'height': h,
                            'name': tex_info['name'],
                            'tex_format': tex_info['format'],
                            'stage': str(stage).split('.')[-1],
                        })
        except Exception:
            pass

        return small_textures

    def analyze(self, on_progress=None):
        """
        执行纹理精度匹配分析。

        Returns:
            dict: 分析结果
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

        # ── 统计容器 ──
        total_draws = len(all_draws)
        analyzed = 0
        draws_with_small_tex = 0
        draws_optimizable = 0          # 小纹理 + float32 UV 的 Draw
        total_saveable_bytes = 0       # 可节省的带宽

        # 精度分布统计
        precision_with_small_tex = defaultdict(int)  # precision -> count
        precision_overall = defaultdict(int)

        # 详细记录
        optimizable_draws = []  # Top N 详细列表
        small_tex_size_dist = defaultdict(int)  # (w,h) -> count

        progress_counter = 0

        for i, draw in enumerate(all_draws):
            try:
                self.controller.SetFrameEvent(draw.eventId, False)
                pipe = self.controller.GetPipelineState()

                # 获取 TEXCOORD 属性
                texcoords = self._get_texcoord_attrs(pipe)

                # 获取绑定的小纹理
                small_textures = self._get_bound_small_textures(pipe)

                # 统计 TEXCOORD 精度
                for tc in texcoords:
                    precision_overall[tc['precision']] += 1

                has_small_tex = len(small_textures) > 0
                if has_small_tex:
                    draws_with_small_tex += 1

                    for tex in small_textures:
                        key = (tex['width'], tex['height'])
                        small_tex_size_dist[key] += 1

                    # 统计小纹理场景下的 UV 精度
                    for tc in texcoords:
                        precision_with_small_tex[tc['precision']] += 1

                    # 判断是否可优化: 小纹理 + float32 UV
                    float32_uvs = [
                        tc for tc in texcoords
                        if tc['precision'] == 'float32'
                    ]
                    if float32_uvs:
                        draws_optimizable += 1
                        num_verts = draw.numIndices
                        num_inst = max(draw.numInstances, 1)
                        # 节省量: float32 UV (8B) -> u16 unorm (4B) = 节省 4B/vertex/TEXCOORD
                        for uv in float32_uvs:
                            save_per_vert = uv['comp_count'] * 2  # 每分量省 2 bytes
                            total_saveable_bytes += (
                                save_per_vert * num_verts * num_inst
                            )

                        if len(optimizable_draws) < self.TOP_N_MAX:
                            optimizable_draws.append({
                                'eid': draw.eventId,
                                'vertices': num_verts * num_inst,
                                'small_textures': small_textures[:5],
                                'texcoords': texcoords[:5],
                                'float32_uv_count': len(float32_uvs),
                            })

                analyzed += 1

            except Exception:
                pass

            progress_counter += 1
            if on_progress and progress_counter % 50 == 0:
                on_progress(progress_counter)

        return {
            'total_draws': total_draws,
            'analyzed': analyzed,
            'draws_with_small_tex': draws_with_small_tex,
            'draws_optimizable': draws_optimizable,
            'total_saveable_bytes': total_saveable_bytes,
            'precision_overall': dict(precision_overall),
            'precision_with_small_tex': dict(precision_with_small_tex),
            'small_tex_size_dist': dict(small_tex_size_dist),
            'optimizable_draws': optimizable_draws,
            'size_threshold': self.SIZE_THRESHOLD,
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
        analyzed = r['analyzed']
        threshold = r['size_threshold']

        report.add_line("")
        report.add_line("=" * 60)
        report.add_line("  🔍 纹理精度匹配分析")
        report.add_line("=" * 60)
        report.add_line(
            f"    分析 Draw 数:        {analyzed:>8,}"
        )
        report.add_line(
            f"    小纹理阈值:          ≤{threshold}×{threshold}"
        )

        # ── 1. 小纹理命中统计 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【小纹理命中统计】")
        report.add_line("-" * 40)

        small_pct = (r['draws_with_small_tex'] / total_draws * 100
                     if total_draws > 0 else 0)
        report.add_line(
            f"    绑定小纹理的 Draw:   {r['draws_with_small_tex']:>8,} "
            f"({small_pct:.1f}%)"
        )

        # 小纹理尺寸分布
        if r['small_tex_size_dist']:
            sorted_sizes = sorted(
                r['small_tex_size_dist'].items(),
                key=lambda x: x[1], reverse=True
            )
            report.add_line("    小纹理尺寸分布:")
            for (w, h), count in sorted_sizes[:10]:
                report.add_line(f"      {w:>4}×{h:<4}: {count:>5} 次")
            if len(sorted_sizes) > 10:
                report.add_line(
                    f"      ... 共 {len(sorted_sizes)} 种尺寸"
                )

        # ── 2. TEXCOORD 精度分布 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【TEXCOORD 属性精度分布 (全局)】")
        report.add_line("-" * 40)

        precision_labels = {
            'float32': 'RG32_FLOAT  (32-bit 全精度)',
            'float16': 'RG16_FLOAT  (16-bit 半精度)',
            'u16_unorm': 'RG16_UNORM  (16-bit 定点)',
            'u8_unorm': 'RG8_UNORM   (8-bit 定点)',
            's16_snorm': 'RG16_SNORM  (16-bit 有符号定点)',
            'other': '其它格式',
        }

        total_tc = sum(r['precision_overall'].values()) or 1
        for prec in ['float32', 'float16', 'u16_unorm', 'u8_unorm',
                      's16_snorm', 'other']:
            count = r['precision_overall'].get(prec, 0)
            if count == 0:
                continue
            pct = count / total_tc * 100
            label = precision_labels.get(prec, prec)
            report.add_line(f"    {label}: {count:>5} ({pct:>5.1f}%)")

        # ── 3. 小纹理场景下的 UV 精度 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line(
            f"  【小纹理 (≤{threshold}×{threshold}) 场景下 TEXCOORD 精度】"
        )
        report.add_line("-" * 40)

        total_stc = sum(r['precision_with_small_tex'].values()) or 1
        for prec in ['float32', 'float16', 'u16_unorm', 'u8_unorm',
                      's16_snorm', 'other']:
            count = r['precision_with_small_tex'].get(prec, 0)
            if count == 0:
                continue
            pct = count / total_stc * 100
            label = precision_labels.get(prec, prec)
            marker = " ⬅️ 可优化" if prec == 'float32' else ""
            report.add_line(
                f"    {label}: {count:>5} ({pct:>5.1f}%){marker}"
            )

        # ── 4. 优化建议 ──
        report.add_line("")
        report.add_line("-" * 40)
        report.add_line("  【优化评估】")
        report.add_line("-" * 40)

        opt_pct = (r['draws_optimizable'] / total_draws * 100
                   if total_draws > 0 else 0)
        report.add_line(
            f"    可优化 Draw 数:      {r['draws_optimizable']:>8,} "
            f"({opt_pct:.1f}%)"
        )
        report.add_line(
            f"    预估可节省带宽:      {fmt_size(r['total_saveable_bytes']):>12s}"
        )
        report.add_line(
            f"    (float32 UV → u16 unorm UV, 每分量省 2 bytes)"
        )

        if r['draws_optimizable'] > 0:
            report.add_line(
                f"    ⚠️ 有 {r['draws_optimizable']} 个 Draw 使用小纹理"
                f"却绑定了 float32 UV"
            )
            report.add_line(
                "    建议: 对 ≤512×512 纹理，将 RG32_FLOAT UV "
                "降为 RG16_UNORM"
            )
        else:
            report.add_line(
                "    ✅ 无需优化: 小纹理 Draw 均未使用高精度 UV"
            )

        # ── 5. 可优化 Draw 详细列表 ──
        opt_draws = r['optimizable_draws']
        if opt_draws:
            report.add_line("")
            report.add_line("-" * 40)
            report.add_line(
                f"  【可优化 Draw 详细 (Top {self.TOP_N_DISPLAY})】"
            )
            report.add_line("-" * 40)

            for d in opt_draws[:self.TOP_N_DISPLAY]:
                report.add_line(
                    f"    EID {d['eid']}  "
                    f"顶点={d['vertices']:,}  "
                    f"float32 UV×{d['float32_uv_count']}"
                )
                # 纹理
                for tex in d['small_textures'][:3]:
                    report.add_line(
                        f"      📷 {tex['width']}×{tex['height']} "
                        f"{tex['tex_format']} "
                        f"[{tex['stage']}]"
                        + (f" {tex['name']}" if tex['name'] else "")
                    )
                # UV 属性
                for tc in d['texcoords'][:4]:
                    marker = " ⬅️ 可降精度" if tc['precision'] == 'float32' else ""
                    report.add_line(
                        f"      📐 {tc['name']}: {tc['fmt_str']}"
                        f" ({tc['precision']}){marker}"
                    )

            if len(opt_draws) > self.TOP_N_DISPLAY:
                report.add_line(
                    f"    ... 共 {len(opt_draws)} 个可优化 Draw"
                )

        report.add_line("=" * 60)
