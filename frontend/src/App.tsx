import React, { useEffect, useRef, useState } from 'react'
import { useApp } from './store'
import { DEMO_ACCOUNTS, ROLE_LABEL } from './types'
import { ToastStack } from './components/ui'
import LoginPage from './pages/Login'
import CustomerPage from './pages/CustomerPage'
import ServicePage from './pages/ServicePage'
import PrepressPage from './pages/PrepressPage'
import WorkshopPage from './pages/WorkshopPage'

const AVATAR_COLORS: Record<string, string> = {
  customer: '#2563eb', service: '#7c3aed', prepress: '#0d9488', workshop: '#d97706',
}

function TopBar() {
  const { user, logout, loginAs, toast } = useApp()
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  if (!user) return null
  const color = AVATAR_COLORS[user.role] ?? '#334155'

  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark">印</div>
        <div>
          <div className="brand-name">印酷云 PrintFlow</div>
        </div>
      </div>
      <span className="badge" style={{ background: 'rgba(255,255,255,.12)', color: '#dbe7ff' }}>
        {ROLE_LABEL[user.role]}工作台
      </span>
      <div className="topbar-spacer" />
      <div className="switch-wrap" ref={menuRef}>
        <button className="btn btn-ghost" style={{ color: '#fff', padding: '6px 10px' }}
          onClick={() => setMenuOpen((v) => !v)}>
          <span className="top-user">
            <span className="avatar" style={{ background: color }}>{user.display_name[0]}</span>
            <span style={{ textAlign: 'left' }}>
              <span className="uname" style={{ display: 'block' }}>{user.display_name}</span>
              <span className="urole" style={{ display: 'block' }}>{user.username}{user.station ? ` · ${user.station}` : ''}</span>
            </span>
            <span style={{ fontSize: 11 }}>▾</span>
          </span>
        </button>
        {menuOpen && (
          <div className="switch-menu">
            <div className="menu-title">切换演示身份（数据与待办随角色变化）</div>
            {DEMO_ACCOUNTS.map((a) => (
              <button key={a.username} className={`switch-item ${a.username === user.username ? 'active' : ''}`}
                onClick={async () => {
                  setMenuOpen(false)
                  try {
                    await loginAs({ username: a.username, password: a.password })
                    toast('success', `已切换为 ${a.name}`, `${ROLE_LABEL[a.role]}身份`)
                  } catch (e) {
                    toast('error', '切换失败', e instanceof Error ? e.message : '')
                  }
                }}>
                <span className="avatar" style={{ background: a.color }}>{a.name[0]}</span>
                <span>
                  <span className="who" style={{ display: 'block' }}>{a.name}</span>
                  <span className="role">{ROLE_LABEL[a.role]} · {a.username}</span>
                </span>
              </button>
            ))}
            <div style={{ borderTop: '1px solid var(--line)', margin: '6px 0', paddingTop: 6 }}>
              <button className="switch-item" onClick={logout}>
                <span className="avatar" style={{ background: '#64748b' }}>⎋</span>
                <span><span className="who" style={{ display: 'block' }}>退出登录</span>
                  <span className="role">返回登录 / 身份选择页</span></span>
              </button>
            </div>
          </div>
        )}
      </div>
    </header>
  )
}

export default function App() {
  const { user } = useApp()
  return (
    <div className="shell">
      <TopBar />
      {!user ? <LoginPage /> : (
        <main className="workspace">
          {/* key 绑定用户 id：顶栏切换演示身份（含同角色换账号）时整页重新加载对应数据与权限 */}
          {user.role === 'customer' && <CustomerPage key={`cust-${user.id}`} />}
          {user.role === 'service' && <ServicePage key={`svc-${user.id}`} />}
          {user.role === 'prepress' && <PrepressPage key={`pp-${user.id}`} />}
          {user.role === 'workshop' && <WorkshopPage key={`ws-${user.id}`} />}
        </main>
      )}
      <ToastStack />
    </div>
  )
}
