/**
 * UI 基础件公共工具。
 *
 * 约定（见 docs/roadmap/b3-07-01-design-system.md）：
 *   - 组件只消费 --ipx-* 设计 token，不写字面量颜色；
 *   - 组件不新增样式表，类名沿用既有 style.css / herdr.css 体系；
 *   - 基础件先在 app/ui/ 落地，再逐页替换既有实现。
 */

/** 拼接 className，过滤空值。 */
export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter((part): part is string => Boolean(part)).join(" ");
}

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

/** 变体映射到既有 .btn 类名；secondary 复用默认外观。 */
export const BUTTON_VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: "primary",
  secondary: "",
  ghost: "ghost",
  danger: "danger",
};

/** 尺寸映射到既有 .btn.sm 等类名；md 复用默认高度。 */
export const BUTTON_SIZE_CLASS: Record<ButtonSize, string> = {
  sm: "sm",
  md: "",
  lg: "lg",
};
