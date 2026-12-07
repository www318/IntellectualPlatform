// @vitest-environment jsdom
/**
 * app/ui 基础件测试。
 *
 * 覆盖第一批评出的 Button / Input / Select / StateViews / PageHead / Toast：
 * 语义标签、可访问性属性、交互回调与状态渲染。
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Button } from "./Button";
import { Input } from "./Input";
import { PageHead, Toolbar } from "./PageHead";
import { Select } from "./Select";
import { EmptyState, ErrorState, LoadingState } from "./StateViews";
import { Textarea } from "./Textarea";
import { ToastProvider, useToast } from "./Toast";
import { toast as legacyToast } from "../../ui";

afterEach(() => {
  cleanup();
});

describe("Button", () => {
  it("默认是 secondary 且 type 为 button", () => {
    render(<Button>保存</Button>);
    const button = screen.getByRole("button", { name: "保存" });
    expect(button.getAttribute("type")).toBe("button");
    expect(button.className).toContain("btn");
    expect(button.className).not.toContain("primary");
  });

  it("primary / danger 变体映射到既有类名", () => {
    render(
      <>
        <Button variant="primary">主</Button>
        <Button variant="danger">危险</Button>
      </>,
    );
    expect(screen.getByRole("button", { name: "主" }).className).toContain("primary");
    expect(screen.getByRole("button", { name: "危险" }).className).toContain("danger");
  });

  it("loading 时禁用并暴露 aria-busy", () => {
    render(<Button loading>提交</Button>);
    const button = screen.getByRole("button", { name: "提交" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(button.getAttribute("aria-busy")).toBe("true");
  });

  it("iconOnly 不渲染文字但保留可访问名称", () => {
    render(<Button iconOnly aria-label="刷新" />);
    const button = screen.getByRole("button", { name: "刷新" });
    expect(button.textContent).toBe("");
  });

  it("尺寸映射到 .sm / .lg 类名", () => {
    render(
      <>
        <Button size="sm">小</Button>
        <Button size="lg">大</Button>
      </>,
    );
    expect(screen.getByRole("button", { name: "小" }).className).toContain("sm");
    expect(screen.getByRole("button", { name: "大" }).className).toContain("lg");
  });
});

describe("Input", () => {
  it("label 与控件关联", () => {
    render(<Input label="租户" />);
    const input = screen.getByLabelText("租户") as HTMLInputElement;
    expect(input.tagName).toBe("INPUT");
  });

  it("错误态设置 aria-invalid 并通过 describedby 关联", () => {
    render(<Input label="名称" hint="用于显示" error="名称不能为空" />);
    const input = screen.getByLabelText("名称");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const describedBy = input.getAttribute("aria-describedby") ?? "";
    expect(describedBy.split(" ")).toHaveLength(2);
    expect(screen.getByText("名称不能为空")).toBeTruthy();
  });

  it("透传受控属性", () => {
    render(<Input label="端口" type="number" defaultValue={8080} />);
    expect((screen.getByLabelText("端口") as HTMLInputElement).value).toBe("8080");
  });

  it("fieldClassName 应用到包裹层", () => {
    const { container } = render(<Input label="名称" fieldClassName="span-2" />);
    expect(container.querySelector(".ui-field")?.className).toContain("span-2");
  });
});

describe("Select", () => {
  it("渲染选项与占位项", () => {
    render(
      <Select
        label="模型"
        placeholder="请选择"
        options={[
          { value: "a", label: "模型 A" },
          { value: "b", label: "模型 B", disabled: true },
        ]}
      />,
    );
    const select = screen.getByLabelText("模型") as HTMLSelectElement;
    expect(select.options).toHaveLength(3);
    expect(select.options[1].textContent).toBe("模型 A");
    expect(select.options[2].disabled).toBe(true);
  });

  it("支持 children 选项并保留原生写法的动态选项", () => {
    render(
      <Select label="知识库" name="kb" defaultValue="b">
        <option value="a">知识库 A</option>
        <option value="b">知识库 B</option>
      </Select>,
    );
    const select = screen.getByLabelText("知识库") as HTMLSelectElement;
    expect(select.options).toHaveLength(2);
    expect(select.value).toBe("b");
  });
});

describe("Textarea", () => {
  it("label 关联并在错误态暴露 aria-invalid", () => {
    render(<Textarea label="理由" hint="必填" error="理由不能为空" />);
    const textarea = screen.getByLabelText("理由") as HTMLTextAreaElement;
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea.getAttribute("aria-invalid")).toBe("true");
    expect((textarea.getAttribute("aria-describedby") ?? "").split(" ")).toHaveLength(2);
  });
});

describe("StateViews", () => {
  it("EmptyState 渲染标题、描述并触发动作", () => {
    let clicked = 0;
    render(
      <EmptyState
        title="暂无数据"
        description="先创建一个会话"
        action={
          <button type="button" onClick={() => (clicked += 1)}>
            新建
          </button>
        }
      />,
    );
    expect(screen.getByText("暂无数据")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "新建" }));
    expect(clicked).toBe(1);
  });

  it("LoadingState 渲染骨架行并标记 status", () => {
    const { container } = render(<LoadingState label="加载中" rows={3} />);
    expect(container.querySelectorAll(".ui-loading-row")).toHaveLength(3);
    expect(screen.getByRole("status").getAttribute("aria-label")).toBe("加载中");
  });

  it("ErrorState 使用 alert 语义", () => {
    render(<ErrorState message="接口不可用" retry={() => undefined} />);
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByText("接口不可用")).toBeTruthy();
  });
});

describe("PageHead", () => {
  it("渲染标题、描述与操作区", () => {
    render(<PageHead title="变更审查" description="CR-12~CR-17" actions={<Button>新建</Button>} />);
    expect(screen.getByRole("heading", { name: "变更审查" })).toBeTruthy();
    expect(screen.getByText("CR-12~CR-17")).toBeTruthy();
    expect(screen.getByRole("button", { name: "新建" })).toBeTruthy();
  });

  it("Toolbar 左右分区渲染", () => {
    const { container } = render(<Toolbar left={<span>左</span>} right={<span>右</span>} />);
    expect(container.querySelector(".ui-toolbar-left")?.textContent).toBe("左");
    expect(container.querySelector(".ui-toolbar-right")?.textContent).toBe("右");
  });
});

describe("Toast", () => {
  function Harness() {
    const toast = useToast();
    return (
      <>
        <button type="button" onClick={() => toast({ kind: "success", title: "已保存" })}>
          触发
        </button>
        <button type="button" onClick={() => toast({ kind: "error", title: "保存失败" })}>
          触发错误
        </button>
      </>
    );
  }

  it("渲染通知并按类型标注", () => {
    render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "触发" }));
    const item = screen.getByText("已保存").closest(".toast");
    expect(item).toBeTruthy();
    expect(item?.className).toContain("toast ok");
  });

  it("旧 toast 调用转发到 Provider", () => {
    render(
      <ToastProvider>
        <button type="button" onClick={() => legacyToast("旧接口通知", "ok")}>
          旧接口
        </button>
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "旧接口" }));
    const item = screen.getByText("旧接口通知").closest(".toast");
    expect(item?.className).toContain("toast ok");
  });

  it("Provider 挂载前的旧通知不会丢失", () => {
    legacyToast("挂载前通知", "warn");
    render(<ToastProvider />);
    const item = screen.getByText("挂载前通知").closest(".toast");
    expect(item?.className).toContain("toast warn");
  });

  it("错误通知使用 alert 语义", () => {
    render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "触发错误" }));
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it("会话清除时清空常驻通知", async () => {
    render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "触发错误" }));
    expect(screen.getByText("保存失败")).toBeTruthy();

    window.dispatchEvent(new Event("ipx:session-cleared"));
    await waitFor(() => expect(screen.queryByText("保存失败")).toBeNull());
  });
});
