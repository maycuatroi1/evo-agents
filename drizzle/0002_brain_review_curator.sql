CREATE TABLE "curator_cycles" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"space_id" uuid NOT NULL,
	"step" text DEFAULT 'capture' NOT NULL,
	"status" text DEFAULT 'open' NOT NULL,
	"signals" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"patterns" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"proposal" jsonb,
	"test_set" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"replay" jsonb,
	"created_by" uuid NOT NULL,
	"decided_by" uuid,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"decided_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "leadership_standards" (
	"space_id" uuid NOT NULL,
	"code" text NOT NULL,
	"label" text NOT NULL,
	"kind" text NOT NULL,
	"value" text NOT NULL,
	CONSTRAINT "leadership_standards_space_id_code_pk" PRIMARY KEY("space_id","code")
);
--> statement-breakpoint
CREATE TABLE "prompt_uses" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"prompt_id" uuid NOT NULL,
	"campaign_id" uuid,
	"member_id" uuid NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "review_history" DROP CONSTRAINT "review_history_version_id_deliverable_versions_id_fk";
--> statement-breakpoint
ALTER TABLE "review_history" ALTER COLUMN "version_id" DROP NOT NULL;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "note" text;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "created_by" uuid;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "created_at" timestamp with time zone DEFAULT now() NOT NULL;--> statement-breakpoint
-- A signature now belongs to a campaign: rows written before take the campaign of their version.
ALTER TABLE "review_history" ADD COLUMN "campaign_id" uuid;--> statement-breakpoint
UPDATE "review_history" r SET "campaign_id" = v."campaign_id" FROM "deliverable_versions" v WHERE v."id" = r."version_id";--> statement-breakpoint
ALTER TABLE "review_history" ALTER COLUMN "campaign_id" SET NOT NULL;--> statement-breakpoint
ALTER TABLE "review_history" ADD COLUMN "round" integer DEFAULT 1 NOT NULL;--> statement-breakpoint
ALTER TABLE "review_history" ADD COLUMN "heads" jsonb DEFAULT '[]'::jsonb NOT NULL;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "outsource_costs" jsonb DEFAULT '{"currency":"","perFormat":{}}'::jsonb NOT NULL;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "brain_synced_hash" text;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "brain_synced_version" integer;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "brain_synced_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD CONSTRAINT "curator_cycles_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD CONSTRAINT "curator_cycles_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "curator_cycles" ADD CONSTRAINT "curator_cycles_decided_by_members_id_fk" FOREIGN KEY ("decided_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "leadership_standards" ADD CONSTRAINT "leadership_standards_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "prompt_uses" ADD CONSTRAINT "prompt_uses_prompt_id_pop_prompts_id_fk" FOREIGN KEY ("prompt_id") REFERENCES "public"."pop_prompts"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "prompt_uses" ADD CONSTRAINT "prompt_uses_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "prompt_uses" ADD CONSTRAINT "prompt_uses_member_id_members_id_fk" FOREIGN KEY ("member_id") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "curator_cycles_space" ON "curator_cycles" USING btree ("space_id");--> statement-breakpoint
CREATE INDEX "prompt_uses_campaign" ON "prompt_uses" USING btree ("campaign_id");--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD CONSTRAINT "pop_prompts_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "review_history" ADD CONSTRAINT "review_history_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "review_history" ADD CONSTRAINT "review_history_version_id_deliverable_versions_id_fk" FOREIGN KEY ("version_id") REFERENCES "public"."deliverable_versions"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
-- Rows written before rounds existed each get a round of their own per tier, so the unique index holds.
UPDATE "review_history" r SET "round" = n."rn" FROM (SELECT "id", row_number() OVER (PARTITION BY "campaign_id", "tier" ORDER BY "created_at") AS "rn" FROM "review_history") n WHERE n."id" = r."id";--> statement-breakpoint
CREATE UNIQUE INDEX "review_history_campaign_round_tier" ON "review_history" USING btree ("campaign_id","round","tier");