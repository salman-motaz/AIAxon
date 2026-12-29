import { useEffect, useRef, useState, type ChangeEvent, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  CostsRejected,
  getCostHistory,
  getCosts,
  getShippingCost,
  putShippingCost,
  saveCosts,
  templateUrl,
  uploadCostsCsv,
  type CostHistoryRow,
  type CostsList,
  type LineError,
  type RowError,
  type ShippingCost,
  type VariantCost,
} from '@/api/costs'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; data: CostsList }

type History =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'ready'; rows: CostHistoryRow[] }

type CsvResult =
  | { state: 'saved'; saved: number; unchanged: number; skipped: number }
  | { state: 'rejected'; errors: LineError[] }
  | { state: 'error'; code: string }

// Shopify names the only variant of a simple product "Default Title": not worth showing.
const DEFAULT_VARIANT = 'Default Title'

// Arabic-Indic (٠-٩) and Persian (۰-۹) digits, as an Arabic or Persian keyboard types them.
const EASTERN_DIGITS = /[\u0660-\u0669\u06F0-\u06F9]/g

// The forms people type become one plain form: 0-9 digits, and "." as the point (the
// Arabic decimal separator "٫" and a single "," mean the point too). The API accepts the
// same forms; we send this normalised text.
function normaliseCost(typed: string): string {
  let value = typed
    .trim()
    .replace(EASTERN_DIGITS, (d) => String(d.charCodeAt(0) & 0xf)) // ٣ (U+0663) and ۳ (U+06F3) -> 3
    .replace(/\u066B/g, '.')
  // "12,5" -> "12.5". More than one comma (or a comma and a point) stays invalid: is it a
  // thousands separator? We do not guess with money.
  if ((value.match(/,/g) ?? []).length === 1 && !value.includes('.')) value = value.replace(',', '.')
  return value
}

// The same rules as the API (backend/app/costs/costs.py), checked here first so a typo
// shows at once. The API checks again: it is the one that decides.
function checkCost(typed: string): string | null {
  const value = normaliseCost(typed)
  if (!value) return 'empty'
  if (/^-[0-9]+(\.[0-9]+)?$/.test(value)) return 'negative'
  const match = /^([0-9]+)(\.([0-9]+))?$/.exec(value)
  if (!match) return 'invalid'
  if (match[3] && match[3].length > 2) return 'too_many_decimals'
  // Up to 14 digits before the point fit in the database (NUMERIC(18, 4)).
  if (match[1].replace(/^0+/, '').length > 14) return 'too_large'
  return null
}

// Display only. Intl formats the decimal string itself (not a float), so every digit is
// kept exactly; as many decimals as the string has, like the statistics screen.
function formatMoney(value: string, currency: string, language: string): string {
  const decimals = value.includes('.') ? value.split('.')[1].length : 0
  return new Intl.NumberFormat(language, {
    style: 'currency',
    currency,
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value as `${number}`)
}

function formatCount(value: number, language: string): string {
  return new Intl.NumberFormat(language).format(value)
}

// A UTC moment, shown in the store's time zone (like the statistics screen).
function formatMoment(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(
    new Date(iso),
  )
}

function variantName(v: VariantCost): string {
  return v.variant_title && v.variant_title !== DEFAULT_VARIANT
    ? `${v.product_title} – ${v.variant_title}`
    : v.product_title
}

// What the input of each variant starts with: its current cost, or empty.
function startingDrafts(data: CostsList): Record<string, string> {
  return Object.fromEntries(data.variants.map((v) => [v.variant_id, v.cost ?? '']))
}

// A row is changed when its (normalised) text differs from the saved cost. An empty
// input on a row without a cost is simply not filled in yet.
function changedRows(data: CostsList, drafts: Record<string, string>): VariantCost[] {
  return data.variants.filter((v) => normaliseCost(drafts[v.variant_id] ?? '') !== (v.cost ?? ''))
}

// Typed costs that are not saved yet survive a tab switch or a reload: they are kept in
// sessionStorage (this browser tab only), per store. Some browsers block storage and
// throw; typing then simply is not kept.
const draftsKey = (storeId: string) => `aiaxon.costDrafts.${storeId}`

function readKeptDrafts(storeId: string): Record<string, string> {
  try {
    const kept = JSON.parse(sessionStorage.getItem(draftsKey(storeId)) ?? '{}')
    return kept && typeof kept === 'object' ? kept : {}
  } catch {
    return {}
  }
}

function keepDrafts(storeId: string, changed: Record<string, string>) {
  try {
    if (Object.keys(changed).length === 0) sessionStorage.removeItem(draftsKey(storeId))
    else sessionStorage.setItem(draftsKey(storeId), JSON.stringify(changed))
  } catch {
    // ignore
  }
}

// The purchase costs screen (M-1.4): which variants have a cost, typing costs quickly,
// and filling them in a CSV file. Shows the same store as the other screens (chooseStore).
export function CostsScreen() {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  // What is typed in each input, by variant id. Kept as text, never turned into a number.
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({})
  const [onlyMissing, setOnlyMissing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [saveResult, setSaveResult] = useState<{ saved: number; unchanged: number } | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  // Saved, but loading the list again failed: said apart, so "saved" stays true. `after`
  // says which result it is shown under.
  const [reloadError, setReloadError] = useState<{ code: string; after: 'save' | 'csv' } | null>(null)
  // Raised after a save found errors: the effect below then focuses the first bad row.
  const [focusError, setFocusError] = useState(0)
  const [csvResult, setCsvResult] = useState<CsvResult | null>(null)
  const [histories, setHistories] = useState<Record<string, History>>({})
  // The cost inputs by variant id, so Enter can move to the next one.
  const inputs = useRef(new Map<string, HTMLInputElement>())

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const data = await getCosts(store.id)
        if (cancelled) return
        setLoad({ state: 'ready', storeId: store.id, data })
        // Typing kept from before, for variants that still exist.
        const drafts = startingDrafts(data)
        for (const [id, typed] of Object.entries(readKeptDrafts(store.id))) {
          if (id in drafts && typeof typed === 'string') drafts[id] = typed
        }
        setDrafts(drafts)
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  const data = load.state === 'ready' ? load.data : null
  const changed = data ? changedRows(data, drafts) : []
  const hasChanges = changed.length > 0

  // Keep only the changed values; a saved one drops out of the list by itself.
  const keptStore = load.state === 'ready' ? load.storeId : null
  useEffect(() => {
    if (!keptStore || !data) return
    keepDrafts(keptStore, Object.fromEntries(changedRows(data, drafts).map((v) => [v.variant_id, drafts[v.variant_id]])))
  }, [keptStore, data, drafts])

  // Closing or reloading the page with unsaved costs: the browser asks first.
  useEffect(() => {
    if (!hasChanges) return
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = '' // older browsers need this to show the question
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [hasChanges])

  // After a save with errors: go to the first bad row, so the owner sees what to fix.
  useEffect(() => {
    if (!focusError || !data) return
    const first = data.variants.find((v) => v.variant_id in rowErrors)
    const input = first && inputs.current.get(first.variant_id)
    if (input) {
      input.focus()
      input.scrollIntoView?.({ block: 'center' }) // missing in some test browsers
    }
    // Only when a save asks for it, not on every typed letter.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusError])

  function errorText(code: string): string {
    return t(`costs.errors.${code}`, { defaultValue: t('costs.errors.unknown') })
  }

  if (load.state === 'no-store') return <p>{t('costs.noStore')}</p>
  if (load.state === 'loading') return <p>{t('costs.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>

  const { storeId } = load
  const list = load.data
  const money = (v: string) => formatMoney(v, list.currency, lang)
  const count = (v: number) => formatCount(v, lang)
  const errorCount = Object.keys(rowErrors).length
  const visible = onlyMissing ? list.variants.filter((v) => v.cost === null) : list.variants

  // After a save or an upload: show what the server has now. Inputs the owner did not
  // touch (or that were just saved) take the new cost; other typing is kept.
  async function reload(sent: Set<string>, after: 'save' | 'csv') {
    let fresh: CostsList
    try {
      fresh = await getCosts(storeId)
    } catch (e) {
      setReloadError({ code: e instanceof ApiError ? e.code : 'unknown', after })
      return
    }
    setLoad({ state: 'ready', storeId, data: fresh })
    setDrafts((prev) => {
      const next = startingDrafts(fresh)
      for (const v of list.variants) {
        const typed = prev[v.variant_id]
        if (!sent.has(v.variant_id) && typed !== undefined && normaliseCost(typed) !== (v.cost ?? ''))
          next[v.variant_id] = typed
      }
      return next
    })
    setHistories({}) // a history shown before may be out of date now
  }

  function type(variantId: string, value: string) {
    setDrafts((prev) => ({ ...prev, [variantId]: value }))
    setRowErrors((prev) => {
      if (!(variantId in prev)) return prev
      const next = { ...prev }
      delete next[variantId]
      return next
    })
  }

  // Enter moves to the next cost, like a spreadsheet, so a long list is typed without the
  // mouse. On the last row it does nothing: saving is always the Save button's job.
  function onKeyDown(event: KeyboardEvent<HTMLInputElement>, variantId: string) {
    if (event.key !== 'Enter') return
    event.preventDefault()
    const index = visible.findIndex((v) => v.variant_id === variantId)
    const next = visible[index + 1] && inputs.current.get(visible[index + 1].variant_id)
    if (next) {
      next.focus()
      next.select() // typing replaces the old value
    }
  }

  // Errors on rows: shown on each row, counted in one alert, and the first bad row gets
  // the focus. A bad row hidden by "Only missing" must be seen, so the filter goes off.
  function showRowErrors(errors: Record<string, string>) {
    setRowErrors(errors)
    if (Object.keys(errors).length === 0) return
    if (list.variants.some((v) => v.variant_id in errors && v.cost !== null)) setOnlyMissing(false)
    setFocusError((n) => n + 1)
  }

  async function save() {
    setSaveResult(null)
    setSaveError(null)
    setReloadError(null)
    const errors: Record<string, string> = {}
    for (const v of changed) {
      const code = checkCost(drafts[v.variant_id] ?? '')
      if (code) errors[v.variant_id] = code
    }
    showRowErrors(errors)
    if (Object.keys(errors).length > 0 || changed.length === 0) return
    const sent = changed.map((v) => ({ variant_id: v.variant_id, cost: normaliseCost(drafts[v.variant_id] ?? '') }))
    setBusy(true)
    try {
      setSaveResult(await saveCosts(storeId, sent))
      await reload(new Set(sent.map((c) => c.variant_id)), 'save')
    } catch (e) {
      if (e instanceof CostsRejected) {
        showRowErrors(Object.fromEntries((e.errors as RowError[]).map((r) => [r.variant_id, r.code])))
      } else {
        setSaveError(e instanceof ApiError ? e.code : 'unknown')
      }
    } finally {
      setBusy(false)
    }
  }

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target
    const file = input.files?.[0]
    if (!file) return
    setCsvResult(null)
    setReloadError(null)
    setBusy(true)
    try {
      const result = await uploadCostsCsv(storeId, file)
      setCsvResult({ state: 'saved', ...result })
      await reload(new Set(), 'csv')
    } catch (e) {
      if (e instanceof CostsRejected) setCsvResult({ state: 'rejected', errors: e.errors as LineError[] })
      else setCsvResult({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
    } finally {
      setBusy(false)
      input.value = '' // choosing the same file again (after fixing it) uploads it again
    }
  }

  async function toggleHistory(variantId: string) {
    if (histories[variantId]) {
      setHistories((prev) => {
        const next = { ...prev }
        delete next[variantId]
        return next
      })
      return
    }
    setHistories((prev) => ({ ...prev, [variantId]: { state: 'loading' } }))
    let history: History
    try {
      history = { state: 'ready', rows: await getCostHistory(storeId, variantId) }
    } catch (e) {
      history = { state: 'error', code: e instanceof ApiError ? e.code : 'unknown' }
    }
    setHistories((prev) => (prev[variantId] ? { ...prev, [variantId]: history } : prev))
  }

  function sourceText(source: string | null): string {
    return source ? t(`costs.source.${source}`, { defaultValue: source }) : ''
  }

  function sinceText(since: string | null): string {
    return since === null ? t('costs.fromStart') : t('costs.since', { when: formatMoment(since, list.timezone, lang) })
  }

  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('costs.title')}</h2>
      <p className="text-sm">{t('costs.intro', { currency: list.currency })}</p>
      <p className="text-sm text-muted-foreground">{t('costs.whenApplies')}</p>
      <p className="text-sm text-muted-foreground">{t('costs.neverWritten')}</p>

      <ShippingCostSection storeId={storeId} />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium">
          {t('costs.missingCount', {
            count: list.counts.missing, // picks the plural form (Arabic has six)
            missing: count(list.counts.missing),
            total: count(list.counts.variants),
          })}
        </p>
        <Button
          type="button"
          size="sm"
          variant={onlyMissing ? 'default' : 'outline'}
          aria-pressed={onlyMissing}
          onClick={() => setOnlyMissing((v) => !v)}
        >
          {t('costs.onlyMissing')}
        </Button>
      </div>

      {visible.length === 0 ? (
        <p>{list.variants.length === 0 ? t('costs.empty') : t('costs.noneMissing')}</p>
      ) : (
        // On a phone the table is wider than the screen: it scrolls sideways inside this box.
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b">
                <th className="p-2 text-start">{t('costs.columns.product')}</th>
                <th className="p-2 text-start">{t('costs.columns.sku')}</th>
                <th className="p-2 text-start">{t('costs.columns.cost', { currency: list.currency })}</th>
                <th className="p-2 text-start">{t('costs.columns.source')}</th>
                <th className="p-2 text-start">
                  <span className="sr-only">{t('costs.columns.history')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {visible.map((v) => {
                const missing = v.cost === null
                const error = rowErrors[v.variant_id]
                const history = histories[v.variant_id]
                const name = variantName(v)
                return (
                  <CostRow
                    key={v.variant_id}
                    missing={missing}
                    history={history && <HistoryView history={history} money={money} moment={(iso) => formatMoment(iso, list.timezone, lang)} sourceText={sourceText} />}
                  >
                    <td className="p-2 text-start">
                      {name}
                      {v.product_status !== 'ACTIVE' && (
                        <span className="ms-2 text-muted-foreground">
                          ({t(`stats.status.${v.product_status}`, { defaultValue: v.product_status })})
                        </span>
                      )}
                      {/* Written in words too, not only a colour, so everyone can see it. */}
                      {missing && <p className="font-semibold text-destructive">{t('costs.missing')}</p>}
                    </td>
                    <td className="p-2 text-start">
                      <span dir="ltr">{v.sku ?? ''}</span>
                    </td>
                    <td className="p-2 text-start">
                      <input
                        ref={(el) => {
                          if (el) inputs.current.set(v.variant_id, el)
                          else inputs.current.delete(v.variant_id)
                        }}
                        type="text"
                        inputMode="decimal"
                        dir="ltr"
                        autoComplete="off"
                        aria-label={t('costs.costFor', { name })}
                        aria-invalid={error ? true : undefined}
                        aria-describedby={error ? `cost-error-${v.variant_id}` : undefined}
                        value={drafts[v.variant_id] ?? ''}
                        readOnly={busy} // what is being saved cannot change under it
                        onChange={(e) => type(v.variant_id, e.target.value)}
                        onKeyDown={(e) => onKeyDown(e, v.variant_id)}
                        className="w-28 rounded-md border px-2 py-1 text-start"
                      />
                      {error && (
                        <p id={`cost-error-${v.variant_id}`} className="text-xs text-destructive">
                          {errorText(error)}
                        </p>
                      )}
                    </td>
                    <td className="p-2 text-start">
                      {!missing && (
                        <>
                          {sourceText(v.source)}
                          <br />
                          <span className="text-muted-foreground">{sinceText(v.since)}</span>
                        </>
                      )}
                    </td>
                    <td className="p-2 text-start">
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-expanded={Boolean(history)}
                        aria-label={t('costs.historyFor', { name })}
                        onClick={() => toggleHistory(v.variant_id)}
                      >
                        {t('costs.history')}
                      </Button>
                    </td>
                  </CostRow>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" disabled={busy || changed.length === 0} onClick={save}>
          {t('costs.save')}
        </Button>
        <span className="text-sm text-muted-foreground">{t('costs.changedCount', { n: count(changed.length) })}</span>
      </div>
      {saveResult && (
        <p role="status">
          {t('costs.saved', { saved: count(saveResult.saved), unchanged: count(saveResult.unchanged) })}
        </p>
      )}
      {/* Gone by itself once every bad row is fixed (typing clears that row's error). */}
      {errorCount > 0 && (
        <p role="alert" className="text-sm text-destructive">
          {t('costs.rowErrors', { count: errorCount, n: count(errorCount) })}
        </p>
      )}
      {saveError && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(saveError)}
        </p>
      )}
      {reloadError?.after === 'save' && (
        <p role="alert" className="text-sm text-destructive">
          {t('costs.reloadFailed', { error: errorText(reloadError.code) })}
        </p>
      )}

      <h3 className="text-lg font-semibold">{t('costs.csvTitle')}</h3>
      <p className="text-sm text-muted-foreground">{t('costs.csvHelp')}</p>
      <div className="flex flex-wrap items-center gap-3">
        <a href={templateUrl(storeId)} download="costs.csv" className="text-sm font-medium underline">
          {t('costs.downloadTemplate')}
        </a>
        <label className="flex flex-wrap items-center gap-2 text-sm font-medium">
          {t('costs.uploadCsv')}
          <input type="file" accept=".csv,text/csv" disabled={busy} onChange={upload} className="text-sm" />
        </label>
      </div>
      {csvResult?.state === 'saved' && (
        <p role="status">
          {t('costs.csvSaved', {
            saved: count(csvResult.saved),
            unchanged: count(csvResult.unchanged),
            skipped: count(csvResult.skipped),
          })}
        </p>
      )}
      {reloadError?.after === 'csv' && (
        <p role="alert" className="text-sm text-destructive">
          {t('costs.reloadFailed', { error: errorText(reloadError.code) })}
        </p>
      )}
      {csvResult?.state === 'error' && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(csvResult.code)}
        </p>
      )}
      {csvResult?.state === 'rejected' && (
        <div role="alert" className="flex flex-col gap-1 rounded-md border border-destructive p-3 text-sm">
          <p className="font-semibold">{t('costs.csvRejected')}</p>
          <ul className="list-inside list-disc">
            {csvResult.errors.map((err, i) => (
              <li key={i}>
                {err.line === null
                  ? errorText(err.code)
                  : t('costs.line', { line: count(err.line), message: errorText(err.code) })}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

// A variant's row, and its history right under it when opened. A row without a cost gets
// a coloured background and a thick start border (and the words, in the row itself).
function CostRow({
  missing,
  history,
  children,
}: {
  missing: boolean
  history: ReactNode
  children: ReactNode
}) {
  return (
    <>
      <tr className={missing ? 'border-b border-s-4 border-s-destructive bg-destructive/10' : 'border-b'}>
        {children}
      </tr>
      {history && (
        <tr className="border-b">
          <td colSpan={5} className="p-2">
            {history}
          </td>
        </tr>
      )}
    </>
  )
}

function HistoryView({
  history,
  money,
  moment,
  sourceText,
}: {
  history: History
  money: (v: string) => string
  moment: (iso: string) => string
  sourceText: (s: string | null) => string
}) {
  const { t } = useTranslation()
  if (history.state === 'loading') return <p>{t('costs.loading')}</p>
  if (history.state === 'error')
    return <p role="alert">{t(`costs.errors.${history.code}`, { defaultValue: t('costs.errors.unknown') })}</p>
  if (history.rows.length === 0) return <p>{t('costs.historyEmpty')}</p>
  return (
    <table className="w-full text-xs">
      <thead>
        <tr className="border-b">
          <th className="p-1 text-start">{t('costs.historyColumns.cost')}</th>
          <th className="p-1 text-start">{t('costs.historyColumns.source')}</th>
          <th className="p-1 text-start">{t('costs.historyColumns.from')}</th>
          <th className="p-1 text-start">{t('costs.historyColumns.to')}</th>
        </tr>
      </thead>
      <tbody>
        {history.rows.map((row, i) => (
          <tr key={i}>
            <td className="p-1 text-start whitespace-nowrap">
              <span dir="ltr">{money(row.cost)}</span>
            </td>
            <td className="p-1 text-start">{sourceText(row.source)}</td>
            <td className="p-1 text-start">
              {row.valid_from === null ? t('costs.fromStartShort') : moment(row.valid_from)}
            </td>
            <td className="p-1 text-start">
              {row.valid_to === null ? t('costs.current') : moment(row.valid_to)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

type ShippingLoad =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'ready'; data: ShippingCost }

// What one delivery costs the owner (M-2.4). Shopify does not know what the courier
// charges the store, so the owner enters it; the Profit screen uses it for the
// contribution margin. It loads on its own: if it fails, the costs list still works.
function ShippingCostSection({ storeId }: { storeId: string }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const [load, setLoad] = useState<ShippingLoad>({ state: 'loading' })
  const [typed, setTyped] = useState('') // kept as text, never turned into a number
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let cancelled = false
    getShippingCost(storeId).then(
      (data) => {
        if (cancelled) return
        setLoad({ state: 'ready', data })
        setTyped(data.cost ?? '')
      },
      (e) => {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      },
    )
    return () => {
      cancelled = true
    }
  }, [storeId])

  function errorText(code: string): string {
    return t(`costs.errors.${code}`, { defaultValue: t('costs.errors.unknown') })
  }

  if (load.state === 'loading') return <p>{t('costs.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>

  const data = load.data
  const money = (v: string) => formatMoney(v, data.currency, lang)
  const moment = (iso: string) => formatMoment(iso, data.timezone, lang)
  // Newest first. Only dates are compared here, never money.
  const history = [...data.history].sort((a, b) => Date.parse(b.entered_at) - Date.parse(a.entered_at))

  async function save() {
    setSaved(false)
    const code = checkCost(typed) // the same rules as a purchase cost; the API checks again
    setError(code)
    if (code) return
    setBusy(true)
    try {
      const fresh = await putShippingCost(storeId, normaliseCost(typed))
      setLoad({ state: 'ready', data: fresh })
      setTyped(fresh.cost ?? '')
      setSaved(true)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-2 rounded-md border p-3">
      <h3 className="text-lg font-semibold">{t('costs.shipping.title')}</h3>
      <p className="text-sm">{t('costs.shipping.intro', { currency: data.currency })}</p>
      <p className="text-sm font-medium">
        {data.cost === null
          ? t('costs.shipping.none')
          : t('costs.shipping.current', {
              cost: money(data.cost),
              since: data.since === null ? t('costs.fromStart') : t('costs.since', { when: moment(data.since) }),
            })}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          inputMode="decimal"
          dir="ltr"
          autoComplete="off"
          aria-label={t('costs.shipping.label', { currency: data.currency })}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? 'shipping-cost-error' : undefined}
          value={typed}
          readOnly={busy}
          onChange={(e) => {
            setTyped(e.target.value)
            setError(null)
            setSaved(false)
          }}
          className="w-28 rounded-md border px-2 py-1 text-start"
        />
        <Button type="button" size="sm" disabled={busy} onClick={save}>
          {t('costs.shipping.save')}
        </Button>
      </div>
      {error && (
        <p id="shipping-cost-error" role="alert" className="text-sm text-destructive">
          {errorText(error)}
        </p>
      )}
      {saved && <p role="status">{t('costs.shipping.saved')}</p>}
      {history.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-medium">{t('costs.shipping.history')}</summary>
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b">
                <th className="p-1 text-start">{t('costs.historyColumns.cost')}</th>
                <th className="p-1 text-start">{t('costs.historyColumns.from')}</th>
                <th className="p-1 text-start">{t('costs.historyColumns.to')}</th>
              </tr>
            </thead>
            <tbody>
              {history.map((row, i) => (
                <tr key={i}>
                  <td className="p-1 text-start whitespace-nowrap">
                    <span dir="ltr">{money(row.cost)}</span>
                  </td>
                  <td className="p-1 text-start">
                    {row.valid_from === null ? t('costs.fromStartShort') : moment(row.valid_from)}
                  </td>
                  <td className="p-1 text-start">{row.valid_to === null ? t('costs.current') : moment(row.valid_to)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  )
}
