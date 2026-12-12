// 极简几何背景：纯黑画布上只保留两道极淡的白色描边圆环。
// 全站改为纯黑白后，原先的低透明度填充块在黑底上会叠成深灰色块，
// 视觉上显脏且与黑白基调冲突，因此去掉所有填充面，只留线框。
export default function GeometricBackground() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 1440 900"
      preserveAspectRatio="xMidYMid slice"
      style={{ width: '100%', height: '100%', display: 'block' }}
    >
      <circle
        cx="1200"
        cy="600"
        r="150"
        fill="none"
        stroke="#ffffff"
        strokeOpacity="0.10"
        strokeWidth="1"
      />
      <circle
        cx="540"
        cy="120"
        r="90"
        fill="none"
        stroke="#ffffff"
        strokeOpacity="0.08"
        strokeWidth="1"
      />
    </svg>
  )
}
