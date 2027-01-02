<template>
  <div class="tv-page">
    <AppHeader title="Sample Bit Report" active="sample-bit-report" :username="auth.username" :designation="auth.designation" :show-back="true" />

    <div class="tv-content">
      <div class="tv-toolbar">
        <div class="tv-dates">
          <input v-model="fromDate" type="date" class="tv-date" aria-label="From date" :max="toDate" />
          to
          <input v-model="toDate" type="date" class="tv-date" aria-label="To date" :min="fromDate" />
        </div>
        <div class="tv-chips">
          <button v-for="p in PERIODS" :key="p.label" class="tv-chip" :class="{ 'tv-chip--on': isPeriod(p) }" @click="setPeriod(p)">{{ p.label }}</button>
        </div>
        <div class="tv-spacer"></div>
        <button class="tv-btn tv-btn--xls" :disabled="busy || !rows.length" @click="toExcel">⬇ Excel</button>
        <button class="tv-btn tv-btn--pdf" :disabled="busy || !rows.length" @click="toPdf">⬇ PDF</button>
        <button class="tv-refresh" :disabled="loading" title="Refresh" @click="load">
          <span v-if="loading" class="tv-spinner"></span><span v-else>↻</span>
        </button>
      </div>
      <div class="tv-toolbar">
        <input v-model="search" class="tv-search" placeholder="Search roll, item, batch, work order, warehouse, remarks…" />
        <select v-model="by" class="tv-select" aria-label="Issued by">
          <option value="">Issued by: all</option>
          <option v-for="n in byOptions" :key="n" :value="n">{{ n }}</option>
        </select>
        <select v-model="to" class="tv-select" aria-label="Issued to">
          <option value="">Issued to: all</option>
          <option v-for="n in toOptions" :key="n" :value="n">{{ n }}</option>
        </select>
        <select v-model="status" class="tv-select" aria-label="Status">
          <option value="Issued">Issued</option>
          <option value="Cancelled">Cancelled</option>
          <option value="">Issued + cancelled</option>
        </select>
      </div>
      <div class="tv-info">{{ totalsText }}</div>

      <div v-if="error" class="tv-err">⚠ {{ error }}</div>
      <div v-if="truncated" class="tv-err">Only the latest 5,000 issues of this period are shown. Choose a shorter period.</div>
      <div v-if="loading && !all.length" class="tv-loading"><span class="tv-spinner"></span> Loading sample bits…</div>
      <DataTable
        v-else ref="table" :columns="COLUMNS" :rows="rows" :row-key="r => r.name"
        :totals="singleUom" empty-text="No sample bits issued in this period."
      >
        <template #cell-status="{ value }">
          <span class="badge" :class="value === 'Issued' ? 'badge-success' : 'badge-secondary'">{{ value }}</span>
        </template>
      </DataTable>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useAuthStore } from '@/stores/auth'
import AppHeader from '@/components/AppHeader.vue'
import DataTable from '@/components/DataTable.vue'
import { getSampleBitReport } from '@/api/frappe'
import { exportExcel, exportPdf, stamp } from '@/utils/tableExport'

const COLUMNS = [
  { key: 'issued_on', label: 'Issued On', type: 'datetime' },
  { key: 'roll', label: 'Roll', type: 'text', width: 11 },
  { key: 'item_code', label: 'Item Code', type: 'text', width: 26 },
  { key: 'item_name', label: 'Item Name', type: 'text', width: 40, pdf: false },
  { key: 'batch', label: 'Batch', type: 'text', width: 30 },
  { key: 'warehouse', label: 'Warehouse', type: 'text', width: 24 },
  { key: 'qty', label: 'Qty', type: 'num', decimals: 3, total: true },
  { key: 'uom', label: 'UOM', type: 'text', width: 7 },
  { key: 'issued_by_name', label: 'Issued By', type: 'text', width: 20 },
  { key: 'issued_to_name', label: 'Issued To', type: 'text', width: 24 },
  { key: 'issued_to_type', label: 'To Type', type: 'text', width: 11, pdf: false },
  { key: 'remarks', label: 'Remarks', type: 'text', width: 30 },
  { key: 'work_order', label: 'Work Order', type: 'text', width: 16, pdf: false },
  { key: 'stock_entry', label: 'Stock Entry', type: 'text', width: 15 },
  { key: 'value', label: 'Value (Rs)', type: 'num', total: true, pdf: false },
  { key: 'status', label: 'Status', type: 'text', width: 11 },
]

const auth = useAuthStore()
const all = ref([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const truncated = ref(false)
const table = ref(null)

// ── Period ──
function ymd(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const today = new Date()
const PERIODS = [
  { label: 'Today', from: ymd(today), to: ymd(today) },
  { label: 'Last 7 days', from: ymd(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 6)), to: ymd(today) },
  { label: 'This month', from: ymd(new Date(today.getFullYear(), today.getMonth(), 1)), to: ymd(today) },
  { label: 'Last month', from: ymd(new Date(today.getFullYear(), today.getMonth() - 1, 1)), to: ymd(new Date(today.getFullYear(), today.getMonth(), 0)) },
]
const fromDate = ref(PERIODS[1].from)
const toDate = ref(PERIODS[1].to)
const isPeriod = p => p.from === fromDate.value && p.to === toDate.value
function setPeriod(p) { fromDate.value = p.from; toDate.value = p.to }

let seq = 0
async function load() {
  if (!fromDate.value || !toDate.value) return
  const my = ++seq
  loading.value = true
  error.value = ''
  try {
    const r = await getSampleBitReport(fromDate.value, toDate.value)
    if (my !== seq) return
    all.value = r.rows || []
    truncated.value = !!r.truncated
  } catch (e) {
    if (my !== seq) return
    all.value = []
    truncated.value = false
    error.value = e.message || 'Could not load the report'
  } finally {
    if (my === seq) loading.value = false
  }
}
watch([fromDate, toDate], load)
onMounted(load)

// ── Filters ──
const search = ref('')
const by = ref('')
const to = ref('')
const status = ref('Issued')
const names = key => [...new Set(all.value.map(r => r[key]).filter(Boolean))].sort((a, b) => a.localeCompare(b))
const byOptions = computed(() => names('issued_by_name'))
const toOptions = computed(() => names('issued_to_name'))
// A name picked in one period may not exist in the next one.
watch(all, () => {
  if (!byOptions.value.includes(by.value)) by.value = ''
  if (!toOptions.value.includes(to.value)) to.value = ''
})
const SEARCH_KEYS = ['roll', 'item_code', 'item_name', 'batch', 'work_order', 'warehouse', 'remarks', 'stock_entry', 'name']
const rows = computed(() => {
  const q = search.value.trim().toLowerCase()
  return all.value.filter(r =>
    (!status.value || r.status === status.value) &&
    (!by.value || r.issued_by_name === by.value) &&
    (!to.value || r.issued_to_name === to.value) &&
    (!q || SEARCH_KEYS.some(k => String(r[k] || '').toLowerCase().includes(q))))
})

// Totals row: only when it adds up like with like (one UOM, one status).
const singleUom = computed(() => new Set(rows.value.map(r => r.uom)).size <= 1 && !!status.value)
const num = (n, d) => (Number(n) || 0).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })
const totalsText = computed(() => {
  const list = rows.value.filter(r => r.status === 'Issued')
  const byUom = {}
  for (const r of list) byUom[r.uom] = (byUom[r.uom] || 0) + Number(r.qty)
  const qty = Object.entries(byUom).map(([u, n]) => `${num(n, u.toLowerCase() === 'pcs' ? 0 : 3)} ${u}`)
  const rolls = new Set(list.map(r => r.roll)).size
  return [`${list.length} issued from ${rolls} ${rolls === 1 ? 'roll' : 'rolls'}`, ...qty, `Rs ${num(list.reduce((s, r) => s + (Number(r.value) || 0), 0), 2)}`].join(' · ')
})

// ── Export ──
const dmy = s => s.split('-').reverse().join('-')
function subtitle() {
  const f = [by.value && `issued by ${by.value}`, to.value && `issued to ${to.value}`,
    status.value !== 'Issued' && (status.value || 'issued + cancelled'), search.value.trim() && `search "${search.value.trim()}"`].filter(Boolean)
  return `${dmy(fromDate.value)} to ${dmy(toDate.value)}${f.length ? ` (${f.join(', ')})` : ''} · ${totalsText.value}`
}
async function run(fn) {
  busy.value = true
  error.value = ''
  try { await fn() } catch (e) { error.value = 'Export failed: ' + (e.message || e) } finally { busy.value = false }
}
const shown = () => table.value?.sortedRows ?? rows.value
const toExcel = () => run(() => exportExcel(`Sample_Bit_Report_${stamp()}.xlsx`, [
  { name: 'Sample Bits', title: 'Sample Bit Report', subtitle: subtitle(), columns: COLUMNS, rows: shown() },
]))
const toPdf = () => run(() => exportPdf(`Sample_Bit_Report_${stamp()}.pdf`, {
  title: 'Sample Bit Report', subtitle: subtitle(), columns: COLUMNS, rows: shown(),
}))
</script>

<style scoped src="../../styles/table-view.css"></style>
