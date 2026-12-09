import { describe, expect, it, vi } from "vitest";
import { KIND_LABELS, dispatchInspected, inspectText, type HubCall, type Inspection } from "@/lib/dlp";
import { HubError } from "@/lib/hub";

function hubAnswering(answer: Inspection | number) {
  const calls: { path: string; init: RequestInit }[] = [];
  const hub: HubCall = async (path, init) => {
    calls.push({ path, init });
    return typeof answer === "number" ? new Response("no", { status: answer }) : Response.json(answer);
  };
  return { hub, calls };
}

const text = "Customer CIF 123456789 asks about account 0123456789012.";

describe("DLP inspection on the hub", () => {
  it("posts the text to the project's dlp/inspect", async () => {
    const { hub, calls } = hubAnswering({ mode: "off", blocked: false, text, findings: [] });
    await inspectText(hub, "lumen-studio", text);
    expect(calls[0]?.path).toBe("/v1/projects/lumen-studio/dlp/inspect");
    expect(calls[0]?.init.method).toBe("POST");
    expect(JSON.parse(calls[0]?.init.body as string)).toEqual({ text });
  });

  it("sends the masked text the hub gives back, never the original", async () => {
    const masked = "Customer [REDACTED:cif] asks about account [REDACTED:account_number].";
    const { hub } = hubAnswering({
      mode: "redact",
      blocked: false,
      text: masked,
      findings: [
        { kind: "account_number", count: 1 },
        { kind: "cif", count: 1 },
      ],
    });
    const send = vi.fn(async (cleared: string) => cleared);
    const out = await dispatchInspected(hub, "p", text, send);
    expect(send).toHaveBeenCalledWith(masked);
    expect(out).toMatchObject({ status: "sent", result: masked });
    if (out.status === "sent") expect(out.inspection.findings.map((f) => f.kind)).toEqual(["account_number", "cif"]);
  });

  it("stops the dispatch on a block and shows what blocked it", async () => {
    const { hub } = hubAnswering({ mode: "block", blocked: true, text, findings: [{ kind: "cif", count: 1 }] });
    const send = vi.fn();
    const out = await dispatchInspected(hub, "p", text, send);
    expect(send).not.toHaveBeenCalled();
    expect(out).toMatchObject({ status: "blocked", inspection: { blocked: true, findings: [{ kind: "cif", count: 1 }] } });
  });

  it("sends nothing when the hub refuses the inspection", async () => {
    const { hub } = hubAnswering(403);
    const send = vi.fn();
    await expect(dispatchInspected(hub, "p", text, send)).rejects.toBeInstanceOf(HubError);
    await expect(dispatchInspected(hub, "p", text, send)).rejects.toMatchObject({ status: 403 });
    expect(send).not.toHaveBeenCalled();
  });

  it("has a label for every rule kind of the hub", () => {
    expect(Object.keys(KIND_LABELS).sort()).toEqual(["account_number", "card_number", "cif", "contract_keyword", "contract_number", "customer_phone", "financial_figure", "national_id"]);
  });
});
