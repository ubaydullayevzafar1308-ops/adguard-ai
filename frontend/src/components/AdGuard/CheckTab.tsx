import { useMutation } from "@tanstack/react-query"
import { isAxiosError } from "axios"
import { Loader2, SearchCheck } from "lucide-react"
import { type FormEvent, Fragment, useState } from "react"

import {
  type CheckFinding,
  CheckService,
  type CheckTextIn,
  type CheckTextOut,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import {
  AD_TYPE_LABELS,
  FINDING_STATUS_LABELS,
  findingStatusVariant,
  formatPercent,
  SEVERITY_LABELS,
  severityVariant,
} from "./format"

async function checkText(body: CheckTextIn): Promise<CheckTextOut> {
  const res = await CheckService.checkText({ body })
  return res.data
}

const MAX_LENGTH = 50_000

const EXAMPLE = `Деньги нужны срочно? 💸
Микрозайм онлайн за 5 минут — без справок и поручителей, одобрение 100%!
Первый займ под 0%. Гарантируем, что вам не откажут.
Оформите прямо сейчас по ссылке в профиле 👇`

type Span = { start: number; end: number; ids: number[] }

/** Where each finding's quote sits in the text; overlapping quotes are merged. */
function quoteSpans(text: string, findings: CheckFinding[]): Span[] {
  const lower = text.toLowerCase()
  const spans: Span[] = []
  findings.forEach((f, i) => {
    const q = f.quote.trim()
    if (!q) return
    let start = text.indexOf(q)
    if (start < 0) start = lower.indexOf(q.toLowerCase())
    if (start >= 0) spans.push({ start, end: start + q.length, ids: [i + 1] })
  })
  spans.sort((a, b) => a.start - b.start)
  const merged: Span[] = []
  for (const s of spans) {
    const last = merged[merged.length - 1]
    if (last && s.start < last.end) {
      last.end = Math.max(last.end, s.end)
      last.ids.push(...s.ids)
    } else {
      merged.push({ ...s, ids: [...s.ids] })
    }
  }
  return merged
}

function HighlightedQuotes({
  text,
  findings,
}: {
  text: string
  findings: CheckFinding[]
}) {
  const spans = quoteSpans(text, findings)
  const parts: React.ReactNode[] = []
  let pos = 0
  for (const s of spans) {
    parts.push(
      <Fragment key={`t${s.start}`}>{text.slice(pos, s.start)}</Fragment>,
    )
    parts.push(
      <mark
        key={`m${s.start}`}
        data-testid="check-quote"
        title={s.ids
          .map((id) => `${id}. ${findings[id - 1].rule_code}`)
          .join(", ")}
        className="rounded bg-yellow-300 px-0.5 text-black dark:bg-yellow-400"
      >
        {text.slice(s.start, s.end)}
        <sup className="ml-0.5 font-semibold text-red-700">
          {s.ids.join(",")}
        </sup>
      </mark>,
    )
    pos = s.end
  }
  parts.push(<Fragment key="tail">{text.slice(pos)}</Fragment>)
  return (
    <p className="whitespace-pre-line rounded-md border bg-muted/30 p-3 text-sm">
      {parts}
    </p>
  )
}

function FindingCard({ n, f }: { n: number; f: CheckFinding }) {
  return (
    <div className="flex flex-col gap-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex size-6 items-center justify-center rounded-full bg-yellow-300 text-xs font-semibold text-black">
          {n}
        </span>
        <span className="font-mono text-sm font-semibold">{f.rule_code}</span>
        <span className="text-sm">{f.rule_title}</span>
        <div className="ml-auto flex flex-wrap gap-1">
          <Badge variant={findingStatusVariant(f.status)}>
            {FINDING_STATUS_LABELS[f.status] ?? f.status}
          </Badge>
          {f.severity && (
            <Badge variant={severityVariant(f.severity)}>
              {SEVERITY_LABELS[f.severity] ?? f.severity}
            </Badge>
          )}
          <Badge variant="outline">{formatPercent(f.confidence)}</Badge>
        </div>
      </div>
      {f.quote && (
        <blockquote className="border-l-2 border-yellow-400 pl-3 text-sm italic">
          {f.quote}
        </blockquote>
      )}
      {f.explanation && (
        <p className="whitespace-pre-line text-sm">{f.explanation}</p>
      )}
      {f.legal_basis && (
        <p className="text-xs text-muted-foreground">
          Основание: {f.legal_basis}
        </p>
      )}
    </div>
  )
}

function errorText(err: unknown): string {
  if (isAxiosError(err)) {
    if (err.response?.status === 404 || err.response?.status === 405) {
      return "Проверка текста ещё не включена на бэкенде (POST /check/text)."
    }
    const detail = err.response?.data?.detail
    if (typeof detail === "string") return detail
    if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg
  }
  return "Не удалось проверить текст. Попробуйте ещё раз."
}

export function CheckTab() {
  const [text, setText] = useState("")
  const [site, setSite] = useState("")
  const [url, setUrl] = useState("")

  const mutation = useMutation({ mutationFn: checkText })
  const result = mutation.data
  const checkedText = mutation.variables?.text ?? ""

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    mutation.mutate({
      text,
      site: site.trim() || undefined,
      url: url.trim() || undefined,
    })
  }

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Проверить рекламу</CardTitle>
          <p className="text-sm text-muted-foreground">
            Вставьте текст объявления — система проверит его по правилам FIN и
            подсветит нарушения. Ничего не сохраняется.
          </p>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <Label htmlFor="check-text">Текст рекламы</Label>
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-auto p-0"
                  onClick={() => setText(EXAMPLE)}
                >
                  Вставить пример
                </Button>
              </div>
              <Textarea
                id="check-text"
                data-testid="check-text"
                value={text}
                onChange={(e) => setText(e.target.value)}
                maxLength={MAX_LENGTH}
                rows={10}
                placeholder="Кредит без справок за 15 минут…"
              />
              <span className="text-right text-xs text-muted-foreground">
                {text.length.toLocaleString("ru-RU")} /{" "}
                {MAX_LENGTH.toLocaleString("ru-RU")}
              </span>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="check-site">
                  Рекламодатель (необязательно)
                </Label>
                <Input
                  id="check-site"
                  value={site}
                  onChange={(e) => setSite(e.target.value)}
                  placeholder="bank.uz или @channel"
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="check-url">
                  Адрес страницы (необязательно)
                </Label>
                <Input
                  id="check-url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://…"
                />
              </div>
            </div>
            <Button
              type="submit"
              disabled={!text.trim() || mutation.isPending}
              className="self-start"
            >
              {mutation.isPending ? (
                <Loader2 className="size-4 animate-spin" />
              ) : (
                <SearchCheck className="size-4" />
              )}
              Проверить
            </Button>
            {mutation.isError && (
              <p className="text-sm text-destructive">
                {errorText(mutation.error)}
              </p>
            )}
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Результат</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {!result ? (
            <p className="text-sm text-muted-foreground">
              Здесь появятся найденные нарушения с подсветкой цитат.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={result.is_ad ? "default" : "outline"}>
                  {result.is_ad ? "Реклама" : "Не похоже на рекламу"}
                </Badge>
                {result.ad_type && (
                  <Badge variant="secondary">
                    {AD_TYPE_LABELS[result.ad_type] ?? result.ad_type}
                  </Badge>
                )}
                {result.sphere && (
                  <Badge variant="outline">{result.sphere}</Badge>
                )}
                <span className="text-sm text-muted-foreground">
                  Нарушений: {result.findings.length}
                </span>
              </div>
              {result.matched.length > 0 && (
                <div className="flex flex-wrap items-center gap-1 text-sm">
                  <span className="text-muted-foreground">
                    Найденные слова:
                  </span>
                  {result.matched.map((m) => (
                    <Badge key={m} variant="outline">
                      {m}
                    </Badge>
                  ))}
                </div>
              )}
              <HighlightedQuotes
                text={checkedText}
                findings={result.findings}
              />
              {result.findings.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  Нарушений правил FIN не найдено.
                </p>
              ) : (
                <div
                  className="flex flex-col gap-3"
                  data-testid="check-findings"
                >
                  {result.findings.map((f, i) => (
                    <FindingCard key={`${f.rule_code}-${i}`} n={i + 1} f={f} />
                  ))}
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
