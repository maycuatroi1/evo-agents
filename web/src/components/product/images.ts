export type ProductImage = "kg-entities" | "project-plugins" | "agent-system" | "plan-run";
export type ImageSize = "wide" | "phone";
export type Scheme = "light" | "dark";

export const IMAGE_SIZES: Record<ImageSize, { width: number; height: number }> = {
  wide: { width: 1200, height: 900 },
  phone: { width: 375, height: 600 },
};

export function imagePath(image: ProductImage, size: ImageSize, scheme: Scheme): string {
  return `/product/${image}-${size}-${scheme}.png`;
}

export const OG_IMAGE = { url: "/product/og.png", width: 1200, height: 630 } as const;
