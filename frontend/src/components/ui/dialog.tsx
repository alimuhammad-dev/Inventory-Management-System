import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { trapTab } from '@/lib/focus-trap'

/**
 * Focus management for the hand-rolled modals: move focus into the dialog on
 * open, trap Tab within it, close on Escape, and restore focus to the
 * previously active element on close (keyboard navigation, tasks.md §6.7).
 */
function useModalFocus(open: boolean, onOpenChange: (open: boolean) => void) {
  const cardRef = useRef<HTMLDivElement>(null)
  const changeRef = useRef(onOpenChange)

  useEffect(() => {
    changeRef.current = onOpenChange
  })

  useEffect(() => {
    if (!open) {
      return
    }
    const previouslyActive =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    cardRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        changeRef.current(false)
      } else if (event.key === 'Tab' && cardRef.current) {
        trapTab(cardRef.current, event)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      previouslyActive?.focus()
    }
  }, [open])

  return cardRef
}

/**
 * Hand-rolled confirmation dialog (no radix dialog dependency): backdrop,
 * Escape to close, role="dialog" + aria-modal, focus trapped and restored.
 * Used for archive actions.
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  destructive = false,
  busy = false,
  onConfirm,
  onOpenChange,
  children,
}: {
  open: boolean
  title: string
  description?: string
  confirmLabel?: string
  destructive?: boolean
  busy?: boolean
  onConfirm: () => void
  onOpenChange: (open: boolean) => void
  children?: ReactNode
}) {
  const cardRef = useModalFocus(open, onOpenChange)

  if (!open) {
    return null
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={() => onOpenChange(false)}
    >
      <Card
        ref={cardRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="w-full max-w-md"
        onClick={(event: React.MouseEvent<HTMLDivElement>) => event.stopPropagation()}
      >
        <CardHeader>
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </CardHeader>
        {children}
        <CardFooter className="justify-end gap-2">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Cancel
          </Button>
          <Button variant={destructive ? 'destructive' : 'default'} onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </Button>
        </CardFooter>
      </Card>
    </div>
  )
}

/** Simple inline dialog wrapper for edit forms (same chrome as ConfirmDialog). */
export function FormDialog({
  open,
  title,
  description,
  children,
  onOpenChange,
}: {
  open: boolean
  title: string
  description?: string
  children: ReactNode
  onOpenChange: (open: boolean) => void
}) {
  const cardRef = useModalFocus(open, onOpenChange)

  if (!open) {
    return null
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4"
      onClick={() => onOpenChange(false)}
    >
      <Card
        ref={cardRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="w-full max-w-lg"
        onClick={(event: React.MouseEvent<HTMLDivElement>) => event.stopPropagation()}
      >
        <CardHeader>
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </CardHeader>
        <CardContent>{children}</CardContent>
      </Card>
    </div>
  )
}