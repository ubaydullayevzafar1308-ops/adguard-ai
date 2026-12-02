import {
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
} from "lucide-react"
import type { ReactNode } from "react"

import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

export const PAGE_SIZES = [25, 50, 100]

export type Column<T> = { header: string; cell: (row: T) => ReactNode }

/** Plain table for rows that are already one server page. */
export function ServerTable<T>({
  columns,
  rows,
  rowKey,
  stale = false,
}: {
  columns: Column<T>[]
  rows: T[]
  rowKey: (row: T) => string
  stale?: boolean
}) {
  return (
    <Table className={stale ? "opacity-60" : undefined}>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          {columns.map((c) => (
            <TableHead key={c.header}>{c.header}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={rowKey(row)}>
            {columns.map((c) => (
              <TableCell key={c.header}>{c.cell(row)}</TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

export function Pager({
  page,
  pages,
  total,
  pageSize,
  shown,
  onPage,
  onPageSize,
}: {
  page: number
  pages: number
  total: number
  pageSize: number
  shown: number
  onPage: (page: number) => void
  onPageSize: (size: number) => void
}) {
  const from = total === 0 ? 0 : page * pageSize + 1
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex items-center gap-4 text-sm text-muted-foreground">
        <span>
          {from}–{page * pageSize + shown} из{" "}
          <span className="font-medium text-foreground">{total}</span>
        </span>
        <Select
          value={String(pageSize)}
          onValueChange={(v) => onPageSize(Number(v))}
        >
          <SelectTrigger className="h-8 w-20" aria-label="Строк на странице">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {PAGE_SIZES.map((n) => (
              <SelectItem key={n} value={String(n)}>
                {n}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex items-center gap-1">
        <span className="mr-2 text-sm text-muted-foreground">
          Страница {page + 1} из {Math.max(pages, 1)}
        </span>
        <Button
          variant="outline"
          size="icon"
          className="size-8"
          onClick={() => onPage(0)}
          disabled={page === 0}
          aria-label="Первая страница"
        >
          <ChevronsLeft className="size-4" />
        </Button>
        <Button
          variant="outline"
          size="icon"
          className="size-8"
          onClick={() => onPage(page - 1)}
          disabled={page === 0}
          aria-label="Предыдущая страница"
        >
          <ChevronLeft className="size-4" />
        </Button>
        <Button
          variant="outline"
          size="icon"
          className="size-8"
          onClick={() => onPage(page + 1)}
          disabled={page + 1 >= pages}
          aria-label="Следующая страница"
        >
          <ChevronRight className="size-4" />
        </Button>
        <Button
          variant="outline"
          size="icon"
          className="size-8"
          onClick={() => onPage(pages - 1)}
          disabled={page + 1 >= pages}
          aria-label="Последняя страница"
        >
          <ChevronsRight className="size-4" />
        </Button>
      </div>
    </div>
  )
}
