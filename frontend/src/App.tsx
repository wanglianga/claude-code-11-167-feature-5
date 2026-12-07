import { NavLink, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { useAuth } from './auth'
import { ROLE_LABEL } from './protocol'
import { Button } from './components/ui'
import Login from './pages/Login'
import Contracts from './pages/Contracts'
import Editor from './pages/Editor'
import ReviewPage from './pages/Review'
import Inbox from './pages/Inbox'
import ComparePage from './pages/Compare'
import FinalPage from './pages/Final'
import DemoPage from './pages/Demo'
import TopicsPage from './pages/Topics'
import { Spinner } from './components/ui'

function TopBar() {
  const { account, logout } = useAuth()
  const nav = useNavigate()
  if (!account) return null
  const initial = account.display_name.slice(0, 1)
  return (
    <header className="topbar">
      <div className="brand" onClick={() => nav('/')} style={{ cursor: 'pointer' }}>
        <span className="brand-logo">🏗️</span>
        <span>
          建设企业合同条款协商平台
          <small>稳定条款 · 显式引用 · 双规范文书交换 · 本地模拟</small>
        </span>
      </div>
      <nav className="topnav">
        <NavLink to="/" end className={({ isActive }) => (isActive ? 'active' : '')}>合同工作台</NavLink>
        <NavLink to="/demo" className={({ isActive }) => (isActive ? 'active' : '')}>演示与自检</NavLink>
      </nav>
      <div className="account-chip">
        <span className="avatar">{initial}</span>
        <span className="acct-meta">
          <span className="acct-name">{account.display_name}</span>
          <span className="acct-role">{ROLE_LABEL[account.role]} · {account.username}</span>
        </span>
        <button className="icon-btn" title="切换测试账号 / 退出登录" onClick={() => { logout(); nav('/') }}>切换</button>
      </div>
    </header>
  )
}

function InternalOnly({ children }: { children: React.ReactNode }) {
  const { account } = useAuth()
  const { cid } = useParams()
  const navigate = useNavigate()
  if (account?.role === 'counterparty') {
    return (
      <div className="main">
        <div className="role-notice">
          <h2>对方模拟账号请使用「对方收件模拟端」</h2>
          <p className="muted">起草、法务私域与内部审核是我方（建设企业）工作区；对方账号只能在收件端核验文书、回稿、接受或拒绝。</p>
          <div style={{ marginTop: 16 }}>
            <Button onClick={() => navigate(`/contract/${cid}/inbox`)}>前往对方收件模拟端</Button>
          </div>
        </div>
      </div>
    )
  }
  return <>{children}</>
}

export default function App() {
  const { account, loading } = useAuth()
  if (loading) return <div className="login-wrap"><Spinner label="正在加载平台…" /></div>
  if (!account) return <Login />
  return (
    <div className="app-shell">
      <TopBar />
      <Routes>
        <Route path="/" element={<Contracts />} />
        <Route path="/demo" element={<DemoPage />} />
        <Route path="/contract/:cid/edit" element={<InternalOnly><Editor /></InternalOnly>} />
        <Route path="/contract/:cid/review" element={<InternalOnly><ReviewPage /></InternalOnly>} />
        <Route path="/contract/:cid/topics" element={<InternalOnly><TopicsPage /></InternalOnly>} />
        <Route path="/contract/:cid/inbox" element={<Inbox />} />
        <Route path="/contract/:cid/compare" element={<ComparePage />} />
        <Route path="/contract/:cid/final" element={<FinalPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <div className="footer-note">
        本平台为课程/评测用本地模拟系统：合同条款与商业约定均为虚构，不推断真实法律效力，不调用电子签服务；
        数据保存在本机 SQLite。
      </div>
    </div>
  )
}
