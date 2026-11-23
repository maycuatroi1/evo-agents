-- The third C.R.E.A.T.E step is Empathy: renamed in place, so a saved step keeps its row.
ALTER TYPE "public"."create_step" RENAME VALUE 'engage' TO 'empathy';--> statement-breakpoint
ALTER TABLE "deliverable_versions" ADD COLUMN "format" text DEFAULT 'kv' NOT NULL;--> statement-breakpoint
ALTER TABLE "deliverable_versions" ADD COLUMN "body" text;--> statement-breakpoint
ALTER TABLE "deliverable_versions" ADD COLUMN "reverted" boolean DEFAULT false NOT NULL;--> statement-breakpoint
CREATE INDEX "review_pins_version" ON "review_pins" USING btree ("version_id");