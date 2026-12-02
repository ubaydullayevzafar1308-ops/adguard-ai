export function formatDate(value?: string | null): string {
  if (!value) return "—"
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  return d.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  })
}

export function formatPercent(value?: number | null): string {
  if (value === null || value === undefined) return "—"
  return `${(value * 100).toFixed(1)}%`
}

export const STATUS_LABELS: Record<string, string> = {
  active: "активен",
  probation: "на проверке",
  paused: "на паузе",
  blocked: "заблокирован",
  skipped: "пропущен",
}

export const KIND_LABELS: Record<string, string> = {
  tg_channel: "Telegram-каналы",
  url: "сайты",
  domain: "домены",
}

export const EVIDENCE_KIND_LABELS: Record<string, string> = {
  html: "HTML-копии",
  screenshot: "скриншоты",
  image: "изображения",
  video: "видео",
  audio: "аудио",
}

export const ORIGIN_LABELS: Record<string, string> = {
  seed: "сиды",
  telegram: "из Telegram",
  site: "с сайтов",
  search: "из поиска",
}

/** "search:<query>" -> "из поиска: <query>". */
export function originLabel(source?: string | null): string {
  if (!source) return "—"
  const [kind, ...rest] = source.split(":")
  const label = ORIGIN_LABELS[kind] ?? kind
  return rest.length ? `${label}: ${rest.join(":")}` : label
}

export function statusVariant(
  status: string,
): "default" | "secondary" | "destructive" | "outline" {
  switch (status) {
    case "active":
      return "default"
    case "probation":
      return "secondary"
    case "blocked":
      return "destructive"
    default:
      return "outline"
  }
}

export const FINDING_STATUS_LABELS: Record<string, string> = {
  match: "нарушение",
  needs_review: "на проверку",
  insufficient_evidence: "мало данных",
}

export function findingStatusVariant(
  status: string,
): "default" | "secondary" | "destructive" | "outline" {
  switch (status) {
    case "match":
      return "destructive"
    case "needs_review":
      return "secondary"
    default:
      return "outline"
  }
}

export const SEVERITY_LABELS: Record<string, string> = {
  high: "высокая",
  medium: "средняя",
  low: "низкая",
}

export function severityVariant(
  severity?: string | null,
): "default" | "secondary" | "destructive" | "outline" {
  if (severity === "high") return "destructive"
  if (severity === "medium") return "secondary"
  return "outline"
}

export const AD_TYPE_LABELS: Record<string, string> = {
  promo: "промо",
  product_page: "страница продукта",
  aggregator: "агрегатор",
}

export function isUrl(value: string): boolean {
  return /^https?:\/\//i.test(value)
}

/** Channel name -> "@name"; URL -> host + path without the scheme. */
export function sourceName(target: string): string {
  if (!isUrl(target)) return target.includes(".") ? target : `@${target}`
  try {
    const u = new URL(target)
    const path = decodeURIComponent(u.pathname + u.search)
    return u.hostname.replace(/^www\./, "") + (path === "/" ? "" : path)
  } catch {
    return target
  }
}

/** Host of a URL (without www.), or the value itself. */
export function hostOf(value: string): string {
  if (!isUrl(value)) return value
  try {
    return new URL(value).hostname.replace(/^www\./, "")
  } catch {
    return value
  }
}
