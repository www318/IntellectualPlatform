import { useCallback, useEffect, useMemo, useState } from "react";

import type { DataTablePagination } from "./DataTable";

export interface LocalPagination<T> {
  /** 当前页的行数据。 */
  rows: T[];
  /** 交给 DataTable 或 TablePager 的分页参数。 */
  pagination: DataTablePagination;
  /** 筛选条件变化后回到第一页。 */
  reset: () => void;
}

/**
 * 本地分页：数据已全部在前端时，按页切片。
 *
 * 不改变数据请求方式，也不引入全局状态；筛选后由调用方按需 reset。
 */
export function useLocalPagination<T>(rows: T[], pageSize = 20): LocalPagination<T> {
  const [page, setPage] = useState(1);
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);

  useEffect(() => {
    if (page !== safePage) setPage(safePage);
  }, [page, safePage]);

  const reset = useCallback(() => setPage(1), []);

  const pageRows = useMemo(
    () => rows.slice((safePage - 1) * pageSize, safePage * pageSize),
    [rows, safePage, pageSize],
  );

  return {
    rows: pageRows,
    pagination: {
      page: safePage,
      pageSize,
      total: rows.length,
      onPageChange: setPage,
    },
    reset,
  };
}
