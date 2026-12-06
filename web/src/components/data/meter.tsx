import { cn } from "@/lib/utils";

const FILL = {
  normal: "bg-chart-1",
  warning: "bg-attention-solid",
  danger: "bg-danger-solid",
} as const;

export type MeterTone = keyof typeof FILL;

export const METER_TEXT: Record<MeterTone, string> = {
  normal: "text-foreground",
  warning: "text-attention",
  danger: "text-danger",
};

export function Meter({
  value,
  tone = "normal",
  label,
  labelledBy,
  valueText,
  className,
}: {
  value: number;
  tone?: MeterTone;
  label?: string;
  labelledBy?: string;
  valueText?: string;
  className?: string;
}) {
  const shown = Math.round(Math.min(Math.max(value, 0), 100));
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={shown}
      aria-valuetext={valueText}
      aria-label={label}
      aria-labelledby={labelledBy}
      data-tone={tone}
      className={cn("h-2 w-full overflow-hidden rounded-full border border-input bg-muted", className)}
    >
      <div className={cn("h-full rounded-full", FILL[tone])} style={{ width: `${shown}%` }} />
    </div>
  );
}
