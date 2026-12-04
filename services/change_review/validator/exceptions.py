"""Validator 异常层级（B3-05-01）。

检查项失败**不抛异常**（记入 ValidationResult）；异常只用于：
输入非法、身份/权限拒绝、幂等冲突、状态机违规。
"""
from __future__ import annotations


class ValidatorError(Exception):
    """验证器公共基类。"""


class ValidatorInputError(ValidatorError):
    """输入非法：对象不存在、跨租户/跨会话引用、指纹缺失。"""


class AuthorityError(ValidatorError):
    """人工裁决权限不足：拒绝操作并触发安全审计留痕。"""


class IdempotencyConflict(ValidatorError):
    """同幂等键不同输入：拒绝复用，要求新建验证运行。"""


class ValidationStateError(ValidatorError):
    """状态机违规：非法状态转换或对终态重复收尾。"""
