import { createFileRoute, redirect } from "@tanstack/react-router"

// AdGuard is the start page: "/" (and the logo link) go straight there.
export const Route = createFileRoute("/_layout/")({
  beforeLoad: () => {
    throw redirect({
      to: "/adguard",
      search: { tab: "stats" },
      replace: true,
    })
  },
})
