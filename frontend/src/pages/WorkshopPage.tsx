import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { api, ApiError, getToken } from '../api'
import { useApp } from '../store'
import {
  type ClaimablePermit, type Todo, type WorkOrder,
  WO_STATUS_META, ORDER_STATUS_META, fmtDateTime, fileUrlWithToken,
} from '../types'
import { Badge, Empty, Loading, StatusBadge } from '../components/ui'
import { Lightbox } from '../components/business'
import { SimControl, RunsPanel, WorkshopDispositions } from '../components/revision'
import type { ProductionRun } from '../types'

const STATION_KEY = 'printshop_station'

export default function WorkshopPage() {
  const { user, toast } = useApp()
  const token = getToken() ?? ''
  const [permits, setPermits] = useState<ClaimablePermit[]>([])
  const [wos, setWos] = useState<WorkOrder[]>([])
  const [runs, setRuns] = useState<ProductionRun[]>([])
  const [todos, setTodos] = useState<Todo[]>([])
  const [loading, setLoading] = useState(true)
  const [station, setStation] = useState(() => localStorage.getItem(STATION_KEY) || user?.station || '')
  const [claimingId, setClaimingId] = useState<number | null>(null)
  const [completingId, setCompletingId] = useState<number | null>(null)
  const [woTab, setWoTab] = useState<'active' | 'stopped' | 'completed' | 'all'>('active')
  const [lightbox, setLightbox] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [p, w, t, r] = await Promise.all([
        api.get<{ permits: ClaimablePermit[] }>('/api/workshop/permits'),
        api.get<{ work_orders: WorkOrder[] }>('/api/workshop/work-orders'),
        api.get<{ todos: Todo[] }>('/api/auth/todos'),
        api.get<{ runs: ProductionRun[] }>('/api/workshop/runs'),
      ])
      setPermits(p.permits)
      setWos(w.work_orders)
      setTodos(t.todos)
      setRuns(r.runs)
    } catch (e) {
      toast('error', '车间数据加载失败', e instanceof Error ? e.message : '')
    } finally {
      setLoading(false)
    }
  }, [toast])

  useEffect(() => { void load() }, [load])

  const saveStation = (v: string) => {
    setStation(v)
    localStorage.setItem(STATION_KEY, v)
  }

  const claim = async (p: ClaimablePermit) => {
    if (!station.trim()) { toast('warn', '请先填写工位/机台编号'); return }
    setClaimingId(p.id)
    try {
      const res = await api.post<{ work_order: WorkOrder; permit: ClaimablePermit }>(
        `/api/workshop/permits/${p.id}/claim`, { station: station.trim() })
      toast('success', `领取成功，${res.work_order.wo_no} 已开工`,
        `操作者 ${res.work_order.operator_name} · 工位 ${res.work_order.station} · 开工时刻 ${fmtDateTime(res.work_order.started_at)}`)
      await load()
    } catch (e) {
      const err = e instanceof ApiError ? e : null
      if (err?.code === 'ALREADY_CLAIMED') {
        toast('warn', '领取失败：该许可已被其他工作站领取',
          `${err.extra.claimed_by_name ?? ''} 于 ${fmtDateTime(err.extra.claimed_at as string)} 在 ${err.extra.station ?? ''} 领取`)
      } else {
        toast('error', '领取被拒', err ? `${err.code} · ${err.message}` : String(e))
      }
      await load()
    } finally {
      setClaimingId(null)
    }
  }

  const complete = async (wo: WorkOrder) => {
    setCompletingId(wo.id)
    try {
      await api.post(`/api/workshop/work-orders/${wo.id}/complete`)
      toast('success', `工单 ${wo.wo_no} 已完工上报`)
      await load()
    } catch (e) {
      toast('error', '完工上报失败', e instanceof ApiError ? e.message : String(e))
    } finally {
      setCompletingId(null)
    }
  }

  const visibleWos = useMemo(() => {
    if (woTab === 'all') return wos
    return wos.filter((w) => w.status === woTab)
  }, [wos, woTab])

  const activeCount = wos.filter((w) => w.status === 'active').length
  const stoppedCount = wos.filter((w) => w.status === 'stopped').length

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>车间领单页</h2>
          <div className="desc">领取前系统核验订单未取消、同版校样双审仍有效且未被其他工作站领取；领取即确认开工，记录操作者与开工时刻。</div>
        </div>
        <div className="flex items-center gap-8">
          <label className="small muted">当前工位</label>
          <input className="input" style={{ width: 140 }} value={station} onChange={(e) => saveStation(e.target.value)} placeholder="如 WS-01" />
          <button className="btn" onClick={load}>刷新</button>
        </div>
      </div>

      {todos.length > 0 && (
        <div className="todo-bar">
          {todos.map((t, i) => (
            <span key={i} className="todo-chip" style={{ cursor: 'default' }}>
              <span className="dot" style={{ background: t.kind === 'claim_due' ? 'var(--green)' : t.kind === 'work_stopped' ? 'var(--amber)' : 'var(--blue)' }} />
              <span className="txt"><b>{t.order_no}</b> · {t.title}</span>
            </span>
          ))}
        </div>
      )}

      <div className="stat-grid">
        <div className="card stat-card"><div className="label">可领取生产许可</div><div className="value" style={{ color: 'var(--green)' }}>{permits.length}</div><div className="sub">每个许可只能领取一次</div></div>
        <div className="card stat-card"><div className="label">进行中工单</div><div className="value" style={{ color: 'var(--primary)' }}>{activeCount}</div><div className="sub">含本工位与其他机台</div></div>
        <div className="card stat-card"><div className="label">停工/变更工单</div><div className="value" style={{ color: 'var(--amber)' }}>{stoppedCount}</div><div className="sub">规格变更或取消受理后停工</div></div>
        <div className="card stat-card"><div className="label">当前操作者</div><div className="value" style={{ fontSize: 20 }}>{user?.display_name}</div><div className="sub">{user?.username}{user?.station ? ` · 默认工位 ${user.station}` : ''}</div></div>
      </div>

      <div style={{ display: 'grid', gap: 16, marginBottom: 16 }}>
        <SimControl onChanged={load} />
        <RunsPanel runs={runs} onChanged={load} />
        <WorkshopDispositions workOrders={wos} onChanged={load} />
      </div>

      <h3 className="card-title mb-12">🟢 可领取许可看板（两浏览器争领以服务端事务裁决）</h3>
      {loading ? <Loading /> : permits.length === 0 ? (
        <div className="card"><Empty icon="📭" title="当前没有待领取的生产许可" hint="校样需内审与客户在同一当前版本双双批准后才会生成许可" /></div>
      ) : (
        <div className="proof-grid" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))' }}>
          {permits.map((p) => {
            const imgUrl = p.proof?.preview_file
              ? fileUrlWithToken(p.proof.preview_file.preview_url, token)
              : p.proof ? fileUrlWithToken(`/api/files/${p.proof.file_id}/content?inline=1`, token) : null
            return (
              <div key={p.id} className="card proof-card">
                <div className="proof-thumb" style={{ aspectRatio: 'auto', height: 220 }}
                  onClick={() => imgUrl && setLightbox(imgUrl)}>
                  {imgUrl ? <img src={imgUrl} alt={p.permit_no} style={{ objectFit: 'contain' }} /> : <Empty icon="🎨" title="无预览" />}
                  <span className="ver-tag">{p.permit_no} · v{p.proof?.version_no ?? '?'}</span>
                </div>
                <div className="proof-body">
                  <div className="pid-line">
                    <b className="ellipsis">{p.order.order_no} · {p.order.title}</b>
                    <StatusBadge status={p.order.order_status} map={ORDER_STATUS_META} />
                  </div>
                  <div className="small mt-8">
                    {p.order.paper} · {p.order.size_label}（{p.order.size_mm}）· {p.order.sides === 'single' ? '单面' : '双面'} · <b className="num">{p.order.quantity}</b> 份
                  </div>
                  <div className="small muted mt-8">交付 {p.order.delivery_date} · 规格 v{p.spec_version} · 签发 {fmtDateTime(p.issued_at)}</div>
                  <div className="flex gap-6 mt-8 flex-wrap">
                    {p.proof?.tasks.internal && <Badge meta={{
                      label: `内审:${p.proof.tasks.internal.status === 'approved' ? '已批' : p.proof.tasks.internal.status}`,
                      cls: p.proof.tasks.internal.status === 'approved' ? 'badge-green' : 'badge-amber',
                    }} />}
                    {p.proof?.tasks.customer && <Badge meta={{
                      label: `客户:${p.proof.tasks.customer.status === 'approved' ? '已批' : p.proof.tasks.customer.status === 'pending' ? '待办' : p.proof.tasks.customer.status}`,
                      cls: p.proof.tasks.customer.status === 'approved' ? 'badge-green' : 'badge-amber',
                    }} />}
                    {p.proof?.integrity && <span className={p.proof.integrity.ok ? 'integrity-ok' : 'integrity-bad'}>
                      {p.proof.integrity.ok ? '🔒 字节完整' : '⚠ 完整性异常'}
                    </span>}
                  </div>
                  <button className="btn btn-primary btn-block mt-12" disabled={claimingId === p.id}
                    onClick={() => claim(p)}>
                    {claimingId === p.id ? '领取裁决中…' : `领取并开工（工位 ${station || '未填'}）`}
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      <h3 className="card-title mt-24 mb-12">🏭 工单记录</h3>
      <div className="card" style={{ padding: 6, marginBottom: 12 }}>
        <div className="flex gap-6" style={{ padding: 6 }}>
          {([['active', `生产中 (${activeCount})`], ['stopped', `已停工 (${stoppedCount})`], ['completed', '已完工'], ['all', '全部']] as const).map(([k, label]) => (
            <button key={k} className={`btn btn-sm ${woTab === k ? 'btn-primary' : ''}`} onClick={() => setWoTab(k)}>{label}</button>
          ))}
        </div>
      </div>
      <div className="card">
        {loading ? <Loading /> : visibleWos.length === 0 ? <Empty icon="🛠️" title="该分类下暂无工单" /> : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr><th>工单号</th><th>订单</th><th>校样</th><th>操作者/工位</th><th>领取/开工时刻</th><th>状态</th><th>停工原因 / 操作</th></tr>
              </thead>
              <tbody>
                {visibleWos.map((w) => (
                  <tr key={w.id}>
                    <td className="mono small"><b>{w.wo_no}</b><br /><span className="muted">{w.permit_no}</span></td>
                    <td>
                      <b className="small">{w.order_no}</b>
                      <div className="small muted ellipsis" style={{ maxWidth: 200 }}>{w.title}</div>
                      <div className="small muted">{w.paper} · {w.size_label} · {w.quantity}份 · 交 {w.delivery_date}</div>
                    </td>
                    <td>
                      {w.proof?.preview_file ? (
                        <img src={fileUrlWithToken(w.proof.preview_file.preview_url, token)} alt=""
                          style={{ width: 56, height: 78, objectFit: 'cover', borderRadius: 6, border: '1px solid var(--line)', cursor: 'zoom-in' }}
                          onClick={() => setLightbox(fileUrlWithToken(w.proof!.preview_file!.preview_url, token))} />
                      ) : <span className="muted small">v{w.version_no}</span>}
                    </td>
                    <td className="small"><b>{w.operator_name}</b><br /><span className="muted">工位 {w.station || '—'}</span></td>
                    <td className="small num">{fmtDateTime(w.started_at)}</td>
                    <td><StatusBadge status={w.status} map={WO_STATUS_META} /></td>
                    <td style={{ maxWidth: 320 }}>
                      {w.status === 'active' && (
                        <button className="btn btn-success btn-sm" disabled={completingId === w.id} onClick={() => complete(w)}>
                          {completingId === w.id ? '提交中…' : '✓ 完工上报'}
                        </button>
                      )}
                      {w.status === 'stopped' && <div className="small" style={{ color: 'var(--amber)' }}>{w.stop_reason || '—'}<br /><span className="muted">{fmtDateTime(w.stopped_at)}</span></div>}
                      {w.status === 'completed' && <span className="small muted">完工于 {fmtDateTime(w.completed_at)}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Lightbox url={lightbox} onClose={() => setLightbox(null)} />
    </div>
  )
}
