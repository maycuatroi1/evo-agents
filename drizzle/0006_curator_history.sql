ALTER TABLE "curator_cycles" ADD COLUMN "read" jsonb;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD COLUMN "applied" jsonb;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD COLUMN "reverted_by" uuid;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD COLUMN "reverted_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD CONSTRAINT "curator_cycles_reverted_by_members_id_fk" FOREIGN KEY ("reverted_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;