import { render, type RenderOptions } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";

import { HubToaster } from "@/components/feedback/toast";
import { TooltipProvider } from "@/components/ui/tooltip";

import messages from "../../messages/vi.json";

export function renderVi(ui: ReactElement, options?: RenderOptions) {
  return render(
    <NextIntlClientProvider locale="vi" messages={messages} timeZone="Asia/Ho_Chi_Minh">
      <TooltipProvider>{ui}</TooltipProvider>
      <HubToaster />
    </NextIntlClientProvider>,
    options,
  );
}
