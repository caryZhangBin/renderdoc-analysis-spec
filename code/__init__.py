# spec/code - RenderDoc Analyzer 实现代码
#
# 目录结构:
#   code/
#   ├── __init__.py              # 包初始化
#   ├── android/                 # Android 平台
#   │   ├── __init__.py
#   │   ├── remote_connection.py # 远程连接管理
#   │   └── run_basic_stats.py   # 入口脚本: 基础统计分析
#   ├── core/                    # 基础设施 (跨平台复用)
#   │   ├── __init__.py
#   │   ├── progress.py          # 进度心跳 (ProgressHeartbeat)
#   │   └── report.py            # 报告保存 (ReportBuilder)
#   ├── analyzers/               # 分析器
#   │   ├── __init__.py
#   │   └── basic_stats.py       # 基础统计分析器
#   └── reports/                 # 报告输出目录 (自动生成)
