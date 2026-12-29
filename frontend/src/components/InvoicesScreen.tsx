import { useEffect, useState, type ChangeEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { getCosts, type VariantCost } from '@/api/costs'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import {
  ACCEPTED,
  MAX_FILE_BYTES,
  decideLine,
  listInvoices,
  uploadInvoice,
  type Invoice,
  type InvoiceList,
  type InvoiceLine,
  type LineAnswer,
} from '@/api/invoices'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; reader: InvoiceList['reader'] }

const codeOf = (e: unknown) => (e instanceof ApiError ? e.code : 'unknown')

function ErrorLine({ code }: { code: string }) {
  const { t } = useTranslation()
  return (
    <p role="alert" className="text-sm text-destructive">
      {t(`invoices.errors.${code}`, { defaultValue: t('invoices.errors.unknown') })}
    </p>
  )
}

// Supplier invoices (S-4.2). What was read is only a proposal: the owner checks each
// line against his paper invoice and confirms it. Nothing is saved before that.
export function InvoicesScreen() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [variants, setVariants] = useState<VariantCost[]>([])
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const [list, costs] = await Promise.all([listInvoices(store.id), getCosts(store.id)])
        if (cancelled) return
        setInvoices(list.invoices)
        setVariants(costs.variants)
        setLoad({ state: 'ready', storeId: store.id, reader: list.reader })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: codeOf(e) })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  if (load.state === 'loading') return <p>{t('invoices.loading')}</p>
  if (load.state === 'no-store') return <p>{t('invoices.noStore')}</p>
  if (load.state === 'error') return <ErrorLine code={load.code} />
  const { storeId, reader } = load

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target
    const file = input.files?.[0]
    if (!file) return
    setError(null)
    if (file.size > MAX_FILE_BYTES) {
      setError('file_too_large')
      input.value = ''
      return
    }
    setUploading(true)
    try {
      const made = await uploadInvoice(storeId, file)
      setInvoices((all) => [made, ...all])
    } catch (e) {
      setError(codeOf(e))
    } finally {
      setUploading(false)
      input.value = '' // so the same file can be chosen again
    }
  }

  function answered(invoiceId: string, answer: LineAnswer) {
    setInvoices((all) =>
      all.map((invoice) =>
        invoice.id !== invoiceId
          ? invoice
          : {
              ...invoice,
              status: answer.invoice_status,
              lines: invoice.lines.map((l) => (l.id === answer.line.id ? answer.line : l)),
            },
      ),
    )
    // The picker shows each product's current cost: keep it true after a confirmation.
    if (answer.line.status === 'confirmed') {
      setVariants((all) =>
        all.map((v) =>
          v.variant_id === answer.line.variant_id
            ? { ...v, cost: answer.line.unit_cost, source: 'invoice' }
            : v,
        ),
      )
    }
  }

  return (
    <section className="flex w-full flex-col gap-6 text-start">
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl font-semibold">{t('invoices.title')}</h2>
        <p className="text-sm text-muted-foreground">{t('invoices.intro')}</p>
        <p className="text-sm font-semibold">{t('invoices.noVat')}</p>
      </div>

      <div className="flex flex-col gap-2 rounded-lg border-2 border-dashed p-4">
        <label htmlFor="invoice-file" className="font-medium">
          {t('invoices.upload')}
        </label>
        <input
          id="invoice-file"
          type="file"
          accept={ACCEPTED}
          disabled={uploading}
          onChange={upload}
          className="text-sm file:me-3 file:rounded-md file:border file:bg-background file:px-3 file:py-2 file:font-medium"
        />
        <p className="text-sm text-muted-foreground">{t('invoices.fileHelp')}</p>
        {reader === 'fake' && <p className="text-sm">{t('invoices.fakeReader')}</p>}
        {uploading && <p role="status">{t('invoices.reading')}</p>}
        {error && <ErrorLine code={error} />}
      </div>

      {invoices.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('invoices.empty')}</p>
      ) : (
        invoices.map((invoice) => (
          <InvoiceView
            key={invoice.id}
            storeId={storeId}
            invoice={invoice}
            variants={variants}
            onAnswer={(answer) => answered(invoice.id, answer)}
          />
        ))
      )}
    </section>
  )
}

function InvoiceView({
  storeId,
  invoice,
  variants,
  onAnswer,
}: {
  storeId: string
  invoice: Invoice
  variants: VariantCost[]
  onAnswer: (answer: LineAnswer) => void
}) {
  const { t } = useTranslation()
  const waiting = invoice.lines.filter((l) => l.status === 'proposed').length
  return (
    <article className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b pb-1">
        <h3 dir="auto" className="text-lg font-semibold">
          {invoice.file_name}
        </h3>
        <span role="status" className="text-sm text-muted-foreground">
          {invoice.status === 'read'
            ? t('invoices.status.read', { n: waiting })
            : t(`invoices.status.${invoice.status}`)}
        </span>
      </div>
      {invoice.error && <ErrorLine code={invoice.error} />}
      <ul className="flex flex-col divide-y">
        {invoice.lines.map((line) => (
          <li key={line.id} className="py-3">
            {line.status === 'proposed' ? (
              <ProposedLine
                storeId={storeId}
                invoiceId={invoice.id}
                line={line}
                variants={variants}
                onAnswer={onAnswer}
              />
            ) : (
              <DecidedLine line={line} variants={variants} />
            )}
          </li>
        ))}
      </ul>
    </article>
  )
}

function variantName(v: VariantCost): string {
  const title = v.variant_title && v.variant_title !== 'Default Title' ? ` - ${v.variant_title}` : ''
  return `${v.product_title}${title}${v.sku ? ` (${v.sku})` : ''}`
}

function DecidedLine({ line, variants }: { line: InvoiceLine; variants: VariantCost[] }) {
  const { t } = useTranslation()
  const product = variants.find((v) => v.variant_id === line.variant_id)
  return (
    <div className="flex flex-col gap-1 text-sm text-muted-foreground">
      <p dir="auto">{line.description}</p>
      <p className={line.status === 'confirmed' ? 'font-medium text-foreground' : undefined}>
        {line.status === 'confirmed'
          ? t('invoices.line.saved', {
              cost: line.unit_cost,
              product: product ? variantName(product) : '',
            })
          : t('invoices.line.skipped')}
      </p>
    </div>
  )
}

function ProposedLine({
  storeId,
  invoiceId,
  line,
  variants,
  onAnswer,
}: {
  storeId: string
  invoiceId: string
  line: InvoiceLine
  variants: VariantCost[]
  onAnswer: (answer: LineAnswer) => void
}) {
  const { t } = useTranslation()
  const [variantId, setVariantId] = useState(line.variant_id ?? '')
  const [quantity, setQuantity] = useState(line.quantity)
  const [unitCost, setUnitCost] = useState(line.unit_cost)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const chosen = variants.find((v) => v.variant_id === variantId)

  async function send(body: Parameters<typeof decideLine>[3]) {
    setBusy(true)
    setError(null)
    try {
      onAnswer(await decideLine(storeId, invoiceId, line.id, body))
    } catch (e) {
      setError(codeOf(e))
      setBusy(false)
    }
  }

  function confirm(event: FormEvent) {
    event.preventDefault()
    if (!variantId) return setError('variant_required')
    send({
      action: 'confirm',
      variant_id: variantId,
      unit_cost: unitCost.trim(),
      quantity: quantity.trim(),
    })
  }

  const field = 'w-28 rounded-md border px-3 py-2 text-start tabular-nums'
  return (
    <form
      noValidate
      onSubmit={confirm}
      aria-label={line.description}
      className="flex flex-col gap-2"
    >
      {/* What the reader saw, to compare with the paper invoice. */}
      <div className={line.needs_check ? 'border-s-4 border-destructive ps-3' : 'border-s-4 ps-3'}>
        <p dir="auto" className="font-medium">
          {line.description}
        </p>
        <p className="text-sm text-muted-foreground">
          {t('invoices.line.read', {
            quantity: line.quantity,
            unit: line.unit_cost,
            total: line.line_total,
          })}
        </p>
        {line.needs_check && (
          <p className="text-sm font-semibold text-destructive">{t('invoices.line.needsCheck')}</p>
        )}
      </div>
      <label className="flex flex-col gap-1 text-sm font-medium">
        {t('invoices.line.product')}
        <select
          value={variantId}
          onChange={(e) => {
            setVariantId(e.target.value)
            setError(null)
          }}
          className="w-full max-w-md rounded-md border bg-background px-3 py-2 font-normal"
        >
          <option value="">{t('invoices.line.chooseProduct')}</option>
          {variants.map((v) => (
            <option key={v.variant_id} value={v.variant_id}>
              {variantName(v)}
            </option>
          ))}
        </select>
      </label>
      {chosen && (
        <p className="text-sm text-muted-foreground">
          {chosen.cost === null
            ? t('invoices.line.noCostYet')
            : t('invoices.line.currentCost', { cost: chosen.cost })}
        </p>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm font-medium">
          {t('invoices.line.quantity')}
          <input
            type="text"
            inputMode="decimal"
            dir="ltr"
            autoComplete="off"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            className={field}
          />
        </label>
        <label className="flex flex-col gap-1 text-sm font-medium">
          {t('invoices.line.unitCost')}
          <input
            type="text"
            inputMode="decimal"
            dir="ltr"
            autoComplete="off"
            value={unitCost}
            onChange={(e) => setUnitCost(e.target.value)}
            className={field}
          />
        </label>
        <Button type="submit" disabled={busy}>
          {t('invoices.line.confirm')}
        </Button>
        <Button type="button" variant="ghost" disabled={busy} onClick={() => send({ action: 'skip' })}>
          {t('invoices.line.skip')}
        </Button>
      </div>
      {error && <ErrorLine code={error} />}
    </form>
  )
}
