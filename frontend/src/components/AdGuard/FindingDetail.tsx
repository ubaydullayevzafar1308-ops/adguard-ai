import { useQuery } from "@tanstack/react-query"
import { Download, ExternalLink } from "lucide-react"
import { useState } from "react"

import { type EvidenceOut, FindingsService } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Skeleton } from "@/components/ui/skeleton"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"
import { isMedia, MEDIA_TITLES, MediaEvidence } from "./EvidenceMedia"
import {
  AD_TYPE_LABELS,
  FINDING_STATUS_LABELS,
  findingStatusVariant,
  formatDate,
  formatPercent,
  hostOf,
  SEVERITY_LABELS,
  severityVariant,
  sourceName,
} from "./format"

/** Text with the first occurrence of `quote` wrapped in <mark>. */
export function HighlightedText({
  text,
  quote,
}: {
  text: string
  quote: string
}) {
  const q = quote.trim()
  let start = q ? text.indexOf(q) : -1
  if (start < 0 && q) start = text.toLowerCase().indexOf(q.toLowerCase())
  if (start < 0) {
    return <p className="whitespace-pre-line text-sm">{text}</p>
  }
  const end = start + q.length
  return (
    <p className="whitespace-pre-line text-sm">
      {text.slice(0, start)}
      <mark
        data-testid="finding-quote"
        className="rounded bg-yellow-300 px-0.5 text-black dark:bg-yellow-400"
      >
        {text.slice(start, end)}
      </mark>
      {text.slice(end)}
    </p>
  )
}

function Section({
  title,
  children,
}: {
  title: string
  children: React.ReactNode
}) {
  return (
    <section className="flex flex-col gap-1.5">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </h3>
      {children}
    </section>
  )
}

function EvidenceButton({
  findingId,
  evidence,
}: {
  findingId: string
  evidence: EvidenceOut
}) {
  const [loading, setLoading] = useState(false)
  const { showErrorToast } = useCustomToast()

  const download = async () => {
    setLoading(true)
    try {
      const res = await FindingsService.downloadEvidence({
        path: { finding_id: findingId, evidence_id: evidence.id },
        responseType: "blob",
      })
      const url = URL.createObjectURL(res.data as Blob)
      const a = document.createElement("a")
      const ext = evidence.storage_key.split(".").pop() ?? "bin"
      a.href = url
      a.download = `evidence-${evidence.sha256.slice(0, 16)}.${ext}`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      handleError.call(showErrorToast, err as Error)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex items-center justify-between gap-2 rounded-md border p-2">
      <div className="min-w-0">
        <div className="text-sm font-medium">
          {evidence.kind.toUpperCase()} · {formatDate(evidence.created_at)}
        </div>
        <div
          className="truncate font-mono text-xs text-muted-foreground"
          title={evidence.sha256}
        >
          sha256: {evidence.sha256}
        </div>
      </div>
      <Button size="sm" variant="outline" onClick={download} disabled={loading}>
        <Download className="size-4" /> Скачать
      </Button>
    </div>
  )
}

export function FindingDetailSheet({
  findingId,
  onClose,
}: {
  findingId: string | null
  onClose: () => void
}) {
  const { data: f, isLoading } = useQuery({
    queryKey: ["findings", "detail", findingId],
    queryFn: async () =>
      (await FindingsService.getFinding({ path: { finding_id: findingId! } }))
        .data,
    enabled: findingId !== null,
  })
  const isSite = f?.channel.kind === "url"

  return (
    <Sheet
      open={findingId !== null}
      onOpenChange={(open) => !open && onClose()}
    >
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
        {isLoading || !f ? (
          <div className="flex flex-col gap-4 p-4">
            <Skeleton className="h-8 w-2/3" />
            <Skeleton className="h-40 w-full" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : (
          <>
            <SheetHeader>
              <SheetTitle>
                {f.rule_code}
                {f.rule_title ? ` — ${f.rule_title}` : ""}
              </SheetTitle>
              <SheetDescription asChild>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={findingStatusVariant(f.status)}>
                    {FINDING_STATUS_LABELS[f.status] ?? f.status}
                  </Badge>
                  {f.severity && (
                    <Badge variant={severityVariant(f.severity)}>
                      важность: {SEVERITY_LABELS[f.severity] ?? f.severity}
                    </Badge>
                  )}
                  {f.observation.ad_type && (
                    <Badge variant="outline">
                      {AD_TYPE_LABELS[f.observation.ad_type] ??
                        f.observation.ad_type}
                    </Badge>
                  )}
                  <Badge variant="outline">
                    уверенность: {formatPercent(f.confidence)}
                  </Badge>
                </div>
              </SheetDescription>
            </SheetHeader>

            <div className="flex flex-col gap-6 px-4 pb-6">
              <Section title={isSite ? "Страница" : "Пост"}>
                <div className="text-sm text-muted-foreground">
                  {isSite ? hostOf(f.channel.target) : `@${f.channel.target}`} ·{" "}
                  {formatDate(
                    f.observation.published_at ?? f.observation.fetched_at,
                  )}
                </div>
                <div className="rounded-md border bg-muted/30 p-3">
                  <HighlightedText text={f.observation.text} quote={f.quote} />
                </div>
                <a
                  href={f.observation.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-sm text-primary hover:underline"
                >
                  {isSite ? "Открыть страницу" : "Открыть пост в Telegram"}{" "}
                  <ExternalLink className="size-3" />
                </a>
              </Section>

              {f.placements.length > 0 && (
                <Section title={`Где размещено (${f.placements_count})`}>
                  <ul className="flex flex-col gap-1">
                    {f.placements.map((pl) => (
                      <li key={pl.observation_id}>
                        <a
                          href={pl.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex max-w-full items-center gap-1 text-sm text-primary hover:underline"
                          title={pl.url}
                        >
                          <span className="truncate">{sourceName(pl.url)}</span>
                          <ExternalLink className="size-3 shrink-0" />
                        </a>
                      </li>
                    ))}
                  </ul>
                  {f.placements_count > f.placements.length && (
                    <p className="text-xs text-muted-foreground">
                      и ещё {f.placements_count - f.placements.length}
                    </p>
                  )}
                </Section>
              )}

              <Section title="Цитата">
                <blockquote className="border-l-2 border-yellow-400 pl-3 text-sm italic">
                  {f.quote || "—"}
                </blockquote>
              </Section>

              <Section title="Объяснение">
                <p className="whitespace-pre-line text-sm">
                  {f.explanation || "—"}
                </p>
              </Section>

              <Section title="Основание">
                <p className="text-sm">{f.legal_basis || "—"}</p>
              </Section>

              {f.evidence.some((e) => isMedia(e.kind)) && (
                <Section title="Скриншот и медиа">
                  {f.evidence
                    .filter((e) => isMedia(e.kind))
                    .sort(
                      (a, b) =>
                        Number(b.kind === "screenshot") -
                        Number(a.kind === "screenshot"),
                    )
                    .map((e) => (
                      <MediaEvidence
                        key={e.id}
                        evidenceId={e.id}
                        kind={e.kind}
                        storageKey={e.storage_key}
                        caption={`${MEDIA_TITLES[e.kind] ?? e.kind} · ${formatDate(e.created_at)}`}
                        load={async () =>
                          (
                            await FindingsService.downloadEvidence({
                              path: { finding_id: f.id, evidence_id: e.id },
                              responseType: "blob",
                            })
                          ).data as Blob
                        }
                      />
                    ))}
                </Section>
              )}

              <Section title="Доказательства">
                {f.evidence.length === 0 ? (
                  <p className="text-sm text-muted-foreground">нет файлов</p>
                ) : (
                  f.evidence.map((e) => (
                    <EvidenceButton key={e.id} findingId={f.id} evidence={e} />
                  ))
                )}
                <p className="text-xs text-muted-foreground">
                  Файлы сохранены на момент обхода; sha256 подтверждает, что они
                  не менялись.
                </p>
              </Section>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
