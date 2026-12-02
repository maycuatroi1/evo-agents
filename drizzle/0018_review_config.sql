CREATE TABLE "gate_judgements" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"campaign_id" uuid NOT NULL,
	"gate" text NOT NULL,
	"heads" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"score" integer NOT NULL,
	"passed" boolean NOT NULL,
	"reason" text NOT NULL,
	"task_id" text,
	"asked_by" uuid,
	"confirmed_by" uuid,
	"confirmed_passed" boolean,
	"confirm_note" text,
	"confirmed_at" timestamp with time zone,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "review_history" ALTER COLUMN "tier" SET DATA TYPE text USING "tier"::text;--> statement-breakpoint
ALTER TABLE "campaigns" ADD COLUMN "review_config" jsonb;--> statement-breakpoint
ALTER TABLE "review_history" ADD COLUMN "label" text;--> statement-breakpoint
ALTER TABLE "review_history" ADD COLUMN "final" boolean DEFAULT false NOT NULL;--> statement-breakpoint
-- The signatures of the three fixed tiers keep their keys, which are the levels of the default chain: the CMO's
-- approval was the last level, and each level gets the label it had.
UPDATE "review_history" SET "final" = true WHERE "tier" = 'cmo' AND "decision" = 'approved';--> statement-breakpoint
UPDATE "review_history" SET "label" = CASE "tier" WHEN 'team_lead' THEN 'Team lead' WHEN 'creative_director' THEN 'Creative Director' WHEN 'cmo' THEN 'CMO' ELSE "tier" END WHERE "label" IS NULL;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "review_config" jsonb;--> statement-breakpoint
ALTER TABLE "gate_judgements" ADD CONSTRAINT "gate_judgements_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_judgements" ADD CONSTRAINT "gate_judgements_asked_by_members_id_fk" FOREIGN KEY ("asked_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_judgements" ADD CONSTRAINT "gate_judgements_confirmed_by_members_id_fk" FOREIGN KEY ("confirmed_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
CREATE UNIQUE INDEX "gate_judgements_campaign_gate" ON "gate_judgements" USING btree ("campaign_id","gate");--> statement-breakpoint
DROP TYPE "public"."approval_tier";