// 与后端序列化结构对齐的前端类型
export type Role = 'customer' | 'service' | 'prepress' | 'workshop'

export interface User {
  id: number
  username: string
  display_name: string
  role: Role
  station?: string | null
}

export interface QuoteLine {
  name: string
  amount_fen: number
}

export interface Quote {
  id: number
  order_id: number
  kind: 'initial' | 'change'
  change_request_id?: number | null
  lines: QuoteLine[]
  amount_fen: number
  status: 'open' | 'accepted' | 'expired' | 'superseded'
  note: string
  valid_from: string
  valid_until: string
  created_at: string
  accepted_at?: string | null
  expired: boolean
}

export interface Spec {
  paper: string
  size_label: string
  size_mm: string
  sides: 'single' | 'double'
  quantity: number
  delivery_date: string
  notes?: string
}

export interface FrozenSpec extends Spec {
  title?: string
  quote_id?: number
  amount_fen?: number
  lines?: QuoteLine[]
  accepted_at?: string
  spec_version?: number
  change_request_id?: number
  change_reason?: string
}

export interface ChangeRequest {
  id: number
  order_id: number
  customer_id: number
  reason: string
  new_spec: Spec
  status: 'requested' | 'quoted' | 'accepted' | 'rejected' | 'withdrawn'
  quote_id?: number | null
  quote?: Quote | null
  response_note: string
  created_at: string
  handled_at?: string | null
}

export interface CancelRequest {
  id: number
  order_id: number
  customer_id: number
  reason: string
  status: 'requested' | 'approved' | 'rejected'
  decision_note: string
  handled_by?: number | null
  created_at: string
  handled_at?: string | null
}

export interface FileInfo {
  id: number
  order_id: number
  proof_version_id?: number | null
  original_name: string
  mime: string
  size_bytes: number
  sha256: string
  kind: 'proof' | 'preview' | 'attachment'
  created_at: string
  content_url: string
  preview_url: string
  download_url: string
}

export interface ReviewTask {
  id: number
  proof_version_id: number
  track: 'internal' | 'customer'
  status: 'pending' | 'approved' | 'rejected' | 'withdrawn'
  valid: boolean
  requested_at?: string | null
  viewed_at?: string | null
  acted_at?: string | null
  actor_id?: number | null
  actor_name?: string | null
  note: string
  created_at: string
  awaiting_customer_send: boolean
}

export interface IntegrityReport {
  ok: boolean
  problems: Array<{ file_id: number; name: string; reason: string; expected_sha256?: string; actual_sha256?: string }>
  checked: Array<{ file_id: number; name: string; ok: boolean }>
}

export interface Permit {
  id: number
  permit_no: string
  order_id: number
  proof_version_id: number
  spec_version: number
  spec_hash: string
  status: 'issued' | 'claimed' | 'stopped' | 'revoked'
  issued_at: string
  claimed_at?: string | null
  claimed_by_id?: number | null
  claimed_by_name?: string | null
  station?: string | null
  started_at?: string | null
  work_order_id?: number | null
}

export interface WorkOrder {
  id: number
  wo_no: string
  permit_id: number
  order_id: number
  proof_version_id: number
  claimed_by_id?: number | null
  operator_name: string
  station: string
  claimed_at: string
  started_at: string
  status: 'active' | 'stopped' | 'completed'
  stopped_at?: string | null
  stop_reason: string
  completed_at?: string | null
  order_no?: string
  title?: string
  paper?: string
  size_label?: string
  size_mm?: string
  sides?: string
  quantity?: number
  delivery_date?: string
  permit_no?: string
  version_no?: number
  proof?: Proof | null
}

export interface ManifestEntry {
  file_id: number
  filename?: string
  name?: string
  mime: string
  size_bytes: number
  sha256: string
}

export interface Proof {
  id: number
  proof_uuid: string
  order_id: number
  spec_version: number
  version_no: number
  file_id: number
  preview_file_id: number
  content_sha256: string
  note: string
  created_at: string
  is_current: boolean
  superseded_by_id?: number | null
  main_file: FileInfo | null
  preview_file: FileInfo | null
  manifest: ManifestEntry[]
  attachments: FileInfo[]
  tasks: { internal: ReviewTask | null; customer: ReviewTask | null }
  permit: Permit | null
  integrity?: IntegrityReport
  permit_issued?: boolean
}

export type OrderStatus =
  | 'pending_quote' | 'quoted' | 'frozen' | 'in_review'
  | 'permitted' | 'claimed' | 'completed' | 'cancelled'

export interface OrderSummary {
  id: number
  order_no: string
  customer_id: number
  customer?: User
  title: string
  paper: string
  size_label: string
  size_mm: string
  sides: 'single' | 'double'
  quantity: number
  delivery_date: string
  notes: string
  status: OrderStatus
  spec_version: number
  frozen_spec?: FrozenSpec | null
  accepted_quote_id?: number | null
  created_at: string
  updated_at: string
  cancelled_at?: string | null
  cancel_reason?: string | null
  latest_quote?: Quote | null
  latest_proof_id?: number | null
  latest_permit?: Permit | null
  latest_work_order?: WorkOrder | null
  unit_cost_fen?: number
  plate_change_fee_fen?: number
  new_unit_cost_fen?: number
}

export interface OrderDetail extends OrderSummary {
  quotes: Quote[]
  change_requests: ChangeRequest[]
  cancel_requests: CancelRequest[]
  proofs: Proof[]
  permits: Permit[]
  work_orders: WorkOrder[]
  revision_orders?: RevisionOrder[]
  production_runs?: ProductionRun[]
  dispositions?: Disposition[]
  ledger?: OrderLedger
}

// ---- 开工后变更（revision）领域 ----

export type RevisionStrategy = 'stop_first' | 'cap_first'

export type RevisionStatus =
  | 'requested' | 'cap_offered' | 'cap_accepted' | 'stopped' | 'settled'
  | 'confirmed' | 'permitted' | 'rejected' | 'withdrawn'

export interface StopCommand {
  id: number
  stop_no: string
  status: 'issued' | 'delivered' | 'acked' | 'obsolete'
  run_generation: number
  reason: string
  stopped_sequence?: number | null
  delivery_attempts: number
  issued_sim_minutes: number
  delivered_sim_minutes?: number | null
  acked_at?: string | null
  current_run_generation?: number | null
  current_run_status?: string | null
}

export interface RevisionFile {
  id: number
  original_name: string
  sha256: string
  size_bytes: number
  download_url: string
}

export interface RevisionOrder {
  id: number
  revision_no: string
  order_id: number
  customer_id: number
  affected_work_order_id: number
  wo_no?: string | null
  original_proof_version_id: number
  reason: string
  strategy: RevisionStrategy
  status: RevisionStatus
  printed_at_request: number
  stopped_sequence?: number | null
  cost_rules: Record<string, number>
  cap_amount_fen?: number | null
  cap_accepted_at?: string | null
  quote_id?: number | null
  final_quote?: { id: number; amount_fen: number; status: string; lines: QuoteLine[] }
  final_amount_fen?: number | null
  final_old_printed?: number | null
  final_new_quantity?: number | null
  service_confirmed_at?: string | null
  customer_confirmed_at?: string | null
  new_spec_version?: number | null
  new_proof_version_id?: number | null
  new_permit_id?: number | null
  rejection_note: string
  withdrawn_at?: string | null
  created_at: string
  updated_at: string
  new_file: RevisionFile | null
  stop_command?: StopCommand | null
  live_printed?: number | null
}

export interface ProductionRun {
  id: number
  run_no: string
  work_order_id: number
  order_id: number
  press_code?: string | null
  press_name?: string | null
  rate_per_minute: number
  target_quantity: number
  generation: number
  status: 'running' | 'paused' | 'completed'
  printed_total: number
  live_printed: number
  wait_minutes: number
  started_sim_minutes: number
  paused_sim_minutes?: number | null
  completed_sim_minutes?: number | null
}

export type DispositionKind = 'scrap' | 'partial_delivery' | 'quarantine'
export type DispositionStatus = 'proposed' | 'approved' | 'rejected'

export interface Disposition {
  id: number
  order_id: number
  revision_order_id?: number | null
  work_order_id: number
  wo_no?: string | null
  proof_version_id: number
  kind: DispositionKind
  kind_label: string
  quantity: number
  status: DispositionStatus
  approver_role: string
  approver_name?: string | null
  requester_name?: string | null
  note: string
  created_at: string
  handled_at?: string | null
}

export interface OrderLedger {
  order_id: number
  owed_quantity: number
  old_printed: number
  old_good_delivered: number
  new_printed: number
  new_good_delivered: number
  scrap: number
  quarantine: number
  old_pending_disposition: number
  delivered_total: number
  not_made: number
  scrap_does_not_reduce_owed: boolean
}

export interface SimState {
  sim_minutes: number
  auto_multiplier: number
  updated_at: string
}

export interface TimelineEvent {
  id: number
  order_id?: number | null
  actor_id?: number | null
  actor_name?: string | null
  actor_role?: Role | null
  action: string
  detail: Record<string, unknown>
  created_at: string
}

export interface Todo {
  kind: string
  title: string
  order_id: number
  order_no: string
  ref_id?: number | null
  ref_type: string
  detail?: string
  created_at?: string | null
}

export interface ClaimablePermit extends Permit {
  order: {
    order_no: string
    title: string
    customer_id: number
    paper: string
    size_label: string
    size_mm: string
    sides: string
    quantity: number
    delivery_date: string
    order_status: OrderStatus
  }
  proof: Proof | null
}

export interface ApiErrorBody {
  error: { code: string; message: string; [k: string]: unknown }
}

export const DEMO_ACCOUNTS: Array<{ username: string; password: string; name: string; role: Role; station?: string; color: string }> = [
  { username: 'customer', password: 'demo1234', name: '王晓明', role: 'customer', color: '#2563eb' },
  { username: 'customer2', password: 'demo1234', name: '李婉', role: 'customer', color: '#0ea5e9' },
  { username: 'service', password: 'demo1234', name: '林客服', role: 'service', color: '#7c3aed' },
  { username: 'prepress', password: 'demo1234', name: '陈印前', role: 'prepress', color: '#0d9488' },
  { username: 'workshop', password: 'demo1234', name: '赵机长', role: 'workshop', station: 'WS-01', color: '#d97706' },
  { username: 'workshop2', password: 'demo1234', name: '孙岗', role: 'workshop', station: 'WS-02', color: '#dc2626' },
]

export const ROLE_LABEL: Record<Role, string> = {
  customer: '客户',
  service: '客服',
  prepress: '印前',
  workshop: '车间',
}

export const ORDER_STATUS_META: Record<OrderStatus, { label: string; cls: string }> = {
  pending_quote: { label: '待报价', cls: 'badge-amber' },
  quoted: { label: '已报价待接受', cls: 'badge-blue' },
  frozen: { label: '规格已冻结', cls: 'badge-dark' },
  in_review: { label: '校样审批中', cls: 'badge-violet' },
  permitted: { label: '许可已发·待领取', cls: 'badge-green' },
  claimed: { label: '车间已开工', cls: 'badge-blue' },
  completed: { label: '已完工', cls: 'badge-gray' },
  cancelled: { label: '已取消', cls: 'badge-red' },
}

export const TASK_STATUS_META: Record<string, { label: string; cls: string }> = {
  pending: { label: '待办理', cls: 'badge-amber' },
  approved: { label: '已批准', cls: 'badge-green' },
  rejected: { label: '已退改', cls: 'badge-red' },
  withdrawn: { label: '请求已撤回', cls: 'badge-gray' },
}

export const PERMIT_STATUS_META: Record<string, { label: string; cls: string }> = {
  issued: { label: '待领取', cls: 'badge-green' },
  claimed: { label: '已领取开工', cls: 'badge-blue' },
  stopped: { label: '已停工', cls: 'badge-amber' },
  revoked: { label: '已撤销', cls: 'badge-red' },
}

export const WO_STATUS_META: Record<string, { label: string; cls: string }> = {
  active: { label: '生产中', cls: 'badge-blue' },
  stopped: { label: '已停工', cls: 'badge-amber' },
  completed: { label: '已完工', cls: 'badge-green' },
}

export const REVISION_STATUS_META: Record<string, { label: string; cls: string }> = {
  requested: { label: '已受理·停机中', cls: 'badge-amber' },
  cap_offered: { label: '待接受费用上限', cls: 'badge-amber' },
  cap_accepted: { label: '上限已接受·停机中', cls: 'badge-blue' },
  stopped: { label: '机器已停·待结算', cls: 'badge-amber' },
  settled: { label: '已结算·待双方确认', cls: 'badge-blue' },
  confirmed: { label: '已授权·待新稿再签', cls: 'badge-violet' },
  permitted: { label: '新稿已放行', cls: 'badge-green' },
  rejected: { label: '已驳回/拒费用·原稿恢复', cls: 'badge-red' },
  withdrawn: { label: '已撤回·原稿恢复', cls: 'badge-gray' },
}

export const STOP_STATUS_META: Record<string, { label: string; cls: string }> = {
  issued: { label: '回执未达（可能丢失）', cls: 'badge-amber' },
  delivered: { label: '已送达', cls: 'badge-blue' },
  acked: { label: '已停机确认', cls: 'badge-green' },
  obsolete: { label: '已失效（生产代变更）', cls: 'badge-gray' },
}

export const RUN_STATUS_META: Record<string, { label: string; cls: string }> = {
  running: { label: '运行中', cls: 'badge-blue' },
  paused: { label: '已暂停', cls: 'badge-amber' },
  completed: { label: '已印完', cls: 'badge-green' },
}

export const DISPOSITION_STATUS_META: Record<string, { label: string; cls: string }> = {
  proposed: { label: '待批准', cls: 'badge-amber' },
  approved: { label: '已批准', cls: 'badge-green' },
  rejected: { label: '已拒绝', cls: 'badge-red' },
}

export const DISPOSITION_KIND_META: Record<string, { label: string; cls: string }> = {
  scrap: { label: '报废', cls: 'badge-red' },
  partial_delivery: { label: '客户接受旧稿部分交付', cls: 'badge-blue' },
  quarantine: { label: '隔离待定', cls: 'badge-amber' },
}

export function fenToYuan(fen: number | undefined | null): string {
  if (fen == null) return '0.00'
  return (fen / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function yuanToFen(yuan: string | number): number {
  const n = typeof yuan === 'number' ? yuan : parseFloat(yuan)
  if (Number.isNaN(n)) return 0
  return Math.round(n * 100)
}

export function fmtDateTime(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (x: number) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

export function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  return iso.slice(0, 10)
}

export function timeAgo(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso).getTime()
  if (Number.isNaN(d)) return iso
  const diff = Date.now() - d
  const m = Math.floor(diff / 60000)
  if (m < 1) return '刚刚'
  if (m < 60) return `${m} 分钟前`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h} 小时前`
  return `${Math.floor(h / 24)} 天前`
}

export function fileUrlWithToken(url: string, token: string): string {
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}access_token=${encodeURIComponent(token)}`
}
