// ── Connectivity signal ───────────────────────────────────────────────────
// Any HTTP answer from the server (other than a gateway error) proves the
// network path works. useSync listens for this and flips the app back online
// even if its own probe failed/timed out — so a real request can never be
// blocked by a stale "offline" flag.
function signalServerReachable(res) {
  const s = res && res.status
  if (s && s !== 502 && s !== 503 && s !== 504) {
    try { window.dispatchEvent(new Event('knit:api-ok')) } catch { /* ignore */ }
  }
}

// ── CSRF ──────────────────────────────────────────────────────────────────
let _csrf = ''

function getCookieValue(name) {
  return document.cookie
    .split('; ')
    .find(r => r.startsWith(name + '='))
    ?.split('=')[1] || ''
}

export async function ensureCSRF() {
  // 1. Already cached
  if (_csrf) return _csrf
  // 2. Injected by Jinja (production)
  if (window.csrf_token) { _csrf = window.csrf_token; return _csrf }
  // 3. Cookie fallback
  const cookie = getCookieValue('csrftoken') || getCookieValue('X-Frappe-CSRF-Token')
  if (cookie) { _csrf = cookie; return _csrf }
  // 4. Fetch from Server Script (dev proxy)
  try {
    const r = await fetch('/api/method/knit_get_csrf', { credentials: 'include' })
    if (r.ok) {
      const d = await r.json()
      if (d?.message) { _csrf = d.message; window.csrf_token = d.message }
      else console.warn('ensureCSRF: knit_get_csrf returned no token (no session/sid cookie?)')
    } else {
      console.warn('ensureCSRF: knit_get_csrf HTTP', r.status)
    }
  } catch(e) {
    console.warn('ensureCSRF: knit_get_csrf failed', e)
  }
  return _csrf
}

// Forget the cached CSRF token so the next ensureCSRF() call re-fetches it.
// Required after login/logout, since both actions issue a brand new session
// (and therefore a brand new token) — reusing the old one causes silent
// CSRFTokenError 403s on the very next authenticated request.
export function resetCSRF() {
  _csrf = ''
  window.csrf_token = ''
}

export async function initCSRF() {
  window.__FRAPPE_SESSION__ = {
    user: decodeURIComponent(getCookieValue('user_id') || '') || 'Guest',
    base_url: ''
  }
  // Pre-warm the token so first API call doesn't need to fetch it
  await ensureCSRF()
  // Keep csrf_token on the session object too — logout()/other callers read
  // it from here, and previously this field was silently dropped because
  // this function replaces window.__FRAPPE_SESSION__ wholesale.
  window.__FRAPPE_SESSION__.csrf_token = _csrf
  console.log('Session user:', window.__FRAPPE_SESSION__.user, '| CSRF:', _csrf ? '✓' : '✗')
}

// True once we've established the browser holds a real (non-Guest) Frappe
// session. Call initCSRF() first so window.__FRAPPE_SESSION__ is current.
export function isLoggedIn() {
  const user = window.__FRAPPE_SESSION__?.user
  return !!user && user !== 'Guest'
}

// ── Session expiry ────────────────────────────────────────────────────────
// The knit endpoints no longer allow Guest access. When a session expires
// (or is logged out elsewhere) the server answers 401/403 — previously those
// calls silently succeeded as "Guest", which is how 210 rolls ended up owned
// by Guest. Callers (notably the offline sync queue) must be able to tell
// "your session is gone, log in again" apart from a real server/validation
// error, so they can keep the work instead of marking it failed.
export class SessionExpiredError extends Error {
  constructor(message = 'Your session has expired. Please log in again.') {
    super(message)
    this.name = 'SessionExpiredError'
  }
}

export function isSessionExpiredError(err) {
  return !!err && (err instanceof SessionExpiredError || err.name === 'SessionExpiredError')
}

let _expiryAnnounced = false

function markSessionExpired() {
  if (window.__FRAPPE_SESSION__) window.__FRAPPE_SESSION__.user = 'Guest'
  resetCSRF()
  if (!_expiryAnnounced) {
    _expiryAnnounced = true
    try { window.dispatchEvent(new Event('knit:session-expired')) } catch { /* ignore */ }
  }
}

// Ask the server who we are. Only a definite "Guest"/unauthenticated answer
// counts as expired — a network failure here is NOT treated as a logout.
async function sessionIsGone() {
  try {
    const r = await fetch('/api/method/frappe.auth.get_logged_user', {
      credentials: 'include', cache: 'no-store'
    })
    if (r.status === 401 || r.status === 403) return true
    if (!r.ok) return false
    const d = await r.json().catch(() => ({}))
    return !d?.message || d.message === 'Guest'
  } catch {
    return false
  }
}

// Throws SessionExpiredError when a failed response is due to a missing
// session. A 403 can also mean "logged in but not permitted", so confirm
// with the server before deciding.
async function throwIfSessionExpired(res, data) {
  if (res.ok) return
  const authish = res.status === 401 || res.status === 403 ||
    /AuthenticationError|SessionExpired|CSRFTokenError/.test(String(data?.exc_type || data?.exc || ''))
  if (!authish) return
  if (await sessionIsGone()) {
    markSessionExpired()
    throw new SessionExpiredError()
  }
}

// Called after a successful login so a later expiry is announced again.
export function clearSessionExpiredFlag() { _expiryAnnounced = false }

// ── Core fetch helpers ────────────────────────────────────────────────────
export async function call(method, args = {}) {
  const token = await ensureCSRF()
  const body = new URLSearchParams()
  for (const [k, v] of Object.entries(args)) {
    // Skip omitted/absent params entirely rather than letting
    // URLSearchParams.append coerce `undefined`/`null` into the literal
    // string "undefined"/"null" — that string then reaches the Python
    // method as a real (invalid) value instead of the missing arg its
    // `=None` default expects, which for a Link field trips validation
    // with a confusing "Could not find <Field>: undefined" error.
    if (v === undefined || v === null) continue
    body.append(k, typeof v === 'object' ? JSON.stringify(v) : v)
  }
  const res = await fetch(`/api/method/${method}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded',
      'X-Frappe-CSRF-Token': token
    },
    body: body.toString(),
    credentials: 'include'
  })
  signalServerReachable(res)
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok || data.exc) throw serverError(data, res)
  return data
}

// An error the ERP actually answered with (validation, not found, permission…),
// as opposed to a network failure (fetch throws TypeError) or the ERP being
// down. `httpStatus` lets callers tell "the server refused this" from "the
// server could not be reached".
function serverError(data, res) {
  const e = new Error(extractServerError(data, res.statusText))
  e.isServerError = true
  e.httpStatus = res.status
  e.excType = data?.exc_type || null
  return e
}

// True when retrying the same request can never succeed: the ERP answered
// with a 4xx (ValidationError 417, DoesNotExist 404, DuplicateEntry 409,
// not-permitted 403…) or an error inside a 200 reply. 5xx and network errors
// are treated as temporary.
export function isPermanentServerError(err) {
  if (!err?.isServerError) return false
  const s = err.httpStatus || 0
  return (s >= 400 && s < 500) || (s >= 200 && s < 300)
}

// Turn Frappe's error payload into a short human-readable message
// instead of dumping the entire Python traceback into the UI.
function extractServerError(data, fallback = 'Request failed') {
  // 1. _server_messages: JSON array of JSON strings, last one is most relevant
  try {
    const msgs = JSON.parse(data._server_messages || '[]')
    if (msgs.length) {
      const last = JSON.parse(msgs[msgs.length - 1])
      const text = String(last.message || last)
        .replace(/<[^>]+>/g, '')   // strip HTML tags
        .trim()
      if (text) return text
    }
  } catch { /* fall through */ }
  // 2. data.exception: "module.path.ErrorClass: message" — keep the message part
  if (data.exception) {
    const parts = String(data.exception).split(':')
    return (parts.length > 1 ? parts.slice(1).join(':') : parts[0]).trim()
  }
  // 3. Last line of the traceback, if that's all we have
  if (data.exc) {
    try {
      const tb = JSON.parse(data.exc)
      const lines = String(tb[0] || '').trim().split('\n')
      return lines[lines.length - 1].trim()
    } catch { /* fall through */ }
  }
  return fallback
}

export async function getList(doctype, { filters = [], orFilters = [], fields = ['name'], limit = 200, start = 0, orderBy } = {}) {
  const params = new URLSearchParams({
    filters: JSON.stringify(filters),
    fields: JSON.stringify(fields),
    limit_page_length: limit,
    limit_start: start,
    ...(orFilters && orFilters.length ? { or_filters: JSON.stringify(orFilters) } : {}),
    ...(orderBy ? { order_by: orderBy } : {})
  })
  const res = await fetch(`/api/resource/${encodeURIComponent(doctype)}?${params}`, {
    credentials: 'include'
  })
  signalServerReachable(res)
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok) throw new Error(data.exc || res.statusText)
  return data.data || []
}

// Paginated variant of getList — fetches EVERY matching row, not just the
// first page. Frappe's REST list endpoint silently truncates at whatever
// limit_page_length you pass, and with no explicit order_by it sorts by
// "modified desc" across the WHOLE doctype (not just this app's records) —
// so a plain single-request limit can drop rows in an unpredictable way
// (e.g. an entire warehouse building missing from the dropdown because its
// records happen to be older than 500 other, unrelated warehouses site-wide).
// Pages through with limit_start until a page comes back short.
export async function getAllList(doctype, { filters = [], orFilters = [], fields = ['name'], pageSize = 500, orderBy = 'name asc', maxPages = 40 } = {}) {
  const all = []
  let start = 0
  for (let page = 0; page < maxPages; page++) {
    const params = new URLSearchParams({
      filters: JSON.stringify(filters),
      fields: JSON.stringify(fields),
      limit_page_length: pageSize,
      limit_start: start,
      order_by: orderBy,
      ...(orFilters && orFilters.length ? { or_filters: JSON.stringify(orFilters) } : {})
    })
    const res = await fetch(`/api/resource/${encodeURIComponent(doctype)}?${params}`, {
      credentials: 'include'
    })
    signalServerReachable(res)
    const data = await res.json().catch(() => ({}))
    await throwIfSessionExpired(res, data)
    if (!res.ok) throw new Error(data.exc || res.statusText)
    const rows = data.data || []
    all.push(...rows)
    if (rows.length < pageSize) break // last page reached
    start += pageSize
  }
  return all
}

export async function getDoc(doctype, name) {
  const res = await fetch(
    `/api/resource/${encodeURIComponent(doctype)}/${encodeURIComponent(name)}`,
    { credentials: 'include' }
  )
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok) throw new Error(data.exc || res.statusText)
  return data.data
}

export async function createDoc(doctype, doc) {
  const token = await ensureCSRF()
  const res = await fetch(`/api/resource/${encodeURIComponent(doctype)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Frappe-CSRF-Token': token },
    body: JSON.stringify(doc),
    credentials: 'include'
  })
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok) throw new Error(data.exc || res.statusText)
  return data.data
}

export async function updateDoc(doctype, name, doc) {
  const token = await ensureCSRF()
  const res = await fetch(
    `/api/resource/${encodeURIComponent(doctype)}/${encodeURIComponent(name)}`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-Frappe-CSRF-Token': token },
      body: JSON.stringify(doc),
      credentials: 'include'
    }
  )
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok) throw new Error(data.exc || res.statusText)
  return data.data
}

// ── Domain helpers ────────────────────────────────────────────────────────
// The signed-in user's own Employee record, via a server method. Reading it
// through /api/resource/Employee needed read permission on all Employees,
// which operators don't have (PermissionError traceback on login). The
// server always uses the session user, so `username` is ignored.
export async function getEmployeeDetails(_username) {
  const resp = await call('knit_get_my_employee', {})
  const rows = resp?.message
  return Array.isArray(rows) ? rows : (rows ? [rows] : [])
}

export const fetchJobCards = (username, designation, employeeId) => {
  const filters = [['Job Card', 'docstatus', '!=', 2]]
  if (designation === 'Knitting Operator' || designation === 'Senior Knitting Operator') {
    // Filter by employee ID (e.g. E254) in time logs — set when supervisor assigns
    const empFilter = employeeId || username
    filters.push(['Job Card Time Log', 'employee', '=', empFilter])
  }
  return getList('Job Card', {
    filters,
    fields: [
      'name', 'work_order', 'production_item', 'item_name',
      'commercial_name', 'color', 'width',
      'status', 'workstation', 'for_quantity',
      'total_completed_qty as produced_qty',
      'project', 'docstatus', 'quality_inspection', 'stock_uom'
    ],
    limit: 500,
    orderBy: 'modified desc'
  })
}

// Fetch current employee assignments (from Job Card Time Log) for a set of
// job cards in ONE query. Returns a map: { [jobCardName]: {employee, custom_employee_name} }.
// Kept separate from fetchJobCards so it can never distort the main list.
// Work orders with item, qty, and job card count (via knit_get_work_orders
// Server Script). Returns [{name, production_item, item_name, qty,
// produced_qty, status, job_card_count}].
export async function fetchWorkOrders() {
  const resp = await call('knit_get_work_orders', {})
  return resp?.message || []
}

export async function fetchJobCardAssignments(jobCardNames = []) {
  if (!jobCardNames.length) return {}
  // Uses the knit_get_job_card_assignments Server Script — child-table
  // (Job Card Time Log) rows can't be listed via /api/resource, so we query
  // server-side. Returns [{job_card, employee, custom_employee_name}].
  const resp = await call('knit_get_job_card_assignments', { job_cards: jobCardNames })
  const rows = resp?.message || []
  const map = {}
  for (const r of rows) {
    if (r.job_card && !map[r.job_card]) {
      map[r.job_card] = { employee: r.employee, custom_employee_name: r.custom_employee_name }
    }
  }
  return map
}

export const createRollInERP         = (data) => createDoc('Roll', data)
export const createQualityInspection = (data) => createDoc('Quality Inspection', data)

export const getQIParameters = () =>
  getList('Quality Inspection Parameter', { filters: [], fields: ['*'] })

export const startJobCard = (jobCardId) =>
  call('frappe.client.set_value', {
    doctype: 'Job Card', name: jobCardId,
    fieldname: 'status', value: 'Work In Progress'
  })

export const createPickingEntry    = (data) => call('pranera_knit.api.knit.create_roll_picking_entry', data)
export const submitRollPackingList = (jobcard, work_order) =>
  call('pranera_knit.api.knit.submit_roll_packing_list', { jobcard, work_order })

export const syncItems = () =>
  getAllList('Item', {
    filters: [['Item', 'disabled', '=', 0]],
    fields: ['name', 'item_code', 'item_name', 'stock_uom', 'quality_inspection_template', 'has_batch_no', 'modified'],
    pageSize: 500
  })

export const syncWorkOrders = () =>
  getAllList('Work Order', {
    filters: [['Work Order', 'docstatus', '!=', 2]],
    fields: ['name', 'production_item', 'item_name', 'status', 'qty', 'produced_qty', 'modified'],
    pageSize: 500,
    orderBy: 'modified desc'
  })

export const syncBatches    = () => getAllList('Batch',     { fields: ['name', 'item', 'expiry_date', 'modified'], pageSize: 500, orderBy: 'modified desc' })
export const syncWarehouses = () => getAllList('Warehouse', { fields: ['name', 'warehouse_name', 'modified'],      pageSize: 500, orderBy: 'name asc' })

// NAP building warehouses only (leaf, enabled) — Stock page dropdown.
export const syncNapWarehouses = () => getAllList('Warehouse', {
  filters: [['Warehouse', 'name', 'like', 'NAP%'], ['Warehouse', 'is_group', '=', 0], ['Warehouse', 'disabled', '=', 0]],
  fields: ['name', 'warehouse_name', 'modified'], pageSize: 500, orderBy: 'name asc',
})

// Stock Entries (parent doctype — listable via /api/resource)
export const syncStockEntries = () =>
  getAllList('Stock Entry', {
    filters: [['Stock Entry', 'docstatus', '=', 1]],
    fields: ['name', 'purpose', 'stock_entry_type', 'work_order', 'posting_date', 'modified'],
    pageSize: 500,
    orderBy: 'modified desc'
  })

// Purchase Orders / Subcontracting Orders — used by the Roll-wise Pick List's
// "From Purchase Order" / "To|From Subcontracting Order" pick types. These were
// missing entirely before, so those pick types always showed "No matches".
export const syncPurchaseOrders = () =>
  getAllList('Purchase Order', {
    filters: [['Purchase Order', 'docstatus', '!=', 2]],
    fields: ['name', 'supplier', 'status', 'transaction_date', 'modified'],
    pageSize: 500,
    orderBy: 'modified desc'
  })

export const syncSubcontractingOrders = () =>
  getAllList('Subcontracting Order', {
    filters: [['Subcontracting Order', 'docstatus', '!=', 2]],
    fields: ['name', 'supplier', 'status', 'transaction_date', 'modified', 'purchase_order'],
    pageSize: 500,
    orderBy: 'modified desc'
  })

// Time Logs: Job Card Time Log is a CHILD table (not listable via /api/resource),
// so cache the parent Job Cards' timing instead. Kept lightweight; these caches
// aren't consumed by any offline feature yet, so this just prevents sync errors.
export const syncTimeLogs = () =>
  getAllList('Job Card', {
    filters: [['Job Card', 'docstatus', '=', 1]],
    fields: ['name', 'employee', 'actual_start_date as from_time', 'total_time_in_mins', 'modified'],
    pageSize: 500,
    orderBy: 'modified desc'
  })
export const syncJobCards   = () =>
  getAllList('Job Card', {
    filters: [['Job Card', 'docstatus', '!=', 2]],
    fields: ['name', 'work_order', 'production_item', 'item_name', 'status', 'workstation', 'modified'],
    pageSize: 500,
    orderBy: 'modified desc'
  })
export const syncQIParameters = () => getAllList('Quality Inspection Parameter', { fields: ['*'], pageSize: 500 })

// Cache the active employee directory for offline assignment
export const syncEmployees = () =>
  getAllList('Employee', {
    filters: [['Employee', 'status', '=', 'Active']],
    fields: ['name', 'employee_name', 'designation', 'user_id', 'modified'],
    pageSize: 500
  })


export const getWorkOrderDetails           = (name) => getDoc('Work Order',           name)
export const getPurchaseOrderDetails       = (name) => getDoc('Purchase Order',        name)
export const getSubcontractingOrderDetails = (name) => getDoc('Subcontracting Order',  name)
export const getStockEntryDetails          = (name) => getDoc('Stock Entry',           name)
export const getBatchDetails               = (name) => getDoc('Batch',                 name)

// Batches for a project (optionally scoped to a work order), matching the
// "{project}/{workOrder}/{job_card}" batch_id naming convention used across
// the whole app (mirrors Node's /api/getBatchesForProject exactly).
export async function getBatchesForProject(project, workOrder) {
  const pattern = workOrder ? `${project}/${workOrder}/%` : `${project}/%`
  const rows = await getList('Batch', {
    filters: [['Batch', 'batch_id', 'like', pattern]],
    fields: ['name', 'batch_id', 'item', 'batch_qty', 'stock_uom'],
    limit: 500
  })
  // Extra client-side safety filter — same double-check the Node endpoint does.
  const expectedPrefix = workOrder ? `${project}/${workOrder}/` : `${project}/`
  return rows
    .filter(b => (b.batch_id || b.name || '').startsWith(expectedPrefix))
    .map(b => ({
      name: b.name,
      batch_id: b.batch_id || b.name,
      item: b.item,
      item_code: b.item,
      batch_qty: b.batch_qty,
      stock_uom: b.stock_uom
    }))
}

// Rolls for a given batch — live query against ERPNext's Roll doctype
// (not a stale local cache), matching the fix applied to Node's
// /api/getRollsForBatch.
export const getRollsForBatch = (batchName) =>
  getList('Roll', {
    filters: [
      ['Roll', 'batch', '=', batchName],
      ['Roll', 'docstatus', '!=', 2]
    ],
    fields: ['name', 'roll_no', 'item_code', 'batch', 'roll_weight', 'total_qty', 'stock_uom'],
    limit: 1000
  }).then(rows => rows.map(r => ({
    roll_no: r.roll_no || r.name,
    item_code: r.item_code || '',
    batch: r.batch || batchName,
    roll_weight: (r.stock_uom || '').toLowerCase() === 'pcs' ? (r.total_qty || 0) : (r.roll_weight || 0),
    stock_uom: r.stock_uom || 'Kg'
  })))

// Rolls for a given job card — used to filter the roll dropdown when a
// Job Card is selected on the Roll-wise Pick List page.
export const getRollsForJobCard = (jobCardName) =>
  getList('Roll', {
    filters: [['Roll', 'job_card', '=', jobCardName]],
    fields: ['name', 'roll_no', 'item_code', 'item_name', 'batch', 'roll_weight', 'total_qty', 'stock_uom'],
    limit: 1000
  }).then(rows => rows.map(r => ({
    roll_no: r.roll_no || r.name,
    job_card: jobCardName,
    item_code: r.item_code,
    item_name: r.item_name,
    batch_no: r.batch,
    qty: (r.stock_uom || '').toLowerCase() === 'pcs' ? (r.total_qty || 0) : (r.roll_weight || 0),
    uom: r.stock_uom || 'Kg'
  })))

// Submitted Job Cards for a work order — populates the (optional) Job Card
// filter on the Roll-wise Pick List page.
export const getJobCardsForWorkOrder = (workOrderName) =>
  getList('Job Card', {
    filters: [
      ['Job Card', 'work_order', '=', workOrderName],
      ['Job Card', 'docstatus', '=', 1]
    ],
    fields: ['name', 'work_order', 'production_item', 'item_name', 'status'],
    limit: 500,
    orderBy: 'creation asc'
  })

// Find a Roll doc by its roll_no field (roll_no is not always the same as
// the document name), used when a barcode is scanned or a roll no is typed.
export const findRollByRollNo = (rollNo) =>
  getList('Roll', {
    filters: [['Roll', 'roll_no', '=', rollNo]],
    fields: ['name', 'roll_no', 'item_code', 'batch', 'roll_weight', 'total_qty', 'stock_uom', 'warehouse'],
    limit: 1
  }).then(rows => rows[0] || null)

// Recent rolls — used by the "Manual Roll Pick" pick type, which lets the
// user search any roll directly without first picking a Work Order/Batch.
export const getRecentRolls = () =>
  getList('Roll', {
    fields: ['name', 'roll_no', 'item_code', 'batch', 'roll_weight', 'total_qty', 'stock_uom'],
    limit: 500,
    orderBy: 'creation desc'
  })

export const callMethod     = call
export const getCurrentUser = () => call('frappe.auth.get_logged_user')

export const getMTMNo = (jobCardId) =>
  getList('Job Card', {
    filters: [['Job Card', 'name', '=', jobCardId]],
    fields: ['name', 'work_order', 'production_item', 'custom_mtm_no'],
    limit: 1
  })

// ── Offline roll number sequencing ───────────────────────────────────────────
// Fetches the last ERP roll number and caches it in localStorage.
// Offline rolls increment from this value so they match ERP's sequence.

const ROLL_SEQ_KEY   = 'KNIT_LAST_ROLL_NO'
const ROLL_SEQ_TS    = 'KNIT_LAST_ROLL_TS'
const SEQ_TTL_MS     = 5 * 60 * 1000   // re-fetch from ERP every 5 minutes when online

export async function getLastRollNo() {
  try {
    const res = await call('knit_get_last_roll_no')
    const no  = parseInt(res?.message || 0, 10)
    if (no > 0) {
      localStorage.setItem(ROLL_SEQ_KEY, String(no))
      localStorage.setItem(ROLL_SEQ_TS, String(Date.now()))
    }
    return no
  } catch(e) {
    console.warn('getLastRollNo failed:', e.message)
    return parseInt(localStorage.getItem(ROLL_SEQ_KEY) || '0', 10)
  }
}

// nextOfflineRollNo() was removed: guessing the next roll number on the
// device collided with numbers the ERP gave other machines meanwhile. Offline
// rolls now run under an OFFLINE-… provisional id (CreateRollPage) and get
// their real number from knit_save_roll_data when they sync.

export function isCachedRollNoStale() {
  const ts = parseInt(localStorage.getItem(ROLL_SEQ_TS) || '0', 10)
  return Date.now() - ts > SEQ_TTL_MS
}

// ── Pick Order (supervisor-assigned pick tasks) ──────────────────────────────
export const getMyPickOrders = () =>
  call('pranera_knit.api.pick_order.get_my_pick_orders').then(r => r.message || [])

export const getPickOrderDetail = (name) =>
  call('pranera_knit.api.pick_order.get_pick_order_detail', { name }).then(r => r.message)

// chosenBatch: the batch the worker picked after the server answered
// { needs_batch_choice: true, candidates } (roll's batch was repacked into
// several batches). Omit on a normal scan.
export const scanPickOrderRoll = (pickOrder, rollNo, sourceWarehouse, chosenBatch = null) =>
  call('pranera_knit.api.pick_order.scan_pick_order_roll', {
    pick_order: pickOrder, roll_no: rollNo, source_warehouse: sourceWarehouse,
    ...(chosenBatch ? { chosen_batch: chosenBatch } : {})
  }).then(r => r.message)

// Add these 4 exports to frontend/src/api/frappe.js, right after the
// existing scanPickOrderRoll export (in the "Pick Order" section).
// Do NOT overwrite the whole file with this — it's a snippet to insert.

export const removeScannedRoll = (pickOrder, rollNo, qiReport = null) =>
  call('pranera_knit.api.pick_order.remove_scanned_roll', {
    pick_order: pickOrder, roll_no: rollNo, qi_report: qiReport
  }).then(r => r.message)

// Persists the worker's Source/Target Warehouse choice for this execution
// session, independent of scanning — so a resumed session (refresh, next
// shift, different device) shows the same choice instead of snapping back
// to the Assignment's original warehouses. Pass only the one(s) that changed.
export const updatePickOrderExecution = (pickOrder, { sourceWarehouse, targetWarehouse } = {}) =>
  call('pranera_knit.api.pick_order.update_pick_order_execution', {
    pick_order: pickOrder,
    source_warehouse: sourceWarehouse,
    target_warehouse: targetWarehouse,
  }).then(r => r.message)

// submitStockEntry: true (default) submits the Stock Entry immediately —
// "Create Pick Entry - Submit". false leaves it as a draft for later
// review — "Create Pick Entry - Draft". The Roll Wise Pick List is always
// submitted either way; this only affects the Stock Entry's docstatus.
export const submitPickOrder = (pickOrder, postingDate, submitStockEntry = true) =>
  call('pranera_knit.api.pick_order.submit_pick_order', {
    pick_order: pickOrder, posting_date: postingDate,
    submit_stock_entry: submitStockEntry ? 1 : 0,
  }).then(r => r.message)

export const searchWorkOrdersForPickOrder = (txt) =>
  call('pranera_knit.api.pick_order.search_work_orders', { txt }).then(r => r.message || [])

export const searchSalesOrdersForPickOrder = (txt) =>
  call('pranera_knit.api.pick_order.search_sales_orders', { txt }).then(r => r.message || [])

export const searchBatchesForPickOrder = (txt) =>
  call('pranera_knit.api.pick_order.search_batches', { txt }).then(r => r.message || [])

export const searchAssignableUsers = (txt) =>
  call('pranera_knit.api.pick_order.search_assignable_users', { txt }).then(r => r.message || [])

// { building, source: [...], target: [...] } — source limited to the user's
// Assigned Building (all for System Managers / users without one).
export const getPickOrderWarehouses = () =>
  call('pranera_knit.api.warehouse_query.get_pick_order_warehouses').then(r => r.message)

// Batch Items row on Create Pick Order: { item, stock_uom, building,
// warehouses: [{ warehouse, qty }] } — the user's building, stock first.
export const getBatchPickInfo = (batch) =>
  call('pranera_knit.api.warehouse_query.get_batch_pick_info', { batch }).then(r => r.message)

export const createPickOrder = (payload) =>
  call('pranera_knit.api.pick_order.create_pick_order', payload).then(r => r.message)

// ── Create Rolls page (Cut Rolls / Purchase Order / Subcontract Order) ──────
// Backed by Server Scripts already live on erp.pranera.in:
// knit_cut_roll, knit_create_po_so_roll, knit_get_po_items, knit_get_so_items.
// All three roll-creation paths share the same "next numeric roll_no, not a
// KCC-prefixed one" sequence (MAX(CAST(name AS UNSIGNED)) WHERE name REGEXP
// '^[0-9]+$'), enforced server-side — nothing to duplicate here.

export const getPOItems = (purchaseOrder) =>
  call('pranera_knit.api.order_rolls.get_po_items', { purchase_order: purchaseOrder }).then(r => r.message || [])

export const getSOItems = (subcontractingOrder) =>
  call('knit_get_so_items', { subcontracting_order: subcontractingOrder }).then(r => r.message || [])

export const createPOSORoll = (payload) =>
  call('knit_create_po_so_roll', payload).then(r => r.message)

// Purchase / Subcontract Order tabs (pranera_knit/api/order_rolls.py): only
// batches actually received on that order's submitted receipts, with
// received qty, rolls already made and what's left; and one-or-many roll
// creation against such a batch.
const ORDER_ROLLS_API = 'pranera_knit.api.order_rolls'
export const getReceivedBatches = ({ itemCode, purchaseOrder, subcontractingOrder }) =>
  call(`${ORDER_ROLLS_API}.get_received_batches`, {
    item_code: itemCode,
    purchase_order: purchaseOrder || undefined,
    subcontracting_order: subcontractingOrder || undefined,
  }).then(r => r.message || [])

export const getDraftReceipts = ({ itemCode, purchaseOrder, subcontractingOrder }) =>
  call(`${ORDER_ROLLS_API}.get_draft_receipts`, {
    item_code: itemCode,
    purchase_order: purchaseOrder || undefined,
    subcontracting_order: subcontractingOrder || undefined,
  }).then(r => r.message || [])

export const createOrderRolls = (payload) =>
  call(`${ORDER_ROLLS_API}.create_order_rolls`, payload).then(r => r.message || [])

export const cutRoll = (payload) =>
  call('knit_cut_roll', payload).then(r => r.message)

// Search rolls by roll no / item code / commercial name for the Cut Rolls
// picker on the Create Rolls page. Excludes cancelled rolls.
export const searchRollsForCut = (txt) =>
  getList('Roll', {
    filters: [['Roll', 'docstatus', '!=', 2]],
    orFilters: [
      ['Roll', 'name', 'like', `%${txt}%`],
      ['Roll', 'item_code', 'like', `%${txt}%`],
      ['Roll', 'commercial_name', 'like', `%${txt}%`]
    ],
    fields: [
      'name', 'item_code', 'item_name', 'commercial_name', 'color', 'width',
      'stock_uom', 'batch', 'roll_weight', 'total_qty', 'project',
      'work_order', 'purchase_order', 'subcontracting_order', 'job_card',
      'warehouse', 'knit_operator', 'knit_operator_name'
    ],
    limit: 25,
    orderBy: 'creation desc'
  })

// Batches for a given item — used by the Purchase Order / Subcontract Order
// tabs on the Create Rolls page (batch is optional there).
export const getBatchesForItemCode = (itemCode) =>
  getList('Batch', {
    filters: [['Batch', 'item', '=', itemCode]],
    fields: ['name', 'batch_id', 'item'],
    limit: 200,
    orderBy: 'creation desc'
  })

// ── Outward Request ──────────────────────────────────────────────────────────
// Backed by pranera_knit/api/outward_request.py. Status (Roll Pick Assigned →
// Picked → Completed) is maintained server-side from the linked pick chain —
// see pranera_knit/outward_request_events.py — so the page only reads it.
const OR_API = 'pranera_knit.api.outward_request'

// { source, receipts, items, existing_request } — existing_request is set
// (and items empty) when the Work Order already has an Outward Request.
export const getOutwardRequestItems = ({ workOrder, purchaseOrder, batch, fromBuilding, name }) =>
  call(`${OR_API}.get_outward_request_items`, {
    work_order: workOrder || undefined, purchase_order: purchaseOrder || undefined,
    batch: batch || undefined,
    from_building: fromBuilding || undefined, name: name || undefined,
  }).then(r => r.message)

export const saveOutwardRequest = (payload) =>
  call(`${OR_API}.save_outward_request`, payload).then(r => r.message)

export const getOutwardRequest = (name) =>
  call(`${OR_API}.get_outward_request`, { name }).then(r => r.message)

// stage: not_assigned | assigned | picked | completed; overdue: over 2 days.
// Each row has progress: [{ uom, requested, picked, sent, pending, pick_diff_pct }].
export const listOutwardRequests = ({
  requestStatus, txt, sameDayApproval, stage, overdue, fromBuilding, toBuilding, view,
} = {}) =>
  call(`${OR_API}.list_outward_requests`, {
    request_status: requestStatus || undefined, txt: txt || undefined,
    same_day_approval: sameDayApproval || undefined,
    stage: stage || undefined, overdue: overdue ? 1 : undefined,
    from_building: fromBuilding || undefined, to_building: toBuilding || undefined,
    view: view || undefined,
  }).then(r => r.message || [])

// Quantity cards (requested / pending / sent per UOM, by view) and chip
// counts, under the same From / To / view / stage / search filters as the list.
export const getOutwardSummary = ({
  txt, sameDayApproval, stage, overdue, fromBuilding, toBuilding, view,
} = {}) =>
  call(`${OR_API}.get_outward_summary`, {
    txt: txt || undefined, same_day_approval: sameDayApproval || undefined,
    stage: stage || undefined, overdue: overdue ? 1 : undefined,
    from_building: fromBuilding || undefined, to_building: toBuilding || undefined,
    view: view || undefined,
  }).then(r => r.message)

// Server-clock date rules: today, default_date, cutoff_time / cutoff_label,
// after_cutoff, require_approval, is_approver, approvers.
export const getOutwardRequestConfig = () =>
  call(`${OR_API}.get_outward_request_config`).then(r => r.message)

// Counted Kgs of the From building's other requests for a date, incl. what it
// still has to deliver from earlier dates (daily limit hint).
export const getOutwardDayKgs = (date, name, fromBuilding) =>
  call(`${OR_API}.get_day_kgs`, {
    date, name: name || undefined, from_building: fromBuilding || undefined,
  }).then(r => r.message)

// { item_code: Kg per piece } for collar / cuff Pcs items (daily Kgs limit)
export const getOutwardKgsFactors = (itemCodes, workOrder) =>
  call(`${OR_API}.get_kgs_factors`, { item_codes: itemCodes, work_order: workOrder || undefined }).then(r => r.message || {})

export const approveOutwardSameDay = (name, remarks) =>
  call(`${OR_API}.approve_same_day`, { name, remarks: remarks || undefined }).then(r => r.message)

export const rejectOutwardSameDay = (name, remarks) =>
  call(`${OR_API}.reject_same_day`, { name, remarks }).then(r => r.message)

export const getBuildings = () =>
  call(`${OR_API}.get_buildings`).then(r => r.message || [])

export const searchWorkOrdersForOutward = (txt) =>
  call(`${OR_API}.search_work_orders`, { txt }).then(r => r.message || [])

export const searchPurchaseOrdersForOutward = (txt) =>
  call(`${OR_API}.search_purchase_orders`, { txt }).then(r => r.message || [])

// "Batch" source: batches with stock in the From building's warehouses
// ({ name, item, item_name, batch_qty, qty_in_building, stock_uom }).
export const searchBatchesForOutward = (txt, fromBuilding) =>
  call(`${OR_API}.search_batches_for_outward`, {
    txt: txt || undefined, from_building: fromBuilding || undefined,
  }).then(r => r.message || [])

export const getOutwardPickDefaults = (name) =>
  call(`${OR_API}.get_pick_assignment_defaults`, { name }).then(r => r.message)

export const createOutwardRollPickAssignment = (payload) =>
  call(`${OR_API}.create_roll_pick_assignment`, payload).then(r => r.message)

// ── Stock page ───────────────────────────────────────────────────────────────
// pranera_knit/api/stock.py — ledger balances per warehouse, split into rolls.
export const getWarehouseStock = (warehouse) =>
  call('pranera_knit.api.stock.get_warehouse_stock', { warehouse }).then(r => r.message)

export const getBatchStock = (batch) =>
  call('pranera_knit.api.stock.get_batch_stock', { batch }).then(r => r.message)

export const searchBatches = (txt) =>
  call('pranera_knit.api.stock.search_batches', { txt }).then(r => r.message || [])

export const resolveStockScan = (value) =>
  call('pranera_knit.api.stock.resolve_scan', { value }).then(r => r.message)

// ── Vehicle Gate Entry ───────────────────────────────────────────────────────────
// pranera_knit/api/vehicle_gate_entry.py (validation: vehicle_gate_entry_events.py)
const VGE_API = 'pranera_knit.api.vehicle_gate_entry'

export const getVehicleGateEntryOptions = () =>
  call(`${VGE_API}.get_form_options`).then(r => r.message)

export const saveVehicleGateEntry = (payload) =>
  call(`${VGE_API}.save_vehicle_gate_entry`, payload).then(r => r.message)

export const getVehicleGateEntry = (name) =>
  call(`${VGE_API}.get_vehicle_gate_entry`, { name }).then(r => r.message)

export const markVehicleDeparted = (name) =>
  call(`${VGE_API}.mark_departed`, { name }).then(r => r.message)

export const listVehicleGateEntries = ({ txt, state } = {}) =>
  call(`${VGE_API}.list_vehicle_gate_entries`, { txt: txt || undefined, state: state || undefined })
    .then(r => r.message || [])

export const searchOutwardRequestsForGate = (txt, gateEntry) =>
  call(`${VGE_API}.search_outward_requests`, { txt: txt || undefined, gate_entry: gateEntry || undefined })
    .then(r => r.message || [])

// Limited to the Work Order's / Purchase Order's project when one is passed.
export const searchBatchesForItem = (itemCode, txt, { workOrder, purchaseOrder } = {}) =>
  call(`${OR_API}.search_batches`, {
    item_code: itemCode,
    txt: txt || undefined,
    work_order: workOrder || undefined,
    purchase_order: purchaseOrder || undefined,
  }).then(r => r.message || [])

// ── Needle / Sinker Issue ────────────────────────────────────────────────────
// pranera_knit/api/spares_issue.py — issues spares to a machine as an Asset
// Repair (stock consumption). It stays a draft until the receiver acknowledges;
// then it's submitted and ERPNext posts the Material Issue.
const SPARES_API = 'pranera_knit.api.spares_issue'

export const getSparesIssueSetup = () =>
  call(`${SPARES_API}.get_setup`).then(r => r.message)

export const getSpareStock = (warehouse) =>
  call(`${SPARES_API}.get_spare_stock`, { warehouse: warehouse || undefined }).then(r => r.message)

export const searchMachineAssets = (txt) =>
  call(`${SPARES_API}.search_assets`, { txt: txt || undefined }).then(r => r.message || [])

export const linkMachineAsset = (workstation, asset) =>
  call(`${SPARES_API}.link_asset`, { workstation, asset }).then(r => r.message)

export const getRecentSpareIssues = (workstation) =>
  call(`${SPARES_API}.get_recent_issues`, { workstation: workstation || undefined }).then(r => r.message)

// Saves the issue as PENDING for `receiver`; stock moves only when they acknowledge.
export const issueSpares = (payload) =>
  call(`${SPARES_API}.issue_spares`, payload).then(r => r.message)

export const searchSpareReceivers = (txt) =>
  call(`${SPARES_API}.search_receivers`, { txt: txt || undefined }).then(r => r.message || [])

export const getPendingSpareIssues = (workstation) =>
  call(`${SPARES_API}.get_pending_issues`, { workstation: workstation || undefined })
    .then(r => r.message || { for_me: [], sent_by_me: [] })

export const acknowledgeSpareIssue = (assetRepair) =>
  call(`${SPARES_API}.acknowledge_issue`, { asset_repair: assetRepair }).then(r => r.message)

export const rejectSpareIssue = (assetRepair, remarks) =>
  call(`${SPARES_API}.reject_issue`, { asset_repair: assetRepair, remarks }).then(r => r.message)

export const withdrawSpareIssue = (assetRepair) =>
  call(`${SPARES_API}.withdraw_issue`, { asset_repair: assetRepair }).then(r => r.message)

// Batch dropdown on an Outward Request row: one option per (batch, warehouse)
// with stock_qty / reserved_qty / available_qty / unallocated_qty and the
// reservations behind them.
export const searchBatchStock = (itemCode, txt, { workOrder, purchaseOrder, batch, fromBuilding, excludeRequest } = {}) =>
  call(`${OR_API}.search_batch_stock`, {
    item_code: itemCode, txt: txt || undefined,
    work_order: workOrder || undefined, purchase_order: purchaseOrder || undefined,
    batch: batch || undefined,
    from_building: fromBuilding || undefined, exclude_request: excludeRequest || undefined,
  }).then(r => r.message || [])

// ── Machine Status (workstation-status page) ──
export const getWorkstationStatus = () =>
  call('pranera_knit.api.workstation_status.get_workstation_status').then(r => r.message || { machines: [] })

// Machine Status email to the list in Machine Status Email Settings.
export const sendMachineStatusEmail = () =>
  call('pranera_knit.machine_status_email.send_now').then(r => r.message)

// ── Operator Job Cards (operator-job-cards page) ──
export const getOperatorJobCards = (fromDate, toDate) =>
  call('pranera_knit.api.operator_job_cards.get_operator_job_cards', { from_date: fromDate, to_date: toDate })
    .then(r => r.message || { operators: [], unassigned: [] })

// ── Knit Down Approval ───────────────────────────────────────────────────────
// pranera_knit/api/knit_down.py (rules + roll-submit gate: knit_down_events.py)
const KD_API = 'pranera_knit.api.knit_down'

export const getKnitDownSetup = () =>
  call(`${KD_API}.get_setup`).then(r => r.message)

export const searchKnitWorkOrders = (txt, knitType) =>
  call(`${KD_API}.search_work_orders`, { txt: txt || undefined, knit_type: knitType || undefined })
    .then(r => r.message || [])

export const getKnitDownDefaults = (workOrder) =>
  call(`${KD_API}.get_work_order_defaults`, { work_order: workOrder }).then(r => r.message)

export const saveKnitDown = (payload) =>
  call(`${KD_API}.save_knit_down`, payload).then(r => r.message)

export const getKnitDown = (name) =>
  call(`${KD_API}.get_knit_down`, { name }).then(r => r.message)

export const listKnitDowns = ({ status, txt, knitType } = {}) =>
  call(`${KD_API}.list_knit_downs`, {
    status: status || undefined, txt: txt || undefined, knit_type: knitType || undefined,
  })
    .then(r => r.message || [])

// gps: { latitude, longitude, accuracy } from the phone (knit down GPS check).
export const approveKnitDown = (name, remarks, gps) =>
  call(`${KD_API}.approve_knit_down`, { name, remarks: remarks || undefined, ...(gps || {}) }).then(r => r.message)

export const rejectKnitDown = (name, remarks, gps) =>
  call(`${KD_API}.reject_knit_down`, { name, remarks, ...(gps || {}) }).then(r => r.message)

export const getKnitDownForJobCard = (jobCard) =>
  call(`${KD_API}.get_job_card_status`, { job_card: jobCard }).then(r => r.message)

// Uploads an image/file through Frappe's upload_file and returns its file_url.
// Public (is_private=0) so every approver can open it from the app.
export async function uploadFile(file, filename) {
  const token = await ensureCSRF()
  const fd = new FormData()
  fd.append('file', file, filename || file.name || 'upload.jpg')
  fd.append('is_private', '0')
  fd.append('folder', 'Home/Attachments')
  const res = await fetch('/api/method/upload_file', {
    method: 'POST',
    headers: { 'X-Frappe-CSRF-Token': token },
    body: fd,
    credentials: 'include'
  })
  signalServerReachable(res)
  const data = await res.json().catch(() => ({}))
  await throwIfSessionExpired(res, data)
  if (!res.ok || data.exc) throw serverError(data, res)
  return data.message?.file_url
}

// ── Loading Scan ─────────────────────────────────────────────────────────────
// pranera_knit/api/loading_scan.py — security scans rolls onto a vehicle and
// cross-checks them against the Vehicle Gate Entry's outbound Stock Entries.
const LS_API = 'pranera_knit.api.loading_scan'

export const listLoadingGateEntries = (txt) =>
  call(`${LS_API}.list_gate_entries`, { txt: txt || undefined }).then(r => r.message || [])

export const getLoadingChecklist = (gateEntry) =>
  call(`${LS_API}.get_checklist`, { gate_entry: gateEntry }).then(r => r.message)

export const scanLoadingRoll = (gateEntry, code) =>
  call(`${LS_API}.scan`, { gate_entry: gateEntry, code }).then(r => r.message)

export const undoLoadingScan = (gateEntry, rollNo) =>
  call(`${LS_API}.undo_scan`, { gate_entry: gateEntry, roll_no: rollNo }).then(r => r.message)

// ── Needle / Sinker Capacity ──────────────────────────────────────────────
// pranera_knit/api/needle_capacity.py — per-machine needle / sinker
// capacity, counted spare stock and the spare % it should keep.
const NC_API = 'pranera_knit.api.needle_capacity'

export const getNeedleCapacityOverview = () =>
  call(`${NC_API}.get_overview`).then(r => r.message)

export const getNeedleSpareItems = () =>
  call(`${NC_API}.get_spare_items`).then(r => r.message || [])

export const saveNeedleCapacity = ({ workstation, items, spare_percent, counted_on, remarks }) =>
  call(`${NC_API}.save_machine`, {
    workstation, items: JSON.stringify(items || []),
    spare_percent: spare_percent ?? undefined, counted_on: counted_on || undefined,
    remarks: remarks ?? undefined,
  }).then(r => r.message)

// ── Knitting Production report ────────────────────────────────────────────
// pranera_knit/api/knitting_production.py — kgs per machine per shift
// (day 08:30–20:30, night 20:30–08:30) and needles broken per shift.
export const getKnittingProduction = (date) =>
  call('pranera_knit.api.knitting_production.get_report', { date }).then(r => r.message)

// ── Sample Bit Issue ──────────────────────────────────────────────────────
// pranera_knit/api/sample_bit_issue.py — a bit cut from a roll is posted as a
// Material Issue, with who issued it and to whom.
const SB_API = 'pranera_knit.api.sample_bit_issue'

export const getSampleBitSetup = () =>
  call(`${SB_API}.get_setup`).then(r => r.message)

export const getSampleBitRoll = (value) =>
  call(`${SB_API}.get_roll`, { value }).then(r => r.message)

export const searchSampleBitParties = (partyType, txt) =>
  call(`${SB_API}.search_parties`, { party_type: partyType, txt: txt || undefined }).then(r => r.message || [])

// payload.request_id must stay the same when one issue is retried.
export const issueSampleBit = (payload) =>
  call(`${SB_API}.issue_bit`, payload).then(r => r.message)

export const getRecentSampleBits = () =>
  call(`${SB_API}.get_recent`).then(r => r.message)

export const cancelSampleBit = (name) =>
  call(`${SB_API}.cancel_bit`, { name }).then(r => r.message)

export const getSampleBitReport = (fromDate, toDate) =>
  call(`${SB_API}.get_report`, { from_date: fromDate, to_date: toDate }).then(r => r.message)
