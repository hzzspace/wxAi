import type { ReactNode } from 'react';

export function StatusDot({ status }: { status: string }) {
  const map: Record<string, string> = {
    online: 'status-online',
    busy: 'status-busy',
    paused: 'status-busy',
    offline: 'status-offline',
    banned: 'status-error',
    error: 'status-error',
  };
  return <span className={`status-dot ${map[status] || 'status-offline'}`} />;
}

export function MetricCard({
  label,
  value,
  suffix,
  trend,
  trendLabel,
  icon,
}: {
  label: string;
  value: string | number;
  suffix?: string;
  trend?: number;
  trendLabel?: string;
  icon?: ReactNode;
}) {
  const up = (trend ?? 0) >= 0;
  return (
    <div className="metric-card">
      <div className="metric-label">
        {icon}
        {label}
      </div>
      <div className="metric-value">
        {value}
        {suffix && (
          <span style={{ fontSize: 14, color: 'var(--text-3)', marginLeft: 6 }}>
            {suffix}
          </span>
        )}
      </div>
      {trend !== undefined && (
        <div className={`metric-trend ${up ? 'trend-up' : 'trend-down'}`}>
          {up ? '▲' : '▼'} {Math.abs(trend)}%{' '}
          <span className="text-sub">{trendLabel || '较昨日'}</span>
        </div>
      )}
    </div>
  );
}
