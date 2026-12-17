import { ArrowRight } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { TEXT_LINK } from "./claim";
import { salesHref, type SalesPlan } from "./links";

const PLANS: readonly SalesPlan[] = ["personal", "teams"];

export function SalesPaths() {
  const t = useTranslations("product.paths");
  const locale = useLocale();
  return (
    <ul className="grid gap-8 md:grid-cols-2 md:gap-x-12">
      {PLANS.map((plan) => (
        <li key={plan} className="flex flex-col items-start gap-3" data-testid={`path-${plan}`}>
          <h3 className="text-lg font-semibold">{t(`${plan}.title`)}</h3>
          <p className="text-base leading-7 text-muted-foreground">{t(`${plan}.body`)}</p>
          <a href={salesHref(plan, locale)} className={`${TEXT_LINK} inline-flex min-h-11 items-center gap-2`} data-testid={`path-${plan}-link`}>
            {t(`${plan}.cta`)}<ArrowRight className="size-4 shrink-0" aria-hidden="true" />
          </a>
        </li>
      ))}
    </ul>
  );
}
