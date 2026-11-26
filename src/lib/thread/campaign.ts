import type { Db } from "@/db/client";
import type { Campaign } from "../create/store";
import { crewRuntimeFor } from "../crew/campaign";
import { hubAs } from "../hub-as";
import type { DeskStore } from "./record";

/** The campaign thread's store for the desk's writes, made on first use, as the signed-in person. */
export function deskStoreFor(db: Db, campaign: Campaign, token: string): () => Promise<DeskStore> {
  return async () => (await crewRuntimeFor(db, campaign, hubAs(token))).store as unknown as DeskStore;
}
