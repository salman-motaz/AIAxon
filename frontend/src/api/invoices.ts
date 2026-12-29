// Supplier invoices (S-4.2). The API reads the file and proposes lines; a cost is saved
// only when the owner confirms a line. Money and quantities are decimal strings.

import { request } from '@/api/decisions'

export type LineStatus = 'proposed' | 'confirmed' | 'skipped'

export type InvoiceLine = {
  id: string
  line_no: number
  description: string // as read from the invoice
  quantity: string
  unit_cost: string // without VAT
  line_total: string // as read; needs_check when quantity x unit_cost differs from it
  needs_check: boolean
  variant_id: string | null // proposed, then confirmed
  status: LineStatus
}

export type Invoice = {
  id: string
  file_name: string
  uploaded_at: string
  status: 'read' | 'confirmed' | 'failed'
  reader: 'tesseract' | 'fake'
  error: string | null // why nothing was read (only in the upload's answer)
  lines: InvoiceLine[]
}

export type InvoiceList = {
  reader: 'tesseract' | 'fake' // 'fake' = no OCR: text files only
  currency: string
  invoices: Invoice[]
}

export type LineAnswer = { line: InvoiceLine; invoice_status: Invoice['status']; cost_changed: boolean }

export const MAX_FILE_BYTES = 5_000_000
export const ACCEPTED = '.png,.jpg,.jpeg,.pdf,.txt'

// By the file's ending: some browsers give no type, or an odd one, for a file.
const TYPES: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  pdf: 'application/pdf',
  txt: 'text/plain',
}

export function listInvoices(storeId: string): Promise<InvoiceList> {
  return request<InvoiceList>(`/api/stores/${storeId}/invoices`)
}

// The file itself is the request body, like the costs CSV: no multipart form.
export function uploadInvoice(storeId: string, file: File): Promise<Invoice> {
  const type = TYPES[file.name.split('.').pop()?.toLowerCase() ?? ''] ?? file.type
  const query = new URLSearchParams({ file_name: file.name })
  return request<Invoice>(`/api/stores/${storeId}/invoices?${query}`, {
    method: 'POST',
    headers: { 'Content-Type': type || 'application/octet-stream' },
    body: file,
  })
}

export function decideLine(
  storeId: string,
  invoiceId: string,
  lineId: string,
  body:
    | { action: 'confirm'; variant_id: string; unit_cost: string; quantity: string }
    | { action: 'skip' },
): Promise<LineAnswer> {
  return request<LineAnswer>(`/api/stores/${storeId}/invoices/${invoiceId}/lines/${lineId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}
