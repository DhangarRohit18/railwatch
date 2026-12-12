import { useId, useState } from "react";

interface SparklinePoint {
  label: string;
  value: number;
  subLabel?: string;
}

interface SparklineChartProps {
  title: string;
  unit: string;
  points: SparklinePoint[];
  budgetValue: number;
  budgetLabel: string;
  accentColor?: string;
  breachColor?: string;
  formatValue?: (v: number) => string;
}

export function SparklineChart({
  title,
  unit,
  points,
  budgetValue,
  budgetLabel,
  accentColor = "#F59E0B",
  breachColor = "#EF4444",
  formatValue = (v) => v.toFixed(1),
}: SparklineChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const gradientId = useId();

  const width = 520;
  const height = 165;
  const padLeft = 48;
  const padRight = 14;
  const padTop = 16;
  const padBottom = 26;
  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;

  const rawValues = points.map((p) => p.value);
  const maxCandidate = Math.max(budgetValue * 1.2, ...rawValues, 0.0001);
  const minVal = 0;
  const maxVal = maxCandidate * 1.08;

  const xFor = (idx: number) => {
    if (points.length <= 1) return padLeft + plotWidth / 2;
    return padLeft + (idx / (points.length - 1)) * plotWidth;
  };

  const yFor = (val: number) => {
    const ratio = Math.max(0, Math.min(1, (val - minVal) / (maxVal - minVal || 1)));
    return padTop + plotHeight - ratio * plotHeight;
  };

  const latest = points[points.length - 1];
  const activePoint = hoverIdx !== null && points[hoverIdx] ? points[hoverIdx] : latest;
  const isBreaching = latest ? latest.value > budgetValue : false;
  const lineColor = isBreaching ? breachColor : accentColor;

  const polyPoints = points.map((p, idx) => `${xFor(idx).toFixed(1)},${yFor(p.value).toFixed(1)}`).join(" ");
  const areaPath =
    points.length > 0
      ? `M ${xFor(0).toFixed(1)},${(padTop + plotHeight).toFixed(1)} ` +
        points.map((p, idx) => `L ${xFor(idx).toFixed(1)},${yFor(p.value).toFixed(1)}`).join(" ") +
        ` L ${xFor(points.length - 1).toFixed(1)},${(padTop + plotHeight).toFixed(1)} Z`
      : "";

  const budgetY = yFor(budgetValue);

  return (
    <div className="panel" style={{ background: "#0B0E12" }}>
      <div
        className="panel-header"
        style={{ padding: "10px 14px", borderBottom: "1px solid var(--border)" }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontSize: 12, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em" }}>
            {title}
          </span>
          <span className={`badge ${isBreaching ? "badge-crimson" : "badge-emerald"}`}>
            {isBreaching ? "BUDGET BREACH" : "WITHIN SLO"}
          </span>
        </div>
        <div className="mono" style={{ fontSize: 13, fontWeight: 700, color: lineColor }}>
          {activePoint ? `${formatValue(activePoint.value)} ${unit}` : "--"}
          {activePoint?.subLabel ? (
            <span style={{ color: "var(--text-muted)", fontSize: 11, marginLeft: 8 }}>
              {activePoint.label}
            </span>
          ) : null}
        </div>
      </div>

      <div style={{ padding: "8px 10px 6px" }}>
        {points.length === 0 ? (
          <div style={{ height: 155, display: "grid", placeItems: "center", color: "var(--text-muted)", fontSize: 12 }}>
            No telemetry samples recorded yet
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${width} ${height}`}
            style={{ width: "100%", height: "auto", display: "block", overflow: "visible" }}
            onMouseLeave={() => setHoverIdx(null)}
          >
            <defs>
              <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={lineColor} stopOpacity="0.28" />
                <stop offset="100%" stopColor={lineColor} stopOpacity="0.01" />
              </linearGradient>
            </defs>

            {/* Horizontal reference gridlines */}
            {[0, 0.5, 1].map((frac) => {
              const val = minVal + (maxVal - minVal) * frac;
              const y = yFor(val);
              return (
                <g key={frac}>
                  <line
                    x1={padLeft}
                    y1={y}
                    x2={width - padRight}
                    y2={y}
                    stroke="#1E2530"
                    strokeWidth="1"
                  />
                  <text
                    x={padLeft - 6}
                    y={y + 3}
                    textAnchor="end"
                    fill="#64748B"
                    fontSize="10"
                    fontFamily="JetBrains Mono, monospace"
                  >
                    {formatValue(val)}
                  </text>
                </g>
              );
            })}

            {/* SLO Budget threshold line */}
            <line
              x1={padLeft}
              y1={budgetY}
              x2={width - padRight}
              y2={budgetY}
              stroke="#EF4444"
              strokeWidth="1.2"
              strokeDasharray="4 4"
              opacity="0.85"
            />
            <text
              x={width - padRight}
              y={Math.max(11, budgetY - 4)}
              textAnchor="end"
              fill="#F87171"
              fontSize="10"
              fontFamily="JetBrains Mono, monospace"
            >
              {budgetLabel}: {formatValue(budgetValue)} {unit}
            </text>

            {/* Area + Sparkline path */}
            <path d={areaPath} fill={`url(#${gradientId})`} />
            <polyline
              fill="none"
              stroke={lineColor}
              strokeWidth="2.1"
              strokeLinejoin="round"
              strokeLinecap="round"
              points={polyPoints}
            />

            {/* Data point markers & invisible hit targets */}
            {points.map((pt, idx) => {
              const cx = xFor(idx);
              const cy = yFor(pt.value);
              const pointBreach = pt.value > budgetValue;
              const active = hoverIdx === idx || idx === points.length - 1;
              return (
                <g key={`${pt.label}-${idx}`}>
                  {active && (
                    <circle
                      cx={cx}
                      cy={cy}
                      r={hoverIdx === idx ? 4.5 : 3.2}
                      fill={pointBreach ? breachColor : accentColor}
                      stroke="#0B0E12"
                      strokeWidth="1.5"
                    />
                  )}
                  <rect
                    x={cx - Math.max(6, plotWidth / Math.max(points.length * 2, 2))}
                    y={padTop}
                    width={Math.max(12, plotWidth / Math.max(points.length, 1))}
                    height={plotHeight}
                    fill="transparent"
                    style={{ cursor: "crosshair" }}
                    onMouseEnter={() => setHoverIdx(idx)}
                  />
                </g>
              );
            })}

            {/* X-axis start / mid / end labels */}
            {points.length > 1 && (
              <>
                <text
                  x={padLeft}
                  y={height - 6}
                  textAnchor="start"
                  fill="#64748B"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {points[0].label}
                </text>
                <text
                  x={padLeft + plotWidth / 2}
                  y={height - 6}
                  textAnchor="middle"
                  fill="#64748B"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {points[Math.floor(points.length / 2)].label}
                </text>
                <text
                  x={width - padRight}
                  y={height - 6}
                  textAnchor="end"
                  fill="#64748B"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {points[points.length - 1].label}
                </text>
              </>
            )}
          </svg>
        )}
      </div>
    </div>
  );
}
