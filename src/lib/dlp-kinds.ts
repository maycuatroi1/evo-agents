// What the hub's DLP inspection answers, and the words the desk shows for each rule kind. Browser-safe.

export type DlpKind = "cif" | "national_id" | "account_number" | "financial_figure" | "contract_keyword" | "card_number" | "contract_number" | "customer_phone";

/** The kinds every hub knows; a hub older than card_number, contract_number and customer_phone refuses a policy
 * that names them. */
export const LEGACY_DLP_KINDS: readonly DlpKind[] = ["cif", "national_id", "account_number", "financial_figure", "contract_keyword"];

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
  card_number: "Card number",
  contract_number: "Contract number",
  customer_phone: "Customer phone number",
};
