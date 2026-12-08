<template>
  <div class="page">
    <AppHeader :title="K.title" :active="K.active" :username="auth.username" :designation="auth.designation" :show-back="true" />

    <div class="page-content si">

      <div v-if="setupLoading" class="loading-center"><div class="spinner"></div>Loading machines…</div>
      <div v-else-if="setupError" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ setupError }}</div>

      <template v-else>
        <div v-if="!setup.can_issue" class="alert alert-warning">
          <i class="pi pi-lock"></i>
          You can view this page, but issuing needs Stock Entry create + submit permission (Stock User). Ask the ERP admin.
        </div>

        <!-- ── Result banner ── -->
        <div v-if="result" class="card result" :class="{ 'result--pending': result.status === 'Pending' }">
          <div class="result__head">
            <i class="pi" :class="result.status === 'Pending' ? 'pi-clock' : 'pi-check-circle'"></i>
            <span v-if="result.status === 'Pending'">Sent to {{ result.receiver_name }} — waiting for acknowledgement</span>
            <span v-else>Acknowledged · issued to {{ result.workstation }}</span>
          </div>
          <div class="result__docs">
            <div><span class="muted">Asset Repair</span> <b>{{ result.asset_repair }}</b></div>
            <div v-if="result.stock_entry"><span class="muted">Material Issue</span> <b>{{ result.stock_entry }}</b></div>
            <div><span class="muted">Value</span> <b>₹{{ fmtMoney(result.total_value) }}</b></div>
            <div v-if="result.status === 'Pending'" class="muted small">No stock has moved yet. It is issued when {{ result.receiver_name }} acknowledges.</div>
          </div>
          <button class="btn-link" @click="result = null">Dismiss</button>
        </div>

        <!-- ── Waiting for MY acknowledgement ── -->
        <div v-if="pending.for_me.length" class="card ack ack--mine">
          <div class="section-title section-title--row">
            <span><i class="pi pi-inbox"></i> Waiting for your acknowledgement</span>
            <span class="badge badge-warning">{{ pending.for_me.length }}</span>
          </div>
          <div v-for="p in pending.for_me" :key="p.name" class="ack__row">
            <div class="recent__top">
              <b>{{ p.workstation }}</b>
              <span class="muted small">{{ fmtDate(p.creation) }}</span>
            </div>
            <div class="recent__items">
              <span v-for="it in p.items" :key="it.item_code" class="chip chip--muted">{{ shortCode(it.item_code) }} × {{ fmtQty(it.qty) }}{{ uomSuffix(it.uom) }}</span>
            </div>
            <div class="muted small">From {{ p.issued_by }} · {{ p.name }} · ₹{{ fmtMoney(p.total_value) }}</div>
            <div v-if="rejecting === p.name" class="ack__reject">
              <textarea v-model="rejectRemarks" class="form-input" rows="2" placeholder="Why are you rejecting it? (required)"></textarea>
            </div>
            <div v-if="ackError[p.name]" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ ackError[p.name] }}</div>
            <div class="ack__actions">
              <template v-if="rejecting === p.name">
                <button class="btn btn-ghost" :disabled="!!busy[p.name]" @click="rejecting = ''">Back</button>
                <button class="btn btn-danger" :disabled="!!busy[p.name] || !rejectRemarks.trim()" @click="doReject(p)">
                  <i class="pi" :class="busy[p.name] === 'reject' ? 'pi-spin pi-spinner' : 'pi-times'"></i> Reject
                </button>
              </template>
              <template v-else>
                <button class="btn btn-ghost" :disabled="!!busy[p.name]" @click="startReject(p)">Reject</button>
                <button class="btn btn-primary" :disabled="!!busy[p.name]" @click="doAcknowledge(p)">
                  <i class="pi" :class="busy[p.name] === 'ack' ? 'pi-spin pi-spinner' : 'pi-check'"></i> I received these
                </button>
              </template>
            </div>
          </div>
        </div>

        <!-- ── Sent by me, not yet acknowledged ── -->
        <div v-if="pending.sent_by_me.length" class="card ack">
          <div class="section-title section-title--row">
            <span><i class="pi pi-send"></i> Sent · not yet acknowledged</span>
            <span class="badge badge-secondary">{{ pending.sent_by_me.length }}</span>
          </div>
          <div v-for="p in pending.sent_by_me" :key="p.name" class="ack__row">
            <div class="recent__top">
              <b>{{ p.workstation }} → {{ p.receiver_name }}</b>
              <span class="status" :class="'status--' + p.custom_ack_status.toLowerCase()">{{ p.custom_ack_status }}</span>
            </div>
            <div class="recent__items">
              <span v-for="it in p.items" :key="it.item_code" class="chip chip--muted">{{ shortCode(it.item_code) }} × {{ fmtQty(it.qty) }}{{ uomSuffix(it.uom) }}</span>
            </div>
            <div class="muted small">{{ p.name }} · {{ fmtDate(p.creation) }}</div>
            <div v-if="p.custom_ack_status === 'Rejected' && p.custom_ack_remarks" class="ack__reason">
              <i class="pi pi-comment"></i> {{ p.custom_ack_remarks }}
            </div>
            <div v-if="ackError[p.name]" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ ackError[p.name] }}</div>
            <div class="ack__actions">
              <button class="btn btn-ghost" :disabled="!!busy[p.name]" @click="doWithdraw(p)">
                <i class="pi" :class="busy[p.name] === 'withdraw' ? 'pi-spin pi-spinner' : 'pi-undo'"></i>
                {{ p.custom_ack_status === 'Rejected' ? 'Clear' : 'Withdraw' }}
              </button>
            </div>
          </div>
        </div>

        <!-- ── 1. Machine ── -->
        <div class="card">
          <div class="section-title">1 · Machine</div>
          <AutoComplete v-model="machine" :options="machineOptions" placeholder="Search machine (SJ05, IL02, FK11…)" @update:modelValue="onMachinePicked" />

          <div v-if="machineRow" class="machine">
            <div class="machine__meta">
              <span class="chip">{{ machineRow.workstation_type || machineGroup(machineRow.workstation) }}</span>
              <span v-if="machineRow.status" class="chip chip--muted">{{ machineRow.status }}</span>
            </div>

            <div v-if="machineRow.asset && !changingAsset" class="asset asset--ok">
              <i class="pi pi-cog"></i>
              <div class="asset__text">
                <div class="asset__id">{{ machineRow.asset }}</div>
                <div class="asset__name">{{ machineRow.asset_name }}</div>
              </div>
              <button v-if="setup.can_change_asset" class="btn-link" @click="startChangeAsset">Change</button>
            </div>

            <div v-else class="asset asset--missing">
              <div class="asset__warn">
                <i class="pi pi-exclamation-circle"></i>
                <span v-if="changingAsset">Pick the correct asset for {{ machineRow.workstation }}.</span>
                <span v-else>{{ machineRow.workstation }} is not linked to its Asset yet. Pick it once — it's remembered for next time.</span>
              </div>
              <AutoComplete v-model="assetPick" :options="assetOptions" placeholder="Search asset (PSS/2023-215, Fukuhara…)" />
              <div class="asset__actions">
                <button v-if="changingAsset" class="btn btn-ghost" @click="changingAsset = false">Cancel</button>
                <button class="btn btn-outline" :disabled="!assetPick || linking" @click="doLinkAsset">
                  <i class="pi" :class="linking ? 'pi-spin pi-spinner' : 'pi-link'"></i> Link to {{ machineRow.workstation }}
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- ── 2. Items ── -->
        <div class="card" :class="{ 'card--dim': !machineRow }">
          <div class="section-title section-title--row">
            <span>2 · {{ K.itemsTitle }}</span>
            <button class="btn-icon" :disabled="stockLoading" title="Refresh stock" @click="loadStock">
              <i class="pi" :class="stockLoading ? 'pi-spin pi-spinner' : 'pi-refresh'"></i>
            </button>
          </div>
          <div class="muted small src">From {{ setup.source_warehouse }}</div>

          <div v-if="frequentItems.length" class="frequent">
            <div class="form-label">Often used on {{ machine }}</div>
            <div class="frequent__chips">
              <button v-for="code in frequentItems" :key="code" class="chip chip--btn" :disabled="!stockByCode[code]" @click="addItem(code)">
                + {{ shortCode(code) }}
              </button>
            </div>
          </div>

          <div class="filters">
            <input v-model="search" class="form-input" type="search" :placeholder="K.searchPlaceholder" />
            <div v-if="K.kinds" class="segmented">
              <button v-for="k in K.kinds" :key="k" class="segmented__btn" :class="{ 'segmented__btn--active': kind === k }" @click="kind = k">{{ k }}</button>
            </div>
          </div>

          <div v-if="stockError" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ stockError }}</div>
          <div v-else-if="!filteredStock.length && !stockLoading" class="muted empty">{{ K.emptyStock }}</div>

          <div class="stock-list">
            <div v-for="it in filteredStock" :key="it.item_code" class="stock-row" :class="{ 'stock-row--in': cart[it.item_code] }">
              <div class="stock-row__main" @click="addItem(it.item_code)">
                <div class="stock-row__top">
                  <span class="kind" :class="'kind--' + it.kind.toLowerCase()">{{ it.kind }}</span>
                  <span class="stock-row__code">{{ shortCode(it.item_code) }}</span>
                  <span v-if="it.has_batch_no" class="kind kind--batch">Batch</span>
                </div>
                <div class="stock-row__name">{{ it.item_name }}</div>
              </div>
              <div class="stock-row__side">
                <div class="stock-row__qty">{{ fmtQty(it.qty) }} <small>{{ it.stock_uom }}</small></div>
                <div v-if="cart[it.item_code]" class="stepper">
                  <button @click="step(it.item_code, -1)"><i class="pi pi-minus"></i></button>
                  <input v-model.number="cart[it.item_code]" type="number" :inputmode="K.whole ? 'numeric' : 'decimal'" :min="K.whole ? 1 : 0.001" :step="K.whole ? 1 : 'any'" :max="it.qty" @blur="clampQty(it.item_code)" />
                  <button @click="step(it.item_code, 1)"><i class="pi pi-plus"></i></button>
                </div>
                <button v-else class="btn btn-outline btn-add" :disabled="!machineRow" @click="addItem(it.item_code)">Add</button>
              </div>
            </div>
          </div>
        </div>

        <!-- ── 3. Reason + submit ── -->
        <div class="card" :class="{ 'card--dim': !cartRows.length }">
          <div class="section-title">3 · Reason</div>
          <div class="reasons">
            <button v-for="r in setup.reasons" :key="r" class="chip chip--btn" :class="{ 'chip--active': reason === r }" @click="reason = r">{{ r }}</button>
          </div>
          <label class="form-label" style="margin-top:12px">Remarks</label>
          <textarea v-model="remarks" class="form-input" rows="2" :placeholder="K.remarksPlaceholder"></textarea>

          <label class="form-label" style="margin-top:12px">Receiver</label>
          <AutoComplete v-model="receiver" :options="receiverOptions" :placeholder="K.receiverPlaceholder" />
          <div class="muted small" style="margin-top:4px">They acknowledge on their own login; stock is issued only then.</div>

          <div v-if="cartRows.length" class="summary">
            <div v-for="r in cartRows" :key="r.item_code" class="summary__row">
              <span>{{ shortCode(r.item_code) }}</span>
              <span>{{ fmtQty(r.qty) }}{{ uomSuffix(r.uom) }} × ₹{{ fmtMoney(r.rate) }}</span>
              <button class="btn-icon" title="Remove" @click="removeItem(r.item_code)"><i class="pi pi-times"></i></button>
            </div>
            <div class="summary__total"><span>{{ totalLabel }}</span><span>₹{{ fmtMoney(totalValue) }}</span></div>
          </div>

          <div v-if="submitError" class="alert alert-error" style="margin-top:12px"><i class="pi pi-exclamation-triangle"></i> {{ submitError }}</div>

          <button class="btn btn-primary btn-full btn-lg" style="margin-top:14px" :disabled="!canSubmit" @click="confirming = true">
            <i class="pi pi-send"></i> Send to {{ receiverName || 'receiver' }} for acknowledgement
          </button>
          <div v-if="blockReason" class="muted small center" style="margin-top:8px">{{ blockReason }}</div>
        </div>

        <!-- ── Recent issues ── -->
        <div v-if="machineRow" class="card">
          <div class="section-title">Recent issues · {{ machine }}</div>
          <div v-if="recentLoading" class="muted small"><i class="pi pi-spin pi-spinner"></i> Loading…</div>
          <div v-else-if="!recent.length" class="muted small">{{ K.recentEmpty }}</div>
          <div v-for="r in recent" :key="r.name" class="recent">
            <div class="recent__top">
              <b>{{ r.name }}</b>
              <span class="muted small">{{ fmtDate(r.completion_date) }}</span>
            </div>
            <div class="recent__items">
              <span v-for="it in r.items" :key="it.item_code" class="chip chip--muted">{{ shortCode(it.item_code) }} × {{ fmtQty(it.qty) }}{{ uomSuffix(it.uom) }}</span>
            </div>
            <div class="muted small">{{ r.issued_by }}<span v-if="r.received_by"> → {{ r.received_by }} <i class="pi pi-check-circle ok"></i></span><span v-if="r.stock_entry"> · {{ r.stock_entry }}</span> · ₹{{ fmtMoney(r.total_repair_cost) }}</div>
          </div>
        </div>
      </template>
    </div>

    <!-- ── Confirm sheet ── -->
    <div v-if="confirming" class="sheet-backdrop" @click.self="confirming = false">
      <div class="sheet">
        <div class="sheet__title">Send to {{ receiverName }} for {{ machine }}?</div>
        <div class="muted small">Asset {{ machineRow?.asset }} · {{ reason }}</div>
        <div class="sheet__list">
          <div v-for="r in cartRows" :key="r.item_code" class="summary__row">
            <span>{{ shortCode(r.item_code) }}</span><b>{{ fmtQty(r.qty) }} {{ r.uom || 'pcs' }}</b>
          </div>
        </div>
        <div class="muted small">This saves the issue as pending. {{ receiverName }} has to acknowledge it on their login; only then are the Asset Repair and the Material Issue from {{ setup.source_warehouse }} posted. You can withdraw it until then.</div>
        <div class="sheet__actions">
          <button class="btn btn-ghost" :disabled="submitting" @click="confirming = false">Back</button>
          <button class="btn btn-primary" :disabled="submitting" @click="submit">
            <i class="pi" :class="submitting ? 'pi-spin pi-spinner' : 'pi-check'"></i> Send
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { issueApi } from '@/api/frappe'
import AppHeader from '@/components/AppHeader.vue'
import AutoComplete from '@/components/AutoComplete.vue'

// One page for both issue flows: kind 'needle' (Needle / Sinker Issue) and
// 'oil' (Oil Issue). Same steps and acknowledgement; only the items, wording
// and quantity rules differ (oil can be issued in decimals, e.g. 1.5 Litre).
const props = defineProps({ kind: { type: String, default: 'needle' } })
const KINDS = {
  needle: {
    title: 'Needle / Sinker Issue', active: 'spares-issue', itemsTitle: 'Needles / Sinkers',
    searchPlaceholder: 'Search needle no., item code…', kinds: ['All', 'Needle', 'Sinker'],
    emptyStock: 'No matching needles / sinkers in stock.', addFirst: 'Add at least one needle / sinker.',
    remarksPlaceholder: 'Track, feeder, what happened… (optional)',
    receiverPlaceholder: 'Who is taking the needles / sinkers?',
    recentEmpty: 'No needle / sinker issues recorded for this machine yet.', whole: true,
  },
  oil: {
    title: 'Oil Issue', active: 'oil-issue', itemsTitle: 'Oil',
    searchPlaceholder: 'Search oil, item code…', kinds: null,
    emptyStock: 'No matching oil in stock.', addFirst: 'Add at least one oil.',
    remarksPlaceholder: 'Oiler / feeders, what happened… (optional)',
    receiverPlaceholder: 'Who is taking the oil?',
    recentEmpty: 'No oil issues recorded for this machine yet.', whole: false,
  },
}
const K = KINDS[props.kind] || KINDS.needle
const api = issueApi(props.kind)

const auth = useAuthStore()
const route = useRoute()

const setup = reactive({ machines: [], reasons: [], source_warehouse: '', can_change_asset: false, can_issue: false })
const setupLoading = ref(true)
const setupError = ref('')

const machine = ref('')
const assets = ref([])
const assetPick = ref('')
const changingAsset = ref(false)
const linking = ref(false)

const stock = ref([])
const stockLoading = ref(false)
const stockError = ref('')
const search = ref('')
const kind = ref('All')
const cart = reactive({})

const reason = ref('')
const remarks = ref('')
const confirming = ref(false)
const submitting = ref(false)
const submitError = ref('')
const result = ref(null)

const recent = ref([])
const recentLoading = ref(false)
const frequentItems = ref([])

// receiver acknowledgement
const receivers = ref([])
const receiver = ref('')
const pending = reactive({ for_me: [], sent_by_me: [] })
const busy = reactive({})      // asset_repair -> 'ack' | 'reject' | 'withdraw'
const ackError = reactive({})  // asset_repair -> message
const rejecting = ref('')
const rejectRemarks = ref('')

// ── computed ──
const machineOptions = computed(() => setup.machines.map(m => ({
  value: m.workstation,
  label: `${m.workstation}${m.asset ? '' : '  · no asset linked'}`,
})))
const machineRow = computed(() => setup.machines.find(m => m.workstation === machine.value) || null)
const assetOptions = computed(() => assets.value.map(a => ({
  value: a.name,
  label: `${a.name} · ${a.asset_name}${a.linked_workstation ? ` (linked to ${a.linked_workstation})` : ''}`,
})))
const receiverOptions = computed(() => receivers.value.map(u => ({
  value: u.name,
  label: u.full_name && u.full_name !== u.name ? `${u.full_name} · ${u.name}` : u.name,
})))
const receiverName = computed(() => {
  const u = receivers.value.find(x => x.name === receiver.value)
  return u ? (u.full_name || u.name) : ''
})
const stockByCode = computed(() => Object.fromEntries(stock.value.map(s => [s.item_code, s])))
const filteredStock = computed(() => {
  const q = search.value.trim().toLowerCase()
  return stock.value.filter(s =>
    (kind.value === 'All' || s.kind === kind.value) &&
    (!q || s.item_code.toLowerCase().includes(q) || (s.item_name || '').toLowerCase().includes(q)))
})
const cartRows = computed(() => Object.entries(cart)
  .filter(([, q]) => Number(q) > 0)
  .map(([code, q]) => ({ item_code: code, qty: Number(q), rate: stockByCode.value[code]?.valuation_rate || 0, uom: stockByCode.value[code]?.stock_uom || '' })))
const totalQty = computed(() => cartRows.value.reduce((s, r) => s + r.qty, 0))
const totalLabel = computed(() => {
  if (K.whole) return `${fmtQty(totalQty.value)} pcs`
  const uoms = [...new Set(cartRows.value.map(r => r.uom))]
  return uoms.length === 1 ? `${fmtQty(totalQty.value)} ${uoms[0]}` : `${cartRows.value.length} items`
})
const totalValue = computed(() => cartRows.value.reduce((s, r) => s + r.qty * r.rate, 0))
const blockReason = computed(() => {
  if (!setup.can_issue) return 'No permission to issue.'
  if (!machineRow.value) return 'Select a machine.'
  if (!machineRow.value.asset) return 'Link the machine to its asset first.'
  if (!cartRows.value.length) return K.addFirst
  if (cartRows.value.some(r => r.qty > (stockByCode.value[r.item_code]?.qty || 0) || (K.whole && r.qty !== Math.floor(r.qty))))
    return K.whole ? 'A quantity is more than the stock, or not a whole number.' : 'A quantity is more than the stock.'
  if (!reason.value) return 'Pick a reason.'
  if (!receiver.value) return 'Pick the receiver who will acknowledge.'
  return ''
})
const canSubmit = computed(() => !blockReason.value && !submitting.value)

// ── loading ──
onMounted(async () => {
  try {
    Object.assign(setup, await api.getSetup())
    reason.value = setup.reasons[0] || ''
  } catch (e) {
    setupError.value = e.message
  } finally {
    setupLoading.value = false
  }
  loadStock()
  loadPending()
  api.searchAssets().then(a => { assets.value = a }).catch(() => {})
  api.searchReceivers().then(u => { receivers.value = u }).catch(() => {})
  const q = String(route.query.machine || '').toUpperCase()
  if (q && setup.machines.some(m => m.workstation === q)) { machine.value = q; onMachinePicked(q) }
})

async function loadStock() {
  stockLoading.value = true
  stockError.value = ''
  try {
    stock.value = (await api.getStock(setup.source_warehouse)).items || []
  } catch (e) {
    stockError.value = e.message
  } finally {
    stockLoading.value = false
  }
}

async function loadPending() {
  try {
    const r = await api.getPending()
    pending.for_me = r.for_me || []
    pending.sent_by_me = r.sent_by_me || []
  } catch {
    // keep whatever was shown; the issue form still works
  }
}

async function loadRecent() {
  if (!machine.value) { recent.value = []; frequentItems.value = []; return }
  recentLoading.value = true
  try {
    const r = await api.getRecent(machine.value)
    recent.value = r.issues || []
    frequentItems.value = r.frequent_items || []
  } catch {
    recent.value = []
    frequentItems.value = []
  } finally {
    recentLoading.value = false
  }
}

function onMachinePicked() {
  changingAsset.value = false
  assetPick.value = ''
  submitError.value = ''
  loadRecent()
}

function startChangeAsset() {
  changingAsset.value = true
  assetPick.value = machineRow.value?.asset || ''
}

async function doLinkAsset() {
  if (!machineRow.value || !assetPick.value) return
  linking.value = true
  submitError.value = ''
  try {
    const r = await api.linkAsset(machineRow.value.workstation, assetPick.value)
    Object.assign(machineRow.value, { asset: r.asset, asset_name: r.asset_name })
    assets.value.forEach(a => {
      if (a.linked_workstation === r.workstation) a.linked_workstation = null
      if (a.name === r.asset) a.linked_workstation = r.workstation
    })
    changingAsset.value = false
    loadRecent()
  } catch (e) {
    submitError.value = e.message
  } finally {
    linking.value = false
  }
}

// ── cart ──
function addItem(code) {
  if (!machineRow.value || !stockByCode.value[code]) return
  if (!cart[code]) cart[code] = Math.min(1, stockByCode.value[code].qty)
}
function removeItem(code) { delete cart[code] }
function step(code, d) {
  const max = stockByCode.value[code]?.qty || 0
  const next = Math.round(((Number(cart[code]) || 0) + d) * 1000) / 1000
  if (next <= 0) return removeItem(code)
  cart[code] = Math.min(next, max)
}
function clampQty(code) {
  const max = stockByCode.value[code]?.qty || 0
  const n = Number(cart[code]) || 0
  let v = K.whole ? Math.floor(n) : Math.round(n * 1000) / 1000
  if (v <= 0) return removeItem(code)
  cart[code] = Math.min(v, max)
}

// ── submit ──
async function submit() {
  submitting.value = true
  submitError.value = ''
  try {
    const r = await api.issue({
      workstation: machineRow.value.workstation,
      asset: machineRow.value.asset,
      items: cartRows.value.map(r => ({ item_code: r.item_code, qty: r.qty })),
      receiver: receiver.value,
      reason: reason.value,
      remarks: remarks.value || undefined,
    })
    result.value = r
    Object.keys(cart).forEach(k => delete cart[k])
    remarks.value = ''
    confirming.value = false
    window.scrollTo({ top: 0, behavior: 'smooth' })
    loadPending()
  } catch (e) {
    submitError.value = e.message
    confirming.value = false
  } finally {
    submitting.value = false
  }
}

// ── acknowledgement ──
async function runAck(p, kind, fn) {
  busy[p.name] = kind
  delete ackError[p.name]
  try {
    return await fn()
  } catch (e) {
    ackError[p.name] = e.message
    return null
  } finally {
    delete busy[p.name]
  }
}

async function doAcknowledge(p) {
  const r = await runAck(p, 'ack', () => api.acknowledge(p.name))
  if (!r) return
  result.value = r
  window.scrollTo({ top: 0, behavior: 'smooth' })
  loadPending()
  loadStock()
  if (machine.value === p.workstation) loadRecent()
}

function startReject(p) {
  rejecting.value = p.name
  rejectRemarks.value = ''
}

async function doReject(p) {
  const r = await runAck(p, 'reject', () => api.reject(p.name, rejectRemarks.value.trim()))
  if (!r) return
  rejecting.value = ''
  loadPending()
}

async function doWithdraw(p) {
  const r = await runAck(p, 'withdraw', () => api.withdraw(p.name))
  if (r) loadPending()
}

// ── formatting ──
function shortCode(code) {
  return String(code).replace('SPARES/KNIT MAC ', '').replace(/^CHEM\d+\//, '')
}
function machineGroup(ws) {
  const p = String(ws).slice(0, 2).toUpperCase()
  return p === 'SJ' ? 'Single Jersey' : p === 'IL' ? 'Interlock' : p === 'FK' ? 'Flat / Collar' : ''
}
function uomSuffix(u) { return !K.whole && u ? ` ${u}` : '' }
function fmtQty(n) { return (Number(n) || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 }) }
function fmtMoney(n) { return (Number(n) || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) }
function fmtDate(d) {
  if (!d) return ''
  const dt = new Date(String(d).replace(' ', 'T'))
  return isNaN(dt) ? d : dt.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}
</script>

<style scoped>
.si { max-width: 680px; margin: 0 auto; padding: 16px; }
.muted { color: var(--slate-500); }
.small { font-size: 12px; }
.center { text-align: center; }
.empty { padding: 16px 0; text-align: center; font-size: 13px; }
.card--dim { opacity: 0.6; }
.section-title--row { display: flex; align-items: center; justify-content: space-between; }
.src { margin: -8px 0 10px; }

.btn-link { background: none; border: none; color: var(--green-700); font-weight: 600; font-size: 13px; cursor: pointer; padding: 4px 0; }
.btn-icon { background: var(--slate-100); border: none; border-radius: 8px; width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; color: var(--slate-700); cursor: pointer; }
.btn-icon:disabled { opacity: 0.5; }

.chip { display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: var(--green-100); color: var(--green-900); border: 1px solid transparent; }
.chip--muted { background: var(--slate-100); color: var(--slate-700); }
.chip--btn { cursor: pointer; background: #fff; border-color: var(--slate-200); color: var(--slate-700); font: inherit; font-size: 13px; font-weight: 600; padding: 7px 12px; }
.chip--btn:disabled { opacity: 0.4; }
.chip--active { background: var(--green-700); border-color: var(--green-700); color: #fff; }

.machine { margin-top: 12px; display: flex; flex-direction: column; gap: 10px; }
.machine__meta { display: flex; gap: 6px; flex-wrap: wrap; }
.asset { border-radius: var(--radius-md); padding: 12px; }
.asset--ok { display: flex; align-items: center; gap: 12px; background: var(--green-50); border: 1px solid var(--green-100); }
.asset--ok > i { color: var(--green-700); font-size: 20px; }
.asset__text { flex: 1; min-width: 0; }
.asset__id { font-weight: 700; color: var(--slate-900); }
.asset__name { font-size: 12px; color: var(--slate-500); overflow: hidden; text-overflow: ellipsis; }
.asset--missing { background: var(--amber-100); display: flex; flex-direction: column; gap: 10px; }
.asset__warn { display: flex; gap: 8px; font-size: 13px; color: #92400e; align-items: flex-start; }
.asset__actions { display: flex; gap: 8px; justify-content: flex-end; }

.frequent { margin-bottom: 12px; }
.frequent__chips { display: flex; flex-wrap: wrap; gap: 6px; }
.filters { display: flex; flex-direction: column; gap: 8px; margin-bottom: 10px; }
.segmented { display: flex; background: var(--slate-100); border-radius: var(--radius-md); padding: 3px; }
.segmented__btn { flex: 1; border: none; background: none; padding: 8px; border-radius: 8px; font: inherit; font-size: 13px; font-weight: 600; color: var(--slate-500); cursor: pointer; }
.segmented__btn--active { background: #fff; color: var(--green-700); box-shadow: var(--shadow-sm); }

.stock-list { display: flex; flex-direction: column; gap: 8px; max-height: 60vh; overflow-y: auto; }
.stock-row { display: flex; gap: 10px; align-items: center; padding: 10px 12px; border: 1px solid var(--slate-200); border-radius: var(--radius-md); background: #fff; }
.stock-row--in { border-color: var(--green-700); background: var(--green-50); }
.stock-row__main { flex: 1; min-width: 0; cursor: pointer; }
.stock-row__top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.stock-row__code { font-weight: 700; font-size: 14px; color: var(--slate-900); }
.stock-row__name { font-size: 12px; color: var(--slate-500); margin-top: 2px; line-height: 1.35; }
.stock-row__side { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; flex-shrink: 0; }
.stock-row__qty { font-weight: 700; font-size: 14px; color: var(--slate-700); white-space: nowrap; }
.stock-row__qty small { font-weight: 500; color: var(--slate-400); }
.btn-add { padding: 6px 14px; font-size: 13px; }
.kind { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; padding: 2px 7px; border-radius: 6px; }
.kind--needle { background: var(--blue-100); color: var(--blue-600); }
.kind--sinker { background: var(--amber-100); color: var(--amber-600); }
.kind--oil { background: var(--amber-100); color: #92400e; }
.kind--batch { background: var(--slate-100); color: var(--slate-500); }

.stepper { display: flex; align-items: center; border: 1.5px solid var(--green-700); border-radius: 10px; overflow: hidden; }
.stepper button { width: 34px; height: 34px; border: none; background: #fff; color: var(--green-700); cursor: pointer; }
.stepper input { width: 58px; height: 34px; border: none; text-align: center; font: inherit; font-weight: 700; font-size: 15px; -moz-appearance: textfield; }
.stepper input::-webkit-outer-spin-button, .stepper input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }

.reasons { display: flex; flex-wrap: wrap; gap: 6px; }
textarea.form-input { resize: vertical; font-family: inherit; }
.summary { margin-top: 14px; border-top: 1px dashed var(--slate-200); padding-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.summary__row { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 14px; }
.summary__row span:first-child { flex: 1; font-weight: 600; }
.summary__total { display: flex; justify-content: space-between; font-weight: 700; padding-top: 6px; border-top: 1px solid var(--slate-100); }

.result { border-color: var(--emerald-100); background: var(--emerald-100); }
.result--pending { border-color: var(--amber-100); background: var(--amber-100); }
.result--pending .result__head { color: #92400e; }

.ack--mine { border: 1.5px solid var(--amber-600); }
.ack .section-title i { margin-right: 6px; }
.ack__row { padding: 10px 0; border-top: 1px solid var(--slate-100); display: flex; flex-direction: column; gap: 6px; }
.section-title + .ack__row { border-top: none; padding-top: 0; }
.ack__actions { display: flex; gap: 8px; justify-content: flex-end; }
.ack__reason { font-size: 13px; color: var(--red-600); display: flex; gap: 6px; align-items: flex-start; }
.status { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; padding: 2px 8px; border-radius: 6px; }
.status--pending { background: var(--amber-100); color: var(--amber-600); }
.status--rejected { background: var(--red-100); color: var(--red-600); }
.ok { color: var(--green-700); font-size: 11px; }
.result__head { font-weight: 700; color: var(--emerald-700); display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.result__docs { display: flex; flex-direction: column; gap: 4px; font-size: 14px; }

.recent { padding: 10px 0; border-top: 1px solid var(--slate-100); display: flex; flex-direction: column; gap: 6px; }
.recent:first-of-type { border-top: none; }
.recent__top { display: flex; justify-content: space-between; align-items: baseline; }
.recent__items { display: flex; flex-wrap: wrap; gap: 4px; }

.sheet-backdrop { position: fixed; inset: 0; background: rgba(15, 23, 42, 0.45); display: flex; align-items: flex-end; justify-content: center; z-index: 50; }
.sheet { background: #fff; width: 100%; max-width: 560px; border-radius: 20px 20px 0 0; padding: 20px 16px calc(16px + env(safe-area-inset-bottom)); display: flex; flex-direction: column; gap: 10px; }
.sheet__title { font-size: 17px; font-weight: 700; }
.sheet__list { display: flex; flex-direction: column; gap: 6px; padding: 8px 0; border-top: 1px solid var(--slate-100); border-bottom: 1px solid var(--slate-100); }
.sheet__actions { display: flex; gap: 10px; }
.sheet__actions .btn { flex: 1; }
@media (min-width: 600px) { .sheet-backdrop { align-items: center; } .sheet { border-radius: 20px; } }
</style>
