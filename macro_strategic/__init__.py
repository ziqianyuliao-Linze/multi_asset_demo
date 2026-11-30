"""第三阶段 2号模块：宏观经济数据与战略层状态感知。

对外接口（给1号决策模块 / 5号集成脚本）：
    from macro_strategic import get_strategic_context, get_macro_record
    见 macro_strategic/README.md 与 docs/stage3_macro_interface_requirements.md
"""
from .macro_interface import (get_macro_record, get_strategic_context,
                              strategic_json)

__all__ = ["get_strategic_context", "get_macro_record", "strategic_json"]
__version__ = "1.1.0"
