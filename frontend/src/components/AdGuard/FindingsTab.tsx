import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { Globe, Send } from "lucide-react"
import { type ReactNode, useState } from "react"

import { type FindingListItem, FindingsService } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { EmptyState } from "./EmptyState"
import { FindingDetailSheet } from "./FindingDetail"
import {
  AD_TYPE_LABELS,
  FINDING_STATUS_LABELS,
  findingStatusVariant,
  formatDate,
  formatPercent,
  hostOf,
  SEVERITY_LABELS,
  severityVariant,
} from "./format"
import { type Column, PAGE_SIZES, Pager, ServerTable } from "./ServerTable"

const ALL = "all"

type Filters = { ruleCode: string; status: string; adType: string }

function makeColumns(open: (id: string) => void): Column<FindingListItem>[] {
  return [
    {
      header: "Правило",
      cell: (f) => (
        <button
          type="button"
          className="text-left hover:underline"
          onClick={() => open(f.id)}
        >
          <div className="font-mono font-semibold">{f.rule_code}</div>
          {f.rule_title && (
            <div className="max-w-56 whitespace-normal text-xs text-muted-foreground line-clamp-2">
              {f.rule_title}
            </div>
          )}
        </button>
      ),
    },
    {
      header: "Статус",
      cell: (f) => (
        <div className="flex flex-col items-start gap-1">
          <Badge variant={findingStatusVariant(f.status)}>
            {FINDING_STATUS_LABELS[f.status] ?? f.status}
          </Badge>
          {f.severity && (
            <Badge variant={severityVariant(f.severity)}>
              важность: {SEVERITY_LABELS[f.severity] ?? f.severity}
            </Badge>
          )}
        </div>
      ),
    },
    {
      header: "Источник",
      cell: (f) => {
        const site = f.source_kind === "url"
        const Icon = site ? Globe : Send
        return (
          <div className="flex max-w-48 flex-col gap-0.5">
            <span
              className="flex items-center gap-1.5 font-medium"
              title={f.channel}
            >
              <Icon className="size-3.5 shrink-0 text-muted-foreground" />
              <span className="truncate">
                {site ? hostOf(f.channel) : `@${f.channel}`}
              </span>
            </span>
            <span className="text-xs text-muted-foreground">
              {formatDate(f.published_at ?? f.created_at)}
            </span>
            <span className="text-xs text-muted-foreground">
              {f.ad_type ? (AD_TYPE_LABELS[f.ad_type] ?? f.ad_type) : ""}
              {f.placements_count > 1 && ` · ${f.placements_count} размещ.`}
            </span>
          </div>
        )
      },
    },
    {
      header: "Цитата",
      cell: (f) => (
        <button
          type="button"
          className="max-w-md whitespace-normal text-left text-sm line-clamp-3 hover:underline"
          onClick={() => open(f.id)}
          title={f.explanation}
        >
          «{f.quote}»
        </button>
      ),
    },
    {
      header: "Уверенность",
      cell: (f) => (
        <span className="tabular-nums">{formatPercent(f.confidence)}</span>
      ),
    },
    {
      header: " ",
      cell: (f) => (
        <Button size="sm" variant="outline" onClick={() => open(f.id)}>
          Подробнее
        </Button>
      ),
    },
  ]
}

function FilterSelect({
  label,
  allLabel,
  value,
  onChange,
  options,
  className = "w-56",
}: {
  label: string
  allLabel: string
  value: string
  onChange: (value: string) => void
  options: [string, ReactNode][]
  className?: string
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className={className} aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{allLabel}</SelectItem>
        {options.map(([v, text]) => (
          <SelectItem key={v} value={v}>
            {text}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

export function FindingsTab() {
  const [filters, setFilters] = useState<Filters>({
    ruleCode: ALL,
    status: ALL,
    adType: ALL,
  })
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(PAGE_SIZES[1])
  const [openId, setOpenId] = useState<string | null>(null)

  const rules = useQuery({
    queryKey: ["findings", "rules"],
    queryFn: async () => (await FindingsService.listRules()).data,
  })
  const list = useQuery({
    queryKey: ["findings", "list", filters, page, pageSize],
    queryFn: async () =>
      (
        await FindingsService.listFindings({
          query: {
            rule_code: filters.ruleCode === ALL ? null : filters.ruleCode,
            status: filters.status === ALL ? null : filters.status,
            ad_type: filters.adType === ALL ? null : filters.adType,
            limit: pageSize,
            offset: page * pageSize,
          },
        })
      ).data,
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  })

  const setFilter = (patch: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...patch }))
    setPage(0)
  }
  const total = list.data?.count ?? 0
  const columns = makeColumns(setOpenId)

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-3">
        {rules.isLoading ? (
          <Skeleton className="h-9 w-80" />
        ) : (
          <FilterSelect
            label="Правило"
            allLabel="Все правила"
            className="w-80"
            value={filters.ruleCode}
            onChange={(ruleCode) => setFilter({ ruleCode })}
            options={(rules.data ?? []).map((r) => [
              r.code,
              `${r.code} — ${r.title} (${r.findings})`,
            ])}
          />
        )}
        <FilterSelect
          label="Статус находки"
          allLabel="Все статусы"
          value={filters.status}
          onChange={(status) => setFilter({ status })}
          options={Object.entries(FINDING_STATUS_LABELS)}
        />
        <FilterSelect
          label="Тип рекламы"
          allLabel="Все типы рекламы"
          value={filters.adType}
          onChange={(adType) => setFilter({ adType })}
          options={Object.entries(AD_TYPE_LABELS)}
        />
      </div>

      {list.isLoading ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : !list.data?.data.length ? (
        <EmptyState
          title="Находок нет"
          text="Измените фильтры или дождитесь, пока движок правил проверит новые посты."
        />
      ) : (
        <div className="flex flex-col gap-4">
          <ServerTable
            columns={columns}
            rows={list.data.data}
            rowKey={(f) => f.id}
            stale={list.isPlaceholderData}
          />
          <Pager
            page={page}
            pages={Math.ceil(total / pageSize)}
            total={total}
            pageSize={pageSize}
            shown={list.data.data.length}
            onPage={setPage}
            onPageSize={(size) => {
              setPageSize(size)
              setPage(0)
            }}
          />
        </div>
      )}
      <FindingDetailSheet findingId={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}
