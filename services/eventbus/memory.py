"""轻量内存总线。

只用于单元测试和本地演示：它记录发布出去的消息，不模拟投递语义。
"""
from __future__ import annotations


class InMemoryBus:
    """记录型 publisher，便于断言 topic、消息体与消息 id。"""

    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes, str]] = []

    def publish(self, queue: str, body: bytes, message_id: str) -> None:
        self.messages.append((queue, body, message_id))

    def published_for(self, queue: str) -> list[tuple[str, bytes, str]]:
        return [item for item in self.messages if item[0] == queue]

    def drain(self) -> list[tuple[str, bytes, str]]:
        messages = list(self.messages)
        self.messages.clear()
        return messages

    def close(self) -> None:
        """与真实 publisher 的接口保持一致。"""
