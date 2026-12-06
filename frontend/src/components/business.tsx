import React, { useEffect, useRef, useState } from 'react'
import { getToken } from '../api'
import {
  type Proof, type ReviewTask, type Role, type Spec, type TimelineEvent, type QuoteLine,
  TASK_STATUS_META, PERMIT_STATUS_META, fenToYuan, fmtDateTime, fileUrlWithToken, yuanToFen,
} from '../types'
import { Badge, Modal } from './ui'

// ---------------------------------------------------------------------------
// 规格表单（新建订单 / 变更申请共用）
// ---------------------------------------------------------------------------

export const PAPER_PRESETS = [
  '铜版纸 157g', '铜版纸 200g', '哑粉纸 128g', '双胶纸 100g',
  '特种纸 250g', '白卡纸 300g', '牛卡纸 300g', 'PP 合成纸', '透明车贴', '相纸 260g',
]

export function todayPlus(days: number): string {
  const d = new Date()
  d.setDate(d.getDate() + days)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

export function emptySpec(): Spec {
  return {
    paper: PAPER_PRESETS[0],
    size_label: 'A4',
    size_mm: '210x297mm',
    sides: 'double',
    quantity: 500,
    delivery_date: todayPlus(14),
    notes: '',
  }
}

export function SpecFields({ value, onChange, disabled }: {
  value: Spec
  onChange: (s: Spec) => void
  disabled?: boolean
}) {
  const set = (patch: Partial<Spec>) => onChange({ ...value, ...patch })
  return (
    <div>
      <div className="field">
        <label>纸张 / 材质</label>
        <input className="input" list="paper-presets" value={value.paper} disabled={disabled}
          onChange={(e) => set({ paper: e.target.value })} placeholder="选择或输入纸张" />
        <datalist id="paper-presets">
          {PAPER_PRESETS.map((p) => <option key={p} value={p} />)}
        </datalist>
      </div>
      <div className="field-row">
        <div className="field">
          <label>尺寸规格名称</label>
          <input className="input" value={value.size_label} disabled={disabled}
            onChange={(e) => set({ size_label: e.target.value })} placeholder="如 A4 / A3 / 90x54mm" />
        </div>
        <div className="field">
          <label>成品尺寸（毫米）</label>
          <input className="input" value={value.size_mm} disabled={disabled}
            onChange={(e) => set({ size_mm: e.target.value })} placeholder="如 210x297mm" />
        </div>
      </div>
      <div className="field-row">
        <div className="field">
          <label>单 / 双面</label>
          <div className="flex gap-8">
            {([['single', '单面印刷'], ['double', '双面印刷']] as const).map(([v, label]) => (
              <label key={v} className="btn" style={{ flex: 1, cursor: disabled ? 'not-allowed' : 'pointer',
                background: value.sides === v ? 'var(--primary-soft)' : '#fff',
                borderColor: value.sides === v ? 'var(--primary)' : 'var(--line-strong)',
                color: value.sides === v ? 'var(--primary-dark)' : 'var(--ink-2)' }}>
                <input type="radio" name="sides" style={{ display: 'none' }} checked={value.sides === v}
                  disabled={disabled} onChange={() => set({ sides: v })} />
                {label}
              </label>
            ))}
          </div>
        </div>
        <div className="field">
          <label>份数（数量）</label>
          <input className="input num" type="number" min={1} max={1_000_000} value={value.quantity}
            disabled={disabled} onChange={(e) => set({ quantity: Math.max(1, parseInt(e.target.value || '1', 10)) })} />
        </div>
      </div>
      <div className="field">
        <label>交付日期</label>
        <input className="input" type="date" min={todayPlus(0)} value={value.delivery_date} disabled={disabled}
          onChange={(e) => set({ delivery_date: e.target.value })} />
      </div>
      <div className="field" style={{ marginBottom: 0 }}>
        <label>工艺 / 备注</label>
        <textarea className="input" value={value.notes ?? ''} disabled={disabled}
          onChange={(e) => set({ notes: e.target.value })} placeholder="如覆哑膜、烫银、出血 3mm 等" />
      </div>
    </div>
  )
}

export function SpecSummary({ spec, compact }: { spec: Partial<Spec>; compact?: boolean }) {
  return (
    <div className="flex flex-wrap gap-6" style={{ fontSize: 12.5 }}>
      <span><b>纸张：</b>{spec.paper ?? '—'}</span>
      <span><b>尺寸：</b>{spec.size_label ?? '—'}（{spec.size_mm ?? '—'}）</span>
      <span><b>印面：</b>{spec.sides === 'single' ? '单面' : spec.sides === 'double' ? '双面' : '—'}</span>
      <span className="num"><b>数量：</b>{spec.quantity ?? '—'} 份</span>
      <span><b>交付：</b>{spec.delivery_date ?? '—'}</span>
      {!compact && spec.notes ? <span style={{ width: '100%' }}><b>备注：</b>{spec.notes}</span> : null}
    </div>
  )
}

// ---------------------------------------------------------------------------
// 报价行编辑器（金额以元录入，提交转整数分）
// ---------------------------------------------------------------------------

export interface QuoteLineDraft { name: string; yuan: string }

export function QuoteLinesEditor({ lines, onChange }: {
  lines: QuoteLineDraft[]
  onChange: (l: QuoteLineDraft[]) => void
}) {
  const update = (i: number, patch: Partial<QuoteLineDraft>) =>
    onChange(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)))
  const totalFen = lines.reduce((s, l) => s + yuanToFen(l.yuan || '0'), 0)
  return (
    <div>
      <div className="small muted mb-8">报价按整数分记账；界面以元录入（最多两位小数），提交时转换为分。</div>
      {lines.map((l, i) => (
        <div key={i} className="flex gap-8 mb-8 items-center">
          <input className="input" placeholder="报价行名称（如 铜版纸A4双面印刷）" value={l.name}
            onChange={(e) => update(i, { name: e.target.value })} style={{ flex: 2 }} />
          <input className="input num" placeholder="金额(元)" type="number" min="0" step="0.01" value={l.yuan}
            onChange={(e) => update(i, { yuan: e.target.value })} style={{ flex: 1 }} />
          <button type="button" className="btn btn-sm" onClick={() => onChange(lines.filter((_, idx) => idx !== i))}
            disabled={lines.length <= 1}>删除</button>
        </div>
      ))}
      <div className="flex justify-between items-center">
        <button type="button" className="btn btn-sm" onClick={() => onChange([...lines, { name: '', yuan: '' }])}>
          + 添加报价行
        </button>
        <div className="font-bold">合计：<span className="num" style={{ color: 'var(--primary)' }}>¥ {fenToYuan(totalFen)}</span>
          <span className="muted small">（{totalFen} 分）</span>
        </div>
      </div>
    </div>
  )
}

export function draftLinesToFen(lines: QuoteLineDraft[]): QuoteLine[] {
  return lines.filter((l) => l.name.trim()).map((l) => ({ name: l.name.trim(), amount_fen: yuanToFen(l.yuan || '0') }))
}

export function QuoteLinesView({ lines, amountFen }: { lines: QuoteLine[]; amountFen?: number }) {
  return (
    <div>
      <table className="data">
        <thead><tr><th>报价行</th><th className="text-right">金额（元）</th><th className="text-right">金额（分）</th></tr></thead>
        <tbody>
          {lines.map((l, i) => (
            <tr key={i}>
              <td>{l.name}</td>
              <td className="text-right num">¥ {fenToYuan(l.amount_fen)}</td>
              <td className="text-right num muted">{l.amount_fen}</td>
            </tr>
          ))}
          <tr>
            <td style={{ fontWeight: 800 }}>合计</td>
            <td className="text-right num" style={{ fontWeight: 800 }}>¥ {fenToYuan(amountFen ?? lines.reduce((s, l) => s + l.amount_fen, 0))}</td>
            <td className="text-right num muted">{amountFen ?? lines.reduce((s, l) => s + l.amount_fen, 0)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}

// ---------------------------------------------------------------------------
// 文件链接 / 校样图片
// ---------------------------------------------------------------------------

export function FileDownloadLink({ file, label }: { file: { id: number; original_name: string }; label?: string }) {
  const token = getToken() ?? ''
  return (
    <a className="attach-item" href={`/api/files/${file.id}/content?download=1&access_token=${encodeURIComponent(token)}`}>
      <span>📎</span>
      <span className="fname ellipsis">{label ?? file.original_name}</span>
      <span className="small muted">下载 ⬇</span>
    </a>
  )
}

export function ProofImage({ proof, onLightbox, onImageLoaded }: {
  proof: Proof
  onLightbox?: (url: string) => void
  onImageLoaded?: () => void
}) {
  const token = getToken() ?? ''
  const url = fileUrlWithToken(proof.preview_file?.preview_url ?? `/api/files/${proof.file_id}/content?inline=1`, token)
  const fired = useRef(false)
  return (
    <div className="proof-thumb" onClick={() => onLightbox?.(url)} title="点击放大预览">
      <img src={url} alt={`校样 v${proof.version_no}`}
        onLoad={() => { if (!fired.current) { fired.current = true; onImageLoaded?.() } }} />
      <span className="ver-tag">v{proof.version_no}{proof.spec_version > 1 ? ` · 规格v${proof.spec_version}` : ''}</span>
      {!proof.is_current && (
        <div className="stale-veil"><span>历史版本 · 不可审批</span></div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// 审批意见弹窗
// ---------------------------------------------------------------------------

export function DecisionModal({ open, onClose, title, decision, trackLabel, onConfirm, busy }: {
  open: boolean
  onClose: () => void
  title: string
  decision: 'approve' | 'reject' | null
  trackLabel: string
  onConfirm: (note: string) => void
  busy?: boolean
}) {
  const [note, setNote] = useState('')
  useEffect(() => { if (open) setNote('') }, [open])
  const needNote = decision === 'reject'
  const valid = !needNote || note.trim().length >= 2
  return (
    <Modal open={open} onClose={onClose} title={title}
      footer={<>
        <button className="btn" onClick={onClose}>取消</button>
        <button className={`btn ${decision === 'reject' ? 'btn-danger' : 'btn-success'}`}
          disabled={!valid || busy} onClick={() => onConfirm(note.trim())}>
          {busy ? '提交中…' : decision === 'reject' ? `确认${trackLabel}退改` : `确认${trackLabel}批准`}
        </button>
      </>}>
      <div className="field">
        <label>{needNote ? '退改意见（必填，将记录到审计与待办）' : '审批备注（可选）'}</label>
        <textarea className="input" autoFocus value={note} onChange={(e) => setNote(e.target.value)}
          placeholder={needNote ? '例如：第2页联系电话少一位，请更正后重新出稿' : '例如：尺寸、色彩、文字核对无误，同意开机'} />
        {needNote && <div className="hint">退改会生成新的校样版本需求；新版上传后旧请求将被撤回/失效。</div>}
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// 单条评审轨道
// ---------------------------------------------------------------------------

function TrackCard({ task, role, proofCurrent, onDecide, onSend, busy }: {
  task: ReviewTask | null
  role: Role
  proofCurrent: boolean
  onDecide?: (task: ReviewTask, decision: 'approve' | 'reject') => void
  onSend?: () => void
  busy?: boolean
}) {
  if (!task) return null
  const meta = TASK_STATUS_META[task.status] ?? TASK_STATUS_META.pending
  const isInternal = task.track === 'internal'
  const title = isInternal ? '印前内审' : '客户审批'
  const canAct = proofCurrent && task.status === 'pending'
  const showInternalActions = isInternal && role === 'prepress' && canAct
  const showCustomerActions = !isInternal && role === 'customer' && canAct && !!task.requested_at
  const showSend = !isInternal && role === 'prepress' && task.awaiting_customer_send && proofCurrent

  return (
    <div className={`review-track ${task.status} ${task.valid ? '' : 'approved'}`}
      style={task.status === 'approved' && !task.valid ? { borderColor: '#f3b4b4', background: '#fef7f7' } : undefined}>
      <div className="track-head">
        <div className="track-name">
          <span>{isInternal ? '🛠️' : '👤'} {title}</span>
          <Badge meta={meta} text={task.status === 'approved' && !task.valid ? '已批准（已失效）' : undefined} />
        </div>
        {task.valid === false && task.status === 'approved' && <span className="badge badge-red">失去当前效力</span>}
      </div>
      <div className="track-meta">
        {task.requested_at && <span>送审请求：{fmtDateTime(task.requested_at)}</span>}
        {!task.requested_at && !isInternal && <span className="muted">尚未送客户（印前可先完成内审再送，也可上传后立即送）</span>}
        {task.viewed_at && <span>客户已查看：{fmtDateTime(task.viewed_at)} <span className="badge badge-gray" style={{ marginLeft: 4 }}>查看≠批准</span></span>}
        {task.acted_at && <span>办理时间：{fmtDateTime(task.acted_at)}（{task.actor_name ?? '系统'}）</span>}
      </div>
      {task.note && <div className="track-note">“{task.note}”</div>}
      {(showInternalActions || showCustomerActions || showSend) && (
        <div className="flex gap-8 mt-12 flex-wrap">
          {showInternalActions && <>
            <button className="btn btn-success btn-sm" disabled={busy}
              onClick={() => onDecide?.(task, 'approve')}>✓ 内审通过</button>
            <button className="btn btn-danger btn-sm" disabled={busy}
              onClick={() => onDecide?.(task, 'reject')}>↩ 内审退改</button>
          </>}
          {showCustomerActions && <>
            <button className="btn btn-success btn-sm" disabled={busy}
              onClick={() => onDecide?.(task, 'approve')}>✓ 明确批准校样</button>
            <button className="btn btn-danger btn-sm" disabled={busy}
              onClick={() => onDecide?.(task, 'reject')}>↩ 要求退改</button>
          </>}
          {showSend && <button className="btn btn-primary btn-sm" disabled={busy} onClick={onSend}>
            📤 送客户审阅（与内审可并行）
          </button>}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// 校样完整详情（图片 + 完整性 + 附件清单 + 双审轨道 + 许可）
// ---------------------------------------------------------------------------

export function ProofDetail({ proof, role, busy, onDecide, onSendCustomer, onLightbox, onProofImageLoad }: {
  proof: Proof
  role: Role
  busy?: boolean
  onDecide?: (task: ReviewTask, decision: 'approve' | 'reject') => void
  onSendCustomer?: (proof: Proof) => void
  onLightbox?: (url: string) => void
  onProofImageLoad?: (proof: Proof) => void
}) {
  const integ = proof.integrity
  const permitMeta = proof.permit ? PERMIT_STATUS_META[proof.permit.status] : null
  return (
    <div>
      <div className="flex items-center justify-between gap-12 flex-wrap mb-12">
        <div>
          <div className="flex items-center gap-8">
            <h3 style={{ fontSize: 16 }}>校样 v{proof.version_no}</h3>
            {proof.is_current
              ? <span className="badge badge-green">当前版本</span>
              : <span className="badge badge-gray">历史版本</span>}
            <span className="badge badge-dark">规格 v{proof.spec_version}</span>
          </div>
          <div className="hash-line mono mt-8">身份 {proof.proof_uuid} · 内容摘要 sha256:{proof.content_sha256.slice(0, 24)}…</div>
          <div className="small muted mt-8">上传于 {fmtDateTime(proof.created_at)}{proof.note ? ` · 备注：${proof.note}` : ''}</div>
        </div>
        {permitMeta && proof.permit && <Badge meta={permitMeta} text={`${proof.permit.permit_no} · ${permitMeta.label}`} />}
      </div>

      {!proof.is_current && (
        <div className="review-track withdrawn" style={{ marginBottom: 12 }}>
          此版本已被后续校样取代，仅供查看历史；所有审批按钮已关闭，不能用旧通知或旧样开机。
        </div>
      )}

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 320px) 1fr', gap: 16 }}>
        <div>
          <ProofImage proof={proof} onLightbox={onLightbox} onImageLoaded={() => onProofImageLoad?.(proof)} />
          <div className="mt-8">
            {integ ? (
              integ.ok
                ? <span className="integrity-ok">🔒 字节完整性校验通过（{integ.checked.length} 个文件，摘要一致）</span>
                : <span className="integrity-bad">⚠ 完整性校验失败：{integ.problems.map((p) => `${p.name}(${p.reason})`).join('；')} —— 审批已被阻止</span>
            ) : <span className="muted small">完整性未校验</span>}
          </div>
        </div>
        <div>
          <div className="card" style={{ boxShadow: 'none' }}>
            <div className="card-pad" style={{ padding: 14 }}>
              <div className="card-title" style={{ fontSize: 13.5 }}>附件清单（真实字节与下载权限受控）</div>
              <div className="attach-list">
                {proof.main_file && <FileDownloadLink file={proof.main_file} label={`主校样 · ${proof.main_file.original_name}（${(proof.main_file.size_bytes / 1024).toFixed(1)} KB）`} />}
                {proof.attachments.map((f) => (
                  <FileDownloadLink key={f.id} file={f} label={`${f.original_name}（${(f.size_bytes / 1024).toFixed(1)} KB）`} />
                ))}
                {proof.attachments.length === 0 && <div className="small muted">无附加附件</div>}
              </div>
              <div className="hash-line mono mt-12">
                {proof.manifest.map((m) => `#${m.file_id} ${m.sha256.slice(0, 12)}…`).join('  ')}
              </div>
            </div>
          </div>
          <TrackCard task={proof.tasks.internal} role={role} proofCurrent={proof.is_current} busy={busy}
            onDecide={onDecide} />
          <TrackCard task={proof.tasks.customer} role={role} proofCurrent={proof.is_current} busy={busy}
            onDecide={onDecide} onSend={() => onSendCustomer?.(proof)} />
          {proof.permit && proof.permit.status === 'issued' && (
            <div className="review-track approved mt-12">
              <b>生产许可 {proof.permit.permit_no} 已生成</b>：两方同版批准且字节完整，车间可在领单页领取一次。
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// 审计时间线
// ---------------------------------------------------------------------------

export const ACTION_LABEL: Record<string, string> = {
  order_created: '提交订单需求',
  quote_created: '客服报价（整数分报价行）',
  quote_accepted: '接受报价 · 规格冻结',
  quote_expired: '报价过期',
  change_requested: '发起规格变更申请',
  change_quote_created: '客服出具变更报价',
  change_accepted: '接受变更报价 · 规格版本升级',
  change_rejected: '客服驳回变更申请',
  change_withdrawn: '客户撤回变更申请',
  spec_invalidated: '旧规格批准/许可/工单失效或停工',
  cancel_requested: '客户申请取消订单',
  cancel_handled: '客服受理取消申请',
  order_cancelled: '订单取消',
  proof_uploaded: '上传校样版本（新身份+内容摘要）',
  customer_review_sent: '送客户审阅',
  customer_viewed_proof: '客户查看校样（仅查看，非批准）',
  internal_review_approve: '内审通过',
  internal_review_reject: '内审退改',
  customer_review_approve: '客户明确批准校样',
  customer_review_reject: '客户退改',
  review_blocked_integrity: '文件完整性拦截审批',
  permit_issued: '生成生产许可（两方同版齐签）',
  work_claimed: '车间领取许可并确认开工',
  work_stopped: '工单停工',
  work_completed: '车间完工上报',
  // 开工后变更 / 印机模拟 / 旧品处置
  revision_strategy_set: '设置开工后变更停机策略',
  revision_created: '受理开工后变更单（保留原签样/许可/已印）',
  revision_cap_offered: '出具最坏费用上限（先核价路线）',
  revision_cap_accepted: '客户接受费用上限并触发停机',
  revision_machine_stopped: '印机按停机回执停机（记录最后完成序号）',
  revision_settled: '按实际停止点整数分结算',
  revision_service_confirmed: '客服确认最终费用与旧品',
  revision_customer_confirmed: '客户确认最终费用（授权新稿）',
  revision_authorized: '双方齐认，授权新规格与新稿再签',
  revision_terminated: '变更终结（驳回/撤回），恢复原稿',
  revision_new_permit: '新稿双签后发放新生产许可',
  permit_blocked_revision: '变更未授权，拦截新许可发放',
  stop_issued: '签发停机指令（原停止号可查）',
  stop_delivery_lost: '停机回执丢失（机器继续运行）',
  stop_obsolete: '旧停机回执失效（生产代已变更，不停错机器）',
  stop_acked: '停机回执确认，机器暂停',
  run_resumed: '恢复原稿生产（生产代+1，累计等待）',
  disposition_proposed: '登记旧品处置（报废/部分交付/隔离）',
  disposition_decided: '批准或拒绝旧品处置',
}

function eventTone(action: string): string {
  if (action.includes('reject') || action.includes('cancel') || action.includes('invalidated')
    || action.includes('blocked') || action.includes('expired') || action.includes('stopped')) return 'danger'
  if (action.includes('approve') || action.includes('issued') || action.includes('claimed') || action.includes('completed')
    || action.includes('accepted')) return 'ok'
  if (action.includes('requested') || action.includes('sent') || action.includes('viewed') || action.includes('quote')) return 'warn'
  return ''
}

export function TimelineView({ events }: { events: TimelineEvent[] }) {
  if (events.length === 0) return <div className="empty">暂无流转记录</div>
  return (
    <div className="timeline">
      {events.map((e) => (
        <div key={e.id} className={`tl-item ${eventTone(e.action)}`}>
          <div className="tl-action">{ACTION_LABEL[e.action] ?? e.action}</div>
          <div className="tl-meta">
            {fmtDateTime(e.created_at)} · {e.actor_name ? `${e.actor_name}（${e.actor_role ?? ''}）` : '系统'}
          </div>
          {e.detail && Object.keys(e.detail).length > 0 && (
            <div className="tl-detail mono">
              {Object.entries(e.detail).slice(0, 6).map(([k, v]) => (
                <span key={k} style={{ marginRight: 10 }}>
                  {k}=<span>{typeof v === 'object' ? JSON.stringify(v) : String(v)}</span>
                </span>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------------------
// 灯箱
// ---------------------------------------------------------------------------

export function Lightbox({ url, onClose }: { url: string | null; onClose: () => void }) {
  useEffect(() => {
    if (!url) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [url, onClose])
  if (!url) return null
  return (
    <div className="lightbox" onClick={onClose}>
      <img src={url} alt="校样大图" />
    </div>
  )
}
