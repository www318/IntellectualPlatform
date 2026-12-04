"""稳定引用根 ``tests/conftest.py`` 的共享助手。

pytest 的 prepend 导入模式下，子目录若有同名 ``conftest.py``，``from conftest
import ...`` 会解析到**最后加载**的那一个（按收集顺序）。这里用文件路径加载
根 conftest，与任何子目录 conftest 互不干扰：

    from testlib import register_account, runtime_connection
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_ROOT_CONFTEST = Path(__file__).resolve().parent / "conftest.py"
_spec = importlib.util.spec_from_file_location("ipx_tests_root_conftest", _ROOT_CONFTEST)
_root = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_root)

register_account = _root.register_account
runtime_connection = _root.runtime_connection
runtime_app_connection = _root.runtime_app_connection
issue_token = _root.issue_token
