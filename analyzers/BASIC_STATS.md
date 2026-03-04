# 基础统计分析器 (basic_stats)

## 概述

统计帧内各类 GPU 调用的数量分布，提供帧的基础概览信息。

## 模块信息

| 属性 | 值 |
|------|------|
| 模块 ID | `basic_stats` |
| 类名 | `BasicStatsAnalyzer` |
| 分析类型 | 静态分析 (自行递归遍历，不依赖调度器遍历) |
| 源文件 | `analyzers/basic_stats.py` |

---

## 输出指标

| 指标 | 类型 | 说明 |
|------|------|------|
| `draw_count` | int | Draw 调用数 (Drawcall) |
| `dispatch_count` | int | Dispatch 调用数 (Compute Shader) |
| `clear_count` | int | Clear 操作数 |
| `copy_count` | int | Copy 操作数 |
| `marker_count` | int | 调试标记数 (PushMarker) |
| `total_actions` | int | 总 Action 数 |
| `max_depth` | int | Action 树最大嵌套深度 |

---

## 报告示例

```
============================================================
  📊 基础统计
============================================================
    Draw 调用数:          1523
    Dispatch 调用数:        45
    Clear 调用数:           12
    Copy 调用数:            89
    Marker 数量:           234
    总 Action 数:         2345
    最大嵌套深度:            8
```

---

## 统计的 Action 类型

| ActionFlags | 说明 |
|-------------|------|
| `Drawcall` | 绘制调用 (DrawIndexed, DrawInstanced 等) |
| `Dispatch` | 计算着色器调度 |
| `Clear` | 清除操作 (ClearRenderTarget, ClearDepth 等) |
| `Copy` | 资源复制 (CopyResource, CopyTexture 等) |
| `PushMarker` | 调试标记开始 |

---

## 实现原理

```python
def analyze(self) -> Dict[str, Any]:
    def count_actions(action, depth=0):
        self.results['total_actions'] += 1
        self.results['max_depth'] = max(self.results['max_depth'], depth)
        
        flags = int(action.flags)
        
        if flags & int(rd.ActionFlags.Drawcall):
            self.results['draw_count'] += 1
        if flags & int(rd.ActionFlags.Dispatch):
            self.results['dispatch_count'] += 1
        if flags & int(rd.ActionFlags.Clear):
            self.results['clear_count'] += 1
        if flags & int(rd.ActionFlags.Copy):
            self.results['copy_count'] += 1
        if flags & int(rd.ActionFlags.PushMarker):
            self.results['marker_count'] += 1
        
        for child in action.children:
            count_actions(child, depth + 1)
    
    for action in controller.GetRootActions():
        count_actions(action)
```

---

## 使用场景

- 快速了解帧的复杂度
- 对比不同帧的 DrawCall 数量
- 检查 Compute Shader 使用情况
- 验证调试标记是否正确嵌套

---

## 性能参考

| 指标 | 参考范围 | 说明 |
|------|----------|------|
| Draw 调用数 | < 2000 | 移动端建议 |
| Draw 调用数 | < 5000 | PC 端建议 |
| Dispatch 调用数 | 视情况 | 取决于后处理复杂度 |
| 嵌套深度 | < 10 | 过深可能影响调试效率 |

---

## 相关 API

| API | 说明 |
|-----|------|
| `controller.GetRootActions()` | 获取根 Action 列表 |
| `action.flags` | Action 类型标志 |
| `action.children` | 子 Action 列表 |
| `rd.ActionFlags.Drawcall` | Draw 标志 |
| `rd.ActionFlags.Dispatch` | Dispatch 标志 |
| `rd.ActionFlags.Clear` | Clear 标志 |
| `rd.ActionFlags.Copy` | Copy 标志 |
| `rd.ActionFlags.PushMarker` | Marker 标志 |