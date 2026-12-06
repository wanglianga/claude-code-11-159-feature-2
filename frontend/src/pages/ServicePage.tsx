import React, { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { useApp } from '../store'
import {
  type CancelRequest, type ChangeRequest, type OrderDetail, type OrderSummary, type Quote,
  type Todo, ORDER_STATUS_META, fenToYuan, fmtDateTime, fmtDate,
} from '../types'
import { Badge, Empty, Loading, Modal, StatusBadge } from '../components/ui'
import {
  QuoteLinesEditor, QuoteLineDraft, draftLinesToFen, QuoteLinesView, SpecSummary, TimelineView,
  ProofDetail, Lightbox,
} from '../components/business'
import { ServiceRevisionBoard } from '../components/revision'
import type { Proof } from '../types'

interface Queues {
  quote_orders: OrderSummary[]
  changes: Array<ChangeRequest & { order_no: string; order_title: string }>
  cancels: Array<CancelRequest & { order_no: string; order_title: string; order_status: string }>
}

type QuoteTarget =
  | { kind: 'initial'; order: OrderSummary }
  | { kind: 'change'; cr: ChangeRequest & { order_no: string; order_title: string } }
  | null

export default function ServicePage() {
  const { toast } = useApp()
  const [queues, setQueues] = useState<Queues | null>(null)
  const [todos, setTodos] = useState<Todo[]>([])
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState<'quote' | 'change' | 'cancel' | 'revision' | 'orders'>('quote')

  const [quoteTarget, setQuoteTarget] = useState<QuoteTarget>(null)
  const [lines, setLines] = useState<QuoteLineDraft[]>([{ name: '', yuan: '' }])
  const [validDays, setValidDays] = useState(7)
  const [quoteNote, setQuoteNote] = useState('')
  const [quoteBusy, setQuoteBusy] = useState(false)

  const [rejectChange, setRejectChange] = useState<(ChangeRequest & { order_no: string }) | null>(null)
  const [rejectNote, setRejectNote] = useState('')
  const [rejectBusy, setRejectBusy] = useState(false)

  const [cancelTarget, setCancelTarget] = useState<(CancelRequest & { order_no: string; order_title: string }) | null>(null)
  const [cancelDecision, setCancelDecision] = useState<'approve' | 'reject'>('approve')
  const [cancelNote, setCancelNote] = useState('')
  const [cancelBusy, setCancelBusy] = useState(false)

  const [detailId, setDetailId] = useState<number | null>(null)
  const [detail, setDetail] = useState<OrderDetail | null>(null)
  const [lightbox, setLightbox] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [q, t] = await Promise.all([
        api.get<Queues>('/api/service/queues'),
        api.get<{ todos: Todo[] }>('/api/auth/todos'),
      ])
      setQueues(q); setTodos(t.todos)
    } catch (e) {
      toast('error', '队列加载失败', e instanceof Error ? e.message : '')
    } finally {
      setLoading(false)
    }
  }, [toast])

  useEffect(() => { void load() }, [load])

  const openQuote = (t: NonNullable<QuoteTarget>) => {
    setQuoteTarget(t)
    if (t.kind === 'change' && t.cr.quote?.lines?.length) {
      setLines(t.cr.quote.lines.map((l) => ({ name: l.name, yuan: (l.amount_fen / 100).toFixed(2) })))
      setValidDays(7)
      setQuoteNote(t.cr.quote.note || '')
    } else {
      setLines([{ name: '', yuan: '' }]); setValidDays(7); setQuoteNote('')
    }
  }

  const submitQuote = async () => {
    if (!quoteTarget) return
    const payloadLines = draftLinesToFen(lines)
    if (payloadLines.length === 0 || payloadLines.some((l) => l.amount_fen <= 0)) {
      toast('warn', '报价行不完整', '每行需要名称和大于 0 的金额'); return
    }
    setQuoteBusy(true)
    try {
      if (quoteTarget.kind === 'initial') {
        await api.post(`/api/orders/${quoteTarget.order.id}/quotes`,
          { lines: payloadLines, note: quoteNote, valid_days: validDays })
        toast('success', '报价已出具', `订单 ${quoteTarget.order.order_no} 的报价行已留档，有效期 ${validDays} 天`)
      } else {
        await api.post(`/api/change-requests/${quoteTarget.cr.id}/quote`,
          { lines: payloadLines, note: quoteNote, valid_days: validDays })
        toast('success', '变更报价已出具', `变更 #${quoteTarget.cr.id} 等待客户接受`)
      }
      setQuoteTarget(null)
      await load()
    } catch (e) {
      toast('error', '报价失败', e instanceof ApiError ? `${e.code}: ${e.message}` : String(e))
    } finally {
      setQuoteBusy(false)
    }
  }

  const submitRejectChange = async () => {
    if (!rejectChange) return
    setRejectBusy(true)
    try {
      await api.post(`/api/change-requests/${rejectChange.id}/reject`, { note: rejectNote || '客服评估后无法按该规格执行' })
      toast('success', '变更申请已驳回')
      setRejectChange(null); setRejectNote(''); await load()
    } catch (e) {
      toast('error', '驳回失败', e instanceof ApiError ? e.message : String(e))
    } finally { setRejectBusy(false) }
  }

  const submitCancel = async () => {
    if (!cancelTarget) return
    setCancelBusy(true)
    try {
      const d = await api.post(`/api/cancel-requests/${cancelTarget.id}/handle`,
        { decision: cancelDecision, note: cancelNote || (cancelDecision === 'approve' ? '同意取消' : '不同意取消') })
      toast(cancelDecision === 'approve' ? 'success' : 'warn',
        cancelDecision === 'approve' ? '取消已受理' : '已驳回取消申请',
        cancelDecision === 'approve' ? '订单已取消；已领取工单将停工、许可撤销' : '订单继续履行')
      setCancelTarget(null); setCancelNote(''); await load()
      void d
    } catch (e) {
      toast('error', '受理失败', e instanceof ApiError ? `${e.code}: ${e.message}` : String(e))
    } finally { setCancelBusy(false) }
  }

  const openDetail = async (id: number) => {
    setDetailId(id); setDetail(null)
    try { setDetail(await api.get<OrderDetail>(`/api/orders/${id}`)) }
    catch (e) { toast('error', '详情加载失败', e instanceof Error ? e.message : '') }
  }

  const counts = {
    quote: queues?.quote_orders.length ?? 0,
    change: queues?.changes.length ?? 0,
    cancel: queues?.cancels.length ?? 0,
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>客服工作台</h2>
          <div className="desc">报价按整数分留报价行与有效期；受理变更报价与取消申请；所有处理进入审计与客户待办。</div>
        </div>
        <button className="btn" onClick={load}>刷新队列</button>
      </div>

      {todos.length > 0 && (
        <div className="todo-bar">
          {todos.map((t, i) => (
            <button key={i} className="todo-chip" onClick={() => {
              if (t.kind === 'quote_due') setTab('quote')
              else if (t.kind === 'change_quote_due') setTab('change')
              else if (t.kind === 'cancel_handle_due') setTab('cancel')
              else openDetail(t.order_id)
            }}>
              <span className="dot" style={{ background: 'var(--primary)' }} />
              <span className="txt"><b>{t.order_no}</b> · {t.title}</span>
            </button>
          ))}
        </div>
      )}

      <div className="stat-grid">
        <div className="card stat-card"><div className="label">待报价订单</div><div className="value" style={{ color: 'var(--amber)' }}>{counts.quote}</div><div className="sub">需求已提交、尚无有效报价</div></div>
        <div className="card stat-card"><div className="label">进行中变更申请</div><div className="value" style={{ color: 'var(--violet)' }}>{counts.change}</div><div className="sub">待报价或待客户接受</div></div>
        <div className="card stat-card"><div className="label">待受理取消</div><div className="value" style={{ color: 'var(--red)' }}>{counts.cancel}</div><div className="sub">含已开工订单的停机处置</div></div>
        <div className="card stat-card"><div className="label">累计订单</div><div className="value">{queues?.quote_orders ? '—' : '…'}</div><div className="sub">在“全部订单”中查看</div></div>
      </div>

      <div className="card" style={{ padding: 6, marginBottom: 16 }}>
        <div className="flex gap-6" style={{ padding: 6 }}>
          {([['quote', `待报价 (${counts.quote})`], ['change', `变更 (${counts.change})`],
            ['cancel', `取消 (${counts.cancel})`], ['revision', '开工后变更'], ['orders', '全部订单']] as const).map(([k, label]) => (
            <button key={k} className={`btn ${tab === k ? 'btn-primary' : ''}`} onClick={() => setTab(k)}>{label}</button>
          ))}
        </div>
      </div>

      {loading ? <Loading /> : (
        <>
          {tab === 'quote' && (
            <div className="queue-col">
              {queues!.quote_orders.length === 0 && <div className="card"><Empty icon="✅" title="没有待报价订单" /></div>}
              {queues!.quote_orders.map((o) => (
                <div key={o.id} className="card card-pad">
                  <div className="flex justify-between items-start gap-12 flex-wrap">
                    <div style={{ minWidth: 240 }}>
                      <div className="flex items-center gap-8"><b style={{ fontSize: 15 }}>{o.title}</b>
                        <StatusBadge status={o.status} map={ORDER_STATUS_META} /></div>
                      <div className="small muted mono mt-8">{o.order_no} · 客户 {o.customer?.display_name ?? o.customer_id} · 提交 {fmtDateTime(o.created_at)}</div>
                      <div className="mt-8"><SpecSummary spec={o} compact /></div>
                      {o.notes && <div className="small mt-8">备注：{o.notes}</div>}
                    </div>
                    <div className="flex gap-8">
                      <button className="btn" onClick={() => openDetail(o.id)}>查看</button>
                      <button className="btn btn-primary" onClick={() => openQuote({ kind: 'initial', order: o })}>
                        {o.latest_quote ? '重新报价（旧报价取代）' : '出具报价'}
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'change' && (
            <div className="queue-col">
              {queues!.changes.length === 0 && <div className="card"><Empty icon="🔁" title="没有进行中的变更申请" /></div>}
              {queues!.changes.map((c) => (
                <div key={c.id} className="card card-pad">
                  <div className="flex justify-between items-start gap-12 flex-wrap">
                    <div style={{ minWidth: 260 }}>
                      <div className="flex items-center gap-8"><b>变更 #{c.id} · {c.order_no}</b>
                        <Badge meta={c.status === 'quoted' ? { label: '已报价·待客户接受', cls: 'badge-blue' } : { label: '待报价', cls: 'badge-amber' }} /></div>
                      <div className="small mt-8">原因：{c.reason}</div>
                      <div className="mt-8"><SpecSummary spec={c.new_spec} compact /></div>
                      {c.quote && <div className="small mt-8" style={{ color: 'var(--primary)' }}>
                        当前变更报价 ¥ {fenToYuan(c.quote.amount_fen)}，有效期至 {fmtDateTime(c.quote.valid_until)}
                        {c.quote.expired ? '（已过期）' : ''}
                      </div>}
                    </div>
                    <div className="flex gap-8 flex-wrap">
                      <button className="btn" onClick={() => openDetail(c.order_id)}>查看订单</button>
                      <button className="btn btn-primary" onClick={() => openQuote({ kind: 'change', cr: c })}>
                        {c.quote ? '更新变更报价' : '出具变更报价'}
                      </button>
                      <button className="btn btn-danger" onClick={() => { setRejectChange(c); setRejectNote('') }}>驳回</button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'cancel' && (
            <div className="queue-col">
              {queues!.cancels.length === 0 && <div className="card"><Empty icon="🚫" title="没有待受理的取消申请" /></div>}
              {queues!.cancels.map((c) => (
                <div key={c.id} className="card card-pad">
                  <div className="flex justify-between items-start gap-12 flex-wrap">
                    <div style={{ minWidth: 260 }}>
                      <div className="flex items-center gap-8"><b>取消申请 #{c.id} · {c.order_no}</b>
                        <StatusBadge status={c.order_status} map={ORDER_STATUS_META} /></div>
                      <div className="small muted mt-8">{c.order_title} · 提交 {fmtDateTime(c.created_at)}</div>
                      <div className="mt-8">原因：{c.reason}</div>
                      {['claimed', 'permitted'].includes(c.order_status) && (
                        <div className="review-track warn mt-12" style={{ margin: '12px 0 0' }}>
                          该订单已进入生产环节：受理通过后，已领取工单将自动停工、许可撤销，并记录停工原因。
                        </div>
                      )}
                    </div>
                    <div className="flex gap-8">
                      <button className="btn" onClick={() => openDetail(c.order_id)}>查看订单</button>
                      <button className="btn btn-danger" onClick={() => { setCancelTarget(c); setCancelDecision('approve'); setCancelNote('') }}>受理</button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'revision' && <ServiceRevisionBoard />}

          {tab === 'orders' && <AllOrders onOpen={openDetail} />}
        </>
      )}

      {/* 报价弹窗 */}
      <Modal open={!!quoteTarget} onClose={() => setQuoteTarget(null)} wide
        title={quoteTarget?.kind === 'initial'
          ? `出具报价 · ${quoteTarget.kind === 'initial' ? quoteTarget.order.order_no : ''}`
          : `变更报价 · ${quoteTarget?.kind === 'change' ? quoteTarget.cr.order_no : ''}`}
        footer={<><button className="btn" onClick={() => setQuoteTarget(null)}>取消</button>
          <button className="btn btn-primary" disabled={quoteBusy} onClick={submitQuote}>{quoteBusy ? '提交中…' : '保存报价行'}</button></>}>
        <QuoteLinesEditor lines={lines} onChange={setLines} />
        <div className="field-row mt-16">
          <div className="field"><label>有效期（天）</label>
            <select className="select" value={validDays} onChange={(e) => setValidDays(Number(e.target.value))}>
              {[1, 3, 7, 14, 30].map((d) => <option key={d} value={d}>{d} 天</option>)}
            </select></div>
          <div className="field"><label>报价备注</label>
            <input className="input" value={quoteNote} onChange={(e) => setQuoteNote(e.target.value)} placeholder="可选" /></div>
        </div>
        <div className="hint">报价以整数分存储；客户接受后规格冻结。初始报价仅在订单待报价/已报价阶段可开。</div>
      </Modal>

      <Modal open={!!rejectChange} onClose={() => setRejectChange(null)} title="驳回变更申请"
        footer={<><button className="btn" onClick={() => setRejectChange(null)}>取消</button>
          <button className="btn btn-danger" disabled={rejectBusy} onClick={submitRejectChange}>确认驳回</button></>}>
        <div className="field"><label>驳回说明（可选，将展示给客户）</label>
          <textarea className="input" value={rejectNote} onChange={(e) => setRejectNote(e.target.value)}
            placeholder="如：该工艺无法在交期内实现，建议维持原规格" /></div>
      </Modal>

      <Modal open={!!cancelTarget} onClose={() => setCancelTarget(null)} title={`受理取消 · ${cancelTarget?.order_no ?? ''}`}
        footer={<><button className="btn" onClick={() => setCancelTarget(null)}>关闭</button>
          <button className={`btn ${cancelDecision === 'approve' ? 'btn-danger' : 'btn'}`} disabled={cancelBusy} onClick={submitCancel}>
            {cancelBusy ? '提交中…' : cancelDecision === 'approve' ? '同意取消并处置工单' : '驳回取消申请'}
          </button></>}>
        <div className="flex gap-8 mb-12">
          <label className="btn" style={{ flex: 1, cursor: 'pointer', background: cancelDecision === 'approve' ? 'var(--red-soft)' : '#fff',
            borderColor: cancelDecision === 'approve' ? 'var(--red)' : 'var(--line-strong)' }}>
            <input type="radio" style={{ display: 'none' }} checked={cancelDecision === 'approve'} onChange={() => setCancelDecision('approve')} />
            同意取消
          </label>
          <label className="btn" style={{ flex: 1, cursor: 'pointer', background: cancelDecision === 'reject' ? 'var(--primary-soft)' : '#fff',
            borderColor: cancelDecision === 'reject' ? 'var(--primary)' : 'var(--line-strong)' }}>
            <input type="radio" style={{ display: 'none' }} checked={cancelDecision === 'reject'} onChange={() => setCancelDecision('reject')} />
            驳回（订单继续）
          </label>
        </div>
        <div className="field"><label>受理意见</label>
          <textarea className="input" value={cancelNote} onChange={(e) => setCancelNote(e.target.value)}
            placeholder="如：已确认未投产，同意取消；或：已上机生产，暂不支持取消" /></div>
      </Modal>

      <OrderDetailModal detailId={detailId} detail={detail} onClose={() => { setDetailId(null); setDetail(null) }}
        onLightbox={setLightbox} />
      <Lightbox url={lightbox} onClose={() => setLightbox(null)} />
    </div>
  )
}

function AllOrders({ onOpen }: { onOpen: (id: number) => void }) {
  const [orders, setOrders] = useState<OrderSummary[] | null>(null)
  useEffect(() => { api.get<{ orders: OrderSummary[] }>('/api/orders').then((d) => setOrders(d.orders)).catch(() => setOrders([])) }, [])
  if (!orders) return <Loading />
  return (
    <div className="card">
      <div className="table-wrap">
        <table className="data">
          <thead><tr><th>订单号</th><th>标题</th><th>客户</th><th>规格</th><th>状态</th><th>更新</th><th></th></tr></thead>
          <tbody>
            {orders.map((o) => (
              <tr key={o.id} className="clickable" onClick={() => onOpen(o.id)}>
                <td className="mono small">{o.order_no}</td>
                <td style={{ fontWeight: 700 }}>{o.title}</td>
                <td className="small">{o.customer?.display_name ?? o.customer_id}</td>
                <td className="small">{o.paper} · {o.size_label} · {o.quantity}份</td>
                <td><StatusBadge status={o.status} map={ORDER_STATUS_META} /></td>
                <td className="small muted">{fmtDate(o.updated_at)}</td>
                <td><button className="btn btn-sm">详情</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function OrderDetailModal({ detailId, detail, onClose, onLightbox }: {
  detailId: number | null
  detail: OrderDetail | null
  onClose: () => void
  onLightbox?: (url: string) => void
}) {
  return (
    <Modal open={detailId !== null} onClose={onClose} wide title={detail ? `${detail.order_no} · ${detail.title}` : '订单详情'}>
      {!detail ? <Loading text="加载详情…" /> : (
        <div style={{ display: 'grid', gap: 16 }}>
          <div className="flex items-center gap-8 flex-wrap">
            <StatusBadge status={detail.status} map={ORDER_STATUS_META} />
            <span className="small muted">客户：{detail.customer?.display_name}（{detail.customer?.username}）</span>
            <span className="small muted">规格版本 v{detail.spec_version}</span>
          </div>
          <SpecSummary spec={detail.frozen_spec ?? detail} />
          {detail.quotes.length > 0 && (
            <div>
              <div className="card-title mb-8">报价记录</div>
              {detail.quotes.map((q: Quote) => (
                <div key={q.id} className="small mb-8">
                  <Badge meta={q.status === 'open' ? (q.expired ? { label: '已过期', cls: 'badge-red' } : { label: '开放', cls: 'badge-blue' })
                    : ({ accepted: { label: '已接受', cls: 'badge-green' }, superseded: { label: '已取代', cls: 'badge-gray' }, expired: { label: '已过期', cls: 'badge-red' } } as Record<string, { label: string; cls: string }>)[q.status]} />
                  {' '}<b className="num">¥ {fenToYuan(q.amount_fen)}</b>（{q.kind === 'change' ? '变更报价' : '初始报价'}）· 有效期至 {fmtDateTime(q.valid_until)}
                  <div className="mt-8"><QuoteLinesView lines={q.lines} /></div>
                </div>
              ))}
            </div>
          )}
          {detail.proofs.map((p: Proof) => (
            <ProofDetail key={p.id} proof={p} role="service" onLightbox={onLightbox} />
          ))}
          <div>
            <div className="card-title mb-8">流转记录</div>
            <ServiceTimeline orderId={detail.id} />
          </div>
        </div>
      )}
    </Modal>
  )
}

function ServiceTimeline({ orderId }: { orderId: number }) {
  const [events, setEvents] = useState<import('../types').TimelineEvent[] | null>(null)
  useEffect(() => { api.get<{ events: import('../types').TimelineEvent[] }>(`/api/orders/${orderId}/timeline`)
    .then((d) => setEvents(d.events)).catch(() => setEvents([])) }, [orderId])
  if (!events) return <Loading />
  return <TimelineView events={events} />
}
