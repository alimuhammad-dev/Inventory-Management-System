import { Boxes } from 'lucide-react'
import { Link, Navigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { useAuth } from '@/hooks/use-auth'

export function LandingPage() {
  const { status, memberships } = useAuth()

  if (status === 'authenticated') {
    return <Navigate to={memberships.length === 0 ? '/onboarding' : '/app'} replace />
  }

  return (
    <div className="bg-background flex min-h-screen flex-col">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-4">
        <div className="flex items-center gap-2 font-semibold">
          <Boxes className="size-5" aria-hidden="true" />
          InventoryOS
        </div>
        <nav className="flex items-center gap-2">
          <Button variant="ghost" asChild>
            <Link to="/login">Sign in</Link>
          </Button>
          <Button asChild>
            <Link to="/register">Create an account</Link>
          </Button>
        </nav>
      </header>
      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col items-center justify-center gap-6 px-6 pb-16 text-center">
        <h1 className="max-w-2xl text-4xl font-bold tracking-tight sm:text-5xl">
          Multi-tenant inventory management for retail &amp; wholesale
        </h1>
        <p className="text-muted-foreground max-w-xl text-lg">
          Track stock across warehouses, purchase and sales orders, and your team — with every
          organization&apos;s data fully isolated.
        </p>
        <div className="flex gap-3">
          <Button size="lg" asChild>
            <Link to="/register">Get started</Link>
          </Button>
          <Button size="lg" variant="outline" asChild>
            <Link to="/login">Sign in</Link>
          </Button>
        </div>
      </main>
    </div>
  )
}