import { useEffect, useState } from 'react'
import { fetchJson, formatDate, formatDuration } from './api'
import { StatCard } from './StatCard'
import { EmptyState, IconActivity, IconClock, IconInbox } from './ui'
import type { DashboardKpi, RealtimeActivity } from './types'

export function DashboardTab({ token }: { token: string }) {
  const [kpi, setKpi] = useState<DashboardKpi | null>(null)
  const [realtime, setRealtime] = useState<RealtimeActivity | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    Promise.all([
      fetchJson('/dashboard/kpi', token),
      fetchJson('/dashboard/realtime', token),
    ])
      .then(([k, r]) => {
        if (cancelled) return
        setKpi(k as DashboardKpi)
        setRealtime(r as RealtimeActivity)
      })
      .catch(err => { if (!cancelled) setError(err instanceof Error ? err.message : '加载失败') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [token])

  if (loading) return <div className="admin-loading">加载中...</div>
  if (error) return <div className="admin-error">{error}</div>
  if (!kpi || !realtime) return null

  const maxWeek = Math.max(1, ...kpi.sessions_week.map(d => d.count))

  return (
    <div>
      <div className="metrics-grid">
        <StatCard label="总会话" value={String(kpi.sessions.total)} onClick={() => { window.location.hash = '#/admin/sessions' }} />
        <StatCard label="今日活跃" value={String(kpi.sessions.active_today)} onClick={() => { window.location.hash = '#/admin/sessions' }} />
        <StatCard label="今日新建" value={String(kpi.sessions.today_new)} onClick={() => { window.location.hash = '#/admin/sessions' }} />
        <StatCard label="待人工接入" value={String(kpi.sessions.waiting_human)} color="var(--text-h)" onClick={() => { window.location.hash = '#/admin/agent' }} />
        <StatCard label="人工服务中" value={String(kpi.sessions.human_chat)} color="var(--text-h)" onClick={() => { window.location.hash = '#/admin/agent' }} />
        <StatCard label="AI 解决率" value={kpi.sessions.ai_resolution_rate > 0 ? `${kpi.sessions.ai_resolution_rate}%` : '--'} color="var(--text-h)" hint="按会话是否由 AI 独立闭环统计，暂不支持下钻" />
        <StatCard label="平均轮数" value={kpi.sessions.avg_turns > 0 ? String(kpi.sessions.avg_turns) : '--'} color="var(--text-h)" hint="单次会话的平均对话轮次，暂不支持下钻" />
        <StatCard label="待处理工单" value={String(kpi.tickets.open)} color="var(--text-h)" onClick={() => { window.location.hash = '#/admin/tickets' }} />
        <StatCard label="未分配工单" value={String(kpi.tickets.unassigned)} color="var(--text-h)" onClick={() => { window.location.hash = '#/admin/tickets' }} />
        <StatCard label="满意度均分" value={kpi.satisfaction.avg_score > 0 ? String(kpi.satisfaction.avg_score) : '--'} color="var(--text-h)" onClick={() => { window.location.hash = '#/admin/satisfaction' }} />
        <StatCard label="客户总数" value={String(kpi.customers.total)} onClick={() => { window.location.hash = '#/admin/customers' }} />
        <StatCard label="今日活跃客户" value={String(kpi.customers.active_today)} onClick={() => { window.location.hash = '#/admin/customers' }} />
      </div>

      <div className="dashboard-section">
        <h3 className="dashboard-section-title">近 7 天会话趋势</h3>
        {kpi.sessions_week.length === 0 ? (
          <EmptyState icon={<IconActivity />} title="暂无趋势数据" desc="会话产生后将显示近 7 天趋势" />
        ) : (
          <div className="trend-bars">
            {kpi.sessions_week.map(d => (
              <div key={d.date} className="trend-bar-item">
                <div className="trend-bar-track">
                  <div
                    className="trend-bar-fill"
                    style={{ height: `${Math.max(4, (d.count / maxWeek) * 100)}%` }}
                  />
                </div>
                <span className="trend-bar-label">{d.date}</span>
                <span className="trend-bar-value">{d.count}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="dashboard-split">
        <div className="dashboard-panel">
          <h3 className="dashboard-section-title">最近活动</h3>
          {realtime.recent_sessions.length === 0 ? (
            <EmptyState icon={<IconClock />} title="暂无最近活动" desc="会话产生后将出现在此处" />
          ) : (
            <ul className="recent-list">
              {realtime.recent_sessions.map(s => (
                <li key={s.session_id} className="recent-item">
                  <span className="recent-item-title">{s.user_id}</span>
                  <span className="recent-item-meta">
                    {s.preview || '无消息'} · {formatDate(s.last_active)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="dashboard-panel">
          <h3 className="dashboard-section-title">
            等待人工接入
            <span className="badge badge-warning">{realtime.waiting_count}</span>
          </h3>
          {realtime.waiting_queue.length === 0 ? (
            <EmptyState icon={<IconInbox />} title="暂无等待接入" desc="当有用户请求人工客服时将显示在此处" />
          ) : (
            <ul className="recent-list">
              {realtime.waiting_queue.map(w => (
                <li key={w.session_id} className="recent-item">
                  <span className="recent-item-title">{w.user_id}</span>
                  <span className="recent-item-meta">
                    等待 {formatDuration(w.wait_time)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}

// ============================================================
// Tickets
// ============================================================

