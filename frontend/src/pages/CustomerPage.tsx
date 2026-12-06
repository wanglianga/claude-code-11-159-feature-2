import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { api, ApiError, getToken } from '../api'
import { useApp } from '../store'
import {
  type OrderDetail, type OrderSummary, type Quote, type ReviewTask, type Todo, type Spec,
  ORDER_STATUS_META, TASK_STATUS_META, fenToYuan, fmtDateTime, fmtDate, timeAgo,
} from '../types'
import { Badge, Empty, ErrorBox, Loading, Modal, StatusBadge } from '../components/ui'
import {
  DecisionModal, Lightbox, ProofDetail, QuoteLinesView, SpecFields, SpecSummary, TimelineView,
  emptySpec, todayPlus,
} from '../components/business'
import { RevisionFlow, LedgerView, DispositionPanel } from '../components/revision'

export default function CustomerPage() {
  const { user, toast } = useApp()
  const token = getToken() ?? ''
  const [orders, setOrders] = useState<OrderSummary[]>([])
  const [todos, setTodos] = useState<Todo[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [detail, setDetail] = useState<OrderDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  const [createOpen, setCreateOpen] = useState(false)
  const [createBusy, setCreateBusy] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [newSpec, setNewSpec] = useState<Spec>(emptySpec())

  const [acceptQuote, setAcceptQuote] = useState<Quote | null>(null)
  const [acceptBusy, setAcceptBusy] = useState(false)
  const [changeOpen, setChangeOpen] = useState(false)
  const [changeReason, setChangeReason] = useState('')
  const [changeSpec, setChangeSpec] = useState<Spec>(emptySpec())
  const [changeBusy, setChangeBusy] = useState(false)
  const [cancelOpen, setCancelOpen] = useState(false)
  const [cancelReason, setCancelReason] = useState('')
  const [cancelBusy, setCancelBusy] = useState(false)

  const [decision, setDecision] = useState<{ task: ReviewTask; decision: 'approve' | 'reject' } | null>(null)
  const [decisionBusy, setDecisionBusy] = useState(false)
  const [lightbox, setLightbox] = useState<string | null>(null)

  const loadList = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const [o, t] = await Promise.all([
        api.get<{ orders: OrderSummary[] }>('/api/orders'),
        api.get<{ todos: Todo[] }>('/api/auth/todos'),
      ])
      setOrders(o.orders)
      setTodos(t.todos)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  const loadDetail = useCallback(async (id: number) => {
    setDetailLoading(true)
    try {
      const d = await api.get<OrderDetail>(`/api/orders/${id}`)
      setDetail(d)
    } catch (e) {
      toast('error', '订单详情加载失败', e instanceof Error ? e.message : '')
    } finally {
      setDetailLoading(false)
    }
  }, [toast])

  useEffect(() => { void loadList() }, [loadList])

  const openOrder = (id: number) => {
    setSelectedId(id)
    void loadDetail(id)
    window.scrollTo({ top: 0 })
  }
  const backToList = () => {
    setSelectedId(null)
    setDetail(null)
    void loadList()
  }

  const stats = useMemo(() => ({
    total: orders.length,
    quotePending: orders.filter((o) => o.status === 'quoted' || o.status === 'pending_quote').length,
    reviewing: orders.filter((o) => o.status === 'in_review').length,
    producing: orders.filter((o) => ['permitted', 'claimed'].includes(o.status)).length,
  }), [orders])

  // 客户打开校样图片即记录“已查看”（后端幂等，且绝不构成批准）
  const markViewed = useCallback(async (proofId: number) => {
    try { await api.post(`/api/proofs/${proofId}/view`) } catch { /* 忽略查看埋点失败 */ }
  }, [])

  const handleCreate = async () => {
    if (!newTitle.trim()) { toast('warn', '请填写订单标题'); return }
    setCreateBusy(true)
    try {
      const order = await api.post<OrderSummary>('/api/orders', { title: newTitle.trim(), ...newSpec })
      toast('success', '需求已提交', `订单 ${order.order_no} 已进入待报价队列`)
      setCreateOpen(false)
      setNewTitle('')
      setNewSpec(emptySpec())
      await loadList()
      openOrder(order.id)
    } catch (e) {
      toast('error', '提交失败', e instanceof ApiError ? e.message : String(e))
    } finally {
      setCreateBusy(false)
    }
  }

  const handleAcceptQuote = async () => {
    if (!acceptQuote) return
    setAcceptBusy(true)
    try {
      const d = await api.post<OrderDetail>(`/api/quotes/${acceptQuote.id}/accept`)
      toast('success', '报价已接受，规格冻结', `订单 ${d.order_no} 已锁定为规格 v${d.spec_version}`)
      setAcceptQuote(null)
      setDetail(d)
      await loadList()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '接受报价失败', err ? `${err.code}: ${err.message}` : String(e))
      setAcceptQuote(null)
      if (detail) void loadDetail(detail.id)
    } finally {
      setAcceptBusy(false)
    }
  }

  const openChange = () => {
    if (!detail?.frozen_spec) return
    const f = detail.frozen_spec
    setChangeSpec({
      paper: f.paper, size_label: f.size_label, size_mm: f.size_mm, sides: f.sides,
      quantity: f.quantity, delivery_date: f.delivery_date, notes: f.notes ?? '',
    })
    setChangeReason('')
    setChangeOpen(true)
  }

  const handleChange = async () => {
    if (changeReason.trim().length < 5) { toast('warn', '请填写至少 5 个字的变更原因'); return }
    setChangeBusy(true)
    try {
      await api.post(`/api/orders/${detail!.id}/change-requests`, { reason: changeReason.trim(), spec: changeSpec })
      toast('success', '变更申请已提交', '客服出具变更报价并经您接受后，规格才会升级；旧工单将停工')
      setChangeOpen(false)
      await loadDetail(detail!.id)
      await loadList()
    } catch (e) {
      toast('error', '变更申请失败', e instanceof ApiError ? e.message : String(e))
    } finally {
      setChangeBusy(false)
    }
  }

  const handleCancel = async () => {
    if (cancelReason.trim().length < 5) { toast('warn', '请填写取消原因（至少 5 字）'); return }
    setCancelBusy(true)
    try {
      await api.post(`/api/orders/${detail!.id}/cancel-requests`, { reason: cancelReason.trim() })
      toast('success', '取消申请已提交', '需客服受理；开工后的工单会在受理通过时停工')
      setCancelOpen(false)
      setCancelReason('')
      await loadDetail(detail!.id)
      await loadList()
    } catch (e) {
      toast('error', '取消申请失败', e instanceof ApiError ? e.message : String(e))
    } finally {
      setCancelBusy(false)
    }
  }

  const handleDecision = async (note: string) => {
    if (!decision || !detail) return
    setDecisionBusy(true)
    try {
      const p = await api.post<typeof detail.proofs[number]>(
        `/api/reviews/${decision.task.id}/decide`, { decision: decision.decision, note },
      )
      if (decision.decision === 'approve' && p.permit) {
        toast('success', '批准成功，两方齐签', `已生成生产许可 ${p.permit.permit_no}，车间可领取`)
      } else if (decision.decision === 'reject') {
        toast('warn', '已退改', '印前将上传新版校样；旧请求与旧批准会按规则失效')
      } else {
        toast('success', '批准已记录', '等待另一方审批同版校样')
      }
      setDecision(null)
      await loadDetail(detail.id)
      await loadList()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '审批被拒绝', err ? `${err.code} · ${err.message}` : String(e))
      setDecision(null)
      if (detail) void loadDetail(detail.id)
    } finally {
      setDecisionBusy(false)
    }
  }

  // ------------------------------------------------------------------ 列表
  if (!selectedId) {
    return (
      <div>
        <div className="page-head">
          <div>
            <h2>客户订单页</h2>
            <div className="desc">提交印刷需求、接受报价冻结规格、对同一校样明确批准或退改；您只能看到自己的订单与可审稿。</div>
          </div>
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>＋ 新建印刷订单</button>
        </div>

        {todos.length > 0 && (
          <div className="todo-bar">
            {todos.map((t, i) => (
              <button key={i} className="todo-chip" onClick={() => openOrder(t.order_id)}>
                <span className="dot" style={{ background: t.kind.includes('review') ? 'var(--violet)' : t.kind.includes('cancel') ? 'var(--red)' : 'var(--amber)' }} />
                <span className="txt"><b>{t.order_no}</b> · {t.title}</span>
              </button>
            ))}
          </div>
        )}

        <div className="stat-grid">
          <div className="card stat-card"><div className="label">我的订单</div><div className="value">{stats.total}</div><div className="sub">含历史与已取消</div></div>
          <div className="card stat-card"><div className="label">待报价 / 待接受</div><div className="value" style={{ color: 'var(--amber)' }}>{stats.quotePending}</div><div className="sub">报价带有效期</div></div>
          <div className="card stat-card"><div className="label">校样审批中</div><div className="value" style={{ color: 'var(--violet)' }}>{stats.reviewing}</div><div className="sub">内审 + 客户双审</div></div>
          <div className="card stat-card"><div className="label">已放行 / 生产中</div><div className="value" style={{ color: 'var(--green)' }}>{stats.producing}</div><div className="sub">生产许可一次性领取</div></div>
        </div>

        <div className="card">
          {loading ? <Loading /> : error ? <ErrorBox message={error} onRetry={loadList} /> : orders.length === 0 ? (
            <Empty icon="🧾" title="还没有订单" hint="点击右上角“新建印刷订单”开始" />
          ) : (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr><th>订单号</th><th>标题</th><th>规格</th><th>数量</th><th>交付日</th><th>状态</th><th>最新报价</th><th></th></tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={o.id} className="clickable" onClick={() => openOrder(o.id)}>
                      <td className="mono small">{o.order_no}</td>
                      <td style={{ fontWeight: 700, maxWidth: 220 }}><span className="ellipsis" style={{ display: 'block' }}>{o.title}</span>
                        <span className="small muted">{timeAgo(o.created_at)}提交</span></td>
                      <td className="small">{o.paper}<br />{o.size_label} · {o.sides === 'single' ? '单面' : '双面'}</td>
                      <td className="num">{o.quantity}</td>
                      <td className="num small">{fmtDate(o.delivery_date)}</td>
                      <td><StatusBadge status={o.status} map={ORDER_STATUS_META} /></td>
                      <td className="num small">
                        {o.latest_quote ? <>¥ {fenToYuan(o.latest_quote.amount_fen)}
                          <div className="muted">{o.latest_quote.status === 'open' ? (o.latest_quote.expired ? '已过期' : `有效期至 ${fmtDate(o.latest_quote.valid_until)}`) : o.latest_quote.status}</div>
                        </> : <span className="muted">待报价</span>}
                      </td>
                      <td><button className="btn btn-sm">查看</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <CreateOrderModal open={createOpen} onClose={() => setCreateOpen(false)} busy={createBusy}
          title={newTitle} setTitle={setNewTitle} spec={newSpec} setSpec={setNewSpec} onSubmit={handleCreate} />
      </div>
    )
  }

  // ------------------------------------------------------------------ 详情
  return (
    <div>
      <div className="page-head">
        <div>
          <button className="btn btn-sm mb-8" onClick={backToList}>← 返回订单列表</button>
          <h2>{detail?.order_no ?? '订单详情'} {detail && <StatusBadge status={detail.status} map={ORDER_STATUS_META} />}</h2>
          <div className="desc">{detail?.title}</div>
        </div>
        {detail && !['cancelled', 'completed'].includes(detail.status) && (
          <div className="flex gap-8">
            {detail.frozen_spec && <button className="btn" onClick={openChange}>🔁 发起规格变更</button>}
            <button className="btn btn-danger" onClick={() => { setCancelReason(''); setCancelOpen(true) }}>申请取消</button>
          </div>
        )}
      </div>

      {detailLoading && !detail ? <Loading text="加载订单详情…" /> : !detail ? <ErrorBox message="详情不可用" onRetry={() => selectedId && loadDetail(selectedId)} /> : (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.25fr)', gap: 18, alignItems: 'start' }}
          className="customer-detail-grid">
          <div style={{ display: 'grid', gap: 16 }}>
            <div className="card card-pad">
              <div className="card-title mb-12">📋 订单规格 {detail.frozen_spec ? <span className="badge badge-green">已冻结 v{detail.spec_version}</span> : <span className="badge badge-amber">未冻结</span>}</div>
              {detail.frozen_spec
                ? <SpecSummary spec={detail.frozen_spec} />
                : <SpecSummary spec={detail} />}
              {detail.notes && <div className="small mt-12 muted">备注：{detail.notes}</div>}
              {detail.status === 'cancelled' && (
                <div className="review-track rejected mt-12"><b>订单已取消</b><div className="small mt-8">{detail.cancel_reason}</div></div>
              )}
            </div>

            <div className="card card-pad">
              <div className="card-title mb-12">💰 报价行与有效期</div>
              {detail.quotes.length === 0 && <div className="small muted">客服尚未报价。</div>}
              {detail.quotes.map((q) => (
                <div key={q.id} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, marginBottom: 10 }}>
                  <div className="flex justify-between items-center gap-8 flex-wrap">
                    <div className="flex items-center gap-8">
                      <b>报价 #{q.id}{q.kind === 'change' ? '（变更报价）' : ''}</b>
                      <Badge meta={q.status === 'open'
                        ? (q.expired ? { label: '已过期', cls: 'badge-red' } : { label: '待接受', cls: 'badge-blue' })
                        : ({ accepted: { label: '已接受', cls: 'badge-green' }, superseded: { label: '已被取代', cls: 'badge-gray' }, expired: { label: '已过期', cls: 'badge-red' } } as Record<string, { label: string; cls: string }>)[q.status]} />
                    </div>
                    <div className="num" style={{ fontSize: 18, fontWeight: 800, color: 'var(--primary)' }}>¥ {fenToYuan(q.amount_fen)}</div>
                  </div>
                  <div className="mt-8"><QuoteLinesView lines={q.lines} amountFen={q.amount_fen} /></div>
                  <div className="small muted mt-8">有效期：{fmtDateTime(q.valid_from)} ～ {fmtDateTime(q.valid_until)}{q.note ? ` · ${q.note}` : ''}</div>
                  {q.status === 'open' && !q.expired && q.kind === 'initial' && detail.status !== 'frozen' && (
                    <button className="btn btn-primary btn-sm mt-12" onClick={() => setAcceptQuote(q)}>接受此报价并冻结规格</button>
                  )}
                  {q.status === 'open' && !q.expired && q.kind === 'change' && detail.change_requests.some((c) => c.quote_id === q.id && c.status === 'quoted') && (
                    <button className="btn btn-primary btn-sm mt-12" onClick={() => setAcceptQuote(q)}>接受变更报价 · 规格升级</button>
                  )}
                  {q.status === 'open' && q.expired && <div className="small mt-8" style={{ color: 'var(--red)' }}>报价已过有效期，请联系客服重新报价。</div>}
                </div>
              ))}
            </div>

            {detail.change_requests.length > 0 && (
              <div className="card card-pad">
                <div className="card-title mb-12">🔁 变更申请</div>
                {detail.change_requests.map((c) => (
                  <div key={c.id} className="review-track" style={{ marginBottom: 10 }}>
                    <div className="track-head">
                      <b>变更 #{c.id}</b>
                      <StatusBadge status={c.status} map={{
                        requested: { label: '待客服报价', cls: 'badge-amber' },
                        quoted: { label: '待您接受变更报价', cls: 'badge-blue' },
                        accepted: { label: '已接受·规格已升级', cls: 'badge-green' },
                        rejected: { label: '客服已驳回', cls: 'badge-red' },
                        withdrawn: { label: '您已撤回', cls: 'badge-gray' },
                      }} />
                    </div>
                    <div className="small mt-8">原因：{c.reason}</div>
                    <div className="mt-8"><SpecSummary spec={c.new_spec} compact /></div>
                    {c.response_note && <div className="track-note">客服备注：{c.response_note}</div>}
                    {c.status === 'requested' && <div className="small muted mt-8">等待客服出具变更报价。</div>}
                  </div>
                ))}
              </div>
            )}

            {detail.cancel_requests.length > 0 && (
              <div className="card card-pad">
                <div className="card-title mb-12">🚫 取消申请</div>
                {detail.cancel_requests.map((c) => (
                  <div key={c.id} className="review-track" style={{ marginBottom: 10 }}>
                    <div className="track-head">
                      <b>取消申请 #{c.id}</b>
                      <StatusBadge status={c.status} map={{
                        requested: { label: '待客服受理', cls: 'badge-amber' },
                        approved: { label: '已受理·订单取消', cls: 'badge-red' },
                        rejected: { label: '未批准取消', cls: 'badge-gray' },
                      }} />
                    </div>
                    <div className="small mt-8">原因：{c.reason}</div>
                    {c.decision_note && <div className="track-note">受理意见：{c.decision_note}（{fmtDateTime(c.handled_at)}）</div>}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div style={{ display: 'grid', gap: 16 }}>
            <div className="card card-pad">
              <div className="card-title mb-12">🎨 校样与审批（同版双审）</div>
              {detail.proofs.length === 0 ? (
                <Empty icon="🎨" title="印前尚未上传校样" hint="报价接受、规格冻结后，印前审核台会上传 PNG 校样" />
              ) : (
                <div style={{ display: 'grid', gap: 16 }}>
                  {detail.proofs.map((p) => (
                    <ProofDetail key={p.id} proof={p} role="customer" busy={decisionBusy}
                      onDecide={(task, d) => setDecision({ task, decision: d })}
                      onLightbox={setLightbox}
                      onProofImageLoad={(pp) => markViewed(pp.id)}
                    />
                  ))}
                </div>
              )}
            </div>
            <div className="card card-pad">
              <div className="card-title mb-12">🧾 流转记录（真实请求与待办）</div>
              <TimelineLoader orderId={detail.id} token={token} />
            </div>
          </div>
          <div style={{ display: 'grid', gap: 16, gridColumn: '1 / -1' }}>
            {detail.ledger && <LedgerView ledger={detail.ledger} />}
            <RevisionFlow detail={detail} role="customer" onChanged={() => loadDetail(detail.id)} />
            <DispositionPanel detail={detail} role="customer" onChanged={() => loadDetail(detail.id)} />
          </div>
        </div>
      )}

      {/* 弹窗 */}
      <Modal open={!!acceptQuote} onClose={() => setAcceptQuote(null)} wide
        title={`接受报价 #${acceptQuote?.id ?? ''} · 接受后规格冻结`}
        footer={<><button className="btn" onClick={() => setAcceptQuote(null)}>再想想</button>
          <button className="btn btn-primary" disabled={acceptBusy} onClick={handleAcceptQuote}>{acceptBusy ? '提交中…' : '确认接受并冻结规格'}</button></>}>
        {acceptQuote && <>
          <QuoteLinesView lines={acceptQuote.lines} amountFen={acceptQuote.amount_fen} />
          <div className="review-track pending mt-16">
            <div className="small">有效期至 <b>{fmtDateTime(acceptQuote.valid_until)}</b>；接受后订单纸张/尺寸/单双面/份数/交付日立即冻结为规格快照，
              后续任何数量或规格修改都必须走变更申请，不能让旧价与新工单数量并存。</div>
          </div>
        </>}
      </Modal>

      <Modal open={changeOpen} onClose={() => setChangeOpen(false)} wide title="发起规格变更申请">
        <div className="field"><label>变更原因（必填）</label>
          <textarea className="input" value={changeReason} onChange={(e) => setChangeReason(e.target.value)}
            placeholder="例如：客户要求加印到 1500 份并提前两天交付" /></div>
        <SpecFields value={changeSpec} onChange={setChangeSpec} />
        <div className="hint">提交后由客服出具变更报价；您接受变更报价的瞬间规格才升级，已开工工单会停工并重新走校样双审。</div>
        <div className="modal-foot" style={{ paddingRight: 0 }}>
          <button className="btn" onClick={() => setChangeOpen(false)}>取消</button>
          <button className="btn btn-primary" disabled={changeBusy} onClick={handleChange}>{changeBusy ? '提交中…' : '提交变更申请'}</button>
        </div>
      </Modal>

      <Modal open={cancelOpen} onClose={() => setCancelOpen(false)} title="申请取消订单">
        <div className="field"><label>取消原因（必填）</label>
          <textarea className="input" value={cancelReason} onChange={(e) => setCancelReason(e.target.value)}
            placeholder="说明取消原因；开工后取消将触发停工受理" /></div>
        <div className="modal-foot" style={{ paddingRight: 0 }}>
          <button className="btn" onClick={() => setCancelOpen(false)}>返回</button>
          <button className="btn btn-danger" disabled={cancelBusy} onClick={handleCancel}>{cancelBusy ? '提交中…' : '提交取消申请'}</button>
        </div>
      </Modal>

      <DecisionModal open={!!decision} onClose={() => setDecision(null)} busy={decisionBusy}
        title={decision?.decision === 'reject' ? '客户退改' : '客户批准校样'}
        decision={decision?.decision ?? null} trackLabel="客户"
        onConfirm={handleDecision} />
      <Lightbox url={lightbox} onClose={() => setLightbox(null)} />
    </div>
  )
}

function CreateOrderModal({ open, onClose, busy, title, setTitle, spec, setSpec, onSubmit }: {
  open: boolean; onClose: () => void; busy: boolean
  title: string; setTitle: (s: string) => void
  spec: Spec; setSpec: (s: Spec) => void; onSubmit: () => void
}) {
  return (
    <Modal open={open} onClose={onClose} wide title="新建印刷需求"
      footer={<><button className="btn" onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={onSubmit}>{busy ? '提交中…' : '提交需求给客服报价'}</button></>}>
      <div className="field">
        <label>订单标题 / 用途</label>
        <input className="input" value={title} onChange={(e) => setTitle(e.target.value)}
          placeholder="如：星辉科技 2026 年会海报" maxLength={120} />
      </div>
      <SpecFields value={spec} onChange={setSpec} />
    </Modal>
  )
}

// 时间线单独加载（避免详情接口过大时仍可独立刷新）
function TimelineLoader({ orderId }: { orderId: number; token: string }) {
  const [events, setEvents] = useState<import('../types').TimelineEvent[] | null>(null)
  useEffect(() => {
    api.get<{ events: import('../types').TimelineEvent[] }>(`/api/orders/${orderId}/timeline`)
      .then((d) => setEvents(d.events))
      .catch(() => setEvents([]))
  }, [orderId])
  if (!events) return <Loading text="加载流转记录…" />
  return <TimelineView events={events} />
}
