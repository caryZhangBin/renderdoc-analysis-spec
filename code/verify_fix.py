"""
验证脚本: 修复后的 TexturePrecisionAnalyzer 针对 EID 836 的检测
"""
import sys
import os

RENDERDOC_PYMODULE = (
    r'E:\code build\renderdoc-1.x\renderdoc-1.x'
    r'\x64\Development\pymodules'
)
sys.path.insert(0, RENDERDOC_PYMODULE)

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _SCRIPT_DIR)

import renderdoc as rd
from android.remote_connection import AndroidRemoteConnection
from core.report import ReportBuilder
from analyzers.texture_precision import TexturePrecisionAnalyzer

RDC_PATH = r'C:\Users\zhangbin24\Downloads\h74-android\10.rdc'
TARGET_EID = 836

def main():
    report = ReportBuilder(RDC_PATH, analyzer_name="verify_fix")
    conn = AndroidRemoteConnection(rd, RDC_PATH, port=39920, auto_adb=True)
    controller = None

    try:
        controller = conn.connect_and_open(report)
        print(f"\n{'='*60}")
        print(f"  验证修复: EID {TARGET_EID}")
        print(f"{'='*60}")

        # 实例化分析器 (会建立纹理查找表)
        analyzer = TexturePrecisionAnalyzer(controller, rd)
        print(f"  纹理查找表大小: {len(analyzer._tex_info)}")

        # 设置到 EID 836
        controller.SetFrameEvent(TARGET_EID, False)
        pipe = controller.GetPipelineState()

        # ── 测试 1: 小纹理检测 ──
        print(f"\n[测试 1] _get_bound_small_textures:")
        small_textures = analyzer._get_bound_small_textures(pipe)
        if small_textures:
            print(f"  ✅ 检测到 {len(small_textures)} 个小纹理:")
            for tex in small_textures:
                print(f"    📷 {tex['width']}×{tex['height']} "
                      f"{tex['tex_format']} [{tex['stage']}] "
                      f"{tex['name']}")
        else:
            print(f"  ❌ 未检测到小纹理!")

        # ── 测试 2: TEXCOORD 属性检测 ──
        print(f"\n[测试 2] _get_texcoord_attrs:")
        texcoords = analyzer._get_texcoord_attrs(pipe)
        if texcoords:
            print(f"  ✅ 检测到 {len(texcoords)} 个 TEXCOORD 属性:")
            for tc in texcoords:
                marker = " ⬅️ 可降精度" if tc['precision'] == 'float32' else ""
                print(f"    📐 {tc['name']}: {tc['fmt_str']} "
                      f"({tc['precision']}){marker}")
        else:
            print(f"  ❌ 未检测到 TEXCOORD 属性!")
            # 诊断: 打印 VS reflection inputSignature
            print(f"\n  [诊断] VS inputSignature:")
            try:
                vs_refl = pipe.GetShaderReflection(rd.ShaderStage.Vertex)
                if vs_refl:
                    for sig in vs_refl.inputSignature:
                        sem = getattr(sig, 'semanticName', '')
                        idx = getattr(sig, 'semanticIndex', '')
                        var = getattr(sig, 'varName', '')
                        reg = getattr(sig, 'regIndex', '')
                        print(f"    reg={reg} sem='{sem}' idx={idx} var='{var}'")
                else:
                    print(f"    VS reflection is None")
            except Exception as e:
                print(f"    异常: {e}")

            # 诊断: 打印 GetVertexInputs
            print(f"\n  [诊断] GetVertexInputs:")
            try:
                vi = pipe.GetVertexInputs()
                for attr in vi:
                    name = getattr(attr, 'name', '')
                    sem = getattr(attr, 'semanticName', '')
                    loc = getattr(attr, 'location', '?')
                    fmt = attr.format
                    fmt_str = f"comp={fmt.compCount} bw={fmt.compByteWidth} type={fmt.compType}"
                    print(f"    loc={loc} name='{name}' sem='{sem}' {fmt_str}")
            except Exception as e:
                print(f"    异常: {e}")

        # ── 测试 3: 组合判断 ──
        print(f"\n[测试 3] 组合判断:")
        if small_textures and texcoords:
            float32_uvs = [tc for tc in texcoords if tc['precision'] == 'float32']
            if float32_uvs:
                print(f"  ✅ EID {TARGET_EID}: 小纹理 + float32 UV → 可优化!")
            else:
                print(f"  ℹ️ EID {TARGET_EID}: 小纹理存在，但 UV 不是 float32")
        elif small_textures:
            print(f"  ⚠️ 小纹理检测到，但未找到 TEXCOORD 属性")
        elif texcoords:
            print(f"  ⚠️ TEXCOORD 检测到，但未找到小纹理")
        else:
            print(f"  ❌ 两者均未检测到")

        print(f"\n{'='*60}")
        print("  验证完成")
        print(f"{'='*60}")

    except Exception as e:
        print(f"❌ 错误: {e}")
        import traceback
        traceback.print_exc()
    finally:
        conn.shutdown(controller)


if __name__ == "__main__":
    main()
