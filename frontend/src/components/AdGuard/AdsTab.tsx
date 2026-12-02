import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { Camera, ExternalLink, Globe, Send } from "lucide-react"
import { useState } from "react"

import { CrawlService, type ObservationOut } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { EmptyState } from "./EmptyState"
import { isMedia, MEDIA_TITLES, MediaEvidence } from "./EvidenceMedia"
import { AD_TYPE_LABELS, formatDate } from "./format"
import { type Column, PAGE_SIZES, Pager, ServerTable } from "./ServerTable"

const ALL = "all"

function sourceLabel(o: ObservationOut): string {
  return o.source_kind === "url" ? o.channel : `@${o.channel}`
}

/** Screenshot first, then Telegram media. */
function mediaOf(o: ObservationOut) {
  return o.evidence
    .filter((e) => isMedia(e.kind))
    .sort(
      (a, b) =>
        Number(b.kind === "screenshot") - Number(a.kind === "screenshot"),
    )
}

function MediaDialog({
  observation: o,
  onClose,
}: {
  observation: ObservationOut | null
  onClose: () => void
}) {
  return (
    <Dialog open={o !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
        {o && (
          <>
            <DialogHeader>
              <DialogTitle>{sourceLabel(o)}</DialogTitle>
              <DialogDescription>
                {formatDate(o.published_at ?? o.fetched_at)} ·{" "}
                <a
                  href={o.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-primary hover:underline"
                >
                  открыть оригинал <ExternalLink className="size-3" />
                </a>
              </DialogDescription>
            </DialogHeader>
            <div className="flex flex-col gap-4">
              {mediaOf(o).map((e) => (
                <MediaEvidence
                  key={e.id}
                  evidenceId={e.id}
                  kind={e.kind}
                  caption={`${MEDIA_TITLES[e.kind] ?? e.kind} · sha256 ${e.sha256.slice(0, 16)}…`}
                  load={async () =>
                    (
                      await CrawlService.observationEvidence({
                        path: { observation_id: o.id, evidence_id: e.id },
                      })
                    ).data as Blob
                  }
                />
              ))}
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

const columns = (
  onMedia: (o: ObservationOut) => void,
): Column<ObservationOut>[] => [
  {
    header: "Источник",
    cell: (o) => {
      const site = o.source_kind === "url"
      const Icon = site ? Globe : Send
      return (
        <span
          className="flex max-w-48 items-center gap-2 font-medium"
          title={o.channel}
        >
          <Icon className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate">{sourceLabel(o)}</span>
        </span>
      )
    },
  },
  {
    header: "Дата",
    cell: (o) => (
      <span className="whitespace-nowrap text-muted-foreground">
        {formatDate(o.published_at ?? o.fetched_at)}
      </span>
    ),
  },
  {
    header: "Тип",
    cell: (o) =>
      o.ad_type ? (
        <Badge variant="secondary">
          {AD_TYPE_LABELS[o.ad_type] ?? o.ad_type}
        </Badge>
      ) : (
        <span className="text-muted-foreground">—</span>
      ),
  },
  {
    header: "Текст",
    cell: (o) => (
      <p
        className="max-w-md whitespace-pre-line line-clamp-4 text-sm [overflow-wrap:anywhere]"
        title={o.text}
      >
        {o.text}
      </p>
    ),
  },
  {
    header: "Найденные слова",
    cell: (o) => (
      <div className="flex max-w-48 flex-wrap gap-1">
        {o.sphere && <Badge>{o.sphere}</Badge>}
        {o.matched.map((m) => (
          <Badge
            key={m}
            variant="outline"
            className="block max-w-full truncate"
            title={m}
          >
            {m}
          </Badge>
        ))}
      </div>
    ),
  },
  {
    header: "Пост",
    cell: (o) => {
      const media = mediaOf(o)
      const shot = media[0]?.kind === "screenshot"
      return (
        <div className="flex flex-col items-start gap-1.5">
          <a
            href={o.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 whitespace-nowrap text-primary hover:underline"
          >
            открыть <ExternalLink className="size-3" />
          </a>
          {media.length > 0 && (
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2"
              onClick={() => onMedia(o)}
              title={shot ? "Показать скриншот" : "Показать медиа из поста"}
            >
              <Camera className="size-3.5" />
              {shot ? "скриншот" : "медиа"}
              {media.length > 1 && (
                <span className="text-muted-foreground">{media.length}</span>
              )}
            </Button>
          )}
        </div>
      )
    },
  },
]

export function AdsTab() {
  const [adType, setAdType] = useState(ALL)
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(PAGE_SIZES[1])
  const [media, setMedia] = useState<ObservationOut | null>(null)

  const list = useQuery({
    queryKey: [
      "crawl",
      "observations",
      { is_ad: true, adType },
      page,
      pageSize,
    ],
    queryFn: async () =>
      (
        await CrawlService.observations({
          query: {
            is_ad: true,
            ad_type: adType === ALL ? null : adType,
            limit: pageSize,
            offset: page * pageSize,
          },
        })
      ).data,
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  })
  const total = list.data?.count ?? 0

  return (
    <div className="flex flex-col gap-4">
      <Select
        value={adType}
        onValueChange={(v) => {
          setAdType(v)
          setPage(0)
        }}
      >
        <SelectTrigger className="w-56" aria-label="Тип рекламы">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>Все типы рекламы</SelectItem>
          {Object.entries(AD_TYPE_LABELS).map(([value, label]) => (
            <SelectItem key={value} value={value}>
              {label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      {list.isLoading ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : !list.data?.data.length ? (
        <EmptyState
          title="Реклама не найдена"
          text="Измените фильтр или подождите: краулер обходит источники раз в минуту."
        />
      ) : (
        <div className="flex flex-col gap-4">
          <ServerTable
            columns={columns(setMedia)}
            rows={list.data.data}
            rowKey={(o) => o.id}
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
      <MediaDialog observation={media} onClose={() => setMedia(null)} />
    </div>
  )
}
