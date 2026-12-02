import { useQuery } from "@tanstack/react-query"
import { useEffect } from "react"

import { Skeleton } from "@/components/ui/skeleton"

/** Evidence kinds that can be shown in the page (html is download-only). */
export const MEDIA_KINDS = ["screenshot", "image", "video", "audio"]

export function isMedia(kind: string): boolean {
  return MEDIA_KINDS.includes(kind)
}

const MIME_BY_EXT: Record<string, string> = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  gif: "image/gif",
  mp4: "video/mp4",
  webm: "video/webm",
  ogg: "audio/ogg",
  oga: "audio/ogg",
  mp3: "audio/mpeg",
}

export const MEDIA_TITLES: Record<string, string> = {
  screenshot: "Скриншот",
  image: "Изображение из поста",
  video: "Видео из поста",
  audio: "Аудио из поста",
}

/**
 * A screenshot or Telegram media file shown inline. The file is fetched with
 * auth as a blob (`load`) and shown through an object URL.
 */
export function MediaEvidence({
  evidenceId,
  kind,
  caption,
  storageKey,
  load,
}: {
  evidenceId: string
  kind: string
  caption: string
  storageKey?: string
  load: () => Promise<Blob>
}) {
  const {
    data: url,
    isPending,
    isError,
  } = useQuery({
    queryKey: ["evidence-media", evidenceId],
    queryFn: async () => {
      const blob = await load()
      const ext = storageKey?.split(".").pop()?.toLowerCase() ?? ""
      const type =
        blob.type && blob.type !== "application/octet-stream"
          ? blob.type
          : (MIME_BY_EXT[ext] ?? "image/jpeg")
      return URL.createObjectURL(new Blob([blob], { type }))
    },
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
  })

  useEffect(() => {
    return () => {
      if (url) URL.revokeObjectURL(url)
    }
  }, [url])

  if (isPending) return <Skeleton className="h-48 w-full" />
  if (isError || !url) {
    return (
      <p className="text-sm text-muted-foreground">
        {caption}: не удалось загрузить файл
      </p>
    )
  }
  return (
    <figure className="flex flex-col gap-1" data-testid="evidence-media">
      {kind === "video" ? (
        // biome-ignore lint/a11y/useMediaCaption: evidence video has no captions
        <video
          src={url}
          controls
          className="max-h-96 w-full rounded-md border"
        />
      ) : kind === "audio" ? (
        // biome-ignore lint/a11y/useMediaCaption: evidence audio has no captions
        <audio src={url} controls className="w-full" />
      ) : (
        // Full-page screenshots are tall (up to 6000 px): show them at full
        // width and scroll inside the frame instead of shrinking to a strip.
        <div className="max-h-[32rem] overflow-y-auto rounded-md border bg-muted">
          <a
            href={url}
            target="_blank"
            rel="noreferrer"
            title="Открыть в полном размере"
          >
            <img src={url} alt={caption} className="block w-full" />
          </a>
        </div>
      )}
      <figcaption className="text-xs text-muted-foreground">
        {caption}
      </figcaption>
    </figure>
  )
}
