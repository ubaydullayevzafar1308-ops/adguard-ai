import { useQuery } from "@tanstack/react-query"
import { ExternalLink, X } from "lucide-react"
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react"
import type {
  default as ForceGraphComponent,
  ForceGraphMethods,
  LinkObject,
  NodeObject,
} from "react-force-graph-2d"

import { CrawlService, type FrontierOut } from "@/client"
import { useTheme } from "@/components/theme-provider"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Label } from "@/components/ui/label"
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
  isUrl,
  KIND_LABELS,
  originLabel,
  STATUS_LABELS,
  sourceName,
  statusVariant,
} from "./format"

// The canvas graph library is big: load it only when the tab is opened.
// (lazy() drops the component's generics, so the cast restores them.)
const ForceGraph2D = lazy(
  () => import("react-force-graph-2d"),
) as unknown as typeof ForceGraphComponent

const ALL = "all"
const PAGE = 1000 // the most GET /crawl/frontier returns per request
const LIMITS = [300, 1000, 2000, 5000] as const
const HEIGHT = 640
const MAX_HITS_FOR_SIZE = 100

type Category = "seed" | "discovered" | "paused"

const CATEGORIES: Record<Category, { label: string; color: string }> = {
  seed: { label: "сид", color: "#f59e0b" },
  discovered: { label: "найден системой", color: "#6366f1" },
  paused: { label: "на паузе или заблокирован", color: "#94a3b8" },
}

type GraphNode = {
  id: string
  name: string
  category: Category
  val: number
  source: FrontierOut
}

type GraphLink = { source: string; target: string }

function categoryOf(f: FrontierOut): Category {
  if (f.status === "paused" || f.status === "blocked") return "paused"
  if (!f.source || f.source === "seed") return "seed"
  return "discovered"
}

function sourceHref(f: FrontierOut): string {
  if (f.kind === "tg_channel") return `https://t.me/s/${f.target}`
  return isUrl(f.target) ? f.target : `https://${f.target}`
}

/** Sources with the most hits first, fetched in pages of 1000 in parallel. */
function useFrontierSlice(limit: number, kind: string) {
  return useQuery({
    queryKey: ["crawl", "graph", { limit, kind }],
    queryFn: async () => {
      const pages = Math.ceil(limit / PAGE)
      const results = await Promise.all(
        Array.from({ length: pages }, (_, i) =>
          CrawlService.listFrontier({
            query: {
              kind: kind === ALL ? null : kind,
              limit: Math.min(PAGE, limit - i * PAGE),
              offset: i * PAGE,
            },
          }),
        ),
      )
      return results.flatMap((r) => r.data ?? [])
    },
    staleTime: 60_000,
  })
}

function buildGraph(sources: FrontierOut[], linkedOnly: boolean) {
  const nodes: GraphNode[] = sources.map((f) => ({
    id: f.target,
    name: sourceName(f.target),
    category: categoryOf(f),
    val: 1 + Math.min(f.hits, MAX_HITS_FOR_SIZE),
    source: f,
  }))
  const ids = new Set(nodes.map((n) => n.id))
  const links: GraphLink[] = []
  let orphans = 0
  for (const f of sources) {
    if (!f.discovered_from) continue
    if (ids.has(f.discovered_from)) {
      links.push({ source: f.discovered_from, target: f.target })
    } else {
      orphans += 1
    }
  }
  const linked = new Set(links.flatMap((l) => [l.source, l.target]))
  const shown = linkedOnly ? nodes.filter((n) => linked.has(n.id)) : nodes
  const counts: Record<Category, number> = { seed: 0, discovered: 0, paused: 0 }
  for (const n of shown) counts[n.category] += 1
  return {
    nodes: shown,
    links,
    counts,
    orphans,
    hidden: nodes.length - shown.length,
  }
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.floor(entry.contentRect.width)),
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return { ref, width }
}

function FilterSelect({
  value,
  onChange,
  options,
  label,
}: {
  value: string
  onChange: (value: string) => void
  options: [string, string][]
  label: string
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-52" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map(([v, text]) => (
          <SelectItem key={v} value={v}>
            {text}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

function NodeCard({ node, onClose }: { node: GraphNode; onClose: () => void }) {
  const f = node.source
  return (
    <Card className="absolute top-3 right-3 z-10 w-80 shadow-lg">
      <CardContent className="flex flex-col gap-2 text-sm">
        <div className="flex items-start justify-between gap-2">
          <a
            href={sourceHref(f)}
            target="_blank"
            rel="noreferrer"
            className="flex min-w-0 items-center gap-1 font-medium hover:underline"
            title={f.target}
          >
            <span className="truncate">{node.name}</span>
            <ExternalLink className="size-3.5 shrink-0" />
          </a>
          <Button
            variant="ghost"
            size="icon"
            className="size-6 shrink-0"
            onClick={onClose}
            aria-label="Закрыть"
          >
            <X className="size-4" />
          </Button>
        </div>
        <div className="flex flex-wrap gap-1">
          <Badge
            style={{ backgroundColor: CATEGORIES[node.category].color }}
            className="text-white"
          >
            {CATEGORIES[node.category].label}
          </Badge>
          <Badge variant={statusVariant(f.status)}>
            {STATUS_LABELS[f.status] ?? f.status}
          </Badge>
          <Badge variant="outline">
            {f.kind === "tg_channel" ? "Telegram" : "сайт"}
          </Badge>
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          <dt className="text-muted-foreground">Откуда</dt>
          <dd className="break-words">{originLabel(f.source)}</dd>
          {f.discovered_from && (
            <>
              <dt className="text-muted-foreground">Родитель</dt>
              <dd className="break-all">{sourceName(f.discovered_from)}</dd>
            </>
          )}
          <dt className="text-muted-foreground">Глубина</dt>
          <dd>{f.depth}</dd>
          <dt className="text-muted-foreground">Hits / misses</dt>
          <dd>
            {f.hits} / {f.misses}
          </dd>
        </dl>
      </CardContent>
    </Card>
  )
}

export function GraphTab() {
  const [limit, setLimit] = useState<number>(1000)
  const [kind, setKind] = useState(ALL)
  const [linkedOnly, setLinkedOnly] = useState(true)
  const [selected, setSelected] = useState<GraphNode | null>(null)
  const fgRef = useRef<
    | ForceGraphMethods<NodeObject<GraphNode>, LinkObject<GraphNode, GraphLink>>
    | undefined
  >(undefined)
  const fitted = useRef(false)
  const { ref, width } = useWidth()
  const { resolvedTheme } = useTheme()
  const dark = resolvedTheme === "dark"

  const { data, isPending, isError } = useFrontierSlice(limit, kind)
  const graph = useMemo(
    () => buildGraph(data ?? [], linkedOnly),
    [data, linkedOnly],
  )
  // Fit the view once per new graph, after the layout settles.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on new graph
  useEffect(() => {
    fitted.current = false
  }, [graph])

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <FilterSelect
          label="Тип источника"
          value={kind}
          onChange={(v) => {
            setKind(v)
            setSelected(null)
          }}
          options={[
            [ALL, "Все источники"],
            ...Object.entries(KIND_LABELS).filter(([k]) => k !== "domain"),
          ]}
        />
        <FilterSelect
          label="Сколько узлов"
          value={String(limit)}
          onChange={(v) => {
            setLimit(Number(v))
            setSelected(null)
          }}
          options={LIMITS.map((n) => [String(n), `Топ ${n} по hits`])}
        />
        <div className="flex items-center gap-2">
          <Checkbox
            id="graph-linked-only"
            checked={linkedOnly}
            onCheckedChange={(v) => {
              setLinkedOnly(v === true)
              setSelected(null)
            }}
          />
          <Label htmlFor="graph-linked-only" className="font-normal">
            Только со связями
          </Label>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-sm sm:ml-auto">
          {(Object.keys(CATEGORIES) as Category[]).map((c) => (
            <span key={c} className="flex items-center gap-1.5">
              <span
                className="inline-block size-3 rounded-full"
                style={{ backgroundColor: CATEGORIES[c].color }}
              />
              {CATEGORIES[c].label}
              <span className="text-muted-foreground">({graph.counts[c]})</span>
            </span>
          ))}
        </div>
      </div>
      <p className="text-sm text-muted-foreground">
        Стрелка ведёт от источника к тому, кого он привёл. Размер узла — hits
        (сколько раз в источнике нашлась реклама).{" "}
        {data &&
          `Узлов: ${graph.nodes.length}, связей: ${graph.links.length}` +
            (graph.hidden ? ` (скрыто одиночных: ${graph.hidden})` : "") +
            (graph.orphans
              ? `, ещё ${graph.orphans} связей ведут к источникам за пределами выборки.`
              : ".")}
      </p>
      <div
        ref={ref}
        className="relative overflow-hidden rounded-lg border bg-muted/30"
        style={{ height: HEIGHT }}
        data-testid="sources-graph"
      >
        {isPending && <Skeleton className="h-full w-full" />}
        {isError && (
          <EmptyState
            title="Не удалось загрузить источники"
            text="Проверьте, что бэкенд запущен."
          />
        )}
        {data && graph.nodes.length === 0 && (
          <EmptyState
            title="Источников пока нет"
            text="Добавьте каналы на вкладке «Добавить каналы»."
          />
        )}
        {data && graph.nodes.length > 0 && width > 0 && (
          <Suspense fallback={<Skeleton className="h-full w-full" />}>
            <ForceGraph2D<GraphNode, GraphLink>
              width={width}
              height={HEIGHT}
              graphData={graph}
              ref={fgRef}
              nodeRelSize={4}
              nodeVal="val"
              nodeColor={(n) => CATEGORIES[n.category].color}
              nodeLabel={(n) =>
                `${n.name} · ${CATEGORIES[n.category].label} · hits ${n.source.hits}`
              }
              linkColor={() =>
                dark ? "rgba(148,163,184,0.35)" : "rgba(100,116,139,0.35)"
              }
              linkDirectionalArrowLength={3}
              linkDirectionalArrowRelPos={1}
              cooldownTicks={150}
              onEngineStop={() => {
                if (fitted.current) return
                fitted.current = true
                fgRef.current?.zoomToFit(400, 40)
              }}
              onNodeClick={(n) => setSelected(n)}
              onBackgroundClick={() => setSelected(null)}
            />
          </Suspense>
        )}
        {selected && (
          <NodeCard node={selected} onClose={() => setSelected(null)} />
        )}
      </div>
    </div>
  )
}
