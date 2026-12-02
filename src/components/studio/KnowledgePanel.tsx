"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { TEXT_STATUS_LABEL } from "@/lib/docs/kinds";
import { canApprove, type Exclusion, type KnowledgeKind, type KnowledgeStatus } from "@/lib/knowledge/lifecycle";
import type { Role } from "@/db/access";
import { button, card, field, ghost } from "./SpaceSelect";

interface Item {
  kind: KnowledgeKind;
  id: string;
  title: string;
  status: KnowledgeStatus;
  shown: KnowledgeStatus;
  leftOut: Exclusion | null;
  validFrom: string | null;
  validUntil: string | null;
  removedAt: string | null;
  textStatus: keyof typeof TEXT_STATUS_LABEL | null;
  chars: number;
}
interface View {
  items: Item[];
  role: Role;
}
interface Policy {
  unlicensed: "warn" | "block";
  role: Role;
}

const KIND: Record<KnowledgeKind, string> = { layer: "Brain layer", doc: "Document", drive: "Drive file", pop: "P.O.P template" };
const STATUS: Record<KnowledgeStatus, string> = { draft: "Draft", in_review: "In review", approved: "Approved", expired: "Expired" };
const LEFT_OUT: Record<Exclusion, string> = {
  draft: "not approved yet",
  in_review: "waiting for the Creative Director",
  expired: "past its window",
  not_yet: "its window has not started",
  removed: "deleted at its source",
};
const day = (v: string | null) => (v ? v.slice(0, 10) : "");

/**
 * The space's knowledge and its lifecycle: each layer, document, Drive file and P.O.P template with its status, its
 * window and, when the agents do not read it, why. A member sends a draft for review; the Creative Director approves,
 * sends back, retires and sets the window. Also the space's policy for assets with no usage rights.
 */
export function KnowledgePanel({ slug }: { slug: string }) {
  const [view, setView] = useState<View | null>(null);
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [assetId, setAssetId] = useState("");
  const [windows, setWindows] = useState<Record<string, { from: string; until: string }>>({});
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    try {
      const [v, p] = await Promise.all([api<View>(`/api/spaces/${slug}/knowledge`), api<Policy>(`/api/spaces/${slug}/policy`)]);
      setView(v);
      setPolicy(p);
      setWindows(Object.fromEntries(v.items.map((i) => [`${i.kind}:${i.id}`, { from: day(i.validFrom), until: day(i.validUntil) }])));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);
  useEffect(() => {
    void load();
  }, [load]);

  const approver = view ? canApprove(view.role) : false;

  async function act(it: Item, action: "submit" | "approve" | "reject" | "expire" | "window") {
    setMessage("");
    const w = windows[`${it.kind}:${it.id}`];
    try {
      await api(`/api/spaces/${slug}/knowledge/review`, {
        method: "POST",
        body: { kind: it.kind, id: it.id, action, ...(action === "window" ? { validFrom: w?.from || null, validUntil: w?.until || null } : {}) },
      });
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  async function attach() {
    setMessage("");
    try {
      await api(`/api/spaces/${slug}/knowledge`, { method: "POST", body: { assetId: assetId.trim() } });
      setAssetId("");
      setMessage("Attached as a draft.");
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  async function setUnlicensed(unlicensed: "warn" | "block") {
    setMessage("");
    try {
      await api(`/api/spaces/${slug}/policy`, { method: "PUT", body: { unlicensed } });
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  if (!view) return message ? <p className="text-sm text-muted">{message}</p> : null;

  return (
    <section className={`${card} space-y-3`} aria-labelledby="knowledge-title">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="knowledge-title" className="font-semibold">
          Knowledge the agents read
        </h2>
        {policy && (
          <label className="ml-auto flex items-center gap-2 text-sm">
            Assets with no usage rights
            <select className={`${field} w-auto`} value={policy.unlicensed} disabled={!canApprove(policy.role)} onChange={(e) => void setUnlicensed(e.target.value as "warn" | "block")}>
              <option value="warn">warn</option>
              <option value="block">block</option>
            </select>
          </label>
        )}
      </div>
      {message && <p className="text-sm text-muted">{message}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <input className={`${field} max-w-sm`} placeholder="Asset id of a PDF, DOCX, TXT or MD file" value={assetId} onChange={(e) => setAssetId(e.target.value)} aria-label="Asset id" />
        <button className={ghost} disabled={!assetId.trim()} onClick={attach}>
          Attach a document
        </button>
      </div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-muted">
            <th className="py-1">Item</th>
            <th>Status</th>
            <th>Valid</th>
            <th>Read by the agents</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {view.items.map((it) => {
            const key = `${it.kind}:${it.id}`;
            const w = windows[key] ?? { from: "", until: "" };
            return (
              <tr key={key} className="border-t border-line align-top">
                <td className="py-1.5">
                  <span className="text-xs text-muted">{KIND[it.kind]}</span>
                  <br />
                  {it.title}
                  {it.textStatus && it.textStatus !== "ok" && <span className="text-xs text-muted"> ({TEXT_STATUS_LABEL[it.textStatus]})</span>}
                </td>
                <td>{it.removedAt ? "Removed" : STATUS[it.shown]}</td>
                <td>
                  {approver ? (
                    <span className="flex flex-wrap items-center gap-1">
                      <input type="date" className={`${field} w-auto`} value={w.from} onChange={(e) => setWindows({ ...windows, [key]: { ...w, from: e.target.value } })} aria-label={`${it.title} valid from`} />
                      <input type="date" className={`${field} w-auto`} value={w.until} onChange={(e) => setWindows({ ...windows, [key]: { ...w, until: e.target.value } })} aria-label={`${it.title} valid until`} />
                      <button className={ghost} onClick={() => act(it, "window")}>
                        Set
                      </button>
                    </span>
                  ) : (
                    `${day(it.validFrom) || "always"} to ${day(it.validUntil) || "no end"}`
                  )}
                </td>
                <td>{it.leftOut ? `No: ${LEFT_OUT[it.leftOut]}` : "Yes"}</td>
                <td className="whitespace-nowrap">
                  {it.status === "draft" && it.kind !== "layer" && (
                    <button className={ghost} onClick={() => act(it, "submit")}>
                      Send for review
                    </button>
                  )}
                  {approver && (it.status === "draft" || it.status === "in_review") && it.kind !== "layer" && (
                    <button className={button} onClick={() => act(it, "approve")}>
                      Approve
                    </button>
                  )}
                  {approver && it.status === "in_review" && (
                    <button className={ghost} onClick={() => act(it, "reject")}>
                      Send back
                    </button>
                  )}
                  {approver && it.status === "approved" && (
                    <button className={ghost} onClick={() => act(it, "expire")}>
                      Retire
                    </button>
                  )}
                  {approver && it.status === "expired" && it.kind === "layer" && (
                    <button className={button} onClick={() => act(it, "approve")}>
                      Approve again
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
