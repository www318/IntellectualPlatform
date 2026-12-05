import { useMemo, useState, type ReactNode } from "react";

import { Button } from "./Button";
import { cn } from "./primitives";
import { EmptyState, ErrorState, LoadingState } from "./StateViews";

export interface DataTableColumn<T> {
  key: string;
  header: ReactNode;
  align?: "left" | "right" | "center";
  width?: number | string;
  sortable?: boolean;
  /** 排序取值；缺省时该列不可排序。 */
  sortValue?: (row: T) => string | number;
  /** 渲染单元格；第三个参数是列序号，便于动态列渲染。 */
  render?: (row: T, index: number, columnIndex: number) => ReactNode;
  /** 单元格附加类名（例如操作列的 ep-actions-cell）。 */
  cellClassName?: string;
}

export interface DataTableSort {
  key: string;
  direction: "asc" | "desc";
}

export interface DataTablePagination {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  loading?: boolean;
  error?: string | null;
  empty?: ReactNode;
  emptyTitle?: string;
  /** 内置空状态的说明与下一步动作；传入 empty 时忽略。 */
  emptyDescription?: string;
  emptyAction?: ReactNode;
  loadingLabel?: string;
  onRowClick?: (row: T) => void;
  /** 给数据行追加类名（例如选中态）；与行点击态类名合并。 */
  rowClassName?: (row: T, index: number) => string | undefined;
  /** 受控排序；不传则使用内部状态。 */
  sort?: DataTableSort | null;
  defaultSort?: DataTableSort | null;
  onSortChange?: (sort: DataTableSort) => void;
  /** 分页接口：组件只负责呈现与回调，不做任何数据请求。 */
  pagination?: DataTablePagination;
  density?: "compact" | "normal";
  /** 固定列宽布局：长文本按列宽截断，不再把表格撑宽。 */
  fixedLayout?: boolean;
}

/**
 * 统一表格：列定义、行数据、排序、空/加载/错误态与分页接口。
 *
 * 只做呈现与交互，不引入第二套数据请求系统——数据由调用方提供。
 * 复用既有 .ep-table 样式，避免再造一套视觉语言。
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  loading = false,
  error = null,
  empty,
  emptyTitle = "暂无数据",
  emptyDescription,
  emptyAction,
  loadingLabel = "加载中",
  onRowClick,
  rowClassName,
  sort,
  defaultSort = null,
  onSortChange,
  pagination,
  density = "normal",
  fixedLayout = false,
}: DataTableProps<T>) {
  const [internalSort, setInternalSort] = useState<DataTableSort | null>(defaultSort);
  const activeSort = sort === undefined ? internalSort : sort;

  const sortedRows = useMemo(() => {
    if (!activeSort) return rows;
    const column = columns.find((item) => item.key === activeSort.key);
    if (!column?.sortValue) return rows;
    const factor = activeSort.direction === "asc" ? 1 : -1;
    return [...rows].sort((left, right) => {
      const a = column.sortValue!(left);
      const b = column.sortValue!(right);
      if (a === b) return 0;
      return (a < b ? -1 : 1) * factor;
    });
  }, [rows, columns, activeSort]);

  const toggleSort = (column: DataTableColumn<T>) => {
    if (!column.sortable || !column.sortValue) return;
    const next: DataTableSort =
      activeSort && activeSort.key === column.key
        ? { key: column.key, direction: activeSort.direction === "asc" ? "desc" : "asc" }
        : { key: column.key, direction: "asc" };
    if (sort === undefined) setInternalSort(next);
    onSortChange?.(next);
  };

  return (
    <div className="ui-table">
      <div className="ep-table-wrap">
        <table className={cn("ep-table", density === "compact" ? "ui-table-compact" : null, fixedLayout ? "ui-table-fixed" : null)}>
          <thead>
            <tr>
              {columns.map((column) => {
                const sorted = activeSort?.key === column.key;
                const canSort = Boolean(column.sortable && column.sortValue);
                return (
                  <th
                    key={column.key}
                    scope="col"
                    style={column.width ? { width: column.width } : undefined}
                    aria-sort={
                      canSort
                        ? sorted
                          ? activeSort.direction === "asc"
                            ? "ascending"
                            : "descending"
                          : "none"
                        : undefined
                    }
                  >
                    {canSort ? (
                      <button
                        type="button"
                        className="ui-table-sort"
                        onClick={() => toggleSort(column)}
                        aria-label={`按${typeof column.header === "string" ? column.header : column.key}排序`}
                      >
                        {column.header}
                        <span className="ui-table-sort-mark" aria-hidden="true">
                          {sorted ? (activeSort.direction === "asc" ? "↑" : "↓") : "↕"}
                        </span>
                      </button>
                    ) : (
                      column.header
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {sortedRows.map((row, index) => (
              <tr
                key={rowKey(row, index)}
                className={cn(rowClassName?.(row, index), onRowClick ? "ui-table-row-clickable" : null)}
                tabIndex={onRowClick ? 0 : undefined}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={
                  onRowClick
                    ? (event) => {
                        if (event.key !== "Enter" && event.key !== " ") return;
                        event.preventDefault();
                        onRowClick(row);
                      }
                    : undefined
                }
              >
                {columns.map((column, columnIndex) => (
                  <td
                    key={column.key}
                    className={column.cellClassName}
                    style={column.align ? { textAlign: column.align } : undefined}
                  >
                    {column.render ? column.render(row, index, columnIndex) : String(column.sortValue?.(row) ?? "")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {loading ? <LoadingState label={loadingLabel} rows={3} /> : null}
      {!loading && error ? <ErrorState message={error} /> : null}
      {!loading && !error && sortedRows.length === 0 ? (
        empty ?? (
          <EmptyState title={emptyTitle} description={emptyDescription} action={emptyAction} />
        )
      ) : null}

      {pagination ? <TablePager pagination={pagination} /> : null}
    </div>
  );
}

/**
 * 分页条：表格与列表页共用，只负责展示与回调。
 *
 * 列表页没有表格语义时直接复用它，避免再写一套「上一页/下一页」。
 */
export function TablePager({ pagination }: { pagination: DataTablePagination }) {
  const totalPages = Math.max(1, Math.ceil(pagination.total / pagination.pageSize));
  return (
    <div className="ui-table-pager">
      <span className="ui-hint">
        共 {pagination.total} 条 · 第 {pagination.page}/{totalPages} 页
      </span>
      <span className="ui-table-pager-actions">
        <Button
          size="sm"
          disabled={pagination.page <= 1}
          onClick={() => pagination.onPageChange(pagination.page - 1)}
        >
          上一页
        </Button>
        <Button
          size="sm"
          disabled={pagination.page >= totalPages}
          onClick={() => pagination.onPageChange(pagination.page + 1)}
        >
          下一页
        </Button>
      </span>
    </div>
  );
}
