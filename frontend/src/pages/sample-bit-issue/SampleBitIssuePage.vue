<template>
  <div class="page">
    <AppHeader title="Sample Bit Issue" active="sample-bit-issue" :username="auth.username" :designation="auth.designation" :show-back="true" />

    <div class="page-content sb">
      <div v-if="setupError" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ setupError }}</div>
      <div v-else-if="setup && !setup.can_issue" class="alert alert-warning">
        <i class="pi pi-lock"></i> You can view this page, but issuing needs Stock Entry create + submit permission. Ask the ERP admin.
      </div>

      <div v-if="result" class="alert alert-success sb__result">
        <i class="pi pi-check-circle"></i>
        <div>
          <b>{{ fmtQty(result.qty) }} {{ result.uom }} issued to {{ result.issued_to_name }}</b>
          <div class="small">{{ result.stock_entry }} · roll {{ result.roll }} now {{ fmtQty(result.roll_qty_after) }} {{ result.uom }}</div>
        </div>
      </div>

      <!-- ── 1. Roll ── -->
      <div class="card">
        <div class="section-title">1 · Roll</div>
        <div class="scan-row">
          <input
            ref="scanInput" v-model="scanText" class="form-input" placeholder="Scan or type roll no" enterkeyhint="search"
            autocomplete="off" autocapitalize="off" @keydown.enter.prevent="submitTyped"
          />
          <button class="btn btn-outline" @click="cameraOn ? stopCamera() : startCamera()">
            <i class="pi" :class="cameraOn ? 'pi-stop-circle' : 'pi-camera'"></i> {{ cameraOn ? 'Stop' : 'Camera' }}
          </button>
        </div>
        <div v-show="cameraOn" id="sample-bit-camera" class="camera"></div>
        <div v-if="rollLoading" class="muted small gap"><i class="pi pi-spin pi-spinner"></i> Finding roll…</div>
        <div v-if="rollError" class="alert alert-error gap"><i class="pi pi-exclamation-triangle"></i> {{ rollError }}</div>

        <dl v-if="roll" class="facts">
          <div><dt>Roll</dt><dd><b>{{ roll.roll }}</b></dd></div>
          <div><dt>Balance</dt><dd><b>{{ fmtQty(roll.available) }} {{ roll.uom }}</b></dd></div>
          <div class="wide"><dt>Item</dt><dd>{{ roll.item_code }}<div class="muted small">{{ roll.item_name }}</div></dd></div>
          <div class="wide"><dt>Batch</dt><dd>{{ roll.batch || '—' }}</dd></div>
          <div v-if="roll.work_order" class="wide"><dt>Work Order</dt><dd>{{ roll.work_order }}</dd></div>
        </dl>
        <div v-if="roll?.blocked" class="alert alert-error gap"><i class="pi pi-ban"></i> {{ roll.blocked }}</div>
      </div>

      <template v-if="roll && !roll.blocked">
        <!-- ── 2. Warehouse + qty ── -->
        <div class="card">
          <div class="section-title">2 · Warehouse and quantity</div>
          <div v-if="!roll.warehouses.length" class="alert alert-error">
            <i class="pi pi-exclamation-triangle"></i> Batch {{ roll.batch }} has no stock in any warehouse.
          </div>
          <template v-else>
            <label class="form-label" for="sb-wh">From warehouse</label>
            <select id="sb-wh" v-model="warehouse" class="form-input">
              <option value="" disabled>Select warehouse…</option>
              <option v-for="w in roll.warehouses" :key="w.warehouse" :value="w.warehouse">
                {{ w.warehouse }} ({{ fmtQty(w.qty) }} {{ roll.uom }} in stock)
              </option>
            </select>
            <div v-if="warehouse && warehouse !== roll.roll_warehouse" class="note">
              <i class="pi pi-info-circle"></i> The roll is recorded in {{ roll.roll_warehouse || 'no warehouse' }}. Check it is really here.
            </div>
            <label class="form-label gap" for="sb-qty">Sample bit quantity ({{ roll.uom }})</label>
            <input
              id="sb-qty" v-model="qty" class="form-input qty" type="number" :inputmode="roll.is_pcs ? 'numeric' : 'decimal'"
              min="0" :step="roll.is_pcs ? 1 : 0.001" :placeholder="roll.is_pcs ? 'e.g. 2' : 'e.g. 0.180'"
            />
          </template>
        </div>

        <!-- ── 3. People ── -->
        <div class="card">
          <div class="section-title">3 · Issued by and to</div>
          <label class="form-label">Issued by</label>
          <AutoComplete v-model="issuedBy" :options="employeeOptions" placeholder="Search employee…" />

          <label class="form-label gap">Issued to</label>
          <div class="segmented">
            <button v-for="t in TO_TYPES" :key="t" class="segmented__btn" :class="{ 'segmented__btn--active': toType === t }" @click="setToType(t)">{{ t }}</button>
          </div>
          <AutoComplete v-if="toType === 'Employee'" v-model="issuedTo" :options="employeeOptions" placeholder="Search employee…" />
          <input v-else-if="toType === 'Other'" v-model="toName" class="form-input" maxlength="140" placeholder="Name of the person taking it" />
          <template v-else>
            <RemoteSelect :key="toType" v-model="issuedTo" :fetcher="txt => searchSampleBitParties(toType, txt)" :placeholder="`Search ${toType.toLowerCase()}…`" @change="o => { partyName = o?.label || '' }" />
            <div v-if="issuedTo && partyName && partyName !== issuedTo" class="muted small">{{ partyName }}</div>
          </template>

          <label class="form-label gap" for="sb-rem">Remarks</label>
          <textarea id="sb-rem" v-model="remarks" class="form-input" rows="2" placeholder="Shade, GSM, lab test… (optional)"></textarea>

          <div v-if="submitError" class="alert alert-error gap"><i class="pi pi-exclamation-triangle"></i> {{ submitError }}</div>
          <button class="btn btn-primary btn-full btn-lg gap" :disabled="!!blockReason || submitting" @click="confirming = true">
            <i class="pi pi-send"></i> Issue sample bit
          </button>
          <div v-if="blockReason" class="muted small center">{{ blockReason }}</div>
        </div>
      </template>

      <!-- ── Recent ── -->
      <div class="card">
        <div class="section-title section-title--row">
          <span>Recent issues</span>
          <router-link v-if="access.can('sample-bit-report')" to="/knit-app/sample-bit-report" class="link">Full report</router-link>
        </div>
        <div v-if="recentError" class="alert alert-error"><i class="pi pi-exclamation-triangle"></i> {{ recentError }}</div>
        <div v-else-if="!recent.length" class="muted small">No sample bits issued yet.</div>
        <div v-for="r in recent" :key="r.name" class="recent" :class="{ 'recent--off': r.status === 'Cancelled' }">
          <div class="recent__top">
            <b>{{ r.roll }} · {{ fmtQty(r.qty) }} {{ r.uom }}</b>
            <span class="muted small">{{ fmtDate(r.issued_on) }}</span>
          </div>
          <div class="small">{{ r.item_code }} · {{ r.batch }}</div>
          <div class="muted small">{{ r.issued_by_name }} → {{ r.issued_to_name }} · {{ r.warehouse }}</div>
          <div class="recent__top">
            <span class="muted small">{{ r.stock_entry }}</span>
            <span v-if="r.status === 'Cancelled'" class="badge badge-secondary">Cancelled</span>
            <button v-else-if="canCancel" class="link link--bad" :disabled="cancelling === r.name" @click="doCancel(r)">
              {{ cancelling === r.name ? 'Cancelling…' : 'Cancel' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- ── Confirm ── -->
    <div v-if="confirming" class="sheet-backdrop" @click.self="!submitting && (confirming = false)">
      <div class="sheet" role="dialog" aria-label="Confirm sample bit issue">
        <div class="sheet__title">Issue {{ fmtQty(qty) }} {{ roll.uom }} from roll {{ roll.roll }}?</div>
        <dl class="facts">
          <div class="wide"><dt>Item</dt><dd>{{ roll.item_code }}</dd></div>
          <div class="wide"><dt>Batch</dt><dd>{{ roll.batch }}</dd></div>
          <div class="wide"><dt>From</dt><dd>{{ warehouse }}</dd></div>
          <div><dt>Issued by</dt><dd>{{ empName(issuedBy) }}</dd></div>
          <div><dt>Issued to</dt><dd>{{ receiverName }}</dd></div>
        </dl>
        <div class="muted small">A Material Issue is submitted now and the roll goes down to {{ fmtQty(roll.available - Number(qty)) }} {{ roll.uom }}.</div>
        <div class="sheet__actions">
          <button class="btn btn-ghost" :disabled="submitting" @click="confirming = false">Back</button>
          <button class="btn btn-primary" :disabled="submitting" @click="submit">
            <i class="pi" :class="submitting ? 'pi-spin pi-spinner' : 'pi-check'"></i> Issue
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { Html5Qrcode } from 'html5-qrcode'
import { useAuthStore } from '@/stores/auth'
import { usePageAccessStore } from '@/stores/pageAccess'
import AppHeader from '@/components/AppHeader.vue'
import AutoComplete from '@/components/AutoComplete.vue'
import RemoteSelect from '@/components/RemoteSelect.vue'
import {
  getSampleBitSetup, getSampleBitRoll, searchSampleBitParties, issueSampleBit,
  getRecentSampleBits, cancelSampleBit,
} from '@/api/frappe'

const TO_TYPES = ['Employee', 'Customer', 'Supplier', 'Other']

const auth = useAuthStore()
const access = usePageAccessStore()

const setup = ref(null)
const setupError = ref('')
const employeeOptions = computed(() => (setup.value?.employees || []).map(e => ({
  value: e.name, label: `${e.employee_name} · ${e.name}`,
})))
const empName = id => setup.value?.employees.find(e => e.name === id)?.employee_name || id

// ── Roll ──
const scanInput = ref(null)
const scanText = ref('')
const roll = ref(null)
const rollLoading = ref(false)
const rollError = ref('')
let seq = 0

async function findRoll(value) {
  const my = ++seq
  rollLoading.value = true
  rollError.value = ''
  submitError.value = ''
  result.value = null
  roll.value = null
  qty.value = ''
  warehouse.value = ''
  try {
    const r = await getSampleBitRoll(value)
    if (my !== seq) return
    roll.value = r
    // The roll's own warehouse, or the only one with stock; otherwise ask.
    const own = r.warehouses.find(w => w.warehouse === r.roll_warehouse)
    warehouse.value = (own || (r.warehouses.length === 1 ? r.warehouses[0] : null))?.warehouse || ''
  } catch (e) {
    if (my === seq) rollError.value = e.message
  } finally {
    if (my === seq) rollLoading.value = false
  }
}
function submitTyped() {
  const v = scanText.value.trim()
  if (!v) return
  scanText.value = ''
  findRoll(v)
}

// ── Camera ──
const cameraOn = ref(false)
let qr = null
async function startCamera() {
  rollError.value = ''
  cameraOn.value = true
  await nextTick()
  let read = false
  try {
    qr = new Html5Qrcode('sample-bit-camera')
    await qr.start({ facingMode: 'environment' }, { fps: 10, qrbox: { width: 240, height: 240 } }, text => {
      if (read) return       // the camera reads one sticker many times a second
      read = true
      stopCamera()
      findRoll(text)
    }, () => {})
  } catch (err) {
    rollError.value = 'Could not access the camera: ' + (err?.message || err)
    cameraOn.value = false
  }
}
async function stopCamera() {
  cameraOn.value = false
  if (!qr) return
  const q = qr
  qr = null
  try { if (q.isScanning) await q.stop(); q.clear() } catch { /* already stopped */ }
}

// ── Form ──
const warehouse = ref('')
const qty = ref('')
const issuedBy = ref('')
const toType = ref('Employee')
const issuedTo = ref('')
const toName = ref('')
const partyName = ref('')
const remarks = ref('')
const confirming = ref(false)
const submitting = ref(false)
const submitError = ref('')
const result = ref(null)

function setToType(t) {
  toType.value = t
  issuedTo.value = ''
  toName.value = ''
  partyName.value = ''
}
const receiverName = computed(() => {
  if (toType.value === 'Employee') return empName(issuedTo.value)
  if (toType.value === 'Other') return toName.value.trim()
  return partyName.value || issuedTo.value
})
const blockReason = computed(() => {
  const r = roll.value
  const n = Number(qty.value)
  if (!setup.value?.can_issue) return 'No permission to issue.'
  if (!r || !warehouse.value) return 'Select the warehouse.'
  if (!(n > 0)) return 'Enter the quantity.'
  if (r.is_pcs && !Number.isInteger(n)) return 'Quantity must be whole pieces.'
  if (n >= r.available) return `The roll has only ${fmtQty(r.available)} ${r.uom}.`
  if (n > (r.warehouses.find(w => w.warehouse === warehouse.value)?.qty || 0)) return 'More than the batch stock in this warehouse.'
  if (!issuedBy.value) return 'Pick who is issuing it.'
  if (!(toType.value === 'Other' ? toName.value.trim() : issuedTo.value)) return 'Pick who it is issued to.'
  return ''
})

// One ID per issue: pressing Issue again after a lost connection returns the
// issue already posted. Any change to the form makes it a new issue.
let requestId = ''
watch([roll, warehouse, qty, issuedBy, toType, issuedTo, toName, remarks], () => { requestId = '' })

async function submit() {
  submitting.value = true
  submitError.value = ''
  requestId ||= `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`
  try {
    const r = await issueSampleBit({
      roll: roll.value.roll, warehouse: warehouse.value, qty: qty.value,
      issued_by: issuedBy.value, issued_to_type: toType.value,
      issued_to: toType.value === 'Other' ? undefined : issuedTo.value,
      issued_to_name: toType.value === 'Other' ? toName.value.trim() : undefined,
      remarks: remarks.value.trim() || undefined, request_id: requestId,
    })
    roll.value = null      // issued by / to stay for the next roll
    qty.value = ''
    remarks.value = ''
    result.value = r
    loadRecent()
    window.scrollTo({ top: 0, behavior: 'smooth' })
    nextTick(() => scanInput.value?.focus({ preventScroll: true }))
  } catch (e) {
    submitError.value = e.message
  } finally {
    submitting.value = false
    confirming.value = false
  }
}

// ── Recent ──
const recent = ref([])
const recentError = ref('')
const canCancel = ref(false)
const cancelling = ref('')
async function loadRecent() {
  try {
    const r = await getRecentSampleBits()
    recent.value = r.issues || []
    canCancel.value = !!r.can_cancel
    recentError.value = ''
  } catch (e) {
    recentError.value = e.message
  }
}
async function doCancel(r) {
  if (!confirm(`Cancel ${r.stock_entry}? ${fmtQty(r.qty)} ${r.uom} goes back to roll ${r.roll}.`)) return
  cancelling.value = r.name
  try {
    await cancelSampleBit(r.name)
    roll.value = null      // its balance changed
    result.value = null
    await loadRecent()
  } catch (e) {
    alert(e.message)
  } finally {
    cancelling.value = ''
  }
}

function fmtQty(n) { return (Number(n) || 0).toLocaleString('en-IN', { maximumFractionDigits: 3 }) }
function fmtDate(d) {
  const dt = new Date(String(d || '').replace(' ', 'T'))
  return isNaN(dt) ? '' : dt.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

onMounted(async () => {
  loadRecent()
  try {
    setup.value = await getSampleBitSetup()
    issuedBy.value = setup.value.my_employee || ''
  } catch (e) {
    setupError.value = e.message
  }
})
onBeforeUnmount(stopCamera)
</script>

<style scoped>
.sb { max-width: 680px; margin: 0 auto; padding: 16px; }
.muted { color: var(--slate-500); }
.small { font-size: 12px; }
.center { text-align: center; margin-top: 8px; }
.gap { margin-top: 12px; }
.section-title--row { display: flex; align-items: center; justify-content: space-between; }
.sb__result { align-items: flex-start; }
.scan-row { display: flex; gap: 8px; }
.scan-row .form-input { flex: 1; min-width: 0; }
.scan-row .btn { white-space: nowrap; }
.camera { margin-top: 10px; border-radius: 10px; overflow: hidden; }

.facts { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 12px; margin: 14px 0 0; }
.facts .wide { grid-column: 1 / -1; }
.facts dt { font-size: 11px; color: var(--slate-500); }
.facts dd { margin: 1px 0 0; font-size: 14px; color: var(--slate-900); overflow-wrap: anywhere; }

.note { margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: var(--amber-100); color: #92400e; font-size: 12px; }
.qty { font-size: 18px; font-weight: 700; }
textarea.form-input { resize: vertical; font-family: inherit; }

.segmented { display: flex; background: var(--slate-100); border-radius: var(--radius-md); padding: 3px; margin-bottom: 8px; }
.segmented__btn { flex: 1; border: none; background: none; padding: 8px 4px; border-radius: 8px; font: inherit; font-size: 13px; font-weight: 600; color: var(--slate-500); cursor: pointer; }
.segmented__btn--active { background: #fff; color: var(--green-700); box-shadow: var(--shadow-sm); }

.link { background: none; border: none; padding: 4px 0; color: var(--green-700); font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; text-decoration: none; }
.link--bad { color: var(--red-600); }
.recent { padding: 10px 0; border-top: 1px solid var(--slate-100); overflow-wrap: anywhere; }
.recent__top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.recent--off b { text-decoration: line-through; color: var(--slate-500); }

.sheet-backdrop { position: fixed; inset: 0; z-index: 500; background: rgba(15, 23, 42, 0.45); display: flex; align-items: flex-end; justify-content: center; }
.sheet { width: 100%; max-width: 560px; background: #fff; border-radius: 18px 18px 0 0; padding: 20px 20px calc(20px + env(safe-area-inset-bottom)); }
.sheet__title { font-size: 17px; font-weight: 700; color: var(--slate-900); }
.sheet .muted { margin-top: 12px; }
.sheet__actions { display: flex; gap: 10px; margin-top: 16px; }
.sheet__actions .btn { flex: 1; }
</style>
