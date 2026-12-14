<template>
  <div class="bsv">
    <!-- ── Pick a batch: scan or search ── -->
    <div class="card">
      <button class="btn btn-primary btn-full btn-scan" @click="openScanner">
        <i class="pi pi-qrcode"></i> Scan QR Code
      </button>
      <div class="hint-text">
        <i class="pi pi-info-circle"></i>
        <span>Scan a roll sticker or batch label to see every warehouse holding that batch.</span>
      </div>

      <div class="divider"><span>or search batch</span></div>

      <div class="wh-row">
        <RemoteSelect
          v-model="batch" :fetcher="fetchBatches"
          placeholder="Search batch..." @change="onBatchPicked" @enter="onTyped"
        />
        <button class="btn btn-outline" :disabled="!loadedFor || loading" title="Refresh" @click="load()">
          <i class="pi" :class="loading ? 'pi-spin pi-spinner' : 'pi-refresh'"></i>
        </button>
      </div>

      <div v-if="error" class="error-banner" style="margin-top:12px">
        <i class="pi pi-exclamation-triangle"></i> {{ error }}
      </div>
    </div>

    <!-- ── Result ── -->
    <div v-if="data" class="card card--table">
      <div class="table-head">
        <div style="min-width:0">
          <div class="table-title"><template v-for="(seg, j) in segs(data.batch)" :key="j"><wbr v-if="j" />{{ seg }}</template></div>
          <div class="muted small item-line">
            <span class="mono">{{ data.item_code }}</span>
            <span v-if="data.commercial_name"> · {{ data.commercial_name }}</span>
          </div>
          <span v-if="data.batch_status" class="status-chip">{{ data.batch_status }}</span>
        </div>
        <div class="live" :class="{ 'live--off': !auto || offline }">
          <button class="live__toggle" :title="auto ? 'Pause live updates' : 'Resume live updates'" @click="toggleAuto">
            <span class="live__dot"></span>{{ offline ? 'Offline' : auto ? 'Live' : 'Paused' }}
          </button>
          <span class="live__time">Updated {{ updatedLabel }}</span>
        </div>
      </div>

      <div class="totals">
        <span class="totals__label">Total stock</span>
        <span v-for="(qty, uom) in data.totals" :key="uom" class="total-chip">
          {{ fmtQty(qty) }} <small>{{ uom || '—' }}</small>
        </span>
        <span v-if="!data.rows.length" class="muted small">No stock</span>
        <span class="count-chip">{{ data.rows.length }} warehouse{{ data.rows.length === 1 ? '' : 's' }}</span>
        <span v-if="rollCount" class="count-chip">{{ rollCount }} roll{{ rollCount === 1 ? '' : 's' }}</span>
      </div>

      <input
        v-if="data.rows.length > 6" v-model="whFilter" class="f-input wh-filter"
        placeholder="Filter warehouses..."
      />

      <div class="wh-list">
        <div
          v-for="r in visibleRows" :key="rowKey(r)" class="wh-row-item"
          :class="{ 'row--hit': hitWarehouse && r.warehouse === hitWarehouse, 'row--gone': r._gone, 'row--flash': flashKeys.has(rowKey(r)) }"
        >
          <div class="wh-main">
            <div class="wh-left">
              <button v-if="!r._gone" class="wh-link" title="Open this warehouse's stock" @click="$emit('open-warehouse', r.warehouse)">
                {{ r.warehouse }} <i class="pi pi-arrow-up-right"></i>
              </button>
              <span v-else class="muted wh-gone">{{ r.warehouse }}</span>
              <div v-if="!r._gone" class="share-bar"><span :style="{ width: share(r) + '%' }"></span></div>
            </div>
            <div class="wh-qty">
              <span class="strong">{{ r._gone ? '0' : fmtQty(r.qty) }}</span><small class="uom"> {{ r.stock_uom }}</small>
              <div v-if="deltas[rowKey(r)]" class="delta" :class="deltas[rowKey(r)] > 0 ? 'delta--up' : 'delta--down'">
                {{ deltas[rowKey(r)] > 0 ? '▲ +' : '▼ ' }}{{ fmtQty(deltas[rowKey(r)]) }}
              </div>
              <div v-else-if="newKeys.has(rowKey(r))" class="delta delta--up">new</div>
            </div>
          </div>
          <div class="wh-meta">
            <span v-if="multiItem" class="mono">{{ r.item_code }}</span>
            <button v-if="r.roll_nos.length" class="rolls-toggle" @click="toggleRolls(r)">
              {{ r.roll_nos.length }} roll{{ r.roll_nos.length > 1 ? 's' : '' }}
              <i class="pi" :class="openRows.has(rowKey(r)) ? 'pi-chevron-up' : 'pi-chevron-down'"></i>
            </button>
            <span class="muted"><i class="pi pi-clock"></i> {{ r._gone ? 'just emptied' : ago(r.last_movement) }}</span>
          </div>
          <div v-if="openRows.has(rowKey(r))" class="roll-list">
            <span v-for="n in r.roll_nos" :key="n" class="roll-chip" :class="{ 'roll-chip--hit': n === hitRoll }">{{ n }}</span>
          </div>
        </div>
        <div v-if="!visibleRows.length" class="empty">
          {{ data.rows.length ? 'No warehouses match this filter.' : 'This batch has no stock in any warehouse right now.' }}
        </div>
      </div>

      <div class="legend">
        <i class="pi pi-info-circle"></i>
        <span>Qty is the stock ledger balance, refreshed every {{ POLL_MS / 1000 }}s while this screen is open. Tap a warehouse to see everything in it. Rolls are the roll records marked at that location, for reference.</span>
      </div>
    </div>

    <div v-else-if="!loading" class="empty empty--page">
      <i class="pi pi-th-large"></i>
      <span>Scan a QR code or search a batch to see where its stock is.</span>
    </div>
    <div v-else class="empty empty--page"><i class="pi pi-spin pi-spinner"></i> Loading stock...</div>

    <!-- Camera scanner -->
    <transition name="modal-fade">
      <div v-if="showScanner" class="modal-overlay" @click.self="closeScanner">
        <div class="modal-box scanner-box">
          <h3 class="modal-title">Scan Batch / Roll</h3>
          <div id="batch-stock-scan-region" class="camera-region"></div>
          <div v-if="scannerError" class="error-banner" style="margin-top:12px">
            <i class="pi pi-exclamation-triangle"></i> {{ scannerError }}
          </div>
          <button class="btn btn-outline btn-full" style="margin-top:14px" @click="closeScanner">Cancel</button>
        </div>
      </div>
    </transition>
  </div>
</template>

<script setup>
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { Html5Qrcode } from 'html5-qrcode'
import { getBatchStock, searchBatches, resolveStockScan } from '@/api/frappe'
import RemoteSelect from '@/components/RemoteSelect.vue'

const props = defineProps({
  initialBatch: { type: String, default: '' },
})
const emit = defineEmits(['open-warehouse', 'batch-changed'])

const POLL_MS = 15000

const batch = ref('')
const loadedFor = ref('')
const data = ref(null)
const loading = ref(false)
const error = ref('')
const offline = ref(false)
const auto = ref(true)
const lastUpdated = ref(0)
const now = ref(Date.now())
const whFilter = ref('')
const hitRoll = ref('')
const hitWarehouse = ref('')
const openRows = ref(new Set())

// Live-change markers from the last refresh that changed something
const deltas = ref({})
const newKeys = ref(new Set())
const flashKeys = ref(new Set())
const goneRows = ref([])

const rowKey = (r) => `${r.item_code}|${r.warehouse}`

// ── Search ────────────────────────────────────────────────────────────────
async function fetchBatches(txt) {
  const rows = await searchBatches(txt)
  return rows.map(b => ({
    value: b.name,
    label: b.name,
    sub: [b.item, b.batch_status].filter(Boolean).join(' · '),
  }))
}
function onBatchPicked(opt) {
  if (opt?.value) open(opt.value)
}
// Enter on raw text (keyboard-wedge scanner) → treat like a camera scan
function onTyped(text) {
  onScan(text, { fromCamera: false })
}

function open(name, { roll = '', warehouse = '' } = {}) {
  hitRoll.value = roll
  hitWarehouse.value = warehouse
  whFilter.value = ''
  batch.value = name
  if (name !== loadedFor.value) {
    data.value = null
    resetMarkers()
  }
  load()
}

// ── Load / live refresh ───────────────────────────────────────────────────
let inflight = 0
async function load({ silent = false } = {}) {
  const name = batch.value
  if (!name) return
  const my = ++inflight
  if (!silent) { loading.value = true; error.value = '' }
  try {
    const res = await getBatchStock(name)
    if (my !== inflight) return
    const isSame = loadedFor.value === res.batch && data.value
    if (isSame) diff(data.value.rows, res.rows)
    else resetMarkers()
    data.value = res
    if (!isSame) {
      openRows.value = hitRoll.value
        ? new Set(res.rows.filter(r => r.roll_nos.includes(hitRoll.value)).map(rowKey))
        : new Set()
      if (hitRoll.value && !hitWarehouse.value) {
        const r = res.rows.find(x => x.roll_nos.includes(hitRoll.value))
        if (r) hitWarehouse.value = r.warehouse
      }
    }
    loadedFor.value = res.batch
    lastUpdated.value = Date.now()
    offline.value = false
    error.value = ''
    emit('batch-changed', res.batch)
  } catch (e) {
    if (my !== inflight) return
    if (silent) offline.value = true
    else error.value = e.message
  } finally {
    if (my === inflight) loading.value = false
  }
}

function resetMarkers() {
  deltas.value = {}
  newKeys.value = new Set()
  flashKeys.value = new Set()
  goneRows.value = []
}

function diff(oldRows, newRows) {
  const before = new Map(oldRows.map(r => [rowKey(r), r]))
  const after = new Map(newRows.map(r => [rowKey(r), r]))
  const d = {}, added = new Set(), flash = new Set()
  for (const [k, r] of after) {
    const o = before.get(k)
    if (!o) { added.add(k); flash.add(k) }
    else if (Math.abs(r.qty - o.qty) > 0.0005) { d[k] = Math.round((r.qty - o.qty) * 1000) / 1000; flash.add(k) }
  }
  const gone = [...before.entries()].filter(([k]) => !after.has(k)).map(([, r]) => ({ ...r, _gone: true }))
  // Keep the previous markers until something actually changes again
  if (!flash.size && !gone.length) return
  deltas.value = d
  newKeys.value = added
  goneRows.value = gone
  flashKeys.value = flash
  setTimeout(() => { flashKeys.value = new Set() }, 2500)
}

let pollTimer = null
let clockTimer = null
function schedule() {
  clearInterval(pollTimer)
  pollTimer = setInterval(() => {
    if (auto.value && loadedFor.value && document.visibilityState === 'visible' && !loading.value) {
      load({ silent: true })
    }
  }, POLL_MS)
}
function onVisible() {
  if (document.visibilityState === 'visible' && auto.value && loadedFor.value) load({ silent: true })
}
function toggleAuto() {
  auto.value = !auto.value
  if (auto.value && loadedFor.value) load({ silent: true })
}

onMounted(() => {
  schedule()
  clockTimer = setInterval(() => { now.value = Date.now() }, 5000)
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener('online', onVisible)
  if (props.initialBatch) open(props.initialBatch)
})
onBeforeUnmount(() => {
  clearInterval(pollTimer)
  clearInterval(clockTimer)
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('online', onVisible)
  stopCameraScanner()
})

watch(() => props.initialBatch, v => { if (v && v !== loadedFor.value) open(v) })

// ── Derived ───────────────────────────────────────────────────────────────
const multiItem = computed(() => new Set((data.value?.rows || []).map(r => r.item_code)).size > 1)
const rollCount = computed(() => (data.value?.rows || []).reduce((n, r) => n + r.roll_nos.length, 0))
const maxQty = computed(() => Math.max(0, ...(data.value?.rows || []).map(r => r.qty)))
const visibleRows = computed(() => {
  const f = whFilter.value.trim().toLowerCase()
  const rows = [...(data.value?.rows || []), ...goneRows.value]
  return f ? rows.filter(r => r.warehouse.toLowerCase().includes(f) || r.item_code.toLowerCase().includes(f)) : rows
})
const updatedLabel = computed(() => {
  if (!lastUpdated.value) return '—'
  const s = Math.max(0, Math.round((now.value - lastUpdated.value) / 1000))
  if (s < 10) return 'just now'
  if (s < 60) return `${s}s ago`
  return new Date(lastUpdated.value).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
})

function share(r) {
  return maxQty.value ? Math.max(2, Math.round((r.qty / maxQty.value) * 100)) : 0
}
function toggleRolls(r) {
  const s = new Set(openRows.value)
  s.has(rowKey(r)) ? s.delete(rowKey(r)) : s.add(rowKey(r))
  openRows.value = s
}

// ── QR scanning ───────────────────────────────────────────────────────────
const showScanner = ref(false)
const scannerError = ref('')

let qr = null
async function openScanner() {
  if (qr) return            // guard against a double-tap starting two streams
  scannerError.value = ''
  showScanner.value = true
  await nextTick()
  try {
    qr = new Html5Qrcode('batch-stock-scan-region')
    await qr.start(
      { facingMode: 'environment' },
      { fps: 10, qrbox: { width: 250, height: 250 }, aspectRatio: 1.0 },
      (t) => onScan(t, { fromCamera: true }),
      () => {}
    )
  } catch (err) {
    scannerError.value = 'Could not access the camera: ' + (err?.message || err)
  }
}
async function stopCameraScanner() {
  if (!qr) return
  const inst = qr
  qr = null
  try {
    if (inst.isScanning) await inst.stop()
    inst.clear()
  } catch (err) {
    console.warn('Failed to stop scanner:', err)
  }
}
async function closeScanner() {
  await stopCameraScanner()
  showScanner.value = false
}

async function onScan(text, { fromCamera }) {
  if (fromCamera) await closeScanner()
  error.value = ''
  try {
    const res = await resolveStockScan(text)
    if (res.type === 'warehouse') {
      // A warehouse label belongs on the warehouse-wise tab
      emit('open-warehouse', res.warehouse)
      return
    }
    if (!res.batch) {
      error.value = `${res.roll_no || text} has no batch recorded.`
      return
    }
    open(res.batch, { roll: res.roll_no || '' })
  } catch (e) {
    error.value = e.message
  }
}

// ── Formatting ────────────────────────────────────────────────────────────
function segs(code) {
  return String(code || '').split(/(?<=\/)/)
}
function fmtQty(n) {
  return (Number(n) || 0).toLocaleString('en-IN', { maximumFractionDigits: 3 })
}
function ago(ts) {
  if (!ts) return '—'
  const t = new Date(ts.replace(' ', 'T')).getTime()
  if (!t) return '—'
  const m = Math.round((now.value - t) / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m} min ago`
  const h = Math.round(m / 60)
  if (h < 24) return `${h} hr ago`
  const d = Math.round(h / 24)
  if (d < 31) return `${d} day${d > 1 ? 's' : ''} ago`
  return new Date(t).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
}
</script>

<style scoped>
.bsv { display: flex; flex-direction: column; gap: 14px; }
.card { background: #fff; border-radius: 12px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); min-width: 0; }
.card--table { padding: 14px; }
.muted { color: #64748b; }
.small { font-size: 12px; }
.nowrap { white-space: nowrap; }

.btn { border: none; border-radius: 10px; cursor: pointer; font-size: 14px; display: inline-flex; align-items: center; justify-content: center; gap: 8px; }
.btn-primary { background: #0f6e56; color: #fff; }
.btn-outline { background: #fff; border: 1.5px solid #0f6e56; color: #0f6e56; padding: 0 14px; }
.btn-outline:disabled { border-color: #cbd5e1; color: #94a3b8; cursor: not-allowed; }
.btn-full { width: 100%; padding: 12px; }
.btn-scan { padding: 14px; font-size: 15px; font-weight: 600; }

.hint-text { font-size: 12px; color: #64748b; margin-top: 8px; display: flex; gap: 6px; align-items: flex-start; }
.hint-text i { margin-top: 1px; }
.divider { display: flex; align-items: center; gap: 10px; margin: 16px 0 12px; font-size: 11px; font-weight: 700; text-transform: uppercase; color: #94a3b8; }
.divider::before, .divider::after { content: ''; flex: 1; height: 1px; background: #e2e8f0; }
.wh-row { display: flex; gap: 8px; }
.wh-row > :first-child { flex: 1; min-width: 0; }

.table-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.table-title { font-weight: 700; font-size: 15px; color: #0f172a; overflow-wrap: anywhere; }
.item-line { margin-top: 2px; overflow-wrap: anywhere; }
.status-chip { display: inline-block; margin-top: 6px; font-size: 11px; font-weight: 700; color: #1e40af; background: #dbeafe; border-radius: 999px; padding: 2px 8px; }

.live { display: flex; flex-direction: column; align-items: flex-end; gap: 3px; flex-shrink: 0; }
.live__toggle { display: inline-flex; align-items: center; gap: 6px; border: 1px solid #bbf7d0; background: #f0fdf4; color: #166534; font-size: 12px; font-weight: 700; border-radius: 999px; padding: 3px 10px; cursor: pointer; }
.live__dot { width: 8px; height: 8px; border-radius: 50%; background: #16a34a; animation: pulse 1.6s infinite; }
.live--off .live__toggle { border-color: #e2e8f0; background: #f8fafc; color: #64748b; }
.live--off .live__dot { background: #94a3b8; animation: none; }
.live__time { font-size: 11px; color: #94a3b8; white-space: nowrap; }
@keyframes pulse { 0% { box-shadow: 0 0 0 0 rgba(22,163,74,.5); } 70% { box-shadow: 0 0 0 6px rgba(22,163,74,0); } 100% { box-shadow: 0 0 0 0 rgba(22,163,74,0); } }

.totals { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 12px 0; }
.totals__label { font-size: 11px; font-weight: 700; text-transform: uppercase; color: #94a3b8; min-width: 86px; }
.total-chip { background: #f0fdf4; color: #166534; font-weight: 700; font-size: 13px; padding: 5px 10px; border-radius: 999px; }
.total-chip small { font-weight: 500; }
.count-chip { background: #f1f5f9; color: #334155; font-weight: 600; font-size: 12px; padding: 4px 10px; border-radius: 999px; }

.f-input { width: 100%; box-sizing: border-box; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 9px; font-size: 13px; font-family: inherit; background: #fff; }
.wh-filter { margin-bottom: 10px; }

.wh-list { border: 1px solid #f1f5f9; border-radius: 10px; max-height: 70vh; overflow: auto; }
.wh-row-item { padding: 10px 12px; border-bottom: 1px solid #f1f5f9; transition: background 0.6s; }
.wh-row-item:last-child { border-bottom: none; }
.wh-main { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.wh-left { min-width: 0; flex: 1; }
.wh-qty { text-align: right; white-space: nowrap; font-size: 14px; }
.wh-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; margin-top: 6px; font-size: 12px; }
.wh-meta .pi-clock { font-size: 11px; }
.strong { font-weight: 700; color: #0f172a; }
.uom { color: #64748b; font-size: 12px; }
.mono { font-variant-numeric: tabular-nums; color: #334155; }

.wh-link { background: none; border: none; padding: 0; color: #0f6e56; font-weight: 600; font-size: 13px; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.wh-link .pi { font-size: 10px; margin-left: 2px; }
.wh-gone { font-size: 13px; }
.share-bar { height: 4px; background: #f1f5f9; border-radius: 2px; margin-top: 6px; max-width: 260px; overflow: hidden; }
.share-bar span { display: block; height: 100%; background: #34d399; border-radius: 2px; transition: width 0.6s; }

.delta { font-size: 11px; font-weight: 700; margin-top: 2px; }
.delta--up { color: #15803d; }
.delta--down { color: #b91c1c; }
.row--flash { background: #fef9c3 !important; }
.row--gone { opacity: 0.55; }
.row--gone .strong { text-decoration: line-through; }
.row--hit { background: #dcfce7; }

.rolls-toggle { background: #f1f5f9; border: none; border-radius: 999px; padding: 3px 10px; font-size: 12px; font-weight: 600; color: #334155; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
.rolls-toggle .pi { font-size: 10px; }
.roll-list { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }
.roll-chip { font-size: 11px; background: #fff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 1px 6px; font-variant-numeric: tabular-nums; }
.roll-chip--hit { background: #dcfce7; border-color: #86efac; font-weight: 700; }

.legend { display: flex; gap: 6px; margin-top: 10px; font-size: 11px; color: #64748b; }
.legend i { margin-top: 1px; }

.empty { text-align: center; color: #94a3b8; padding: 22px 10px; }
.empty--page { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 40px 16px; font-size: 14px; }
.empty--page .pi { font-size: 28px; }

.error-banner { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 8px; text-align: center; display: flex; align-items: center; justify-content: center; gap: 6px; font-size: 13px; }

.modal-overlay { position: fixed; inset: 0; background: rgba(15, 23, 42, 0.55); display: flex; align-items: center; justify-content: center; z-index: 500; padding: 20px; }
.modal-box { background: #fff; border-radius: 14px; padding: 22px; width: 100%; max-width: 380px; text-align: center; box-shadow: 0 10px 40px rgba(0,0,0,0.25); }
.modal-title { font-size: 17px; font-weight: 700; margin: 0 0 12px; color: #0f172a; }
.camera-region { width: 100%; min-height: 260px; border-radius: 10px; overflow: hidden; background: #0f172a; }
.modal-fade-enter-active, .modal-fade-leave-active { transition: opacity 0.2s; }
.modal-fade-enter-from, .modal-fade-leave-to { opacity: 0; }
</style>
