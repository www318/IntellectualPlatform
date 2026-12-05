// @vitest-environment jsdom
/**
 * DataTable 测试：列与行渲染、排序、空/加载/错误态、分页回调、行点击。
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DataTable, type DataTableColumn } from "./DataTable";

interface Row {
  id: string;
  name: string;
  score: number;
}

const rows: Row[] = [
  { id: "a", name: "甲", score: 30 },
  { id: "b", name: "乙", score: 10 },
  { id: "c", name: "丙", score: 20 },
];

const columns: DataTableColumn<Row>[] = [
  { key: "name", header: "名称", sortable: true, sortValue: (row) => row.name },
  { key: "score", header: "分数", sortable: true, sortValue: (row) => row.score },
];

afterEach(cleanup);

describe("DataTable", () => {
  it("渲染表头与行", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} />);
    expect(screen.getByRole("columnheader", { name: /名称/ })).toBeTruthy();
    expect(screen.getAllByRole("row")).toHaveLength(rows.length + 1);
    expect(screen.getByText("甲")).toBeTruthy();
  });

  it("点击表头切换排序并回调", () => {
    const onSortChange = vi.fn();
    render(
      <DataTable columns={columns} rows={rows} rowKey={(row) => row.id} onSortChange={onSortChange} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "按分数排序" }));
    expect(onSortChange).toHaveBeenCalledWith({ key: "score", direction: "asc" });
  });

  it("受控排序时按传入顺序渲染", () => {
    render(
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        sort={{ key: "score", direction: "desc" }}
      />,
    );
    const body = screen.getAllByRole("row");
    expect(body[1].textContent).toContain("甲");
  });

  it("空数据显示空状态", () => {
    render(<DataTable columns={columns} rows={[]} rowKey={(row) => row.id} emptyTitle="没有记录" />);
    expect(screen.getByText("没有记录")).toBeTruthy();
  });

  it("加载态与错误态优先于数据", () => {
    const { rerender } = render(
      <DataTable columns={columns} rows={rows} rowKey={(row) => row.id} loading loadingLabel="加载中" />,
    );
    expect(screen.getByRole("status")).toBeTruthy();
    rerender(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} error="接口不可用" />);
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByText("接口不可用")).toBeTruthy();
  });

  it("分页按钮回调页码", () => {
    const onPageChange = vi.fn();
    render(
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        pagination={{ page: 2, pageSize: 2, total: 6, onPageChange }}
      />,
    );
    expect(screen.getByText(/共 6 条/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(onPageChange).toHaveBeenCalledWith(3);
  });

  it("行类名按行数据渲染", () => {
    render(
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        rowClassName={(row) => (row.id === "b" ? "is-active" : undefined)}
      />,
    );
    const body = screen.getAllByRole("row");
    expect(body[2].className).toBe("is-active");
    expect(body[1].className).toBe("");
  });

  it("固定列宽布局附加 ui-table-fixed", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} fixedLayout />);
    expect(screen.getByRole("table").className).toContain("ui-table-fixed");
  });

  it("行点击回调整行数据", () => {
    const onRowClick = vi.fn();
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} onRowClick={onRowClick} />);
    fireEvent.click(screen.getByText("乙"));
    expect(onRowClick).toHaveBeenCalledWith(rows[1]);
  });

  it("空格键与 Enter 都能打开可点击行", () => {
    const onRowClick = vi.fn();
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} onRowClick={onRowClick} />);
    const body = screen.getAllByRole("row");
    fireEvent.keyDown(body[1], { key: " " });
    fireEvent.keyDown(body[1], { key: "Enter" });
    expect(onRowClick).toHaveBeenCalledTimes(2);
  });

  it("空状态支持描述与下一步动作", () => {
    render(
      <DataTable
        columns={columns}
        rows={[]}
        rowKey={(row) => row.id}
        emptyTitle="还没有项目"
        emptyDescription="创建项目后在这里跟进"
        emptyAction={<button type="button">新建项目</button>}
      />,
    );
    expect(screen.getByText("创建项目后在这里跟进")).toBeTruthy();
    expect(screen.getByRole("button", { name: "新建项目" })).toBeTruthy();
  });

  it("未激活的可排序列标记 aria-sort=none", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} />);
    const headers = screen.getAllByRole("columnheader");
    expect(headers[0].getAttribute("scope")).toBe("col");
    expect(headers[0].getAttribute("aria-sort")).toBe("none");
  });
});
