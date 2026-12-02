import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"

import { CrawlService, type SeedsOut } from "@/client"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

function splitChannels(raw: string): string[] {
  return raw
    .split(/[\s,;]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function SeedsForm() {
  const [raw, setRaw] = useState("")
  const [result, setResult] = useState<SeedsOut | null>(null)
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const channels = splitChannels(raw)

  const mutation = useMutation({
    mutationFn: (list: string[]) =>
      CrawlService.addSeeds({ body: { channels: list } }),
    onSuccess: ({ data }) => {
      setResult(data)
      showSuccessToast(`Добавлено каналов: ${data.added}`)
      if (data.skipped.length === 0) setRaw("")
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["crawl"] })
    },
  })

  return (
    <Card className="max-w-2xl">
      <CardHeader>
        <CardTitle>Добавить каналы</CardTitle>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            if (channels.length) mutation.mutate(channels)
          }}
        >
          <div className="flex flex-col gap-2">
            <Label htmlFor="channels">
              Каналы — по одному в строке, через пробел или запятую
            </Label>
            <textarea
              id="channels"
              rows={8}
              value={raw}
              onChange={(e) => setRaw(e.target.value)}
              placeholder={"@kunuzofficial\nhttps://t.me/daryo\ngazetauz"}
              className="border-input placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 w-full rounded-md border bg-transparent px-3 py-2 font-mono text-sm shadow-xs outline-none focus-visible:ring-[3px]"
            />
            <p className="text-xs text-muted-foreground">
              Принимаются @name, name и ссылки t.me/name. Каналы добавляются как
              сиды (глубина 0) и обходятся в течение минуты.
            </p>
          </div>
          <div className="flex items-center gap-4">
            <LoadingButton
              type="submit"
              loading={mutation.isPending}
              disabled={channels.length === 0}
            >
              Добавить{channels.length ? ` (${channels.length})` : ""}
            </LoadingButton>
            {result && (
              <p className="text-sm text-muted-foreground">
                Добавлено: {result.added}
                {result.skipped.length > 0 && (
                  <span className="text-destructive">
                    {" "}
                    · пропущены (неверное имя): {result.skipped.join(", ")}
                  </span>
                )}
              </p>
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
