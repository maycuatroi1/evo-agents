import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { AdminCredentials } from "@/components/admin/credentials-page";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin.credentials");
  return { title: t("title") };
}

export default function CredentialsPage() {
  return <AdminCredentials />;
}
