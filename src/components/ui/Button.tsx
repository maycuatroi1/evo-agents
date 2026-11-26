import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant = "primary" | "ghost" | "quiet" | "danger";
export type ButtonSize = "sm" | "md" | "icon";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-signal text-on-signal hover:brightness-105",
  ghost: "border border-line-2 bg-transparent text-ink hover:bg-hover",
  quiet: "bg-transparent text-ink-2 hover:bg-hover hover:text-ink",
  danger: "bg-bad-fill text-on-bad hover:brightness-105",
};

const SIZES: Record<ButtonSize, string> = {
  sm: "h-8 gap-1.5 rounded-lg px-2.5 text-xs",
  md: "h-[38px] gap-2 rounded-[10px] px-3.5 text-sm",
  icon: "h-9 w-9 justify-center rounded-[10px]",
};

/** The classes of a button of the system, for links and other elements that must look like one. */
export function buttonClass(variant: ButtonVariant = "ghost", size: ButtonSize = "md", extra = ""): string {
  return `inline-flex shrink-0 cursor-pointer items-center font-semibold no-underline transition-[filter,background-color] duration-150 disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]} ${SIZES[size]} ${extra}`.trim();
}

export function Button({
  variant = "ghost",
  size = "md",
  className = "",
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: ButtonSize }) {
  return <button type={type} className={buttonClass(variant, size, className)} {...rest} />;
}
