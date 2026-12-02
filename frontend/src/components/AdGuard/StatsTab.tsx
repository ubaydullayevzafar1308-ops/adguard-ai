import { useSuspenseQuery } from "@tanstack/react-query"

import { CrawlService } from "@/client"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import {
  AD_TYPE_LABELS,
  EVIDENCE_KIND_LABELS,
  formatPercent,
  KIND_LABELS,
  ORIGIN_LABELS,
  STATUS_LABELS,
} from "./format"

export const statsQuery = {
  queryKey: ["crawl", "stats"],
  queryFn: async () => (await CrawlService.stats()).data,
  refetchInterval: 30_000,
}

function Breakdown({
  title,
  counts,
  labels,
}: {
  title: string
  counts: Record<string, number>
  labels: Record<string, string>
}) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1])
  const total = entries.reduce((sum, [, n]) => sum + n, 0)
  return (
    <Card className="gap-2">
      <CardHeader>
        <CardTitle className="text-sm font-medium text-muted-foreground">
          {title}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {entries.length === 0 && (
          <span className="text-sm text-muted-foreground">нет данных</span>
        )}
        {entries.map(([key, n]) => (
          <div key={key} className="flex flex-col gap-1">
            <div className="flex justify-between text-sm">
              <span>{labels[key] ?? key}</span>
              <span className="font-semibold tabular-nums">{n}</span>
            </div>
            <div className="h-1.5 rounded-full bg-muted">
              <div
                className="h-1.5 rounded-full bg-primary"
                style={{ width: `${total ? (n / total) * 100 : 0}%` }}
              />
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  )
}

function Stat({
  label,
  value,
  hint,
}: {
  label: string
  value: string | number
  hint?: string
}) {
  return (
    <Card className="gap-2">
      <CardHeader>
        <CardTitle className="text-sm font-medium text-muted-foreground">
          {label}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold tabular-nums">{value}</div>
        {hint && <p className="text-xs text-muted-foreground mt-1">{hint}</p>}
      </CardContent>
    </Card>
  )
}

export function StatsTab() {
  const { data: s } = useSuspenseQuery(statsQuery)
  const statuses = Object.entries(s.sources_by_status)

  return (
    <div className="flex flex-col gap-4">
      <Card className="border-primary/50">
        <CardHeader>
          <CardTitle className="text-sm font-medium text-muted-foreground">
            Доля рекламы из источников, найденных системой
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div
            className="text-5xl font-bold tabular-nums"
            data-testid="discovered-share"
          >
            {formatPercent(s.ads_share_from_discovered)}
          </div>
          <p className="text-sm text-muted-foreground mt-2">
            {s.ads_from_discovered} из {s.ads} рекламных постов найдены в
            источниках, найденных системой (Telegram, сайты, поиск), а не в
            сидах
          </p>
        </CardContent>
      </Card>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <Stat label="Источников всего" value={s.sources_total} />
        <Stat
          label="Найдено системой"
          value={s.sources_discovered}
          hint="Telegram, сайты, поиск — всё, кроме сидов"
        />
        <Stat
          label="Обойдено"
          value={s.crawled}
          hint={`ещё в очереди: ${s.queued}`}
        />
        <Stat label="Наблюдений (постов и страниц)" value={s.observations} />
        <Stat
          label="Реклама"
          value={s.ads}
          hint={
            s.observations
              ? `${formatPercent(s.ads / s.observations)} от всех наблюдений`
              : undefined
          }
        />
        <Stat
          label="Находок (нарушений)"
          value={s.findings_total}
          hint="после склейки одинаковых"
        />
        <Stat label="Уникальных сайтов" value={s.unique_domains} />
        <Stat label="Telegram-каналов" value={s.unique_channels} />
        <Stat label="Доменов рекламодателей" value={s.domains} />
        <Stat
          label="Реклама со скриншотом"
          value={s.ads_with_screenshot}
          hint={
            s.ads
              ? `${formatPercent(s.ads_with_screenshot / s.ads)} рекламы`
              : undefined
          }
        />
      </div>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Breakdown
          title="Реклама по типу"
          counts={s.ads_by_type}
          labels={AD_TYPE_LABELS}
        />
        <Breakdown
          title="Находки по правилам"
          counts={s.findings_by_rule}
          labels={{}}
        />
        <Breakdown
          title="Источники по типу"
          counts={s.sources_by_kind}
          labels={KIND_LABELS}
        />
        <Breakdown
          title="Откуда взялись источники"
          counts={s.sources_by_origin}
          labels={ORIGIN_LABELS}
        />
        <Breakdown
          title="Источники по статусу"
          counts={statuses.length ? s.sources_by_status : {}}
          labels={STATUS_LABELS}
        />
        <Breakdown
          title="Доказательства по типу"
          counts={s.evidence_by_kind}
          labels={EVIDENCE_KIND_LABELS}
        />
      </div>
    </div>
  )
}

export function StatsSkeleton() {
  return (
    <div className="flex flex-col gap-4">
      <Skeleton className="h-36 w-full" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {Array.from({ length: 10 }, (_, i) => (
          <Skeleton key={i} className="h-24" />
        ))}
      </div>
      <div className="grid gap-4 md:grid-cols-3">
        {Array.from({ length: 3 }, (_, i) => (
          <Skeleton key={i} className="h-40" />
        ))}
      </div>
    </div>
  )
}
