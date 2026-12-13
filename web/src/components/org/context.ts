"use client";

import { createContext, useContext } from "react";

import type { PersonRuns, Rights } from "./model";
import type { OrgAutonomy, OrgSeat, OrgUnit, StopSet } from "./queries";
import type { StopRight } from "./stops";

export type OrgAction =
  | { kind: "createUnit"; parent: OrgUnit }
  | { kind: "editUnit"; unit: OrgUnit }
  | { kind: "archiveUnit"; unit: OrgUnit }
  | { kind: "unitCeiling"; unit: OrgUnit }
  | { kind: "addSeat"; unit: string; login?: string }
  | { kind: "editSeat"; seat: OrgSeat }
  | { kind: "endSeat"; seat: OrgSeat }
  | { kind: "seatCeiling"; seat: OrgSeat }
  | { kind: "stop"; target: StopSet }
  | { kind: "sandboxSeat"; seat: OrgSeat };

export type OrgView = {
  units: readonly OrgUnit[];
  rights: Rights;
  runs: Map<string, PersonRuns>;
  today: string | null;
  act: (action: OrgAction) => void;
  autonomy: OrgAutonomy | undefined;
  mayStop: StopRight;
};

export const OrgViewContext = createContext<OrgView | null>(null);

export function useOrgView(): OrgView {
  const view = useContext(OrgViewContext);
  if (!view) throw new Error("useOrgView outside OrgViewContext");
  return view;
}
