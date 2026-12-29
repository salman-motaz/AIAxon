// Display helpers for the actions screens (M-3.5): kept out of the component files so
// React's fast refresh works.

// A price string ("84.00") shown as money, with exactly its own decimals. Display only:
// Number() is never used to calculate.
export function formatMoney(value: string, language: string): string {
  const decimals = value.includes('.') ? value.split('.')[1].length : 0
  return new Intl.NumberFormat(language, {
    style: 'currency',
    currency: 'ILS',
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(Number(value))
}

// The side border tells the status at a glance; the words always say it too.
const BORDER: Record<string, string> = {
  done: 'border-s-primary',
  owner_done: 'border-s-primary',
  failed: 'border-s-destructive',
  needs_check: 'border-s-destructive border-dashed',
  waiting_owner: 'border-s-muted-foreground border-dashed',
  undone: 'border-s-muted',
}

export function statusBorder(status: string): string {
  return BORDER[status] ?? 'border-s-muted'
}
