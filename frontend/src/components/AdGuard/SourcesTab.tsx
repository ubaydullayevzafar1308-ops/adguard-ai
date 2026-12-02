import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { Globe, Send } from "lucide-react"
import { useState } from "react"

import { CrawlService, type FrontierOut } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { EmptyState } from "./EmptyState"
import {
  formatDate,
  isUrl,
  KIND_LABELS,
  originLabel,
  STATUS_LABELS,
  sourceName,
  statusVariant,
} from "./format"
import { type Column, PAGE_SIZES, Pager, ServerTable } from "./ServerTable"

const ALL = "all"

type Filters = { status: string; kind: string }

function toQuery({ status, kind }: Filters) {
  return {
    status: status === ALL ? null : status,
    kind: kind === ALL ? null : kind,
  }
}

function sourceHref(f: FrontierOut): string {
  if (f.kind === "tg_channel") return `https://t.me/s/${f.target}`
  return isUrl(f.target) ? f.target : `https://${f.target}`
}

const columns: Column<FrontierOut>[] = [
  {
    header: "Имя",
    cell: (f) => {
      const Icon = f.kind === "tg_channel" ? Send : Globe
      return (
        <a
          href={sourceHref(f)}
          target="_blank"
          rel="noreferrer"
          className="flex max-w-xs items-center gap-2 font-medium hover:underline"
          title={f.target}
        >
          <Icon className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate">{sourceName(f.target)}</span>
        </a>
      )
    },
  },
  { header: "Глубина", cell: (f) => f.depth },
  {
    header: "Откуда найден",
    cell: ({ source, discovered_from }) => (
      <div className="flex max-w-52 flex-col">
        <span
          className="truncate text-sm text-muted-foreground"
          title={originLabel(source)}
        >
          {originLabel(source)}
        </span>
        {discovered_from && (
          <span className="truncate text-sm" title={discovered_from}>
            ← {sourceName(discovered_from)}
          </span>
        )}
      </div>
    ),
  },
  {
    header: "Hits / misses",
    cell: (f) => (
      <span className="tabular-nums">
        <span className="font-semibold">{f.hits}</span>
        <span className="text-muted-foreground"> / {f.misses}</span>
        {f.errors > 0 && (
          <span className="text-destructive"> · ошибок {f.errors}</span>
        )}
      </span>
    ),
  },
  {
    header: "Статус",
    cell: (f) => (
      <Badge variant={statusVariant(f.status)}>
        {STATUS_LABELS[f.status] ?? f.status}
      </Badge>
    ),
  },
  {
    header: "След. обход",
    cell: (f) => (
      <span className="whitespace-nowrap text-muted-foreground">
        {formatDate(f.next_fetch_at)}
      </span>
    ),
  },
]

export function SourcesTab() {
  const [filters, setFilters] = useState<Filters>({ status: ALL, kind: ALL })
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(PAGE_SIZES[1])
  const query = toQuery(filters)

  const count = useQuery({
    queryKey: ["crawl", "frontier", "count", filters],
    queryFn: async () => (await CrawlService.countFrontier({ query })).data,
    refetchInterval: 60_000,
  })
  const rows = useQuery({
    queryKey: ["crawl", "frontier", "page", filters, page, pageSize],
    queryFn: async () =>
      (
        await CrawlService.listFrontier({
          query: { ...query, limit: pageSize, offset: page * pageSize },
        })
      ).data,
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  })

  const total = count.data ?? 0
  const pages = Math.ceil(total / pageSize)
  const setFilter = (patch: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...patch }))
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-3">
        <Select
          value={filters.kind}
          onValueChange={(kind) => setFilter({ kind })}
        >
          <SelectTrigger className="w-56" aria-label="Тип источника">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Все типы</SelectItem>
            {Object.entries(KIND_LABELS).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={filters.status}
          onValueChange={(status) => setFilter({ status })}
        >
          <SelectTrigger className="w-56" aria-label="Статус">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Все статусы</SelectItem>
            {Object.entries(STATUS_LABELS).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {rows.isLoading ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : !rows.data?.length ? (
        <EmptyState
          title="Источников нет"
          text="Измените фильтры или добавьте каналы на вкладке «Добавить каналы»."
        />
      ) : (
        <div className="flex flex-col gap-4">
          <ServerTable
            columns={columns}
            rows={rows.data}
            rowKey={(f) => f.id}
            stale={rows.isPlaceholderData}
          />
          <Pager
            page={page}
            pages={pages}
            total={total}
            pageSize={pageSize}
            shown={rows.data.length}
            onPage={setPage}
            onPageSize={(size) => {
              setPageSize(size)
              setPage(0)
            }}
          />
        </div>
      )}
    </div>
  )
}
