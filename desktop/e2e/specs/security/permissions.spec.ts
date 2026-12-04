import { bridge, FIXTURE, state, waitFor } from "../../helpers/bridge";

describe("安全：权限与策略开关", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  after(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("agent_enabled 开关可持久化并被状态读取", async () => {
    // 说明：真实 Agent 工具通道（execute_agent_tool）的 agent_enabled 门禁由
    // Rust 单元测试覆盖；E2E 调试桥为了能驱动场景会绕过该门禁，
    // 因此这里只验证开关本身的状态读写，不伪装成门禁验证。
    await bridge("set_settings", { agentEnabled: false });
    const off = await state();
    expect(off.agentEnabled).toBe(false);
    await bridge("set_settings", { agentEnabled: true });
    const on = await state();
    expect(on.agentEnabled).toBe(true);
  });

  it("blocked_hosts 生效：被拦截域名的导航被拒绝", async () => {
    await bridge("set_settings", { blockedHosts: ["blocked.example"] });
    await expect(
      bridge("agent_navigate", { url: "http://blocked.example/" }),
    ).rejects.toThrow(/拦截|策略/);
    await bridge("set_settings", { blockedHosts: [] });
  });

  it("blocked_hosts 不误伤相似前缀域名", async () => {
    await bridge("set_settings", { blockedHosts: ["evil.example"] });
    // evil.example.com 不属于 evil.example：不应被拦截。
    const rejected = await bridge("agent_navigate", { url: "http://evil.example.com/" }).then(
      () => false,
      (error: Error) => /拦截/.test(error.message),
    );
    expect(rejected).toBe(false);
    await bridge("set_settings", { blockedHosts: [] });
  });

  it("协议限制：非 http/https 地址一律拒绝", async () => {
    for (const target of ["file:///etc/passwd", "ftp://example.com/", "javascript:alert(1)"]) {
      await expect(bridge("agent_navigate", { url: target })).rejects.toThrow(
        /仅支持|无法识别|协议|策略/,
      );
    }
  });

  it("凭据内嵌地址被拒绝", async () => {
    await expect(
      bridge("agent_navigate", { url: "http://user:pass@example.com/" }),
    ).rejects.toThrow(/账号密码|策略/);
  });
});
