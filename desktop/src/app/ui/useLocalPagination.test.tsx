// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useLocalPagination } from "./useLocalPagination";

const rows = Array.from({ length: 45 }, (_, index) => index + 1);

describe("useLocalPagination", () => {
  it("按页切片并暴露总条数", () => {
    const { result } = renderHook(() => useLocalPagination(rows, 20));
    expect(result.current.rows).toEqual(rows.slice(0, 20));
    expect(result.current.pagination).toMatchObject({ page: 1, pageSize: 20, total: 45 });
  });

  it("翻页到末页后不再前进", () => {
    const { result } = renderHook(() => useLocalPagination(rows, 20));
    act(() => result.current.pagination.onPageChange(2));
    expect(result.current.rows).toEqual(rows.slice(20, 40));
    act(() => result.current.pagination.onPageChange(3));
    expect(result.current.rows).toEqual(rows.slice(40));
    expect(result.current.pagination.page).toBe(3);
  });

  it("reset 回到第一页", () => {
    const { result } = renderHook(() => useLocalPagination(rows, 20));
    act(() => result.current.pagination.onPageChange(2));
    act(() => result.current.reset());
    expect(result.current.pagination.page).toBe(1);
    expect(result.current.rows[0]).toBe(1);
  });

  it("数据变少时把页码收敛到最后一页", () => {
    const { result, rerender } = renderHook(({ data }) => useLocalPagination(data, 20), {
      initialProps: { data: rows },
    });
    act(() => result.current.pagination.onPageChange(3));
    rerender({ data: rows.slice(0, 10) });
    expect(result.current.pagination.page).toBe(1);
    expect(result.current.rows).toHaveLength(10);
  });
});
