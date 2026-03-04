"""
诊断脚本: 检查 EID 836 — 第三轮
重点: descriptor 子对象的 resourceId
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

RDC_PATH = r'C:\Users\zhangbin24\Downloads\h74-android\10.rdc'
TARGET_EID = 836

def main():
    report = ReportBuilder(RDC_PATH, analyzer_name="debug3")
    conn = AndroidRemoteConnection(rd, RDC_PATH, port=39920, auto_adb=True)
    controller = None

    try:
        controller = conn.connect_and_open(report)
        print(f"\n{'='*60}")
        print(f"  诊断 EID {TARGET_EID} — 第三轮")
        print(f"{'='*60}")

        controller.SetFrameEvent(TARGET_EID, False)
        pipe = controller.GetPipelineState()

        # 构建纹理查找表
        tex_lookup = {}
        for t in controller.GetTextures():
            tex_lookup[t.resourceId] = {
                'width': t.width,
                'height': t.height,
                'format': t.format.Name() if hasattr(t.format, 'Name') else str(t.format),
            }

        # ── 1. 深入探查 UsedDescriptor.descriptor ──
        print(f"\n[1] Fragment SRV — descriptor 子对象:")
        stage = rd.ShaderStage.Fragment
        ro = pipe.GetReadOnlyResources(stage)

        for i, ud in enumerate(ro):
            desc = ud.descriptor
            print(f"\n  --- UsedDescriptor [{i}] ---")
            print(f"  descriptor 类型: {type(desc).__name__}")

            # 列出 descriptor 所有属性
            for attr_name in sorted(dir(desc)):
                if attr_name.startswith('_'):
                    continue
                try:
                    val = getattr(desc, attr_name)
                    if not callable(val):
                        # 检查是否为 ResourceId
                        if 'resource' in attr_name.lower() or 'id' in attr_name.lower():
                            # 尝试在纹理表中查找
                            tex = tex_lookup.get(val)
                            if tex:
                                print(f"  {attr_name} = {val}  → 📷 {tex['width']}x{tex['height']} {tex['format']}")
                            else:
                                print(f"  {attr_name} = {val}")
                        else:
                            print(f"  {attr_name} = {val}")
                except Exception as e:
                    print(f"  {attr_name}: 异常 {e}")

            # 也看 access 子对象
            acc = ud.access
            print(f"  access.type = {acc.type}")
            print(f"  access.index = {acc.index}")
            print(f"  access.stage = {acc.stage}")

        # ── 2. 同样检查 GetAllUsedDescriptors ──
        print(f"\n[2] GetAllUsedDescriptors — descriptor 子对象:")
        all_ud = pipe.GetAllUsedDescriptors()
        for i, ud in enumerate(all_ud):
            desc = ud.descriptor
            acc = ud.access

            # 找 resourceId
            rid = None
            for attr_name in dir(desc):
                if 'resource' in attr_name.lower():
                    try:
                        val = getattr(desc, attr_name)
                        if not callable(val):
                            rid = val
                            break
                    except:
                        pass

            tex = tex_lookup.get(rid) if rid else None
            tex_str = f"→ 📷 {tex['width']}x{tex['height']} {tex['format']}" if tex else ""

            print(f"  [{i}] type={acc.type} index={acc.index} stage={acc.stage} rid={rid} {tex_str}")

        print(f"\n{'='*60}")
        print("  诊断完成")
        print(f"{'='*60}")

    except Exception as e:
        print(f"❌ 错误: {e}")
        import traceback
        traceback.print_exc()
    finally:
        conn.shutdown(controller)


if __name__ == "__main__":
    main()