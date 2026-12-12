import { useState, useRef, useEffect, createContext, useContext } from 'react'
import './App.css'
import AdminDashboard from './components/AdminDashboard'

// ============================================================
// Types
// ============================================================

interface User {
  id: string
  username: string
  email?: string
  role?: string
}

// ============================================================
// Theme Context — dark by default for v2
// ============================================================

const ThemeContext = createContext<{
  theme: 'light' | 'dark'
  toggleTheme: () => void
}>({ theme: 'dark', toggleTheme: () => {} })

// ============================================================
// Navigation — Glass floating bar
// ============================================================

function Navigation({
  onAdminClick,
  user,
  onLoginClick,
  onLogout,
  onProfileClick,
}: {
  onAdminClick: () => void
  user: User | null
  onLoginClick: () => void
  onLogout: () => void
  onProfileClick: () => void
}) {
  const [activeSection, setActiveSection] = useState('hero')
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const userMenuRef = useRef<HTMLLIElement>(null)
  const { theme, toggleTheme } = useContext(ThemeContext)

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) {
        setUserMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  const getInitials = (name: string) => name.charAt(0).toUpperCase()

  return (
    <nav className="nav">
      <a href="#hero" className="nav-brand" data-testid="nav-brand">
        <div className="nav-logo">E</div>
        <span className="nav-title">Enterprise<span className="brand-highlight">AI</span></span>
      </a>

      <ul className="nav-links">
        <li><a href="#capabilities" className={activeSection === 'capabilities' ? 'active' : ''} onClick={() => setActiveSection('capabilities')}>产品</a></li>
        <li><a href="#architecture" className={activeSection === 'architecture' ? 'active' : ''} onClick={() => setActiveSection('architecture')}>架构</a></li>
        <li><a href="#details" className={activeSection === 'details' ? 'active' : ''} onClick={() => setActiveSection('details')}>技术细节</a></li>
        <li>
          <button className="theme-toggle-btn" onClick={toggleTheme} data-testid="theme-toggle"
            title={theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
            aria-label="Toggle theme">
            {theme === 'light' ? '\u263E' : '\u2600'}
          </button>
        </li>
        <li><button className="btn btn-ghost nav-admin-btn" onClick={(e) => { e.preventDefault(); onAdminClick() }} data-testid="nav-admin">管理后台</button></li>

        {user ? (
          <li className="nav-user-menu" ref={userMenuRef}>
            <button className="nav-user" onClick={() => setUserMenuOpen(!userMenuOpen)} data-testid="nav-user">
              <div className="nav-user-avatar">{getInitials(user.username)}</div>
              <span className="nav-user-name">{user.username}</span>
            </button>
            {userMenuOpen && (
              <div className="user-dropdown" style={{
                position: 'absolute', top: '100%', right: 0, marginTop: 8,
                background: 'var(--bg-primary)', border: '1px solid var(--glass-border)',
                borderRadius: 'var(--radius-md)', padding: 4, minWidth: 160, boxShadow: 'var(--shadow-lg)', zIndex: 50,
              }}>
                <button style={{ display: 'flex', width: '100%', gap: 8, padding: '8px 12px', border: 'none', background: 'none', fontSize: 13, color: 'var(--text-secondary)', cursor: 'pointer', borderRadius: 'var(--radius-sm)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-glass)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'none')}
                  onClick={() => { setUserMenuOpen(false); onProfileClick() }}>
                  个人中心
                </button>
                <button style={{ display: 'flex', width: '100%', gap: 8, padding: '8px 12px', border: 'none', background: 'none', fontSize: 13, color: 'var(--text-secondary)', cursor: 'pointer', borderRadius: 'var(--radius-sm)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-glass)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'none')}
                  onClick={() => { setUserMenuOpen(false); onAdminClick() }}>
                  我的会话
                </button>
                <div style={{ height: 1, background: 'var(--border-subtle)', margin: '4px 8px' }} />
                <button style={{ display: 'flex', width: '100%', gap: 8, padding: '8px 12px', border: 'none', background: 'none', fontSize: 13, color: '#ffffff', cursor: 'pointer', borderRadius: 'var(--radius-sm)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'rgba(255, 255, 255, 0.03)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'none')}
                  data-testid="nav-logout" onClick={() => { setUserMenuOpen(false); onLogout() }}>
                  退出登录
                </button>
              </div>
            )}
          </li>
        ) : (
          <li><button className="btn btn-ghost" onClick={(e) => { e.preventDefault(); onLoginClick() }} data-testid="nav-login">登录</button></li>
        )}
        <li><a href="#chat" className="btn btn-primary nav-cta">开始使用</a></li>
      </ul>
    </nav>
  )
}

// ============================================================
// Hero Section — Split layout with chat preview (Qumica style)
// ============================================================

// 纯静态几何色块背景（SVG 矢量，零依赖、零动画、零 glow）。
// 静态矢量不需要懒加载/降级门控，直接渲染即最稳方案。
import GeometricBackground from './components/GeometricBackground'

function HeroBackground() {
  return (
    <div className="hero-bg" aria-hidden="true">
      <GeometricBackground />
    </div>
  )
}

function HeroSection() {
  return (
    <section className="hero" id="hero">
      <HeroBackground />
      <div className="container">
        <div className="hero-content">
          {/* Left: Copy */}
          <div className="hero-left">
            <div className="hero-tag">
              <span className="hero-tag-dot"></span>
              智能客服工作台 v2.0
            </div>

            <h1 className="hero-title">
              AI 驱动的企业级<br />
              <span className="gradient-text">智能客服平台</span>
            </h1>

            <p className="hero-description">
              融合 LangGraph Agent、RAG 知识库、MCP 工具调用与多租户 RBAC，
              为客服团队打造全链路 AI 辅助决策系统。真实对接阿里云 API，开箱即用。
            </p>

            <div className="hero-actions">
              <button className="btn btn-primary" onClick={() => {
                // 浮窗按钮只监听 mousedown/mouseup 来区分拖拽与点击，
                // 直接 click() 不会触发开关，这里派发完整事件序列。
                const el = document.querySelector('.chat-toggle') as HTMLElement
                if (el) {
                  const rect = el.getBoundingClientRect()
                  const opts = {
                    bubbles: true,
                    cancelable: true,
                    clientX: rect.left + rect.width / 2,
                    clientY: rect.top + rect.height / 2,
                  }
                  el.dispatchEvent(new MouseEvent('mousedown', opts))
                  document.dispatchEvent(new MouseEvent('mouseup', opts))
                }
              }}>
                打开控制台
              </button>
              <button className="btn btn-secondary" onClick={() => {
                const el = document.getElementById('architecture')
                el?.scrollIntoView({ behavior: 'smooth' })
              }}>
                查看文档
              </button>
            </div>

            <div className="hero-metrics">
              <div className="hero-metric">
                <div className="hero-metric-value">108</div>
                <div className="hero-metric-label">REST 接口</div>
              </div>
              <div className="hero-metric">
                <div className="hero-metric-value">314</div>
                <div className="hero-metric-label">知识库分块</div>
              </div>
              <div className="hero-metric">
                <div className="hero-metric-value">15</div>
                <div className="hero-metric-label">管理模块</div>
              </div>
            </div>
          </div>

          {/* Right: Chat Preview */}
          <div className="hero-right">
            <div className="hero-chat-preview">
              <div className="hero-chat-header">
                <span className="hero-chat-status-dot"></span>
                <span className="hero-chat-status-text">AI 助手在线</span>
                <span className="hero-chat-status-detail">WebSocket 已连接</span>
              </div>

              <div className="hero-chat-bubbles">
                <div className="chat-bubble chat-bubble-ai">
                  您好！我是企业智能客服助手。我可以帮您查询云资源状态、创建工单或诊断问题。有什么需要帮助的吗？
                </div>
                <div className="chat-bubble chat-bubble-self">
                  帮我查一下生产环境的 ECS 实例状态
                </div>
                <div className="chat-bubble chat-bubble-ai">
                  正在通过阿里云 API 查询...
                  <div className="chat-result-card">
                    <div className="chat-result-card-title">ecs-web-server-prod</div>
                    <div className="chat-result-card-body">
                      状态: <span className="highlight">Running</span> | CPU: 34% | 内存: 56%
                    </div>
                    <div className="chat-result-card-meta">47.98.12.34 | cn-shenzhen</div>
                  </div>
                </div>
              </div>

              <div className="hero-chat-input">
                <span className="hero-chat-input-placeholder">输入消息...</span>
                <div className="hero-chat-input-actions">
                  <div className="hero-chat-input-icon">+</div>
                  <div className="hero-chat-input-send">&#9654;</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  )
}

// ============================================================
// Architecture Section — Glass cards
// ============================================================

interface ArchLayer {
  number: string
  name: string
  desc: string
}

const ARCH_LAYERS: ArchLayer[] = [
  { number: '01', name: '接入层', desc: 'HTTP 与 WebSocket 双通道，对话流走长连接推送，不必轮询。FastAPI 异步服务，APISIX 负责网关路由。' },
  { number: '02', name: '安全层', desc: '五角色权限与 JWT 鉴权打底，叠加输入检测和输出校验。越权、注入、话题越界都在入口拦下，不进业务链路。' },
  { number: '03', name: '编排层', desc: 'LangGraph 状态图编排对话，三类意图自动分流到 FAQ、技术排查、人工，节点顺序可按工作流定义重排。' },
  { number: '04', name: '能力层', desc: '检索、工具调用、三层记忆、质量评估四类能力彼此解耦，任何一类都能单独替换，不影响其余链路。' },
  { number: '05', name: '数据层', desc: '四类存储各司其职。PostgreSQL 存业务数据，Chroma 存语义向量，Redis 管会话与注册中心，MinIO 放上传文件。' },
]

function ArchitectureSection() {
  return (
    <section id="architecture" className="architecture">
      <div className="container" style={{ textAlign: 'center' }}>
        <p className="section-label reveal">System Architecture</p>
        <h2 className="section-title reveal">五层架构设计</h2>
        <p className="section-subtitle reveal">
          从接入到数据，每一层都经过精心设计，确保系统的可扩展性、安全性和可维护性。
        </p>
      </div>

      <div className="arch-layers">
        {ARCH_LAYERS.map((layer, i) => (
          <div key={layer.number} className="arch-layer reveal" style={{ transitionDelay: `${i * 80}ms` }}>
            <div className="arch-layer-num">{layer.number}</div>
            <div className="arch-layer-content">
              <div className="arch-layer-name">{layer.name}</div>
              <div className="arch-layer-desc">{layer.desc}</div>
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

// ============================================================
// Capabilities Section — Feature grid with colored icons
// ============================================================

interface CapItem {
  index: string
  title: string
  desc: string
  tech: string
}

const CAPABILITIES: CapItem[] = [
  { index: '01', title: '智能问答', desc: '常见问题直接答，设备故障走排查流程，每个结论都带原文出处和页码。', tech: 'LangGraph 状态图 + RAG 混合检索' },
  { index: '02', title: '知识运营', desc: '文档上传即解析，按标题层级切块，支持命中测试、重建索引与权重调整。', tech: 'Chroma + BM25 + RRF 融合 + BGE 重排' },
  { index: '03', title: '云资源查询', desc: '直接查生产环境的 ECS、RDS、SLB 和监控指标，不必在控制台之间来回切。', tech: 'MCP 协议 + 阿里云 OpenAPI' },
  { index: '04', title: '权限与隔离', desc: '五种角色各管一段，数据按租户隔离，越权请求在入口就被拒绝。', tech: 'RBAC + JWT + 租户级检索过滤' },
  { index: '05', title: '质量评估', desc: '离线检索指标与在线对话评分并行跑，幻觉单独检测并计入风险面板。', tech: 'LLM-as-Judge + 自定义指标集' },
  { index: '06', title: '人机协同', desc: 'AI 拿不准时转人工，坐席带着完整上下文接手，处理完可回到自动流程。', tech: 'HITL 中断恢复 + 坐席工作台' },
]

function CapabilitiesSection() {
  return (
    <section id="capabilities" className="capabilities">
      <div className="container" style={{ textAlign: 'center' }}>
        <p className="section-label reveal">Core Capabilities</p>
        <h2 className="section-title reveal">全方位 AI 能力矩阵</h2>
        <p className="section-subtitle reveal">
          六大核心能力覆盖企业客服全场景，从简单 FAQ 到复杂工单处理。
        </p>
      </div>

      <div className="capabilities-grid">
        {CAPABILITIES.map((cap, i) => (
          <div className="capability-card reveal" key={cap.title} style={{ transitionDelay: `${i * 60}ms` }}>
            <div className="capability-index">{cap.index}</div>
            <div className="capability-name">{cap.title}</div>
            <div className="capability-desc">{cap.desc}</div>
            <div className="capability-tech">{cap.tech}</div>
          </div>
        ))}
      </div>
    </section>
  )
}

// ============================================================
// Conversation Scenes — 三条真实路径
// ============================================================

interface Scene {
  index: string
  path: string
  label: string
  question: string
  action: string
  result: string
}

const SCENES: Scene[] = [
  {
    index: '01',
    path: 'FAQ',
    label: '直接命中',
    question: 'ThermoView T100 的测温范围是多少？',
    action: '命中常识问答库，不触发检索与推理',
    result: '−20℃ 至 500℃，约 2 秒返回',
  },
  {
    index: '02',
    path: 'RAG',
    label: '混合检索',
    question: '高低速报警怎么设置？',
    action: '向量与 BM25 双路召回，重排后取前三块注入',
    result: '三步操作说明 + 3 条原文引用',
  },
  {
    index: '03',
    path: 'HITL',
    label: '兜底转人工',
    question: 'XG-9000 冷却水报警怎么处理？',
    action: '检索未覆盖，判定超出知识边界',
    result: '带完整对话上下文转交坐席',
  },
]

function SceneSection() {
  return (
    <section id="scenes" className="scenes">
      <div className="container" style={{ textAlign: 'center' }}>
        <p className="section-label reveal">Conversation Paths</p>
        <h2 className="section-title reveal">同一个入口，三条不同的路</h2>
        <p className="section-subtitle reveal">
          系统先判断意图再决定走哪条链路，能答的直接答，答不了的转人工，每一步都留痕。
        </p>
      </div>

      <div className="scenes-grid">
        {SCENES.map((sc, i) => (
          <div className="scene-card reveal" key={sc.index} style={{ transitionDelay: `${i * 70}ms` }}>
            <div className="scene-head">
              <span className="scene-index">{sc.index}</span>
              <span className="scene-path">{sc.path}</span>
              <span className="scene-label">{sc.label}</span>
            </div>
            <div className="scene-question">{sc.question}</div>
            <div className="scene-row">
              <span className="scene-key">处理</span>
              <span className="scene-val">{sc.action}</span>
            </div>
            <div className="scene-row">
              <span className="scene-key">结果</span>
              <span className="scene-val">{sc.result}</span>
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

// ============================================================
// Console Modules — 十五个管理模块
// ============================================================

const MODULES = [
  { key: 'dashboard', name: '仪表盘', desc: 'KPI 与趋势' },
  { key: 'tickets', name: '工单看板', desc: '分派与流转' },
  { key: 'customers', name: '客户管理', desc: '画像与时间线' },
  { key: 'satisfaction', name: '满意度', desc: '评分与分布' },
  { key: 'notifications', name: '通知中心', desc: '规则与触达' },
  { key: 'sessions', name: '会话管理', desc: '实时与历史' },
  { key: 'agent', name: '人工坐席', desc: '接管与协作' },
  { key: 'knowledge', name: '知识库', desc: '分块与命中测试' },
  { key: 'health', name: 'Agent 监控', desc: '健康与熔断' },
  { key: 'workflow', name: '工作流', desc: 'DSL 编排' },
  { key: 'evaluation', name: '评估管理', desc: '数据集与运行' },
  { key: 'monitoring', name: '监控大屏', desc: '指标与告警' },
  { key: 'rbac', name: '权限管理', desc: '角色与租户' },
  { key: 'channels', name: '渠道管理', desc: '接入与配置' },
  { key: 'config', name: '配置中心', desc: '热更新参数' },
]

function ModulesSection({ onNavigate }: { onNavigate: (key: string) => void }) {
  return (
    <section id="modules" className="modules">
      <div className="container">
        <div className="modules-head">
          <div>
            <p className="section-label reveal">Console</p>
            <h2 className="section-title reveal">十五个管理模块</h2>
          </div>
          <p className="modules-note reveal">
            从工单流转到知识运营，从权限配置到质量评估，坐席和管理员在同一个控制台完成全部操作。
          </p>
        </div>

        <div className="modules-grid">
          {MODULES.map((m) => (
            <button
              type="button"
              className="module-cell"
              key={m.key}
              onClick={() => onNavigate(m.key)}
              title={`打开${m.name}`}
            >
              <span className="module-name">{m.name}</span>
              <span className="module-desc">{m.desc}</span>
              <span className="module-arrow">&#8599;</span>
            </button>
          ))}
        </div>
      </div>
    </section>
  )
}

// ============================================================
// Engineering — 可查证的工程指标
// ============================================================

const ENGINEERING = [
  { value: '68.6%', label: '单元测试覆盖率', note: 'pytest 并行执行，含检索与工作流回归用例' },
  { value: '108', label: 'REST 接口', note: 'OpenAPI 自动生成，只读接口全量通过' },
  { value: '五层', label: '安全纵深', note: '输入检测、编排护栏、Agent 约束、输出校验、审计' },
  { value: '4', label: '容器服务', note: 'app / PostgreSQL / Redis / 监控栈，Compose 一键启动' },
]

function EngineeringSection() {
  return (
    <section className="engineering">
      <div className="container" style={{ textAlign: 'center' }}>
        <p className="section-label reveal">Engineering</p>
        <h2 className="section-title reveal">工程实现</h2>
        <p className="section-subtitle reveal">
          以下数字都能在仓库里查证，不是估算值。
        </p>
      </div>

      <div className="engineering-grid">
        {ENGINEERING.map((e, i) => (
          <div className="engineering-cell reveal" key={e.label} style={{ transitionDelay: `${i * 70}ms` }}>
            <div className="engineering-value">{e.value}</div>
            <div className="engineering-label">{e.label}</div>
            <div className="engineering-note">{e.note}</div>
          </div>
        ))}
      </div>
    </section>
  )
}

// ============================================================
// Tech Details Accordion
// ============================================================

interface DetailItem {
  question: string
  answer: React.ReactNode
}

const DETAILS: DetailItem[] = [
  {
    question: '检索精度如何保障？',
    answer: <>采用 <code>向量语义检索 + BM25 关键词 + RRF 融合排序</code> 三路召回策略。Embedding 使用 bge-m3（本地 Ollama 部署，1024 维），文档按标题层级语义分块，保留章节路径用于溯源。</>,
  },
  {
    question: '记忆管理怎么做？',
    answer: <>三层架构：<code>滑窗短期记忆</code>（Redis 优先，不可用时回落进程内存）、<code>对话摘要压缩</code>（提炼前序关键信息）、<code>向量长期记忆</code>（PostgreSQL + Chroma 持久化）。三节点接入：entry → rag → reply。</>,
  },
  {
    question: '安全护栏有几层？',
    answer: <>五层纵深防御：<code>输入检测</code> → <code>编排护栏</code> → <code>Agent 约束</code> → <code>输出校验</code> → <code>审计告警</code>。</>,
  },
  {
    question: '支持哪些 LLM？',
    answer: <>默认本地 Ollama 运行 qwen2.5:7b，复杂任务可切 14B 级别模型；走 OpenAI 兼容协议，改一行配置即可换成百炼 Qwen-Plus。</>,
  },
]

function TechDetailsSection() {
  const [expandedIndex, setExpandedIndex] = useState<number | null>(0)

  return (
    <section id="details" className="tech-details">
      <div className="container" style={{ textAlign: 'center' }}>
        <p className="section-label reveal">Deep Dive</p>
        <h2 className="section-title reveal">技术细节</h2>
      </div>

      <div className="details-list">
        {DETAILS.map((item, i) => (
          <div className={`detail-item ${expandedIndex === i ? 'open' : ''}`} key={i}>
            <button
              className="detail-summary"
              onClick={() => setExpandedIndex(expandedIndex === i ? null : i)}
            >
              <span>{item.question}</span>
              <span className="detail-chevron">&#9660;</span>
            </button>
            {expandedIndex === i && (
              <div className="detail-body">{item.answer}</div>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}

// ============================================================
// CTA Section
// ============================================================

function CTASection() {
  return (
    <section id="chat" className="cta-section">
      <div className="container">
        <div className="cta-card reveal">
          <h2 className="cta-title">准备好升级你的客服体验了吗？</h2>
          <p className="cta-desc">
            从传统 FAQ 机器人到真正的企业级 AI 智能客服，只差一次对话的距离。
          </p>
          <div className="cta-buttons">
            <button className="btn btn-primary" onClick={() => {
              // 同首屏入口：浮窗只认 mousedown/mouseup，需派发完整事件序列
              const el = document.querySelector('.chat-toggle') as HTMLElement
              if (el) {
                const rect = el.getBoundingClientRect()
                const opts = {
                  bubbles: true,
                  cancelable: true,
                  clientX: rect.left + rect.width / 2,
                  clientY: rect.top + rect.height / 2,
                }
                el.dispatchEvent(new MouseEvent('mousedown', opts))
                document.dispatchEvent(new MouseEvent('mouseup', opts))
              }
            }}>
              开始对话
            </button>
            <button className="btn btn-secondary" onClick={() => {
              window.open('https://github.com/addhai/enterprise-agent', '_blank')
            }}>
              GitHub
            </button>
          </div>
        </div>
      </div>
    </section>
  )
}

// ============================================================
// Footer — Tech stack wall
// ============================================================

function Footer() {
  const techStack = ['Python / FastAPI', 'React 19 + TypeScript', 'LangGraph', 'Chroma + PostgreSQL', 'Docker Compose', '阿里云 API']

  return (
    <footer className="footer">
      <div className="container">
        <div className="footer-inner">
          <div className="footer-brand">
            <div className="footer-brand-logo">E</div>
            EnterpriseAI
          </div>
          <div className="footer-tech-stack">
            {techStack.map(t => (
              <span key={t} className="footer-tech-item">{t}</span>
            ))}
          </div>
          <div className="footer-copy">Enterprise Agent &copy; {new Date().getFullYear()}</div>
        </div>
      </div>
    </footer>
  )
}

// ============================================================
// Auth Modal — Glassmorphism
// ============================================================

function AuthModal({
  isOpen,
  onClose,
  onLoginSuccess,
}: {
  isOpen: boolean
  onClose: () => void
  onLoginSuccess: (user: User, token: string) => void
}) {
  const [activeTab, setActiveTab] = useState<'login' | 'register'>('login')
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  if (!isOpen) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)

    try {
      const endpoint = activeTab === 'login' ? '/api/v1/auth/login' : '/api/v1/auth/register'
      const body = activeTab === 'login' ? { username, password } : { username, email, password }

      const response = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })

      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new Error(data.detail || data.message || (activeTab === 'login' ? '登录失败' : '注册失败'))
      }

      const data = await response.json()
      const token = data.token || data.access_token || ''
      const returnedUser = data.user || {}
      const userData: User = {
        id: returnedUser.id || returnedUser.user_id || data.user_id || data.id || '',
        username: returnedUser.username || data.username || username,
        email: returnedUser.email || data.email || email,
        role: returnedUser.role || data.role || '',
      }

      localStorage.setItem('token', token)
      localStorage.setItem('user', JSON.stringify(userData))
      onLoginSuccess(userData, token)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请稍后重试')
    } finally {
      setLoading(false)
    }
  }

  const handleAdminLogin = async () => {
    setError('')
    setLoading(true)
    try {
      const response = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: 'admin', password: 'admin123' }),
      })
      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new Error(data.detail || data.message || '管理员登录失败')
      }
      const data = await response.json()
      const token = data.token || data.access_token || ''
      const returnedUser = data.user || {}
      const userData: User = {
        id: returnedUser.id || returnedUser.user_id || data.user_id || data.id || '',
        username: returnedUser.username || data.username || 'admin',
        email: returnedUser.email || data.email || '',
        role: returnedUser.role || data.role || '',
      }
      localStorage.setItem('token', token)
      localStorage.setItem('user', JSON.stringify(userData))
      onLoginSuccess(userData, token)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '管理员登录失败')
    } finally {
      setLoading(false)
    }
  }

  const handleDemoLogin = () => {
    const demoUser: User = { id: 'demo-user', username: 'demo' }
    const demoToken = 'demo-token'
    localStorage.setItem('token', demoToken)
    localStorage.setItem('user', JSON.stringify(demoUser))
    onLoginSuccess(demoUser, demoToken)
    onClose()
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} style={{ position: 'relative' }} data-testid="auth-modal">
        <button className="modal-close" onClick={onClose}>&times;</button>

        <h2 className="modal-title">{activeTab === 'login' ? '欢迎回来' : '创建账号'}</h2>
        <p className="modal-subtitle">{activeTab === 'login' ? '登录你的 Enterprise AI 账号' : '注册一个新账号开始使用'}</p>

        <div className="modal-tabs">
          <button className={`modal-tab ${activeTab === 'login' ? 'active' : ''}`} onClick={() => { setActiveTab('login'); setError('') }}>登录</button>
          <button className={`modal-tab ${activeTab === 'register' ? 'active' : ''}`} onClick={() => { setActiveTab('register'); setError('') }}>注册</button>
        </div>

        {error && <div style={{ padding: '10px 14px', borderRadius: 'var(--radius-sm)', background: 'rgba(255, 255, 255, 0.037)', border: '1px solid rgba(255, 255, 255, 0.093)', color: '#ffffff', fontSize: 13, marginBottom: 16 }}>{error}</div>}

        <form onSubmit={handleSubmit}>
          <div className="form-group">
            <label className="form-label">用户名</label>
            <input className="form-input" type="text" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="请输入用户名" required />
          </div>

          {activeTab === 'register' && (
            <div className="form-group">
              <label className="form-label">邮箱</label>
              <input className="form-input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="请输入邮箱" required />
            </div>
          )}

          <div className="form-group">
            <label className="form-label">密码</label>
            <input className="form-input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="请输入密码" required />
          </div>

          {activeTab === 'register' && (
            <div className="form-group">
              <label className="form-label">确认密码</label>
              <input className="form-input" type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} placeholder="请再次输入密码" required />
            </div>
          )}

          <button type="submit" className="form-submit" disabled={loading}>
            {loading ? '处理中...' : (activeTab === 'login' ? '登录' : '注册')}
          </button>
        </form>

        <div className="admin-quick-login">
          <p style={{ fontSize: 12, color: 'var(--text-muted)', margin: '0 0 8px' }}>快速入口：</p>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'center' }}>
            <button className="admin-quick-login-btn" onClick={handleAdminLogin} disabled={loading}>管理员登录</button>
            <button className="btn btn-ghost" style={{ fontSize: 12, padding: '6px 16px' }} onClick={handleDemoLogin} data-testid="demo-login">演示模式</button>
          </div>
        </div>
      </div>
    </div>
  )
}

// ============================================================
// Profile Modal
// ============================================================

function ProfileModal({
  isOpen,
  onClose,
  user,
  onLogout,
}: {
  isOpen: boolean
  onClose: () => void
  user: User | null
  onLogout: () => void
}) {
  const getInitials = (name: string) => name.charAt(0).toUpperCase()

  const [stats, setStats] = useState<{ totalSessions: number | null; monthlyConversations: number | null; avgTurns: number | null }>({ totalSessions: null, monthlyConversations: null, avgTurns: null })
  const [statsLoading, setStatsLoading] = useState(false)

  useEffect(() => {
    if (!isOpen || !user) return
    const token = localStorage.getItem('token')
    if (!token) return

    setStatsLoading(true)
    fetch('/api/v1/dashboard/kpi', { headers: { Authorization: `Bearer ${token}` } })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        const sessions = data?.sessions
        if (sessions) {
          setStats({
            totalSessions: typeof sessions.total === 'number' ? sessions.total : 0,
            monthlyConversations: typeof sessions.active_today === 'number' ? sessions.active_today : 0,
            avgTurns: typeof sessions.avg_turns === 'number' ? sessions.avg_turns : 0,
          })
        } else {
          setStats({ totalSessions: 0, monthlyConversations: 0, avgTurns: 0 })
        }
      })
      .catch(() => setStats({ totalSessions: 0, monthlyConversations: 0, avgTurns: 0 }))
      .finally(() => setStatsLoading(false))
  }, [isOpen, user])

  const formatStat = (v: number | null): string => {
    if (v === null) return '--'
    if (!Number.isInteger(v)) return v.toFixed(2)
    return String(v)
  }

  if (!isOpen || !user) return null

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal profile-modal" onClick={(e) => e.stopPropagation()} style={{ position: 'relative', maxHeight: '80vh', overflowY: 'auto' }}>
        <button className="modal-close" onClick={onClose}>&times;</button>

        <p className="section-label" style={{ textAlign: 'left' }}>Profile</p>
        <h2 className="modal-title" style={{ textAlign: 'left' }}>个人中心</h2>

        <div className="profile-header">
          <div className="profile-avatar">{getInitials(user.username)}</div>
          <div className="profile-info">
            <div className="profile-name">{user.username}</div>
            <div className="profile-role">{user.email || '未设置邮箱'}</div>
          </div>
        </div>

        <div className="profile-stats">
          <div className="profile-stat">
            <div className="profile-stat-value">{statsLoading ? '...' : formatStat(stats.totalSessions)}</div>
            <div className="profile-stat-label">会话总数</div>
          </div>
          <div className="profile-stat">
            <div className="profile-stat-value">{statsLoading ? '...' : formatStat(stats.monthlyConversations)}</div>
            <div className="profile-stat-label">今日对话</div>
          </div>
          <div className="profile-stat">
            <div className="profile-stat-value">{statsLoading ? '...' : formatStat(stats.avgTurns)}</div>
            <div className="profile-stat-label">平均轮次</div>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {[
            { label: '用户 ID', value: user.id },
            { label: '用户名', value: user.username },
            { label: '邮箱', value: user.email || '未设置' },
            { label: '角色', value: user.role || '默认角色' },
          ].map(row => (
            <div key={row.label} style={{ display: 'flex', justifyContent: 'space-between', padding: '8px 0', borderBottom: '1px solid var(--border-subtle)', fontSize: 13 }}>
              <span style={{ color: 'var(--text-secondary)' }}>{row.label}</span>
              <span style={{ color: 'var(--text-primary)', fontFamily: 'var(--mono)', fontSize: 12 }}>{row.value}</span>
            </div>
          ))}
        </div>

        <button className="btn btn-ghost" style={{ marginTop: 24, width: '100%', justifyContent: 'center', color: '#ffffff', borderColor: 'rgba(255, 255, 255, 0.093)' }}
          onClick={() => { onClose(); onLogout() }}>
          退出登录
        </button>
      </div>
    </div>
  )
}

// ============================================================
// Chat Widget — Floating (preserving ALL logic, updating class names)
// ============================================================

interface ChatCitation {
  title: string
  content: string
  score: number
  source: string
  doc_id?: string
  kb_id?: string
  // PDF 语料 chunk 的物理页码（1 起），md 等非 PDF 来源为 null/undefined
  page?: number | null
  // 6.4 章节面包屑，outline 切块时写入，形如「1. 概述 / 2.1 认证方式」；
  // 老索引块与无章节语料为 null/undefined，前端不占位
  chapter_path?: string | null
  // P2-14 分数来源：retrieval 为正常检索，tail_backfill 为尾部补检的排名占位伪分
  score_source?: string
  // 真实绝对向量相似度；补检块无此戳，为 null/undefined
  vector_similarity?: number | null
}

interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  timestamp: number
  image?: string
  audio?: string
  suggestHuman?: boolean
  citations?: ChatCitation[]
}

interface ChatSession {
  session_id: string
  last_message: string
  updated_at: string
  message_count: number
}

const WS_URL = '/ws/chat'

const QUICK_QUESTIONS = [
  { icon: '', text: '如何重置密码？' },
  { icon: '', text: '定价方案是什么？' },
  { icon: '', text: '如何联系人工客服？' },
  { icon: '', text: '查看系统架构' },
]

function FloatingChatWidget({ user, token, onLoginClick }: { user: User | null; token: string | null; onLoginClick: () => void }) {
  const [isOpen, setIsOpen] = useState(false)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [input, setInput] = useState('')
  // 匿名引导登录（产品方向 B）：未登录用户的业务动作被后端 need_login 挡回后置真，
  // 输入区上方显示登录引导条；登录拿到 token 后自动清除。
  const [authBlocked, setAuthBlocked] = useState(false)
  const [connected, setConnected] = useState(false)
  const [connecting, setConnecting] = useState(true)
  const [isTyping, setIsTyping] = useState(false)
  const [sessionId, setSessionId] = useState('')
  const [imagePreview, setImagePreview] = useState<string | null>(null)
  const [audioPreview, setAudioPreview] = useState<string | null>(null)
  const [isRecording, setIsRecording] = useState(false)
  const [humanEscalated, setHumanEscalated] = useState(false)
  const [userId, setUserId] = useState('')
  const [showSessionList, setShowSessionList] = useState(false)
  const [sessions, setSessions] = useState<ChatSession[]>([])
  const [sessionsLoading, setSessionsLoading] = useState(false)

  // 浮动窗位置：可拖拽，持久化到 localStorage
  const [widgetPos, setWidgetPos] = useState<{ x: number; y: number } | null>(() => {
    try {
      const saved = localStorage.getItem('chat_widget_pos')
      if (saved) {
        const p = JSON.parse(saved)
        if (typeof p?.x === 'number' && typeof p?.y === 'number') return p
      }
    } catch {}
    return null
  })

  const wsRef = useRef<WebSocket | null>(null)
  // 标记下一条 need_login 是否由 onopen 的自动 resume 触发。
  // 自动 resume 引发的拒绝要静默（只置引导态），用户尚未主动发问，不该弹消息。
  const autoResumeRef = useRef(false)
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioChunksRef = useRef<Blob[]>([])

  useEffect(() => {
    if (user) { setUserId(user.id) } else {
      let uid = localStorage.getItem('user_id')
      if (!uid) { uid = 'user_' + Math.random().toString(36).substring(2, 15); localStorage.setItem('user_id', uid) }
      setUserId(uid)
    }
    const sid = localStorage.getItem('session_id') || ''
    if (sid) setSessionId(sid)
  }, [user])

  useEffect(() => { messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, isTyping])

  // 登录拿到 token 后解除匿名拦截态；登出回到匿名态时重新置位
  useEffect(() => { setAuthBlocked(!token) }, [token])

  useEffect(() => {
    if (!userId) return
    // 已登录则把 JWT 拼到 WS URL（浏览器 WebSocket 无法设 Authorization 头，用 query 最稳）；
    // 后端 /ws/chat 会解码 token 派生真实租户，未带 token 则按连接隔离租户。
    const wsUrl = token ? `${WS_URL}?token=${encodeURIComponent(token)}` : WS_URL
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.onopen = () => {
      setConnected(true); setConnecting(false); inputRef.current?.focus()
      const savedSessionId = localStorage.getItem('session_id')
      if (savedSessionId) {
        autoResumeRef.current = true
        ws.send(JSON.stringify({ type: 'resume_session', session_id: savedSessionId, user_id: userId, token: token || undefined }))
      }
    }

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.type === 'session_ready') { setSessionId(data.session_id); localStorage.setItem('session_id', data.session_id) }
        else if (data.type === 'typing_indicator') { setIsTyping(data.is_typing || false) }
        else if (data.type === 'streaming_chunk') {
          if (data.delta && !data.done) {
            setMessages(prev => {
              const last = prev[prev.length - 1]
              if (last && last.role === 'assistant') {
                const newContent = last.content + data.delta
                const shouldShowButton = data.suggest_human || newContent.includes('点击下方按钮转接人工客服') || newContent.includes('转接人工客服')
                const updated = [...prev]
                updated[updated.length - 1] = { ...last, content: newContent, suggestHuman: shouldShowButton ? true : last.suggestHuman }
                return updated
              }
              return [...prev, { id: crypto.randomUUID(), role: 'assistant', content: data.delta, timestamp: Date.now() }]
            })
          } else if (data.done) {
            if (data.suggest_human) {
              setMessages(prev => { const updated = [...prev]; const lastIdx = updated.length - 1; if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') updated[lastIdx] = { ...updated[lastIdx], suggestHuman: true }; return updated })
            }
            // 把本回答引用的知识片段挂到末尾这条 AI 消息上（供「引用知识片段」气泡展示）
            if (data.citations && data.citations.length) {
              setMessages(prev => { const updated = [...prev]; const lastIdx = updated.length - 1; if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') updated[lastIdx] = { ...updated[lastIdx], citations: data.citations }; return updated })
            }
          }
        } else if (data.type === 'transfer_notice') { if (!humanEscalated) setHumanEscalated(true); setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: '正在为您转接人工客服...', timestamp: Date.now() }]); setIsTyping(false) }
        else if (data.type === 'handoff_context') { setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: '转接上下文已记录', timestamp: Date.now() }]); setIsTyping(false) }
        else if (data.type === 'message_received') { setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: '消息已发送给人工客服', timestamp: Date.now() }]) }
        else if (data.type === 'need_login') {
          // 后端身份守卫：匿名动作被挡。自动 resume 引发的静默处理，
          // 用户主动发问/转人工引发的推一条可见引导。
          setAuthBlocked(true); setIsTyping(false)
          if (!autoResumeRef.current) {
            setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: data.message || '请先登录后再向知识库提问', timestamp: Date.now() }])
          }
          autoResumeRef.current = false
        }
        else if (data.type === 'info') { setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: data.text || '', timestamp: Date.now() }]); setIsTyping(false) }
        else if (data.type === 'error') { setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: data.error_message || '发生错误', timestamp: Date.now() }]); setIsTyping(false) }
      } catch { /* ignore */ }
    }

    ws.onclose = () => { setConnected(false); setConnecting(false) }
    ws.onerror = () => { setConnecting(false); setConnected(false); setMessages([]) }
    return () => ws.close()
  }, [userId, token])

  const fetchSessions = async () => {
    if (!user || !token) return
    setSessionsLoading(true)
    try {
      const response = await fetch('/api/v1/sessions', { headers: { Authorization: `Bearer ${token}` } })
      if (response.ok) { const data = await response.json(); setSessions(data.sessions || data || []) }
    } catch { setSessions([]) } finally { setSessionsLoading(false) }
  }

  const loadSession = async (sid: string) => {
    if (!token) return
    try {
      const response = await fetch(`/api/v1/sessions/${sid}`, { headers: { Authorization: `Bearer ${token}` } })
      if (response.ok) {
        const data = await response.json()
        const msgs: ChatMessage[] = (data.messages || []).map((m: any, idx: number) => ({
          id: String(idx), role: m.role as 'user' | 'assistant' | 'system',
          content: m.content, timestamp: new Date(m.timestamp).getTime(),
          citations: m.metadata?.citations || undefined,
        }))
        setMessages(msgs); setSessionId(sid); localStorage.setItem('session_id', sid)
      }
    } catch { /* ignore */ }
    setShowSessionList(false)
  }

  const createNewSession = () => {
    setMessages([]); setSessionId(''); localStorage.removeItem('session_id'); setHumanEscalated(false); setShowSessionList(false)
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'new_session', user_id: userId, token: token || undefined }))
    }
  }

  const sendMessage = () => {
    const text = input.trim()
    if ((!text && !imagePreview && !audioPreview) || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return
    // 匿名乐观拦截：未登录不向服务端发问答，直接在本地给出登录引导
    if (!token) {
      setAuthBlocked(true); setInput('')
      setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: '当前为匿名会话，请登录后再向知识库提问', timestamp: Date.now() }])
      return
    }
    setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'user', content: text || (imagePreview ? '[图片]' : '[语音]'), timestamp: Date.now(), image: imagePreview || undefined, audio: audioPreview || undefined }])
    wsRef.current.send(JSON.stringify({ type: 'chat_message', message: text || '[图片消息]', session_id: sessionId, user_id: userId, token: token || undefined, image_base64: imagePreview, audio_base64: audioPreview }))
    setInput(''); setImagePreview(null); setAudioPreview(null); setIsTyping(true); inputRef.current?.focus()
  }

  const handleKeyDown = (e: React.KeyboardEvent) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage() } }

  const handleHumanEscalate = (_msgId: string) => {
    if (humanEscalated || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return
    if (!token) { setAuthBlocked(true); return }
    setHumanEscalated(true)
    wsRef.current.send(JSON.stringify({ type: 'human_escalation', session_id: sessionId, user_id: userId, reason: 'user_requested' }))
    setMessages(prev => [...prev, { id: crypto.randomUUID(), role: 'system', content: '正在为您转接人工客服...', timestamp: Date.now() }])
  }

  const handleQuickQuestion = (text: string) => { setInput(text); setTimeout(() => sendMessage(), 100) }

  // 浮窗几何常量（按钮 + 面板以同一点为锚点）
  const PANEL_W = 380
  const PANEL_H_MAX = 520
  const BUTTON_SIZE = 56
  const PANEL_GAP = 12
  const EDGE_SAFETY = 16

  // 根据目标位置算「按钮留在视口内、面板不会越界」的最小/最大允许坐标
  // 同时返回面板该朝哪个方向展开（panelAbove / isRightSide）
  const computeSafeBounds = (p: { x: number, y: number }, vw: number, vh: number) => {
    const isRightSide = p.x > vw / 2
    const spaceAbove = p.y
    const spaceBelow = vh - p.y - BUTTON_SIZE
    // 面板优先展开在上方，但前提是上方真的能塞下 520px 面板
    const panelAbove = spaceAbove >= PANEL_H_MAX + PANEL_GAP + EDGE_SAFETY && spaceAbove >= spaceBelow
    // 横向：按钮在右半 → 面板右对齐，按钮最左 PANEL_W - BUTTON_SIZE；按钮在左半 → 面板左对齐，按钮最右 vw - PANEL_W
    const minX = isRightSide ? PANEL_W - BUTTON_SIZE : 0
    const maxX = isRightSide ? vw - BUTTON_SIZE : vw - PANEL_W
    // 纵向：面板在上 → 按钮最上 PANEL_H_MAX + GAP；面板在下 → 按钮最下 vh - PANEL_H_MAX - GAP - BUTTON_SIZE
    const minY = panelAbove ? PANEL_H_MAX + PANEL_GAP + EDGE_SAFETY : 0
    const maxY = panelAbove ? vh - BUTTON_SIZE : vh - PANEL_H_MAX - PANEL_GAP - EDGE_SAFETY - BUTTON_SIZE
    return {
      isRightSide,
      panelAbove,
      minX: Math.max(0, minX),
      maxX: Math.max(BUTTON_SIZE, maxX),
      minY: Math.max(0, minY),
      maxY: Math.max(BUTTON_SIZE, maxY),
    }
  }

  // 拖拽手柄：mousedown 启动拖动，位移 > 3px 视为拖动（否则视为点击）
  // toggleOnClick: true 用于按钮（点击展开/收起），false 用于面板头部（已开，不再切换）
  const handleDragStart = (e: React.MouseEvent, toggleOnClick: boolean = true) => {
    e.preventDefault()
    const startX = e.clientX
    const startY = e.clientY
    const defaultX = Math.max(24, window.innerWidth - 80)
    const defaultY = Math.max(24, window.innerHeight - 80)
    const orig = widgetPos ?? { x: defaultX, y: defaultY }
    let moved = false

    const onMove = (ev: MouseEvent) => {
      const dx = ev.clientX - startX
      const dy = ev.clientY - startY
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
        moved = true
        const target = { x: orig.x + dx, y: orig.y + dy }
        const bounds = computeSafeBounds(target, window.innerWidth, window.innerHeight)
        const newX = Math.max(bounds.minX, Math.min(bounds.maxX, target.x))
        const newY = Math.max(bounds.minY, Math.min(bounds.maxY, target.y))
        setWidgetPos({ x: newX, y: newY })
      }
    }
    const onUp = () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      if (moved) {
        setWidgetPos(prev => {
          if (prev) localStorage.setItem('chat_widget_pos', JSON.stringify(prev))
          return prev
        })
      } else if (toggleOnClick) {
        setIsOpen(prev => !prev)
      }
    }
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }

  const handleImageChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; if (!file) return
    const reader = new FileReader()
    reader.onload = (ev) => setImagePreview(ev.target?.result as string)
    reader.readAsDataURL(file)
  }

  const removeImage = () => { setImagePreview(null); if (fileInputRef.current) fileInputRef.current.value = '' }

  const toggleRecording = async () => {
    if (isRecording) { mediaRecorderRef.current?.stop(); setIsRecording(false); return }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const mr = new MediaRecorder(stream)
      mediaRecorderRef.current = mr; audioChunksRef.current = []
      mr.ondataavailable = (e) => audioChunksRef.current.push(e.data)
      mr.onstop = () => {
        const blob = new Blob(audioChunksRef.current, { type: 'audio/webm' })
        const reader = new FileReader()
        reader.onloadend = () => setAudioPreview(reader.result as string)
        reader.readAsDataURL(blob); stream.getTracks().forEach(t => t.stop())
      }
      mr.start(); setIsRecording(true)
    } catch { alert('无法访问麦克风') }
  }

  const formatTime = (ts: number) => new Date(ts).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })

  const BotIcon = ({ color = 'var(--brand-teal)', style }: { color?: string; style?: React.CSSProperties }) => (
    <svg viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" width="20" height="20" style={style}>
      <rect x="3" y="7" width="18" height="13" rx="3" /><circle cx="9" cy="13" r="1.5" fill={color} stroke="none" /><circle cx="15" cy="13" r="1.5" fill={color} stroke="none" />
      <path d="M12 2v3" stroke={color} strokeWidth="1.5" /><path d="M8 5h8" stroke={color} strokeWidth="1.5" /><path d="M7 18h10" stroke={color} strokeWidth="1.5" opacity="0.5" />
    </svg>
  )

  const handleToggleSessionList = () => { if (!showSessionList && user) fetchSessions(); setShowSessionList(!showSessionList) }

  const defaultX = Math.max(24, window.innerWidth - 80)
  const defaultY = Math.max(24, window.innerHeight - 80)
  const pos = widgetPos ?? { x: defaultX, y: defaultY }

  // 渲染时再用一次 clamp，兜底历史 localStorage 里的死角位置
  const bounds = computeSafeBounds(pos, window.innerWidth, window.innerHeight)
  const safePos = {
    x: Math.max(bounds.minX, Math.min(bounds.maxX, pos.x)),
    y: Math.max(bounds.minY, Math.min(bounds.maxY, pos.y)),
  }

  // 挂载时校正 localStorage 里的旧位置（之前没有边界约束）
  useEffect(() => {
    if (widgetPos) {
      const b = computeSafeBounds(widgetPos, window.innerWidth, window.innerHeight)
      const clamped = {
        x: Math.max(b.minX, Math.min(b.maxX, widgetPos.x)),
        y: Math.max(b.minY, Math.min(b.maxY, widgetPos.y)),
      }
      if (clamped.x !== widgetPos.x || clamped.y !== widgetPos.y) {
        setWidgetPos(clamped)
        localStorage.setItem('chat_widget_pos', JSON.stringify(clamped))
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <>
      <div
        className="chat-widget-container"
        style={{
          position: 'fixed',
          left: 0,
          top: 0,
          width: BUTTON_SIZE,
          height: BUTTON_SIZE,
          transform: `translate3d(${safePos.x}px, ${safePos.y}px, 0)`,
          zIndex: 90,
          pointerEvents: 'none',
        }}
      >
        <button data-testid="chat-toggle"
          className="chat-toggle"
          style={{ pointerEvents: 'auto', cursor: 'grab' }}
          onMouseDown={(e) => handleDragStart(e, true)}
          title="拖动移动 · 点击展开"
        >
          {isOpen ? (
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
          ) : (
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
          )}
        </button>

        {isOpen && (
          <div
            data-testid="chat-panel"
            className="chat-widget"
            style={{
              position: 'absolute',
              right: bounds.isRightSide ? 0 : 'auto',
              left: bounds.isRightSide ? 'auto' : 0,
              top: bounds.panelAbove ? 'auto' : `${BUTTON_SIZE + PANEL_GAP}px`,
              bottom: bounds.panelAbove ? `${BUTTON_SIZE + PANEL_GAP}px` : 'auto',
              pointerEvents: 'auto',
            }}
          >
            <div className="chat-panel">
              <div
                className="chat-panel-header"
                onMouseDown={(e) => handleDragStart(e, false)}
                style={{ cursor: 'grab' }}
              >
                <div className="chat-panel-title">
                  {user && (
                    <button className="chat-panel-action-btn" onClick={handleToggleSessionList} onMouseDown={(e) => e.stopPropagation()} title="会话列表" style={{ marginRight: 4 }}>&#9776;</button>
                  )}
                  <BotIcon />
                  <span style={{ marginLeft: 8 }}>智能客服</span>
                </div>
                <div className="chat-panel-actions">
                  <span className={`hero-chat-status-dot ${connected ? '' : 'chat-panel-status-disconnected'} ${connecting ? 'chat-panel-status-connecting' : ''}`}></span>
                  <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{connecting ? '连接中' : connected ? '已连接' : '离线'}</span>
                  <button className="chat-panel-action-btn" onClick={() => setIsOpen(false)} onMouseDown={(e) => e.stopPropagation()} title="关闭">&times;</button>
                </div>
              </div>

            {showSessionList && user && (
              <div className="chat-session-sidebar">
                <div style={{ padding: '10px 12px', borderBottom: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 12, fontWeight: 600 }}>我的会话</span>
                  <button className="dash-btn dash-btn-sm" onClick={createNewSession}>+ 新会话</button>
                </div>
                <div className="chat-session-list">
                  {sessionsLoading && <div style={{ padding: 16, textAlign: 'center', color: 'var(--text-muted)', fontSize: 12 }}>加载中...</div>}
                  {!sessionsLoading && sessions.length === 0 && <div style={{ padding: 16, textAlign: 'center', color: 'var(--text-muted)', fontSize: 12 }}>暂无会话</div>}
                  {!sessionsLoading && sessions.map(s => (
                    <div key={s.session_id} className={`chat-session-item ${s.session_id === sessionId ? 'active' : ''}`} onClick={() => loadSession(s.session_id)}>
                      {s.last_message || '新会话'}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="chat-messages">
              {messages.length === 0 && !connecting && (
                <div style={{ padding: 24, textAlign: 'center' }}>
                  <p style={{ color: 'var(--text-secondary)', fontSize: 13, marginBottom: 12 }}>你好！我是 Enterprise AI 智能客服助手。</p>
                  <div className="chat-quick-questions">
                    {QUICK_QUESTIONS.map((q, i) => (
                      <button key={i} className="chat-quick-q" onClick={() => handleQuickQuestion(q.text)}>{q.text}</button>
                    ))}
                  </div>
                </div>
              )}

              {messages.map(msg => (
                <div key={msg.id} className={`chat-msg ${msg.role}`}>
                  {msg.role === 'assistant' && <BotIcon style={{ marginRight: 8, flexShrink: 0, opacity: 0.6 }} />}
                  <div className={msg.role === 'system' ? 'chat-msg system' : msg.role === 'user' ? 'chat-msg user' : 'chat-msg ai'}>
                    {msg.image && <img src={msg.image} alt="" style={{ maxWidth: 200, borderRadius: 8, marginTop: 6 }} />}
                    {msg.audio && <audio controls src={msg.audio} style={{ width: 200, height: 28, marginTop: 6 }} />}
                    {msg.content && <span>{msg.content}</span>}
                    {msg.role === 'assistant' && msg.suggestHuman && (
                      <button className="badge badge-purple" style={{ marginTop: 8, cursor: 'pointer', border: 'none', padding: '6px 14px' }}
                        onClick={() => handleHumanEscalate(msg.id)} disabled={humanEscalated}>
                        {humanEscalated ? '已申请转接' : '转接人工客服'}
                      </button>
                    )}
                    {/* 引用知识片段：对标阿里云智能客服，坐席/用户可展开看本回答基于哪些知识 */}
                    {msg.role === 'assistant' && msg.citations && msg.citations.length > 0 && (
                      <details className="chat-citations">
                        <summary className="chat-citations-summary">引用知识片段 {msg.citations.length}</summary>
                        <div className="chat-citations-list">
                          {msg.citations.map((c, i) => (
                            <div key={i} className="chat-citation-item">
                              <div className="chat-citation-head">
                                <span className="chat-citation-title">{c.title || '未知文档'}</span>
                                {typeof c.page === 'number' && c.page > 0 && (
                                  <span className="chat-citation-page">第 {c.page} 页</span>
                                )}
                                {c.score_source === 'tail_backfill' ? (
                                  <span
                                    className="chat-citation-score chat-citation-score-backfill"
                                    title="该片段由安全网补检召回，数值为排名占位而非真实相似度"
                                  >
                                    补检参考
                                  </span>
                                ) : (
                                  <span className="chat-citation-score">
                                    匹配度 {(c.vector_similarity ?? c.score ?? 0).toFixed(3)}
                                  </span>
                                )}
                              </div>
                              {c.chapter_path && (
                                <div className="chat-citation-chapter" title={c.chapter_path}>
                                  {c.chapter_path}
                                </div>
                              )}
                              {c.content && <div className="chat-citation-content">{c.content}</div>}
                            </div>
                          ))}
                        </div>
                      </details>
                    )}
                    <span style={{ display: 'block', fontSize: 10, color: 'var(--text-dim)', marginTop: 4 }}>{formatTime(msg.timestamp)}</span>
                  </div>
                </div>
              ))}

              {isTyping && (
                <div className="chat-msg ai">
                  <BotIcon style={{ marginRight: 8, flexShrink: 0, opacity: 0.6 }} />
                  <div className="chat-msg-thinking">
                    <span className="chat-thinking-dot"></span>
                    <span className="chat-thinking-dot"></span>
                    <span className="chat-thinking-dot"></span>
                  </div>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>

            {imagePreview && (
              <div style={{ padding: '8px 12px', borderTop: '1px solid var(--border-subtle)', display: 'flex', alignItems: 'center', gap: 8 }}>
                <img src={imagePreview} alt="" style={{ height: 40, borderRadius: 6 }} />
                <button className="chat-panel-action-btn" onClick={removeImage}>&times;</button>
              </div>
            )}

            {authBlocked && !token && (
              <div className="chat-login-gate" data-testid="chat-login-gate">
                <span className="chat-login-gate-text">登录后即可向设备知识库提问</span>
                <button className="chat-login-gate-btn" data-testid="chat-login-btn" onClick={onLoginClick}>去登录</button>
              </div>
            )}

            <div className="chat-input-area">
              <div className="chat-input-row">
                <input ref={inputRef} className="chat-input" data-testid="chat-input" type="text" value={input} onChange={e => setInput(e.target.value)} onKeyDown={handleKeyDown} placeholder="输入消息..." disabled={!connected} />
                <button className="chat-send-btn" data-testid="chat-send-btn" onClick={sendMessage} disabled={!input.trim() && !imagePreview && !audioPreview || !connected}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M22 2L11 13" /><path d="M22 2L15 22L11 13L2 9L22 2Z" /></svg>
                </button>
              </div>
              <div className="chat-input-tools">
                <button className="chat-tool-btn" onClick={() => fileInputRef.current?.click()} title="发送图片">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>
                </button>
                <input ref={fileInputRef} type="file" accept="image/*" onChange={handleImageChange} style={{ display: 'none' }} />
                <button className={`chat-tool-btn ${isRecording ? 'badge-danger' : ''}`} onClick={toggleRecording} title={isRecording ? '停止录音' : '语音输入'}>
                  {isRecording ? '\u25A0\u25A0' : '\uD83C\uDFA4'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
      </div>
    </>
  )
}

// ============================================================
// Main App
// ============================================================

function App() {
  const [authModalOpen, setAuthModalOpen] = useState(false)
  const [profileModalOpen, setProfileModalOpen] = useState(false)
  const [user, setUser] = useState<User | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [route, setRoute] = useState<string>(() => {
    if (typeof window === 'undefined') return '/'
    const h = window.location.hash.slice(1)
    return h || '/'
  })

  // 默认浅色（白底黑字）。旧版本会把 dark 写进 localStorage，
  // 这里用一次性标记做迁移，之后仍尊重用户手动切换的结果。
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    if (!localStorage.getItem('theme_scheme_v3')) {
      localStorage.setItem('theme_scheme_v3', '1')
      return 'light'
    }
    return (localStorage.getItem('theme') as 'light' | 'dark') || 'light'
  })

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
    localStorage.setItem('theme', theme)
  }, [theme])

  const toggleTheme = () => setTheme(prev => (prev === 'light' ? 'dark' : 'light'))

  useEffect(() => {
    const savedToken = localStorage.getItem('token')
    const savedUser = localStorage.getItem('user')
    if (savedToken && savedUser) {
      try { setUser(JSON.parse(savedUser)); setToken(savedToken) } catch { localStorage.removeItem('token'); localStorage.removeItem('user') }
    }
  }, [])

  // Hash 路由：监听 #/admin 切换
  useEffect(() => {
    const onHash = () => {
      const h = window.location.hash.slice(1)
      setRoute(h || '/')
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const navigateTo = (path: string) => {
    window.location.hash = '#' + path
  }

  const handleLoginSuccess = (u: User, t: string) => { setUser(u); setToken(t) }
  const handleLogout = () => { setUser(null); setToken(null); localStorage.removeItem('token'); localStorage.removeItem('user') }
  const handleBackToHome = () => navigateTo('/')

  // Scroll reveal observer
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => entries.forEach(entry => { if (entry.isIntersecting) { entry.target.classList.add('visible'); observer.unobserve(entry.target) } }),
      { threshold: 0.1, rootMargin: '0px 0px -40px 0px' }
    )
    document.querySelectorAll('.reveal').forEach(el => observer.observe(el))
    return () => observer.disconnect()
  }, [route])

  // 管理后台路由：独立全屏页面（支持 #/admin 和 #/admin/<tab> 子路由）
  if (route === '/admin' || route.startsWith('/admin/')) {
    return (
      <ThemeContext.Provider value={{ theme, toggleTheme }}>
        <AdminDashboard
          user={user}
          token={token}
          onLoginClick={() => setAuthModalOpen(true)}
          onBack={handleBackToHome}
        />
        <AuthModal isOpen={authModalOpen} onClose={() => setAuthModalOpen(false)} onLoginSuccess={handleLoginSuccess} />
      </ThemeContext.Provider>
    )
  }

  return (
    <ThemeContext.Provider value={{ theme, toggleTheme }}>
      <div className="landing-page">
        <Navigation onAdminClick={() => navigateTo('/admin')} user={user} onLoginClick={() => setAuthModalOpen(true)} onLogout={handleLogout} onProfileClick={() => setProfileModalOpen(true)} />
        <HeroSection />
        <SceneSection />
        <CapabilitiesSection />
        <ModulesSection onNavigate={(key) => navigateTo('/admin/' + key)} />
        <ArchitectureSection />
        <EngineeringSection />
        <TechDetailsSection />
        <CTASection />
        <Footer />
        <FloatingChatWidget user={user} token={token} onLoginClick={() => setAuthModalOpen(true)} />
        <AuthModal isOpen={authModalOpen} onClose={() => setAuthModalOpen(false)} onLoginSuccess={handleLoginSuccess} />
        <ProfileModal isOpen={profileModalOpen} onClose={() => setProfileModalOpen(false)} user={user} onLogout={() => { setProfileModalOpen(false); handleLogout() }} />
      </div>
    </ThemeContext.Provider>
  )
}

export default App
