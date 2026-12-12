// 共享统计卡片组件。
// onClick 传入后卡片可点击，用于下钻到对应模块；hint 作为悬停说明。
export function StatCard({
  label,
  value,
  color,
  onClick,
  hint,
}: {
  label: string
  value: string
  color?: string
  onClick?: () => void
  hint?: string
}) {
  const clickable = Boolean(onClick)
  return (
    <div
      className={`stat-card${clickable ? ' is-clickable' : ''}`}
      onClick={onClick}
      title={hint || (clickable ? `查看${label}详情` : undefined)}
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      onKeyDown={clickable ? (e) => { if (e.key === 'Enter') onClick?.() } : undefined}
    >
      <div className="stat-label">{label}</div>
      <div className="stat-value" style={{ color: color || 'var(--text-h)' }}>{value}</div>
      {clickable && <span className="stat-link">查看明细 &rarr;</span>}
    </div>
  )
}
