import { IMAGE_SIZES, imagePath, type ProductImage, type Scheme } from "./images";

const PHONE = "(max-width: 767px)";

function Picture({ image, scheme, alt, className }: { image: ProductImage; scheme: Scheme; alt: string; className: string }) {
  const { wide, phone } = IMAGE_SIZES;
  return (
    <picture className={className}>
      <source media={PHONE} srcSet={imagePath(image, "phone", scheme)} width={phone.width} height={phone.height} />
      <img
        src={imagePath(image, "wide", scheme)}
        width={wide.width}
        height={wide.height}
        alt={alt}
        loading="lazy"
        decoding="async"
        className="block h-auto w-full"
      />
    </picture>
  );
}

export function Screenshot({ image, alt, testId }: { image: ProductImage; alt: string; testId?: string }) {
  return (
    <div className="min-w-0 self-start overflow-hidden rounded-md border bg-card shadow-raised" data-testid={testId}>
      <Picture image={image} scheme="light" alt={alt} className="block dark:hidden" />
      <Picture image={image} scheme="dark" alt={alt} className="hidden dark:block" />
    </div>
  );
}
