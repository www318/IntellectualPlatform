import { describe, expect, it } from "vitest";

import { explicitModelProfileId } from "./chat-panel-utils";

const profiles = [
  { id: "enabled-profile", enabled: true },
  { id: "disabled-profile", enabled: false },
];

describe("explicitModelProfileId", () => {
  it("自动路由关闭时才把仍存在且启用的 Profile 作为显式模型发送", () => {
    expect(explicitModelProfileId(false, "enabled-profile", profiles)).toBe("enabled-profile");
  });

  it("自动路由打开或未选择模型时交给服务端决定", () => {
    expect(explicitModelProfileId(true, "enabled-profile", profiles)).toBeNull();
    expect(explicitModelProfileId(false, "", profiles)).toBeNull();
  });

  it("localStorage 遗留的失效 Profile id 不再作为显式模型发送", () => {
    expect(explicitModelProfileId(false, "deleted-profile", profiles)).toBeNull();
  });

  it("已停用的 Profile 不发送，回退到自动路由", () => {
    expect(explicitModelProfileId(false, "disabled-profile", profiles)).toBeNull();
  });

  it("模型目录还没加载完时不把已保存的 id 发给服务端", () => {
    expect(explicitModelProfileId(false, "enabled-profile", [])).toBeNull();
  });
});
