"""IPX 现代 Web 规范检索层。

触发（``trigger``）→ 检索（``search``）→ 截断渲染（``render``）三段都是纯函数，
只读语料由 ``corpus`` 负责。本包导入时不连接数据库、不读取环境变量、不产生
任何副作用：运行时是否启用由调用方查询 ``corpus.master_enabled()`` 决定。
"""
