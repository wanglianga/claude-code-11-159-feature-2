import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, getToken } from '../api'
import { useApp } from '../store'
import {
  type OrderDetail, type RevisionOrder, type Disposition, type OrderLedger, type ProductionRun,
  REVISION_STATUS_META, STOP_STATUS_META, RUN_STATUS_META, DISPOSITION_STATUS_META,
  DISPOSITION_KIND_META, fenToYuan, fmtDateTime, fileUrlWithToken,
} from '../types'
import { Badge, Loading, Modal, StatusBadge } from './ui'

// ---------------------------------------------------------------------------
// 开工后变更单流程（客户/客服共用，按角色与状态渲染动作）
// ---------------------------------------------------------------------------

export function RevisionFlow({ detail, role, onChanged }: {
  detail: OrderDetail
  role: 'customer' | 'service' | 'workshop' | 'prepress'
  onChanged: () => void
}) {
  const { toast } = useToastShim()
  const revs = detail.revision_orders ?? []
  const [createOpen, setCreateOpen] = useState(false)
  const activeWo = detail.work_orders.find((w) => w.status === 'active')
  const canCreate = role === 'customer' && !!activeWo && revs.every(
    (r) => ['rejected', 'withdrawn', 'permitted'].includes(r.status))

  if (revs.length === 0 && !canCreate) return null

  const act = async (path: string, body?: unknown) => {
    try {
      await api.post(path, body ?? {})
      toast('success', '操作成功')
      onChanged()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '操作被拒', err ? `${err.code} · ${err.message}` : String(e))
    }
  }

  return (
    <div className="card card-pad">
      <div className="card-title mb-12">🔁 开工后变更办理（保留原签样/原许可/真实已印，不覆盖旧工单）</div>
      {revs.length === 0 && <div className="small muted">暂无变更单。</div>}
      <div style={{ display: 'grid', gap: 14 }}>
        {revs.map((r) => <RevisionCard key={r.id} rev={r} role={role} onChanged={onChanged} />)}
      </div>
      {canCreate && (
        <button className="btn btn-primary mt-12" onClick={() => setCreateOpen(true)}>
          🛑 机器已开工，发起改稿（选择工单 + 上传新文件 + 原因）
        </button>
      )}
      {createOpen && activeWo && (
        <CreateRevisionModal orderId={detail.id} workOrderId={activeWo.id} onClose={() => setCreateOpen(false)}
          onDone={() => { setCreateOpen(false); onChanged() }} />
      )}
    </div>
  )
}

function RevisionCard({ rev, role, onChanged }: {
  rev: RevisionOrder
  role: 'customer' | 'service' | 'workshop' | 'prepress'
  onChanged: () => void
}) {
  const { toast } = useToastShim()
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const act = async (path: string, body?: unknown) => {
    setBusy(true)
    try {
      await api.post(path, body ?? {})
      toast('success', '操作成功')
      onChanged()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '操作被拒', err ? `${err.code} · ${err.message}` : String(e))
    } finally { setBusy(false) }
  }
  const stop = rev.stop_command
  return (
    <div className="review-track" style={{ borderLeft: '4px solid var(--primary)' }}>
      <div className="track-head">
        <div className="track-name">
          <span>📝 {rev.revision_no} · 工单 {rev.wo_no}</span>
          <StatusBadge status={rev.status} map={REVISION_STATUS_META} />
          <Badge meta={{ label: rev.strategy === 'stop_first' ? '路线一·收到即停' : '路线二·先核上限',
            cls: rev.strategy === 'stop_first' ? 'badge-dark' : 'badge-violet' }} />
        </div>
        <span className="small muted">{fmtDateTime(rev.created_at)}</span>
      </div>
      <div className="small mt-8">原因：{rev.reason}</div>
      <div className="small mt-8">
        受理瞬间真实已印 <b className="num">{rev.printed_at_request}</b> 份（不可变）；
        实际停机点 <b className="num">{rev.stopped_sequence ?? '—'}</b>；当前印机计数 <b className="num">{rev.live_printed ?? '—'}</b>
      </div>
      {rev.new_file && (
        <div className="small mt-8">新文件：<a className="attach-item" style={{ display: 'inline-flex' }}
          href={fileUrlWithToken(rev.new_file.download_url, getToken() ?? '')}>📎 {rev.new_file.original_name}</a>
          <span className="muted">（sha {rev.new_file.sha256.slice(0, 12)}…，{rev.new_file.size_bytes} 字节）</span></div>
      )}

      {stop && (
        <div className="card" style={{ boxShadow: 'none', margin: '10px 0' }}>
          <div className="flex items-center gap-8 flex-wrap">
            <b className="small">停机指令 {stop.stop_no}</b>
            <StatusBadge status={stop.status} map={STOP_STATUS_META} />
            <span className="small muted">生产代 {stop.run_generation}
              {stop.current_run_generation != null && stop.current_run_generation !== stop.run_generation
                ? `（当前已到 ${stop.current_run_generation}，旧回执失效）` : ''}</span>
            <span className="small">投递 {stop.delivery_attempts} 次</span>
            {stop.stopped_sequence != null && <span className="small">最后完成序号 <b className="num">{stop.stopped_sequence}</b></span>}
          </div>
        </div>
      )}

      {rev.cap_amount_fen != null && (
        <div className="review-track warn mt-8">
          最坏费用上限（受当前计数→订单总数约束）：<b className="num">¥ {fenToYuan(rev.cap_amount_fen)}</b>
          <div className="small muted">估价前已印数可能继续增长；最终按实际停止点核算，超过已接受上限不得开新稿。</div>
        </div>
      )}

      {rev.final_quote && (
        <div className="review-track approved mt-8">
          <div className="flex justify-between items-center flex-wrap gap-8">
            <b>最终结算（整数分，按实际停止点）</b>
            <b className="num" style={{ color: 'var(--primary)', fontSize: 16 }}>¥ {fenToYuan(rev.final_amount_fen)}</b>
          </div>
          <table className="data mt-8">
            <tbody>
              {rev.final_quote.lines.map((l, i) => (
                <tr key={i}><td className="small">{l.name}</td><td className="num small">¥ {fenToYuan(l.amount_fen)}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="small mt-8">
            客服确认：{rev.service_confirmed_at ? '✅ ' + fmtDateTime(rev.service_confirmed_at) : '⏳ 待客服确认'}
            客户确认：{rev.customer_confirmed_at ? '✅ ' + fmtDateTime(rev.customer_confirmed_at) : '⏳ 待客户确认'}
          </div>
        </div>
      )}
      {rev.rejection_note && <div className="track-note">终结说明：{rev.rejection_note}</div>}

      <div className="flex gap-8 mt-12 flex-wrap">
        {/* 路线二：客户接受上限才停机 */}
        {role === 'customer' && rev.status === 'cap_offered' && (
          <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/accept-cap`)}>
            接受最坏费用上限并停机
          </button>
        )}
        {/* 车间/客服：送达停机回执（可模拟丢失） */}
        {(role === 'workshop' || role === 'service') && stop && ['issued', 'delivered'].includes(stop.status) && (
          <>
            <button className="btn btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/stop-receipt?lost=true`)}>
              模拟回执丢失
            </button>
            <button className="btn btn-success btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/stop-receipt`)}>
              送达停机回执（按原停止号）
            </button>
          </>
        )}
        {/* 客服按实结算 */}
        {role === 'service' && rev.status === 'stopped' && (
          <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/settle`)}>
            按实际停止点出具结算
          </button>
        )}
        {/* 双方确认 */}
        {role === 'service' && rev.status === 'settled' && !rev.service_confirmed_at && (
          <button className="btn btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/confirm/service`)}>
            客服确认费用与旧品
          </button>
        )}
        {role === 'customer' && rev.status === 'settled' && !rev.customer_confirmed_at && (
          <>
            <button className="btn btn-success btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/confirm/customer`)}>
              确认最终费用（授权新稿）
            </button>
            <button className="btn btn-danger btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/decline`, { note })}>
              拒绝费用并恢复原稿
            </button>
          </>
        )}
        {/* 拒绝 / 撤回 / 恢复 */}
        {role === 'service' && ['requested', 'cap_offered', 'cap_accepted', 'stopped'].includes(rev.status) && (
          <button className="btn btn-danger btn-sm" disabled={busy}
            onClick={() => act(`/api/revisions/${rev.id}/reject`, { note: note || '客服驳回变更' })}>
            驳回变更（恢复原稿）
          </button>
        )}
        {role === 'customer' && ['requested', 'cap_offered', 'cap_accepted', 'stopped'].includes(rev.status) && (
          <button className="btn btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/withdraw`)}>
            撤回变更（恢复原稿）
          </button>
        )}
        {(role === 'service' || role === 'workshop') && (
          <button className="btn btn-sm" disabled={busy} onClick={() => act(`/api/revisions/${rev.id}/restore-original`)}>
            恢复原稿生产
          </button>
        )}
      </div>
      {['settled'].includes(rev.status) && role === 'customer' && (
        <div className="field mt-8"><label>拒绝原因（可选）</label>
          <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="如费用高于预期" /></div>
      )}
      {rev.status === 'confirmed' && <div className="small mt-8" style={{ color: 'var(--violet)' }}>
        已授权：请印前在审核台上传新稿并完成内审+客户同稿批准，系统才会发放新生产许可。</div>}
      {rev.status === 'permitted' && <div className="small mt-8" style={{ color: 'var(--green)' }}>
        新稿已完成双签并取得新生产许可，车间可领取新工单；旧工单仍保留为停工记录。</div>}
    </div>
  )
}

function CreateRevisionModal({ orderId, workOrderId, onClose, onDone }: {
  orderId: number; workOrderId: number; onClose: () => void; onDone: () => void
}) {
  const { toast } = useToastShim()
  const [file, setFile] = useState<File | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const submit = async () => {
    if (!file) { toast('warn', '请选择新文件（PNG/JPEG/WebP）'); return }
    if (reason.trim().length < 5) { toast('warn', '变更原因至少 5 个字'); return }
    const fd = new FormData()
    fd.append('order_id', String(orderId))
    fd.append('work_order_id', String(workOrderId))
    fd.append('reason', reason.trim())
    fd.append('new_file', file)
    setBusy(true)
    try {
      await api.upload('/api/revisions', fd)
      toast('success', '变更单已受理', '原签样/许可/已印计数已保留；按系统策略决定先停或先核价')
      onDone()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '受理失败', err ? `${err.code} · ${err.message}` : String(e))
    } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} wide title="开工后变更：受影响工单 + 新文件 + 原因">
      <div className="review-track pending mb-12">
        系统保留原签样、原生产许可与真实已印计数；变更单与订单关联但<b>不覆盖旧工单</b>。
        “先停机/先核价”是系统级策略，无需您选择。
      </div>
      <div className="field"><label>变更原因（至少 5 字）</label>
        <textarea className="input" value={reason} onChange={(e) => setReason(e.target.value)}
          placeholder="如：印刷中途客户电话号码变更，需停机换版" /></div>
      <div className="field"><label>新文件（PNG/JPEG/WebP，浏览器可预览）</label>
        <input ref={inputRef} className="input" type="file" accept="image/png,image/jpeg,image/webp"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        {file && <div className="hint">已选择 {file.name}（{(file.size / 1024).toFixed(1)} KB）</div>}
      </div>
      <div className="modal-foot" style={{ paddingRight: 0 }}>
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={submit}>{busy ? '提交中…' : '提交变更单'}</button>
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// 数量台账
// ---------------------------------------------------------------------------

export function LedgerView({ ledger }: { ledger: OrderLedger }) {
  const items: Array<[string, number, string]> = [
    ['客户应得总数', ledger.owed_quantity, 'var(--ink-1)'],
    ['旧稿合格交付', ledger.old_good_delivered, 'var(--blue)'],
    ['新稿合格交付', ledger.new_good_delivered, 'var(--green)'],
    ['废品（不减应得）', ledger.scrap, 'var(--red)'],
    ['隔离待定（不减应得）', ledger.quarantine, 'var(--amber)'],
    ['旧稿待处置', ledger.old_pending_disposition, 'var(--amber)'],
    ['未做', ledger.not_made, 'var(--ink-2)'],
  ]
  return (
    <div className="card card-pad">
      <div className="card-title mb-12">📊 数量台账（报废/隔离不削减客户应得）</div>
      <div className="stat-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))' }}>
        {items.map(([label, val, color]) => (
          <div key={label} className="card stat-card" style={{ padding: 12 }}>
            <div className="label">{label}</div>
            <div className="value" style={{ color, fontSize: 22 }}>{val}</div>
          </div>
        ))}
      </div>
      <div className="small muted mt-8">
        旧稿实际印出 {ledger.old_printed} · 新稿实际印出 {ledger.new_printed} · 已交付合计 {ledger.delivered_total}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// 旧品处置
// ---------------------------------------------------------------------------

export function DispositionPanel({ detail, role, onChanged }: {
  detail: OrderDetail
  role: 'customer' | 'service' | 'workshop' | 'prepress'
  onChanged: () => void
}) {
  const { toast } = useToastShim()
  const disps = detail.dispositions ?? []
  const stoppedWo = detail.work_orders.find((w) => w.status === 'stopped')
  const canPropose = (role === 'workshop' || role === 'service') && !!stoppedWo
  const [kind, setKind] = useState<'scrap' | 'quarantine' | 'partial_delivery'>('scrap')
  const [qty, setQty] = useState(1)
  const [dnote, setDnote] = useState('')
  const [busy, setBusy] = useState(false)

  const propose = async () => {
    if (!stoppedWo) return
    setBusy(true)
    try {
      await api.post('/api/dispositions', {
        order_id: detail.id, work_order_id: stoppedWo.id, proof_version_id: stoppedWo.proof_version_id,
        revision_order_id: detail.revision_orders?.[0]?.id ?? null, kind, quantity: qty, note: dnote,
      })
      toast('success', '处置已登记，等待相应角色批准')
      setDnote(''); onChanged()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '登记失败', err ? `${err.code} · ${err.message}` : String(e))
    } finally { setBusy(false) }
  }
  const decide = async (id: number, decision: 'approve' | 'reject') => {
    try {
      await api.post(`/api/dispositions/${id}/decide`, { decision, note: '' })
      toast('success', decision === 'approve' ? '已批准' : '已拒绝')
      onChanged()
    } catch (e) { toast('error', '办理失败', e instanceof ApiError ? e.message : String(e)) }
  }

  if (disps.length === 0 && !canPropose) return null
  return (
    <div className="card card-pad">
      <div className="card-title mb-12">🗃️ 旧稿件实物处置（数量与批准依据留档）</div>
      {disps.length === 0 && <div className="small muted">暂无处置记录。</div>}
      <div className="table-wrap">
        <table className="data">
          <thead><tr><th>类型</th><th>工单</th><th>数量</th><th>状态</th><th>批准</th><th>说明</th><th></th></tr></thead>
          <tbody>
            {disps.map((d: Disposition) => (
              <tr key={d.id}>
                <td><Badge meta={DISPOSITION_KIND_META[d.kind]} /></td>
                <td className="mono small">{d.wo_no}</td>
                <td className="num">{d.quantity}</td>
                <td><StatusBadge status={d.status} map={DISPOSITION_STATUS_META} /></td>
                <td className="small">{d.approver_name ?? '—'}<div className="muted">{d.approver_role}</div></td>
                <td className="small" style={{ maxWidth: 200 }}>{d.note}</td>
                <td>
                  {d.status === 'proposed' && (
                    (d.kind === 'partial_delivery' ? role === 'customer' : role === 'service') && (
                      <div className="flex gap-6">
                        <button className="btn btn-success btn-sm" onClick={() => decide(d.id, 'approve')}>批准</button>
                        <button className="btn btn-danger btn-sm" onClick={() => decide(d.id, 'reject')}>拒绝</button>
                      </div>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canPropose && stoppedWo && (
        <div className="review-track pending mt-12">
          <div className="flex gap-8 flex-wrap items-center">
            <select className="select" style={{ width: 200 }} value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
              <option value="scrap">报废（客服批准）</option>
              <option value="quarantine">隔离待定（客服批准）</option>
              <option value="partial_delivery">客户接受部分交付（客户批准）</option>
            </select>
            <input className="input num" type="number" min={1} style={{ width: 110 }} value={qty}
              onChange={(e) => setQty(Math.max(1, parseInt(e.target.value || '1', 10)))} />
            <input className="input" style={{ flex: 1, minWidth: 160 }} placeholder="处置说明" value={dnote}
              onChange={(e) => setDnote(e.target.value)} />
            <button className="btn btn-primary btn-sm" disabled={busy} onClick={propose}>登记处置</button>
          </div>
          <div className="hint">数量不能超过该工单真实印出且未处置的份数；报废不减少客户应得。</div>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// 车间：模拟时钟与生产运行
// ---------------------------------------------------------------------------

export function SimControl({ onChanged }: { onChanged: () => void }) {
  const { toast } = useToastShim()
  const [sim, setSim] = useState<{ sim_minutes: number; auto_multiplier: number } | null>(null)
  const [minutes, setMinutes] = useState(1)
  const load = () => api.get<{ sim_minutes: number; auto_multiplier: number }>('/api/workshop/sim').then(setSim)
  useEffect(() => { void load() }, [])
  const advance = async () => {
    await api.post('/api/workshop/sim/advance', { minutes })
    toast('success', `模拟时钟推进 ${minutes} 业务分钟（印机 10 份/分钟）`)
    await load(); onChanged()
  }
  if (!sim) return <Loading text="加载模拟时钟…" />
  return (
    <div className="card card-pad">
      <div className="card-title mb-12">⏱️ 本地印机模拟时钟（10 份/业务分钟）</div>
      <div className="flex items-center gap-8 flex-wrap">
        <span className="small">当前业务分钟 <b className="num">{sim.sim_minutes}</b></span>
        <span className="small muted">自动倍率 {sim.auto_multiplier}</span>
        <input className="input num" type="number" min={0} step={0.5} style={{ width: 110 }} value={minutes}
          onChange={(e) => setMinutes(parseFloat(e.target.value || '0'))} />
        <button className="btn btn-primary btn-sm" onClick={advance}>推进时钟</button>
        <button className="btn btn-sm" onClick={async () => {
          await api.post('/api/workshop/sim/auto', { multiplier: 0 }); await load(); onChanged()
        }}>回到手动</button>
      </div>
      <div className="hint">默认手动推进，停机点可精确复现；自动倍率由客服在后台设置。</div>
    </div>
  )
}

export function RunsPanel({ runs, onChanged }: {
  runs: ProductionRun[]
  onChanged: () => void
}) {
  const { toast } = useToastShim()
  const [stopNo, setStopNo] = useState('')
  const deliver = async (no: string, lost: boolean) => {
    try {
      const r = await api.post<{ status: string; stopped_sequence?: number }>(
        `/api/workshop/stops/${encodeURIComponent(no)}/deliver?lost=${lost}`)
      toast(lost ? 'info' : 'success', lost ? '已模拟回执丢失（机器继续）' : `回执送达：${r.status}${
        r.stopped_sequence != null ? `，停在第 ${r.stopped_sequence} 份` : ''}`)
      onChanged()
    } catch (e) { toast('error', '投递失败', e instanceof ApiError ? e.message : String(e)) }
  }
  const query = async () => {
    try {
      const r = await api.get<{ status: string; current_printed: number; run_generation_current: number }>(
        `/api/workshop/stops/${encodeURIComponent(stopNo)}`)
      toast('info', `停止号 ${stopNo}`, `状态 ${r.status}；当前已印 ${r.current_printed}；生产代 ${r.run_generation_current}`)
    } catch (e) { toast('error', '查询失败', e instanceof ApiError ? e.message : String(e)) }
  }
  return (
    <div className="card card-pad">
      <div className="card-title mb-12">🖨️ 印机生产运行与停机回执（真实已印只增不减）</div>
      <div className="table-wrap">
        <table className="data">
          <thead><tr><th>运行</th><th>印机</th><th>状态/生产代</th><th>已印/目标</th><th>等待分钟</th><th>实时计数</th></tr></thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id}>
                <td className="mono small">{r.run_no}</td>
                <td className="small">{r.press_code} {r.press_name}</td>
                <td><StatusBadge status={r.status} map={RUN_STATUS_META} /><span className="small muted"> 代{r.generation}</span></td>
                <td className="num">{r.printed_total} / {r.target_quantity}</td>
                <td className="num">{r.wait_minutes}</td>
                <td className="num"><b>{r.live_printed}</b></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex gap-8 items-center mt-12 flex-wrap">
        <input className="input" style={{ width: 200 }} placeholder="输入原停止号 STP-xxxxxx" value={stopNo}
          onChange={(e) => setStopNo(e.target.value)} />
        <button className="btn btn-sm" onClick={query}>查询原停止号</button>
        <button className="btn btn-sm" disabled={!stopNo} onClick={() => deliver(stopNo, true)}>模拟回执丢失</button>
        <button className="btn btn-success btn-sm" disabled={!stopNo} onClick={() => deliver(stopNo, false)}>送达回执</button>
      </div>
      <div className="hint">回执可迟到/丢失：先查询原停止号核对真实计数再重投；机器恢复后生产代+1，旧回执自动失效，不会停错机器。</div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// 客服：开工后变更办理看板（系统策略 + 变更队列 + 处置批准）
// ---------------------------------------------------------------------------

export function ServiceRevisionBoard() {
  const { toast } = useToastShim()
  const [revs, setRevs] = useState<RevisionOrder[]>([])
  const [strategy, setStrategy] = useState<string>('')
  const [queue, setQueue] = useState<Disposition[]>([])
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [r, s, q] = await Promise.all([
        api.get<{ revisions: RevisionOrder[] }>('/api/revisions'),
        api.get<{ strategy: string }>('/api/revisions/strategy'),
        api.get<{ dispositions: Disposition[] }>('/api/dispositions/queue'),
      ])
      setRevs(r.revisions); setStrategy(s.strategy); setQueue(q.dispositions)
    } catch (e) {
      toast('error', '看板加载失败', e instanceof Error ? e.message : '')
    } finally { setLoading(false) }
  }, [toast])
  useEffect(() => { void load() }, [load])

  const setStrat = async (value: string) => {
    try {
      await api.post('/api/revisions/strategy', { strategy: value })
      toast('success', '停机策略已更新（系统级，客户界面无此选择）')
      await load()
    } catch (e) { toast('error', '策略设置失败', e instanceof ApiError ? e.message : String(e)) }
  }
  const act = async (path: string, body?: unknown) => {
    try { await api.post(path, body ?? {}); toast('success', '操作成功'); await load() }
    catch (e) { const err = e instanceof ApiError ? e : null; toast('error', '操作被拒', err ? `${err.code} · ${err.message}` : String(e)) }
  }

  if (loading) return <Loading text="加载变更看板…" />
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div className="card card-pad">
        <div className="card-title mb-12">⚙️ 开工后变更停机策略（开发者/客服级设定，不做成客户按钮）</div>
        <div className="flex gap-8 flex-wrap">
          {([['stop_first', '路线一：收到格式有效变更即停机，再核价'],
            ['cap_first', '路线二：先给最坏费用上限，客户接受上限再停机']] as const).map(([v, label]) => (
            <label key={v} className="btn" style={{
              flex: 1, cursor: 'pointer', minWidth: 280,
              background: strategy === v ? 'var(--primary-soft)' : '#fff',
              borderColor: strategy === v ? 'var(--primary)' : 'var(--line-strong)' }}>
              <input type="radio" name="strategy" style={{ display: 'none' }} checked={strategy === v}
                onChange={() => setStrat(v)} />
              <b>{label}</b>
            </label>
          ))}
        </div>
        <div className="hint">当前策略：{strategy === 'cap_first' ? '路线二（先核上限）' : '路线一（收到即停）'}。
          两路都支持客户拒绝/撤回、停机查询、原稿恢复与新稿再签。</div>
      </div>

      <div className="card card-pad">
        <div className="card-title mb-12">🔁 开工后变更单队列</div>
        {revs.length === 0 && <div className="small muted">暂无变更单。</div>}
        <div style={{ display: 'grid', gap: 12 }}>
          {revs.map((r) => (
            <div key={r.id} className="review-track">
              <div className="track-head">
                <div className="track-name"><span>{r.revision_no} · 工单 {r.wo_no} · 订单 #{r.order_id}</span>
                  <StatusBadge status={r.status} map={REVISION_STATUS_META} /></div>
                <span className="small muted">{fmtDateTime(r.created_at)}</span>
              </div>
              <div className="small mt-8">{r.reason}</div>
              <div className="small mt-8">
                策略 <b>{r.strategy === 'stop_first' ? '先停机' : '先核上限'}</b> ·
                受理已印 <b className="num">{r.printed_at_request}</b> ·
                停机点 <b className="num">{r.stopped_sequence ?? '—'}</b>
                {r.cap_amount_fen != null && <> · 上限 <b className="num">¥{fenToYuan(r.cap_amount_fen)}</b></>}
                {r.final_amount_fen != null && <> · 最终 <b className="num">¥{fenToYuan(r.final_amount_fen)}</b></>}
              </div>
              {r.stop_command && (
                <div className="small mt-8">
                  停机 {r.stop_command.stop_no}
                  <StatusBadge status={r.stop_command.status} map={STOP_STATUS_META} />
                  {r.stop_command.stopped_sequence != null && <>最后完成序号 <b className="num">{r.stop_command.stopped_sequence}</b></>}
                </div>
              )}
              <div className="flex gap-8 mt-12 flex-wrap">
                {(r.stop_command && ['issued', 'delivered'].includes(r.stop_command.status)) && (
                  <>
                    <button className="btn btn-sm" onClick={() => act(`/api/revisions/${r.id}/stop-receipt?lost=true`)}>模拟回执丢失</button>
                    <button className="btn btn-success btn-sm" onClick={() => act(`/api/revisions/${r.id}/stop-receipt`)}>送达停机回执</button>
                  </>
                )}
                {r.status === 'stopped' && <button className="btn btn-primary btn-sm" onClick={() => act(`/api/revisions/${r.id}/settle`)}>按实结算</button>}
                {r.status === 'settled' && !r.service_confirmed_at &&
                  <button className="btn btn-sm" onClick={() => act(`/api/revisions/${r.id}/confirm/service`)}>客服确认费用/旧品</button>}
                {['requested', 'cap_offered', 'cap_accepted', 'stopped'].includes(r.status) &&
                  <button className="btn btn-danger btn-sm" onClick={() => act(`/api/revisions/${r.id}/reject`, { note: '客服驳回变更，恢复原稿' })}>驳回（恢复原稿）</button>}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card card-pad">
        <div className="card-title mb-12">🗃️ 待客服批准的旧品处置（报废/隔离）</div>
        {queue.filter((d) => d.kind !== 'partial_delivery').length === 0 && <div className="small muted">暂无待批处置。</div>}
        <div style={{ display: 'grid', gap: 8 }}>
          {queue.filter((d) => d.kind !== 'partial_delivery').map((d) => (
            <div key={d.id} className="flex items-center justify-between gap-8 flex-wrap review-track">
              <div className="small">
                <Badge meta={DISPOSITION_KIND_META[d.kind]} /> 工单 {d.wo_no} · <b className="num">{d.quantity}</b> 份
                <div className="muted">{d.note}（登记人 {d.requester_name ?? '—'}）</div>
              </div>
              <div className="flex gap-6">
                <button className="btn btn-success btn-sm" onClick={() => act(`/api/dispositions/${d.id}/decide`, { decision: 'approve' })}>批准</button>
                <button className="btn btn-danger btn-sm" onClick={() => act(`/api/dispositions/${d.id}/decide`, { decision: 'reject' })}>拒绝</button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

// 轻量 toast 适配（复用全局 store，避免层层传 props）
function useToastShim() {
  return useApp()
}

// ---------------------------------------------------------------------------
// 车间：对停工工单登记旧品处置（报废/隔离/部分交付）
// ---------------------------------------------------------------------------

export function WorkshopDispositions({ workOrders, onChanged }: {
  workOrders: Array<{ id: number; wo_no: string; order_id: number; proof_version_id: number; status: string }>
  onChanged: () => void
}) {
  const { toast } = useToastShim()
  const stopped = workOrders.filter((w) => w.status === 'stopped')
  const [selWo, setSelWo] = useState<number | ''>(stopped[0]?.id ?? '')
  const [kind, setKind] = useState<'scrap' | 'quarantine' | 'partial_delivery'>('scrap')
  const [qty, setQty] = useState(1)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  if (stopped.length === 0) return null
  const submit = async () => {
    const wo = stopped.find((w) => w.id === selWo)
    if (!wo) return
    setBusy(true)
    try {
      await api.post('/api/dispositions', {
        order_id: wo.order_id, work_order_id: wo.id, proof_version_id: wo.proof_version_id,
        kind, quantity: qty, note,
      })
      toast('success', '处置已登记', kind === 'partial_delivery' ? '等待客户接受' : '等待客服批准')
      setNote(''); onChanged()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '登记失败', err ? `${err.code} · ${err.message}` : String(e))
    } finally { setBusy(false) }
  }
  return (
    <div className="card card-pad">
      <div className="card-title mb-12">🧰 停工工单旧品处置（车间登记，按角色批准）</div>
      <div className="flex gap-8 items-center flex-wrap">
        <select className="select" style={{ width: 220 }} value={selWo}
          onChange={(e) => setSelWo(Number(e.target.value))}>
          {stopped.map((w) => <option key={w.id} value={w.id}>{w.wo_no}（订单 #{w.order_id}）</option>)}
        </select>
        <select className="select" style={{ width: 200 }} value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          <option value="scrap">报废（客服批）</option>
          <option value="quarantine">隔离待定（客服批）</option>
          <option value="partial_delivery">客户接受部分交付（客户批）</option>
        </select>
        <input className="input num" type="number" min={1} style={{ width: 100 }} value={qty}
          onChange={(e) => setQty(Math.max(1, parseInt(e.target.value || '1', 10)))} />
        <input className="input" style={{ flex: 1, minWidth: 140 }} placeholder="说明" value={note}
          onChange={(e) => setNote(e.target.value)} />
        <button className="btn btn-primary btn-sm" disabled={busy} onClick={submit}>登记处置</button>
      </div>
    </div>
  )
}
