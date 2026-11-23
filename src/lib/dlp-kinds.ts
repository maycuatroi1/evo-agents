// What the hub's DLP inspection answers, and the words the desk shows for each rule kind. Browser-safe.

export type DlpKind = "cif" | "national_id" | "account_number" | "financial_figure" | "contract_keyword";

export interface Inspection {
  mode: "off" | "redact" | "block";
  blocked: boolean;
  text: string;
  findings: { kind: DlpKind; count: number }[];
}

export const KIND_LABELS: Record<DlpKind, string> = {
  cif: "Customer file code (CIF)",
  national_id: "National ID number",
  account_number: "Account number",
  financial_figure: "Confidential financial figure",
  contract_keyword: "Confidential contract keyword",
};
