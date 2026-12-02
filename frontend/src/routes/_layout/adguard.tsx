import { createFileRoute, useNavigate } from "@tanstack/react-router"
import { type ReactNode, Suspense } from "react"
import { z } from "zod"

import { AdsTab } from "@/components/AdGuard/AdsTab"
import { CheckTab } from "@/components/AdGuard/CheckTab"
import { FindingsTab } from "@/components/AdGuard/FindingsTab"
import { GraphTab } from "@/components/AdGuard/GraphTab"
import { SeedsForm } from "@/components/AdGuard/SeedsForm"
import { SourcesTab } from "@/components/AdGuard/SourcesTab"
import { StatsSkeleton, StatsTab } from "@/components/AdGuard/StatsTab"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"

const TABS = [
  "stats",
  "ads",
  "sources",
  "graph",
  "seeds",
  "findings",
  "check",
] as const
type Tab = (typeof TABS)[number]

const searchSchema = z.object({
  tab: z.enum(TABS).catch("stats"),
})

export const Route = createFileRoute("/_layout/adguard")({
  component: AdGuard,
  validateSearch: searchSchema,
  head: () => ({
    meta: [{ title: "AdGuard AI" }],
  }),
})

function TableSkeleton() {
  return (
    <div className="flex flex-col gap-2">
      {Array.from({ length: 8 }, (_, i) => (
        <Skeleton key={i} className="h-12 w-full" />
      ))}
    </div>
  )
}

function Lazy({
  children,
  fallback = <TableSkeleton />,
}: {
  children: ReactNode
  fallback?: ReactNode
}) {
  return <Suspense fallback={fallback}>{children}</Suspense>
}

function AdGuard() {
  const { tab } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">AdGuard AI</h1>
        <p className="text-muted-foreground">
          Финансовая реклама в Telegram и на сайтах Узбекистана
        </p>
      </div>
      <Tabs
        value={tab}
        onValueChange={(value) =>
          navigate({ search: { tab: value as Tab }, replace: true })
        }
      >
        <TabsList>
          <TabsTrigger value="stats">Статистика</TabsTrigger>
          <TabsTrigger value="ads">Реклама</TabsTrigger>
          <TabsTrigger value="sources">Источники</TabsTrigger>
          <TabsTrigger value="graph">Граф источников</TabsTrigger>
          <TabsTrigger value="seeds">Добавить каналы</TabsTrigger>
          <TabsTrigger value="findings">Находки</TabsTrigger>
          <TabsTrigger value="check">Проверить рекламу</TabsTrigger>
        </TabsList>
        <TabsContent value="stats" className="pt-4">
          <Lazy fallback={<StatsSkeleton />}>
            <StatsTab />
          </Lazy>
        </TabsContent>
        <TabsContent value="ads" className="pt-4">
          <AdsTab />
        </TabsContent>
        <TabsContent value="sources" className="pt-4">
          <SourcesTab />
        </TabsContent>
        <TabsContent value="graph" className="pt-4">
          <GraphTab />
        </TabsContent>
        <TabsContent value="seeds" className="pt-4">
          <SeedsForm />
        </TabsContent>
        <TabsContent value="findings" className="pt-4">
          <FindingsTab />
        </TabsContent>
        <TabsContent value="check" className="pt-4">
          <CheckTab />
        </TabsContent>
      </Tabs>
    </div>
  )
}
