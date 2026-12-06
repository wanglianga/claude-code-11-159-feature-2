import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError } from '../api'
import { useApp } from '../store'
import {
  type OrderDetail, type OrderSummary, type ReviewTask, type Todo,
  ORDER_STATUS_META, fmtDateTime,
} from '../types'
import { Empty, Loading, StatusBadge } from '../components/ui'
import {
  DecisionModal, Lightbox, ProofDetail, TimelineView,
} from '../components/business'

export default function PrepressPage() {
  const { toast } = useApp()
  const [orders, setOrders] = useState<OrderSummary[]>([])
  const [todos, setTodos] = useState<Todo[]>([])
  const [loading, setLoading] = useState(true)

  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [detail, setDetail] = useState<OrderDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  // 上传表单
  const [uploadOrderId, setUploadOrderId] = useState<number | ''>('')
  const [proofFile, setProofFile] = useState<File | null>(null)
  const [attFiles, setAttFiles] = useState<File[]>([])
  const [uploadNote, setUploadNote] = useState('')
  const [uploadBusy, setUploadBusy] = useState(false)
  const idemKeyRef = useRef<string>('')
  const proofInputRef = useRef<HTMLInputElement>(null)
  const attInputRef = useRef<HTMLInputElement>(null)

  const [decision, setDecision] = useState<{ task: ReviewTask; decision: 'approve' | 'reject' } | null>(null)
  const [decisionBusy, setDecisionBusy] = useState(false)
  const [lightbox, setLightbox] = useState<string | null>(null)
  const [tlNonce, setTlNonce] = useState(0)

  const load = useCallback(async (keepSelected?: number | null) => {
    setLoading(true)
    try {
      const [o, t] = await Promise.all([
        api.get<{ orders: OrderSummary[] }>('/api/orders'),
        api.get<{ todos: Todo[] }>('/api/auth/todos'),
      ])
      setOrders(o.orders)
      setTodos(t.todos)
      const sid = keepSelected ?? selectedId
      if (sid) {
        try { setDetail(await api.get<OrderDetail>(`/api/orders/${sid}`)) } catch { /* ignore */ }
      }
    } catch (e) {
      toast('error', '数据加载失败', e instanceof Error ? e.message : '')
    } finally {
      setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toast])

  useEffect(() => { void load() }, [])

  const openOrder = useCallback(async (id: number) => {
    setSelectedId(id)
    setDetailLoading(true)
    try { setDetail(await api.get<OrderDetail>(`/api/orders/${id}`)) }
    catch (e) { toast('error', '订单详情加载失败', e instanceof Error ? e.message : '') }
    finally { setDetailLoading(false) }
  }, [toast])

  // 可上传校样的订单：规格已冻结、未取消、无进行中工单（已开工须走变更）
  const uploadableOrders = useMemo(() => orders.filter((o) =>
    !!o.frozen_spec && o.status !== 'cancelled' && o.latest_work_order?.status !== 'active'), [orders])

  useEffect(() => {
    if (uploadOrderId === '' && uploadableOrders.length > 0) setUploadOrderId(uploadableOrders[0].id)
  }, [uploadableOrders, uploadOrderId])

  const resetUploadForm = () => {
    setProofFile(null); setAttFiles([]); setUploadNote(''); idemKeyRef.current = ''
    if (proofInputRef.current) proofInputRef.current.value = ''
    if (attInputRef.current) attInputRef.current.value = ''
  }

  const submitUpload = async () => {
    if (!uploadOrderId) { toast('warn', '请选择订单'); return }
    if (!proofFile) { toast('warn', '请选择校样主文件（PNG/JPEG，可浏览器预览）'); return }
    if (!/^image\//.test(proofFile.type) && !/\.(png|jpe?g|webp)$/i.test(proofFile.name)) {
      toast('error', '校样主文件必须是 PNG/JPEG/WebP 图片'); return
    }
    if (proofFile.size > 30 * 1024 * 1024) { toast('error', '校样文件超过 30MB'); return }
    if (!idemKeyRef.current) idemKeyRef.current = crypto.randomUUID()
    const fd = new FormData()
    fd.append('order_id', String(uploadOrderId))
    fd.append('note', uploadNote)
    fd.append('proof', proofFile)
    attFiles.forEach((f) => fd.append('attachments', f))
    setUploadBusy(true)
    try {
      const p = await api.upload<import('../types').Proof>('/api/proofs/upload', fd, idemKeyRef.current)
      toast('success', `校样 v${p.version_no} 已上传并建立新身份`,
        `摘要 ${p.content_sha256.slice(0, 16)}…；内审任务已建立，可直接内审或立即送客户`)
      resetUploadForm()
      await load(uploadOrderId as number)
      setSelectedId(uploadOrderId as number)
      setTlNonce((n) => n + 1)
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '上传失败', err ? `${err.code} · ${err.message}` : String(e))
      // 保留幂等键与文件，用户重试不会产生重复校样身份
    } finally {
      setUploadBusy(false)
    }
  }

  const handleSend = async (proofId: number) => {
    try {
      await api.post(`/api/proofs/${proofId}/send-customer`)
      toast('success', '已送客户审阅', '客户待办已生成；两方同版批准后才放行')
      if (selectedId) await openOrder(selectedId)
      setTlNonce((n) => n + 1)
      await load()
    } catch (e) {
      toast('error', '送审失败', e instanceof ApiError ? e.message : String(e))
    }
  }

  const handleDecision = async (note: string) => {
    if (!decision || !selectedId) return
    setDecisionBusy(true)
    try {
      const p = await api.post<import('../types').Proof>(
        `/api/reviews/${decision.task.id}/decide`, { decision: decision.decision, note },
      )
      if (decision.decision === 'approve' && p.permit) {
        toast('success', '内审通过且客户已批准同版', `已生成生产许可 ${p.permit.permit_no}`)
      } else if (decision.decision === 'approve') {
        toast('success', '内审已通过', p.tasks.customer?.requested_at ? '等待客户批准同版校样' : '可点击“送客户审阅”进入客户审批')
      } else {
        toast('warn', '内审已退改', '请上传更正后的新版校样；旧版未完成请求会被撤回、旧批准失效')
      }
      setDecision(null)
      await openOrder(selectedId)
      setTlNonce((n) => n + 1)
      await load()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      toast('error', '办理被阻止', err ? `${err.code} · ${err.message}` : String(e))
      setDecision(null)
      if (selectedId) await openOrder(selectedId)
    } finally {
      setDecisionBusy(false)
    }
  }

  const ppTodos = todos.filter((t) => ['internal_review', 'send_customer', 'rework_due'].includes(t.kind))

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>印前审核台</h2>
          <div className="desc">上传校样（同名也生成新身份与内容摘要、真实字节校验）、办理内审、决定送客户时机；同版两方齐签才放行。</div>
        </div>
        <button className="btn" onClick={() => load()}>刷新</button>
      </div>

      <div className="review-track pending" style={{ marginBottom: 16 }}>
        <b>一种送审组织，两种办理节奏：</b>每个校样版本同时拥有「内审」与「客户」两条任务。
        可<b>先内审通过再点“送客户”</b>（串行，无改样单约 2+5=7 分钟齐签），也可<b>上传后立即送客户</b>（并行，约 5 分钟齐签）；
        无论哪种，都只在<b>两方审批指向同一当前版本且均有效</b>时合并放行。换稿会撤回未完成请求并使旧批准失效，客户必须重审。
      </div>

      {ppTodos.length > 0 && (
        <div className="todo-bar">
          {ppTodos.map((t, i) => (
            <button key={i} className="todo-chip" onClick={() => openOrder(t.order_id)}>
              <span className="dot" style={{ background: t.kind === 'internal_review' ? 'var(--amber)' : t.kind === 'rework_due' ? 'var(--red)' : 'var(--blue)' }} />
              <span className="txt"><b>{t.order_no}</b> · {t.title}</span>
            </button>
          ))}
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(340px, 420px) minmax(0, 1fr)', gap: 18, alignItems: 'start' }}
        className="pp-grid">
        <div style={{ display: 'grid', gap: 16 }}>
          <div className="card card-pad">
            <div className="card-title mb-12">⬆️ 上传校样文件</div>
            <div className="field">
              <label>关联订单（须已接受报价、规格冻结且未开工）</label>
              <select className="select" value={uploadOrderId} onChange={(e) => setUploadOrderId(Number(e.target.value))}>
                {uploadableOrders.length === 0 && <option value="">无可上传订单</option>}
                {uploadableOrders.map((o) => (
                  <option key={o.id} value={o.id}>{o.order_no} · {o.title}（v{o.spec_version} · {ORDER_STATUS_META[o.status].label}）</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>校样主文件（PNG / JPEG / WebP，浏览器可预览）</label>
              <input ref={proofInputRef} className="input" type="file" accept="image/png,image/jpeg,image/webp"
                onChange={(e) => setProofFile(e.target.files?.[0] ?? null)} />
              {proofFile && <div className="hint">已选择：{proofFile.name}（{(proofFile.size / 1024).toFixed(1)} KB）</div>}
            </div>
            <div className="field">
              <label>附件清单（可多选，任意类型；字节与摘要受控留存）</label>
              <input ref={attInputRef} className="input" type="file" multiple
                onChange={(e) => setAttFiles(Array.from(e.target.files ?? []))} />
              {attFiles.length > 0 && <div className="hint">已选 {attFiles.length} 个：{attFiles.map((f) => f.name).join('、')}</div>}
            </div>
            <div className="field">
              <label>校样说明</label>
              <input className="input" value={uploadNote} onChange={(e) => setUploadNote(e.target.value)}
                placeholder="如：首版校样 / 已更正错字（同名文件也会生成新版本）" />
            </div>
            <button className="btn btn-primary btn-block" disabled={uploadBusy || !uploadOrderId} onClick={submitUpload}>
              {uploadBusy ? '上传与校验中…' : '上传校样并建立内审任务'}
            </button>
            <div className="hint mt-8">重复点击/网络重试携带同一幂等键，不会产生重复校样身份；同名文件内容不同同样生成新身份与新摘要。</div>
          </div>

          <div className="card card-pad">
            <div className="card-title mb-12">订单队列</div>
            {loading ? <Loading /> : (
              <div style={{ display: 'grid', gap: 6, maxHeight: 460, overflowY: 'auto' }}>
                {orders.map((o) => (
                  <button key={o.id} onClick={() => openOrder(o.id)}
                    className="switch-item" style={{
                      background: selectedId === o.id ? 'var(--primary-soft)' : '#fff',
                      border: '1px solid var(--line)', width: '100%', textAlign: 'left',
                    }}>
                    <span style={{ minWidth: 0, flex: 1 }}>
                      <span className="flex items-center gap-8">
                        <b className="mono small">{o.order_no}</b>
                        <StatusBadge status={o.status} map={ORDER_STATUS_META} />
                      </span>
                      <span className="small muted ellipsis" style={{ display: 'block' }}>{o.title} · {o.quantity}份</span>
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="card card-pad" style={{ minHeight: 420 }}>
          {!selectedId ? (
            <Empty icon="🖥️" title="选择左侧订单查看校样审核台" hint="或从上方待办芯片直接进入" />
          ) : detailLoading && !detail ? <Loading text="加载审核台…" /> : !detail ? <Empty title="详情不可用" /> : (
            <div style={{ display: 'grid', gap: 18 }}>
              <div className="flex items-center gap-12 flex-wrap">
                <h2 style={{ fontSize: 18 }}>{detail.order_no} · {detail.title}</h2>
                <StatusBadge status={detail.status} map={ORDER_STATUS_META} />
                <span className="small muted">规格 v{detail.spec_version} · 更新 {fmtDateTime(detail.updated_at)}</span>
              </div>
              {detail.proofs.length === 0 ? (
                <Empty icon="🎨" title="该订单暂无校样" hint="使用左侧上传表单提交第一版校样" />
              ) : (
                detail.proofs.map((p) => (
                  <ProofDetail key={p.id} proof={p} role="prepress" busy={decisionBusy}
                    onDecide={(task, d) => setDecision({ task, decision: d })}
                    onSendCustomer={(pp) => handleSend(pp.id)}
                    onLightbox={setLightbox} />
                ))
              )}
              <div>
                <div className="card-title mb-12">流转记录</div>
                <PrepressTimeline key={tlNonce} orderId={detail.id} />
              </div>
            </div>
          )}
        </div>
      </div>

      <DecisionModal open={!!decision} onClose={() => setDecision(null)} busy={decisionBusy}
        title={decision?.decision === 'reject' ? '内审退改' : '内审通过'}
        decision={decision?.decision ?? null} trackLabel="内审"
        onConfirm={handleDecision} />
      <Lightbox url={lightbox} onClose={() => setLightbox(null)} />
    </div>
  )
}

function PrepressTimeline({ orderId }: { orderId: number }) {
  const [events, setEvents] = useState<import('../types').TimelineEvent[] | null>(null)
  useEffect(() => {
    api.get<{ events: import('../types').TimelineEvent[] }>(`/api/orders/${orderId}/timeline`)
      .then((d) => setEvents(d.events)).catch(() => setEvents([]))
  }, [orderId])
  if (!events) return <Loading />
  return <TimelineView events={events} />
}
