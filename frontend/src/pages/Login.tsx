import React, { useState } from 'react'
import { useApp } from '../store'
import { DEMO_ACCOUNTS, ROLE_LABEL } from '../types'
import { Spinner } from '../components/ui'

export default function LoginPage() {
  const { login, loginAs, toast } = useApp()
  const [username, setUsername] = useState('customer')
  const [password, setPassword] = useState('demo1234')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const doLogin = async (u: string, p: string) => {
    setBusy(true); setError('')
    try {
      const user = await login(u, p)
      toast('success', `欢迎，${user.display_name}`, `已以${ROLE_LABEL[user.role]}身份进入工作台`)
    } catch (e) {
      setError(e instanceof Error ? e.message : '登录失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-hero">
        <div className="brand">
          <div className="brand-mark">印</div>
          <div>
            <div className="brand-name">印酷云 PrintFlow</div>
            <div className="brand-tag">CUSTOM PRINT · ORDER → PROOF → SHOP FLOOR</div>
          </div>
        </div>
        <div>
          <h1>“就按这个印”<br />必须对应确定的文件、纸张与数量</h1>
          <p>客户选纸、选尺寸、单双面、份数与交付日；客服按整数分报价并留有效期；接受后规格冻结。
            校样经内审与客户两方在<b style={{ color: '#fff' }}>同一当前版本</b>明确批准后，才生成车间只能领取一次的生产许可。</p>
          <div className="hero-flow">
            <div className="hero-flow-item"><span className="n">1</span><span>客户提交需求 → 客服报价（整数分 + 有效期）→ 客户接受，规格冻结</span></div>
            <div className="hero-flow-item"><span className="n">2</span><span>印前上传校样（新身份 + 内容摘要 + 字节校验），内审与客户双审同版齐签</span></div>
            <div className="hero-flow-item"><span className="n">3</span><span>生产许可一次性领取，争领/换稿/停工/变更全部有事务与审计记录</span></div>
          </div>
        </div>
        <div className="small" style={{ color: '#7f93bd' }}>FastAPI + SQLite 事务 · React + TypeScript · 文件存本地受控附件目录</div>
      </div>

      <div className="login-panel">
        <div className="login-card">
          <div className="card card-pad">
            <h2 style={{ fontSize: 20 }}>登录 / 切换演示身份</h2>
            <div className="card-sub mt-8">六个演示账号密码均为 <code>demo1234</code>，点击卡片一键进入对应工作台</div>

            <div className="demo-accounts">
              {DEMO_ACCOUNTS.map((a) => (
                <button key={a.username} className="account-card" disabled={busy}
                  onClick={() => loginAs({ username: a.username, password: a.password }).then(() =>
                    toast('success', `已切换为 ${a.name}`, `${ROLE_LABEL[a.role]}工作台${a.station ? ` · ${a.station}` : ''}`))
                    .catch((e) => toast('error', '切换失败', e.message))}>
                  <span className="account-avatar" style={{ background: a.color }}>{a.name[0]}</span>
                  <span style={{ minWidth: 0 }}>
                    <span className="who ellipsis" style={{ display: 'block' }}>{a.name}</span>
                    <span className="role">{ROLE_LABEL[a.role]} · {a.username}{a.station ? ` · ${a.station}` : ''}</span>
                  </span>
                </button>
              ))}
            </div>

            <div className="login-divider">或使用账号密码登录</div>

            <form onSubmit={(e) => { e.preventDefault(); doLogin(username, password) }}>
              <div className="field">
                <label>用户名</label>
                <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" />
              </div>
              <div className="field">
                <label>密码</label>
                <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
              </div>
              {error && <div className="badge badge-red" style={{ display: 'inline-flex', marginBottom: 10 }}>{error}</div>}
              <button className="btn btn-primary btn-block" disabled={busy}>
                {busy ? <><Spinner /> 登录中…</> : '登录进入工作台'}
              </button>
            </form>
          </div>
          <div className="small muted text-center mt-16" style={{ textAlign: 'center' }}>
            本地启动：后端 <code>uvicorn app.main:app --port 8000</code> · 前端 <code>npm run dev</code>
          </div>
        </div>
      </div>
    </div>
  )
}
