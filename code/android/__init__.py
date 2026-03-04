"""
android 平台包

提供 Android 远程连接管理和入口脚本。
"""

try:
    from .remote_connection import AndroidRemoteConnection
except ImportError:
    pass  # 作为入口脚本运行时跳过包级导入
