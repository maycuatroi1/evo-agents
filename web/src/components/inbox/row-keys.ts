import { useEffect } from "react";

import { characterKeyBlocked } from "@/lib/keyboard";

export function useRowKeys() {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.shiftKey || characterKeyBlocked(event)) return;
      const key = event.key.toLowerCase();
      if (key !== "j" && key !== "k") return;
      const rows = [...document.querySelectorAll<HTMLElement>("#main [data-inbox-row]")].filter((row) => row.getClientRects().length > 0);
      if (rows.length === 0) return;
      event.preventDefault();
      const at = rows.findIndex((row) => row === document.activeElement);
      const next = at === -1 ? (key === "j" ? 0 : rows.length - 1) : Math.min(rows.length - 1, Math.max(0, at + (key === "j" ? 1 : -1)));
      rows[next].focus();
      rows[next].scrollIntoView({ block: "nearest" });
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);
}
