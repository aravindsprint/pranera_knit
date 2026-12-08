<template>
  <div class="page">
    <AppHeader title="Needle / Sinker Capacity" active="needle-capacity" :username="auth.username" :designation="auth.designation" :show-back="true" />

    <div class="page-content">
      <div v-if="loading && !data" class="empty"><i class="pi pi-spin pi-spinner"></i> Loading machines...</div>
      <div v-else-if="error && !data" class="error-banner"><i class="pi pi-exclamation-triangle"></i> {{ error }}</div>

      <template v-else-if="data">
        <!-- Summary -->
        <div class="summary">
          <div class="summary__box">
            <div class="summary__label">Needles required</div>
            <div class="summary__value" :class="{ bad: totals.needles }">{{ fmt(totals.needles) }} <small>Pcs</small></div>
            <div class="summary__label">{{ totals.needleMachines }} machines short</div>
          </div>
          <div class="summary__box">
            <div class="summary__label">Sinkers required</div>
            <div class="summary__value" :class="{ bad: totals.sinkers }">{{ fmt(totals.sinkers) }} <small>Pcs</small></div>
            <div class="summary__label">{{ totals.sinkerMachines }} machines short</div>
          </div>
          <div class="summary__box">
            <div class="summary__label">To buy</div>
            <div class="summary__value" :class="{ bad: totals.toBuyItems }">{{ totals.toBuyItems }} <small>items</small></div>
            <div class="summary__label">after spare store stock</div>
          </div>
        </div>

        <div class="card card--tight">
          <div class="segmented">
            <button v-for="v in VIEWS" :key="v.key" class="segmented__btn" :class="{ 'segmented__btn--active': view === v.key }" @click="view = v.key">{{ v.label }}</button>
          </div>
          <div class="chips" style="margin-top:10px">
            <button v-for="f in FILTERS.filter(x => view === 'machines' || x.key !== 'unset')" :key="f.key" class="chip" :class="{ 'chip--active': filter === f.key }" @click="filter = f.key">
              {{ f.label }}<span class="chip__n">{{ filterCount(f.key) }}</span>
            </button>
          </div>
          <input v-model="search" class="form-input" style="margin-top:10px" :placeholder="view === 'machines' ? 'Search machine or needle no...' : 'Search needle / sinker...'" />
          <div class="hint"><i class="pi pi-info-circle"></i>
            Required = spare % × capacity − stock counted for the machine.
            <template v-if="!data.can_edit_setup"> Only managers can change the setup; you can update the counted stock.</template>
          </div>
        </div>

        <div v-if="error" class="error-banner"><i class="pi pi-exclamation-triangle"></i> {{ error }}</div>

        <!-- ══════════ BY MACHINE ══════════ -->
        <template v-if="view === 'machines'">
          <div v-if="!shownMachines.length" class="empty">No machines match.</div>
          <div v-for="m in shownMachines" :key="m.workstation" class="card mc" :class="{ 'mc--short': m.total_required > 0, 'mc--edit': editing === m.workstation }">
            <div class="mc__head" @click="editing !== m.workstation && toggle(m.workstation)">
              <div class="mc__title">
                <span class="mc__name">{{ machineCode(m.workstation) }}</span>
                <span class="muted small">{{ m.workstation }}</span>
              </div>
              <span v-if="!m.is_setup" class="pill pill--grey">Not set up</span>
              <span v-else-if="m.total_required > 0" class="pill pill--red">Required {{ fmt(m.total_required) }}</span>
              <span v-else class="pill pill--green"><i class="pi pi-check"></i> Stock OK</span>
            </div>
            <div v-if="m.is_setup" class="mc__meta">
              <span>Needle capacity <b>{{ fmt(m.needle_capacity) }}</b></span>
              <span v-if="m.sinker_capacity">Sinker capacity <b>{{ fmt(m.sinker_capacity) }}</b></span>
              <span>Spare <b>{{ m.spare_percent }}%</b></span>
              <span v-if="m.counted_on" class="muted">Counted {{ fmtDate(m.counted_on) }}<template v-if="m.counted_by_name"> · {{ m.counted_by_name }}</template></span>
            </div>

            <!-- Read view -->
            <template v-if="editing !== m.workstation && (open[m.workstation] || m.total_required > 0 || search)">
              <div v-if="m.items.length" class="rows">
                <div class="rows__head"><span>{{ m.is_flat ? 'Bed' : 'Track' }}</span><span>{{ m.is_flat ? 'Needle' : 'Needle / Sinker' }}</span><span>Capacity</span><span>Target</span><span>Stock</span><span>Required</span></div>
                <div v-for="r in m.items" :key="r.name" class="rows__row" :class="{ 'rows__row--short': r.required_qty > 0 }">
                  <span class="trk">{{ trackLabel(r) }}</span>
                  <span class="nd"><b>{{ shortName(r.item_name) }}</b><small>{{ shortCode(r.item_code) }}</small></span>
                  <span>{{ fmt(r.capacity) }}</span>
                  <span>{{ fmt(r.spare_target) }}</span>
                  <span>{{ fmt(r.current_stock) }}</span>
                  <strong :class="r.required_qty > 0 ? 'bad' : 'ok'">{{ r.required_qty > 0 ? fmt(r.required_qty) : '✓' }}</strong>
                </div>
              </div>
              <div v-else class="muted small">No needles or sinkers set up for this machine.</div>
            </template>
            <div v-if="editing !== m.workstation" class="mc__actions">
              <button v-if="m.is_setup || data.can_edit_setup" class="btn btn-outline" @click="startEdit(m)">
                <i class="pi" :class="data.can_edit_setup ? 'pi-pencil' : 'pi-box'"></i>
                {{ data.can_edit_setup ? (m.is_setup ? 'Edit setup & stock' : 'Set up machine') : 'Update stock' }}
              </button>
              <button v-if="m.is_setup && !(m.total_required > 0) && !search" class="btn-link" @click="toggle(m.workstation)">
                {{ open[m.workstation] ? 'Hide' : 'Show' }} {{ m.items.length }} rows
              </button>
            </div>

            <!-- Edit view -->
            <div v-if="editing === m.workstation" class="edit">
              <div v-if="data.can_edit_setup" class="edit__top">
                <label class="form-label">Spare %</label>
                <input v-model.number="draft.spare_percent" type="number" min="0" max="100" step="1" class="form-input form-input--sm" style="width:90px" />
                <span class="muted small">of each track's capacity is kept as spare stock</span>
              </div>
              <div class="erows">
                <div v-for="(r, i) in draft.items" :key="r._key" class="erow">
                  <template v-if="data.can_edit_setup">
                    <select v-model="r.section" class="form-input form-input--sm" :disabled="m.is_flat" @change="onSection(r)">
                      <option v-for="s in sectionsFor(m)" :key="s" :value="s">{{ s }}</option>
                    </select>
                    <select v-if="r.section === 'Bed'" v-model.number="r.track" class="form-input form-input--sm">
                      <option :value="0" disabled>Bed</option>
                      <option v-for="(label, t) in BEDS" :key="t" :value="Number(t)">{{ label }}</option>
                    </select>
                    <select v-else v-model.number="r.track" class="form-input form-input--sm" :disabled="r.section === 'Sinker'">
                      <option :value="0" disabled>Track</option>
                      <option v-for="t in [1, 2, 3, 4]" :key="t" :value="t">Track {{ t }}</option>
                    </select>
                    <select v-model="r.item_code" class="form-input form-input--sm erow__item">
                      <option value="" disabled>{{ r.section === 'Sinker' ? 'Pick sinker...' : 'Pick needle...' }}</option>
                      <option v-for="it in itemsFor(r.section)" :key="it.item_code" :value="it.item_code">{{ shortName(it.item_name) }} · {{ shortCode(it.item_code) }}</option>
                    </select>
                    <label class="erow__num"><small>Capacity</small><input v-model.number="r.capacity" type="number" min="0" class="form-input form-input--sm" /></label>
                  </template>
                  <template v-else>
                    <span class="trk">{{ trackLabel(r) }}</span>
                    <span class="nd erow__item"><b>{{ shortName(nameOf(r.item_code)) }}</b><small>Capacity {{ fmt(r.capacity) }} · target {{ fmt(target(r)) }}</small></span>
                  </template>
                  <label class="erow__num"><small>Stock</small><input v-model.number="r.current_stock" type="number" min="0" class="form-input form-input--sm" /></label>
                  <span class="erow__req" :class="reqOf(r) > 0 ? 'bad' : 'ok'"><small>Required</small>{{ reqOf(r) > 0 ? fmt(reqOf(r)) : '✓' }}</span>
                  <button v-if="data.can_edit_setup" class="btn-row" title="Remove row" @click="draft.items.splice(i, 1)"><i class="pi pi-times"></i></button>
                </div>
              </div>
              <div v-if="data.can_edit_setup && m.is_flat" class="edit__add">
                <button class="btn-link" @click="addRow('Bed')"><i class="pi pi-plus"></i> Bed needle</button>
              </div>
              <div v-else-if="data.can_edit_setup" class="edit__add">
                <button class="btn-link" @click="addRow('Cylinder')"><i class="pi pi-plus"></i> Cylinder track</button>
                <button class="btn-link" @click="addRow('Dial')"><i class="pi pi-plus"></i> Dial track</button>
                <button class="btn-link" @click="addRow('Sinker')"><i class="pi pi-plus"></i> Sinker</button>
              </div>
              <div v-if="draftError" class="hint hint--error"><i class="pi pi-exclamation-circle"></i> {{ draftError }}</div>
              <div v-if="saveError" class="error-banner">{{ saveError }}</div>
              <div class="edit__actions">
                <button class="btn btn-ghost" :disabled="saving" @click="cancelEdit">Cancel</button>
                <button class="btn btn-primary" :disabled="saving || !!draftError" @click="save(m)">
                  <i class="pi" :class="saving ? 'pi-spin pi-spinner' : 'pi-check'"></i> Save
                </button>
              </div>
            </div>
          </div>
        </template>

        <!-- ══════════ BY NEEDLE / SINKER ══════════ -->
        <template v-else>
          <div v-if="!shownItems.length" class="empty">No needles or sinkers match.</div>
          <div v-for="it in shownItems" :key="it.item_code" class="card ic" :class="{ 'ic--buy': it.to_buy > 0 }">
            <div class="ic__head">
              <div class="nd"><b>{{ shortName(it.item_name) }}</b><small>{{ it.item_code }}</small></div>
              <span class="pill" :class="it.kind === 'Sinker' ? 'pill--amber' : 'pill--blue'">{{ it.kind }}</span>
            </div>
            <div class="ic__machines">
              <span v-for="w in it.machines" :key="w" class="mchip">{{ machineCode(w) }}</span>
            </div>
            <div class="ic__nums">
              <div><span>Capacity</span><b>{{ fmt(it.capacity) }}</b></div>
              <div><span>Spare target</span><b>{{ fmt(it.spare_target) }}</b></div>
              <div><span>Machine stock</span><b>{{ fmt(it.machine_stock) }}</b></div>
              <div><span>Required</span><b :class="{ bad: it.required_qty > 0 }">{{ fmt(it.required_qty) }}</b></div>
              <div><span>Spare store</span><b>{{ fmt(it.store_stock) }}</b></div>
              <div class="ic__buy"><span>To buy</span><b :class="it.to_buy > 0 ? 'bad' : 'ok'">{{ it.to_buy > 0 ? fmt(it.to_buy) : '—' }}</b></div>
            </div>
          </div>
          <div class="muted small" style="text-align:center">Spare store: {{ data.store_warehouse }}</div>
        </template>
      </template>
    </div>

    <transition name="modal-fade">
      <div v-if="savedMsg" class="toast"><i class="pi pi-check-circle"></i> {{ savedMsg }}</div>
    </transition>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useAuthStore } from '@/stores/auth'
import AppHeader from '@/components/AppHeader.vue'
import { getNeedleCapacityOverview, getNeedleSpareItems, saveNeedleCapacity } from '@/api/frappe'

const auth = useAuthStore()
const VIEWS = [{ key: 'machines', label: 'By machine' }, { key: 'items', label: 'By needle / sinker' }]
const FILTERS = [{ key: 'all', label: 'All' }, { key: 'short', label: 'Stock required' }, { key: 'unset', label: 'Not set up' }]
const SECTIONS = ['Cylinder', 'Dial', 'Sinker']
// Flat knitting machines (FK..) have two needle beds and no sinkers.
// On a Bed row the track is the bed.
const FLAT_SECTIONS = ['Bed']
const BEDS = { 1: 'Low bed (front)', 2: 'High bed (back)' }

const data = ref(null)
const loading = ref(false)
const error = ref('')
const view = ref('machines')
watch(view, v => { if (v === 'items' && filter.value === 'unset') filter.value = 'all' })
const filter = ref('all')
const search = ref('')
const open = ref({})

async function load() {
  loading.value = true
  error.value = ''
  try { data.value = await getNeedleCapacityOverview() } catch (e) { error.value = e.message }
  finally { loading.value = false }
}
onMounted(load)

// ── Lists ──────────────────────────────────────────────────────────────────
const totals = computed(() => {
  const t = { needles: 0, sinkers: 0, needleMachines: 0, sinkerMachines: 0, toBuyItems: 0 }
  for (const m of data.value?.machines || []) {
    const n = m.items.filter(r => r.kind === 'Needle').reduce((a, r) => a + r.required_qty, 0)
    const s = m.items.filter(r => r.kind === 'Sinker').reduce((a, r) => a + r.required_qty, 0)
    t.needles += n; t.sinkers += s
    if (n) t.needleMachines++
    if (s) t.sinkerMachines++
  }
  t.toBuyItems = (data.value?.items || []).filter(i => i.to_buy > 0).length
  return t
})
const q = computed(() => search.value.trim().toLowerCase())
function machineMatches(m) {
  if (!q.value) return true
  return m.workstation.toLowerCase().includes(q.value) ||
    m.items.some(r => `${r.item_code} ${r.item_name}`.toLowerCase().includes(q.value))
}
function machinePass(m, f) {
  if (f === 'short') return m.total_required > 0
  if (f === 'unset') return !m.is_setup
  return true
}
function itemPass(it, f) {
  if (f === 'short') return it.required_qty > 0
  if (f === 'unset') return false
  return true
}
const shownMachines = computed(() => (data.value?.machines || []).filter(m => machinePass(m, filter.value) && machineMatches(m)))
const shownItems = computed(() => (data.value?.items || []).filter(it => itemPass(it, filter.value) &&
  (!q.value || `${it.item_code} ${it.item_name} ${it.machines.join(' ')}`.toLowerCase().includes(q.value))))
function filterCount(f) {
  return view.value === 'machines'
    ? (data.value?.machines || []).filter(m => machinePass(m, f)).length
    : (data.value?.items || []).filter(it => itemPass(it, f)).length
}
function toggle(w) { open.value = { ...open.value, [w]: !open.value[w] } }

// ── Edit ───────────────────────────────────────────────────────────────────
const editing = ref('')
const draft = ref({ spare_percent: 10, items: [] })
const spareItems = ref([])
const saving = ref(false)
const saveError = ref('')
const savedMsg = ref('')
let keySeq = 0

async function startEdit(m) {
  saveError.value = ''
  draft.value = {
    spare_percent: m.spare_percent ?? data.value.default_spare_percent,
    items: m.items.map(r => ({ ...r, _key: ++keySeq })),
  }
  if (!m.items.length && data.value.can_edit_setup) {
    if (m.is_flat) draft.value.items.push(blankRow('Bed', 1), blankRow('Bed', 2))
    else draft.value.items.push(blankRow('Cylinder', 1), blankRow('Sinker', 0))
  }
  editing.value = m.workstation
  if (data.value.can_edit_setup && !spareItems.value.length) {
    try { spareItems.value = await getNeedleSpareItems() } catch (e) { saveError.value = e.message }
  }
}
function cancelEdit() { editing.value = ''; saveError.value = '' }
function blankRow(section, track) {
  return { _key: ++keySeq, name: null, section, track, item_code: '', capacity: null, current_stock: 0 }
}
function sectionsFor(m) { return m.is_flat ? FLAT_SECTIONS : SECTIONS }
function addRow(section) {
  const used = draft.value.items.filter(r => r.section === section).map(r => r.track)
  const tracks = section === 'Bed' ? [1, 2] : [1, 2, 3, 4]
  const track = section === 'Sinker' ? 0 : (tracks.find(t => !used.includes(t)) || 1)
  draft.value.items.push(blankRow(section, track))
}
function onSection(r) {
  if (r.section === 'Sinker') r.track = 0
  else if (!r.track) r.track = 1
  const kind = r.section === 'Sinker' ? 'Sinker' : 'Needle'
  if (r.item_code && kindOf(r.item_code) !== kind) r.item_code = ''
}
// Codes look like "SPARES/KNIT MAC SINKER/002" ("SINKER" follows a space,
// not a slash). Prefer the kind the server sent for the item.
function kindOf(code) {
  const known = spareItems.value.find(i => i.item_code === code)?.kind
  if (known) return known
  return /\bSINKER\s*\//i.test(String(code)) ? 'Sinker' : 'Needle'
}
function itemsFor(section) {
  const kind = section === 'Sinker' ? 'Sinker' : 'Needle'
  return spareItems.value.filter(i => i.kind === kind)
}
function nameOf(code) {
  return draft.value.items.find(r => r.item_code === code)?.item_name ||
    spareItems.value.find(i => i.item_code === code)?.item_name || code
}
function target(r) { return Math.ceil(((Number(r.capacity) || 0) * (Number(draft.value.spare_percent) || 0)) / 100 - 1e-9) }
function reqOf(r) { return Math.max(target(r) - Math.floor(Number(r.current_stock) || 0), 0) }

const draftError = computed(() => {
  if (!editing.value) return ''
  const pct = Number(draft.value.spare_percent)
  if (data.value?.can_edit_setup && !(pct >= 0 && pct <= 100)) return 'Spare % must be between 0 and 100.'
  for (const [i, r] of draft.value.items.entries()) {
    const n = i + 1
    if (!r.item_code) return `Row ${n}: pick a ${r.section === 'Sinker' ? 'sinker' : 'needle'}.`
    if (r.section === 'Bed' && !BEDS[r.track]) return `Row ${n}: pick the bed.`
    if (r.section !== 'Sinker' && !(r.track >= 1 && r.track <= 4)) return `Row ${n}: pick a track.`
    if (!(Number(r.capacity) > 0)) return `Row ${n}: enter the capacity.`
    if (Number(r.current_stock) < 0) return `Row ${n}: stock can't be negative.`
  }
  return ''
})

async function save(m) {
  saving.value = true
  saveError.value = ''
  try {
    const updated = await saveNeedleCapacity({
      workstation: m.workstation,
      spare_percent: data.value.can_edit_setup ? draft.value.spare_percent : undefined,
      items: draft.value.items.map(r => ({
        name: r.name || undefined, section: r.section, track: r.track, item_code: r.item_code,
        capacity: r.capacity, current_stock: Number(r.current_stock) || 0,
      })),
    })
    editing.value = ''
    savedMsg.value = `${machineCode(m.workstation)} saved`
    setTimeout(() => { savedMsg.value = '' }, 2200)
    await load()
    open.value = { ...open.value, [updated?.workstation || m.workstation]: true }
  } catch (e) {
    saveError.value = e.message
  } finally {
    saving.value = false
  }
}

// ── Display helpers ────────────────────────────────────────────────────────
function machineCode(w) { return String(w || '').split('/')[0] }
function trackLabel(r) {
  if (r.section === 'Sinker') return 'Sinker'
  if (r.section === 'Bed') return r.track === 2 ? 'High bed' : 'Low bed'
  return `${r.section === 'Dial' ? 'Dial' : 'Cyl'} T${r.track}`
}
// "Pai Lung 28GG ... Needle 218932 Vo-LS™ 141.41 G 002 (GROZ-BECKERT)" → "218932 Vo-LS™ 141.41 G 002"
function shortName(name) {
  let s = String(name || '').trim()
  const m = s.match(/.*\b(?:Needle|Sinker)\s+(.+)$/i)
  if (m && m[1].length >= 4) s = m[1]
  return s.replace(/\s*\(GROZ-BECKERT\)\s*$/i, '').replace(/\s+/g, ' ').trim()
}
function shortCode(code) { return String(code || '').replace('SPARES/KNIT MAC ', '') }
function fmt(v) { return (Number(v) || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 }) }
function fmtDate(d) { if (!d) return ''; const [y, mo, dd] = String(d).split('-'); return `${dd}-${mo}-${y}` }
</script>

<style scoped>
.page-content { padding: 16px; max-width: 760px; margin: 0 auto; display: flex; flex-direction: column; gap: 12px; }
.card { background: #fff; border-radius: 12px; padding: 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.card--tight { padding: 12px; }
.form-label { font-size: 12px; font-weight: 700; text-transform: uppercase; color: #64748b; }
.form-input { width: 100%; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; font-size: 14px; box-sizing: border-box; font-family: inherit; background: #fff; }
.form-input--sm { padding: 7px 8px; font-size: 13px; border-radius: 8px; }
.form-input:disabled { background: #f8fafc; color: #94a3b8; }
.muted { color: #64748b; }
.small { font-size: 12px; }
.ok { color: #15803d; }
.bad { color: #b91c1c; }
.empty { text-align: center; color: #94a3b8; padding: 28px 12px; font-size: 14px; }
.error-banner { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 8px; font-size: 13px; }
.hint { font-size: 12px; color: #64748b; margin-top: 8px; display: flex; gap: 6px; line-height: 1.5; }
.hint i { margin-top: 2px; }
.hint--error { color: #dc2626; }

.summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.summary__box { background: #fff; border-radius: 12px; padding: 12px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.summary__label { font-size: 12px; color: #64748b; }
.summary__value { font-size: 22px; font-weight: 700; color: #0f172a; }
.summary__value.bad { color: #b91c1c; }
.summary__value small { font-size: 13px; font-weight: 500; color: #64748b; }
@media (max-width: 420px) { .summary__value { font-size: 18px; } }

.segmented { display: flex; background: #f1f5f9; border-radius: 10px; padding: 3px; }
.segmented__btn { flex: 1; border: none; background: none; padding: 9px; border-radius: 8px; font-size: 13px; font-weight: 600; color: #475569; cursor: pointer; font-family: inherit; }
.segmented__btn--active { background: #fff; color: #0f6e56; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }
.chips { display: flex; gap: 6px; flex-wrap: wrap; }
.chip { border: 1px solid #e2e8f0; background: #fff; color: #475569; border-radius: 999px; padding: 6px 12px; font-size: 13px; cursor: pointer; font-family: inherit; }
.chip--active { background: #0f6e56; border-color: #0f6e56; color: #fff; }
.chip__n { font-weight: 700; margin-left: 5px; }

.pill { font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 999px; white-space: nowrap; display: inline-flex; gap: 4px; align-items: center; }
.pill--grey { background: #f1f5f9; color: #475569; }
.pill--green { background: #dcfce7; color: #166534; }
.pill--red { background: #fee2e2; color: #991b1b; }
.pill--blue { background: #dbeafe; color: #1e40af; }
.pill--amber { background: #fef3c7; color: #92400e; }

.btn { border: none; border-radius: 10px; cursor: pointer; font-size: 14px; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 9px 14px; font-family: inherit; }
.btn-primary { background: #0f6e56; color: #fff; }
.btn-primary:disabled { background: #94a3b8; cursor: not-allowed; }
.btn-outline { background: #fff; border: 1.5px solid #0f6e56; color: #0f6e56; }
.btn-ghost { background: #f1f5f9; color: #334155; }
.btn-link { background: none; border: none; color: #0f6e56; font-weight: 600; font-size: 13px; cursor: pointer; padding: 4px 0; display: inline-flex; gap: 5px; align-items: center; font-family: inherit; }
.btn-row { background: none; border: none; color: #94a3b8; cursor: pointer; width: 28px; height: 28px; border-radius: 6px; }
.btn-row:hover { background: #fef2f2; color: #dc2626; }

.mc { border-left: 4px solid #cbd5e1; display: flex; flex-direction: column; gap: 8px; }
.mc--short { border-left-color: #ef4444; }
.mc--edit { border-left-color: #0f6e56; }
.mc__head { display: flex; justify-content: space-between; align-items: center; gap: 10px; cursor: pointer; }
.mc__title { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.mc__name { font-size: 17px; font-weight: 800; color: #0f172a; }
.mc__meta { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: #475569; }
.mc__meta b { color: #0f172a; }
.mc__actions { display: flex; justify-content: space-between; align-items: center; gap: 10px; }

.rows { display: flex; flex-direction: column; border: 1px solid #f1f5f9; border-radius: 10px; overflow: hidden; }
.rows__head, .rows__row { display: grid; grid-template-columns: 58px minmax(0, 1fr) 64px 56px 56px 64px; gap: 6px; padding: 7px 10px; align-items: center; font-size: 13px; }
.rows__head { background: #f8fafc; font-size: 10px; font-weight: 700; color: #94a3b8; text-transform: uppercase; }
.rows__head span:nth-child(n+3), .rows__row > :nth-child(n+3) { text-align: right; }
.rows__row { border-top: 1px solid #f1f5f9; }
.rows__row--short { background: #fef2f2; }
.trk { font-size: 11px; font-weight: 700; color: #475569; }
.nd { display: flex; flex-direction: column; min-width: 0; }
.nd b { font-size: 13px; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nd small { font-size: 11px; color: #94a3b8; }
@media (max-width: 480px) {
  .rows__head, .rows__row { grid-template-columns: 48px minmax(0, 1fr) 48px 50px 58px; }
  .rows__head span:nth-child(4), .rows__row > :nth-child(4) { display: none; }
}

.edit { display: flex; flex-direction: column; gap: 10px; }
.edit__top { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.erows { display: flex; flex-direction: column; gap: 8px; }
.erow { display: grid; grid-template-columns: 96px 116px minmax(0, 1fr) 84px 84px 64px 28px; gap: 6px; align-items: end; padding: 8px; background: #f8fafc; border-radius: 10px; }
.erow__num { display: flex; flex-direction: column; gap: 2px; }
.erow__num small, .erow__req small { font-size: 10px; color: #94a3b8; text-transform: uppercase; font-weight: 700; }
.erow__req { display: flex; flex-direction: column; font-weight: 800; font-size: 15px; text-align: right; padding-bottom: 6px; }
.erow:has(.trk) { grid-template-columns: 58px minmax(0, 1fr) 84px 64px; align-items: center; }
@media (max-width: 600px) {
  .erow { grid-template-columns: 1fr 1fr 28px; }
  .erow__item { grid-column: 1 / -1; order: -1; }
  .erow:has(.trk) { grid-template-columns: 52px minmax(0, 1fr) 74px 58px; }
  .erow:has(.trk) .erow__item { grid-column: auto; order: 0; }
}
.edit__add { display: flex; gap: 14px; flex-wrap: wrap; }
.edit__actions { display: flex; justify-content: flex-end; gap: 10px; }

.ic { border-left: 4px solid #cbd5e1; display: flex; flex-direction: column; gap: 8px; }
.ic--buy { border-left-color: #ef4444; }
.ic__head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; }
.ic__machines { display: flex; flex-wrap: wrap; gap: 4px; }
.mchip { background: #f1f5f9; color: #334155; border-radius: 6px; padding: 2px 7px; font-size: 11px; font-weight: 700; }
.ic__nums { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 6px; }
.ic__nums div { display: flex; flex-direction: column; }
.ic__nums span { font-size: 10px; color: #94a3b8; text-transform: uppercase; font-weight: 700; }
.ic__nums b { font-size: 15px; color: #0f172a; }
.ic__buy { background: #f8fafc; border-radius: 8px; padding: 2px 6px; }
@media (max-width: 520px) { .ic__nums { grid-template-columns: repeat(3, minmax(0, 1fr)); row-gap: 10px; } }

.toast { position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%); background: #0f6e56; color: #fff; padding: 10px 16px; border-radius: 999px; font-weight: 600; font-size: 14px; display: flex; gap: 8px; align-items: center; box-shadow: 0 6px 20px rgba(0,0,0,.2); z-index: 600; }
.modal-fade-enter-active, .modal-fade-leave-active { transition: opacity 0.2s; }
.modal-fade-enter-from, .modal-fade-leave-to { opacity: 0; }
</style>
