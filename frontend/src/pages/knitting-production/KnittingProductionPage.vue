<template>
  <div class="page">
    <AppHeader title="Knitting Production" active="knitting-production" :username="auth.username" :designation="auth.designation" :show-back="true" />

    <div class="page-content">
      <div class="card card--tight bar">
        <button class="btn-icon" title="Previous day" :disabled="loading" @click="shiftDate(-1)"><i class="pi pi-chevron-left"></i></button>
        <input v-model="date" type="date" class="form-input bar__date" :max="todayStr" />
        <button class="btn-icon" title="Next day" :disabled="loading || date >= todayStr" @click="shiftDate(1)"><i class="pi pi-chevron-right"></i></button>
        <button class="btn btn-ghost" :disabled="loading" title="Refresh" @click="load"><i class="pi pi-refresh" :class="{ 'pi-spin': loading }"></i></button>
        <span class="bar__spacer"></span>
        <button class="btn btn-outline" :disabled="!data || exporting" @click="toExcel"><i class="pi pi-file-excel"></i> Excel</button>
        <button class="btn btn-outline" :disabled="!data || exporting" @click="toPdf"><i class="pi pi-file-pdf"></i> PDF</button>
      </div>
      <div class="hint"><i class="pi pi-info-circle"></i>
        Day shift 08:30 AM – 08:30 PM, night shift 08:30 PM – 08:30 AM next morning, by each roll's End Roll time.
        Needles broken come from posted Needle / Sinker Issues (time the needle broke).
      </div>

      <div v-if="error" class="error-banner"><i class="pi pi-exclamation-triangle"></i> {{ error }}</div>
      <div v-if="loading && !data" class="empty"><i class="pi pi-spin pi-spinner"></i> Loading production...</div>

      <template v-if="data">
        <div class="summary">
          <div class="summary__box">
            <div class="summary__label">Day production</div>
            <div class="summary__value">{{ kg(circ.totals.day_kgs) }} <small>Kgs</small></div>
            <div class="summary__label">{{ needleText(circ.totals.day_needles) }}</div>
          </div>
          <div class="summary__box">
            <div class="summary__label">Night production</div>
            <div class="summary__value">{{ kg(circ.totals.night_kgs) }} <small>Kgs</small></div>
            <div class="summary__label">{{ needleText(circ.totals.night_needles) }}</div>
          </div>
          <div class="summary__box summary__box--total">
            <div class="summary__label">Total production</div>
            <div class="summary__value">{{ kg(circ.totals.total_kgs) }} <small>Kgs</small></div>
            <div class="summary__label">{{ circ.totals.running }} of {{ circ.totals.machines }} machines ran</div>
          </div>
        </div>

        <div v-for="g in data.groups" :key="g.key" class="card sheet-card">
          <div class="sheet-title">
            <span>{{ g.title }}</span>
            <span class="muted small">Date: {{ fmtDate(data.date) }}</span>
          </div>
          <div v-if="!g.rows.length" class="empty">No machines.</div>
          <div v-else class="table-wrap">
            <table class="sheet">
              <thead>
                <tr>
                  <th class="l">MC No</th>
                  <th>Dia/GG</th>
                  <th class="r">Day Shift</th>
                  <th>Needle Broken</th>
                  <th class="r">Night Shift</th>
                  <th>Needle Broken</th>
                  <th class="r">Total</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in g.rows" :key="r.machine" :class="{ idle: !r.day_rolls && !r.night_rolls }" :title="r.workstation">
                  <td class="l"><b>{{ r.machine }}</b></td>
                  <td>{{ r.dia_gg || '-' }}</td>
                  <td class="r">{{ qty(r, 'day', g.key) }}</td>
                  <td :class="{ bad: r.day_needles }">{{ needles(r, 'day') }}</td>
                  <td class="r">{{ qty(r, 'night', g.key) }}</td>
                  <td :class="{ bad: r.night_needles }">{{ needles(r, 'night') }}</td>
                  <td class="r"><b>{{ qty(r, 'total', g.key) }}</b></td>
                </tr>
              </tbody>
              <tfoot>
                <tr>
                  <td class="l" colspan="2">Total</td>
                  <td class="r">{{ qty(g.totals, 'day', g.key) }}</td>
                  <td>{{ needles(g.totals, 'day') }}</td>
                  <td class="r">{{ qty(g.totals, 'night', g.key) }}</td>
                  <td>{{ needles(g.totals, 'night') }}</td>
                  <td class="r">{{ qty(g.totals, 'total', g.key) }}</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <div class="totals">
            <div><span>Day production</span><b>{{ kg(g.totals.day_kgs) }}</b></div>
            <div><span>Night production</span><b>{{ kg(g.totals.night_kgs) }}</b></div>
            <div class="totals__grand"><span>Total production</span><b>{{ kg(g.totals.total_kgs) }}</b></div>
            <div v-if="g.key === 'flat'" class="muted small">{{ int(g.totals.total_pcs) }} pcs</div>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import AppHeader from '@/components/AppHeader.vue'
import { getKnittingProduction } from '@/api/frappe'
import { exportExcel, exportPdf } from '@/utils/tableExport'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

function ymd(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const todayStr = ymd(new Date())
// Default: yesterday — the last production date whose night shift has ended.
const yesterday = (() => { const d = new Date(); d.setDate(d.getDate() - 1); return ymd(d) })()

const date = ref(/^\d{4}-\d{2}-\d{2}$/.test(route.query.date || '') ? route.query.date : yesterday)
const data = ref(null)
const loading = ref(false)
const exporting = ref(false)
const error = ref('')
let seq = 0

const circ = computed(() => data.value?.groups.find(g => g.key === 'circular') || { totals: {} })

async function load() {
  if (!date.value) return
  const my = ++seq
  loading.value = true
  error.value = ''
  try {
    const res = await getKnittingProduction(date.value)
    if (my === seq) data.value = res
  } catch (e) {
    if (my === seq) error.value = e?.message || 'Could not load the report'
  } finally {
    if (my === seq) loading.value = false
  }
}

function shiftDate(n) {
  const d = new Date(`${date.value}T12:00:00`)
  d.setDate(d.getDate() + n)
  const s = ymd(d)
  if (s <= todayStr) date.value = s
}

watch(date, v => {
  router.replace({ query: { ...route.query, date: v } })
  load()
})
onMounted(load)

// ── formatting ──
const kg = v => (Number(v) || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const int = v => (Number(v) || 0).toLocaleString('en-IN')
function qty(r, s, group) {
  const k = Number(r[`${s}_kgs`]) || 0
  if (!k) return '-'
  const p = Number(r[`${s}_pcs`]) || 0
  return group === 'flat' && p ? `${kg(k)} · ${int(p)} pcs` : kg(k)
}
function needles(r, s) {
  const n = Number(r[`${s}_needles`]) || 0
  const sk = Number(r[`${s}_sinkers`]) || 0
  if (!n && !sk) return '-'
  return [n ? int(n) : '', sk ? `${int(sk)} sinker` : ''].filter(Boolean).join(' + ')
}
const needleText = n => (n ? `${int(n)} needles broken` : 'No needles broken')
function fmtDate(s) {
  const d = new Date(`${s}T00:00:00`)
  return d.toLocaleDateString('en-IN', { day: '2-digit', month: '2-digit', year: '2-digit' })
}

// ── export ──
function exportColumns(group) {
  const cols = [
    { key: 'machine', label: 'MC No', width: 10 },
    { key: 'dia_gg', label: 'Dia/GG', width: 10 },
    { key: 'day_kgs', label: 'Day Shift (Kgs)', type: 'num' },
    { key: 'day_needles', label: 'Needle Broken (Day)', type: 'int' },
    { key: 'night_kgs', label: 'Night Shift (Kgs)', type: 'num' },
    { key: 'night_needles', label: 'Needle Broken (Night)', type: 'int' },
    { key: 'total_kgs', label: 'Total (Kgs)', type: 'num' },
  ]
  if (group.key === 'flat') {
    cols.splice(3, 0, { key: 'day_pcs', label: 'Day Pcs', type: 'int' })
    cols.splice(6, 0, { key: 'night_pcs', label: 'Night Pcs', type: 'int' })
    cols.push({ key: 'total_pcs', label: 'Total Pcs', type: 'int' })
  }
  return cols
}
function exportRows(group) {
  return [...group.rows, { machine: 'TOTAL', dia_gg: '', ...group.totals }]
}
const subtitle = () => `Date ${fmtDate(data.value.date)} · Day 08:30–20:30, Night 20:30–08:30 · `
  + `Day ${kg(circ.value.totals.day_kgs)} · Night ${kg(circ.value.totals.night_kgs)} · Total ${kg(circ.value.totals.total_kgs)} Kgs (SJ / IL)`

async function toExcel() {
  exporting.value = true
  try {
    await exportExcel(`Knitting Production ${data.value.date}.xlsx`, data.value.groups.map(g => ({
      name: g.title.replace(/[^\w ]/g, '').trim(),
      title: `Knitting Production — ${g.title}`,
      subtitle: subtitle(),
      columns: exportColumns(g),
      rows: exportRows(g),
    })))
  } catch (e) {
    error.value = e?.message || 'Export failed'
  } finally {
    exporting.value = false
  }
}

async function toPdf() {
  exporting.value = true
  try {
    const g = circ.value
    await exportPdf(`Knitting Production ${data.value.date}.pdf`, {
      title: `Knitting Production — ${fmtDate(data.value.date)}`,
      subtitle: subtitle(),
      columns: exportColumns(g),
      rows: exportRows(g),
      rowStyle: r => (r.machine === 'TOTAL' ? { fontStyle: 'bold', fillColor: [254, 249, 195] } : null),
    })
  } catch (e) {
    error.value = e?.message || 'Export failed'
  } finally {
    exporting.value = false
  }
}
</script>

<style scoped>
.page-content { padding: 16px; max-width: 900px; margin: 0 auto; display: flex; flex-direction: column; gap: 12px; }
.card { background: #fff; border-radius: 12px; padding: 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.card--tight { padding: 10px 12px; }
.form-input { border: 1px solid #e2e8f0; border-radius: 10px; padding: 9px 12px; font-size: 14px; box-sizing: border-box; font-family: inherit; background: #fff; }
.muted { color: #64748b; }
.small { font-size: 12px; }
.bad { color: #b91c1c; font-weight: 700; }
.empty { text-align: center; color: #94a3b8; padding: 28px 12px; font-size: 14px; }
.error-banner { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 8px; font-size: 13px; }
.hint { font-size: 12px; color: #64748b; display: flex; gap: 6px; line-height: 1.5; padding: 0 4px; }
.hint i { margin-top: 2px; }

.bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.bar__date { width: 160px; }
.bar__spacer { flex: 1; }
.btn-icon { border: 1px solid #e2e8f0; background: #fff; border-radius: 10px; width: 38px; height: 38px; cursor: pointer; color: #334155; }
.btn-icon:disabled { opacity: 0.4; cursor: default; }
.btn { border-radius: 10px; padding: 9px 12px; font-size: 13px; font-weight: 600; cursor: pointer; font-family: inherit; display: inline-flex; align-items: center; gap: 6px; }
.btn:disabled { opacity: 0.5; cursor: default; }
.btn-outline { border: 1px solid #0f6e56; background: #fff; color: #0f6e56; }
.btn-ghost { border: 1px solid #e2e8f0; background: #fff; color: #334155; }

.summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.summary__box { background: #fff; border-radius: 12px; padding: 12px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.summary__box--total { background: #fef9c3; }
.summary__label { font-size: 12px; color: #64748b; }
.summary__value { font-size: 22px; font-weight: 700; color: #0f172a; }
.summary__value small { font-size: 13px; font-weight: 500; color: #64748b; }
@media (max-width: 480px) { .summary__value { font-size: 17px; } }

.sheet-card { padding: 0; overflow: hidden; }
.sheet-title { display: flex; justify-content: space-between; align-items: center; padding: 12px 14px; background: #fde047; font-weight: 800; letter-spacing: 0.02em; text-transform: uppercase; color: #1e293b; }
.table-wrap { overflow-x: auto; }
.sheet { width: 100%; border-collapse: collapse; font-size: 14px; font-variant-numeric: tabular-nums; }
.sheet th, .sheet td { border: 1px solid #e2e8f0; padding: 7px 10px; text-align: center; white-space: nowrap; }
.sheet th { background: #fef9c3; font-size: 12px; text-transform: uppercase; color: #334155; white-space: normal; line-height: 1.2; }
.sheet td.l, .sheet th.l { position: sticky; left: 0; background: #fff; z-index: 1; }
.sheet th.l, .sheet tfoot td.l { background: #fef9c3; }
@media (max-width: 600px) {
  .sheet { font-size: 13px; }
  .sheet th, .sheet td { padding: 6px 6px; }
  .sheet th { font-size: 10px; }
}
.sheet .l { text-align: left; }
.sheet .r { text-align: right; }
.sheet tr.idle td { color: #94a3b8; }
.sheet tfoot td { background: #fef9c3; font-weight: 700; }
.totals { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; padding: 12px 14px; }
.totals > div { display: flex; flex-direction: column; font-size: 12px; color: #64748b; }
.totals b { font-size: 16px; color: #0f172a; font-variant-numeric: tabular-nums; }
.totals__grand b { color: #0f6e56; }
</style>
