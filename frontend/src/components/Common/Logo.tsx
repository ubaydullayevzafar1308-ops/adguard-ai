import { Link } from "@tanstack/react-router"

import { cn } from "@/lib/utils"

interface LogoProps {
  variant?: "full" | "icon" | "responsive"
  size?: "md" | "lg"
  className?: string
  asLink?: boolean
}

/** Shield with a magnifier: the AdGuard AI mark (also used as the favicon). */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      className={cn("shrink-0", className)}
    >
      <path
        d="M16 2.5 4.5 7v8.2c0 7.1 4.9 12.4 11.5 14.3 6.6-1.9 11.5-7.2 11.5-14.3V7L16 2.5Z"
        fill="#4f46e5"
      />
      <circle cx="14.6" cy="14.4" r="5" stroke="#fff" strokeWidth="2.4" />
      <path
        d="m18.3 18.1 4 4"
        stroke="#fff"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
    </svg>
  )
}

function Wordmark({
  size,
  className,
}: {
  size: "md" | "lg"
  className?: string
}) {
  return (
    <span
      className={cn(
        "font-semibold tracking-tight whitespace-nowrap",
        size === "lg" ? "text-4xl" : "text-lg",
        className,
      )}
    >
      AdGuard <span className="text-indigo-600 dark:text-indigo-400">AI</span>
    </span>
  )
}

export function Logo({
  variant = "full",
  size = "md",
  className,
  asLink = true,
}: LogoProps) {
  const mark = size === "lg" ? "size-14" : "size-7"

  const content = (
    <span
      className={cn(
        "flex items-center gap-2",
        size === "lg" && "gap-3",
        className,
      )}
      title="AdGuard AI"
    >
      <LogoMark className={mark} />
      {variant === "full" && <Wordmark size={size} />}
      {variant === "responsive" && (
        <Wordmark
          size={size}
          className="group-data-[collapsible=icon]:hidden"
        />
      )}
    </span>
  )

  if (!asLink) {
    return content
  }

  return (
    <Link to="/adguard" search={{ tab: "stats" }}>
      {content}
    </Link>
  )
}
