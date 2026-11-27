CREATE TABLE "brand_rule_hits" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"rule_id" uuid NOT NULL,
	"version_id" uuid NOT NULL,
	"campaign_id" uuid NOT NULL,
	"source" text DEFAULT 'review' NOT NULL,
	"outcome" text NOT NULL,
	"detail" text,
	"call_id" uuid,
	"task_id" text,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "brand_rules" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"space_id" uuid NOT NULL,
	"kind" text NOT NULL,
	"subtype" text NOT NULL,
	"title" text NOT NULL,
	"text" text NOT NULL,
	"scope" jsonb DEFAULT '["all"]'::jsonb NOT NULL,
	"on_violation" text DEFAULT 'block' NOT NULL,
	"status" text DEFAULT 'translating' NOT NULL,
	"checks" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"asset_ids" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"translation" jsonb,
	"dry_run" jsonb,
	"created_by" uuid NOT NULL,
	"approved_by" uuid,
	"approved_at" timestamp with time zone,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "brand_rule_hits" ADD CONSTRAINT "brand_rule_hits_rule_id_brand_rules_id_fk" FOREIGN KEY ("rule_id") REFERENCES "public"."brand_rules"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brand_rule_hits" ADD CONSTRAINT "brand_rule_hits_version_id_deliverable_versions_id_fk" FOREIGN KEY ("version_id") REFERENCES "public"."deliverable_versions"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brand_rule_hits" ADD CONSTRAINT "brand_rule_hits_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brand_rules" ADD CONSTRAINT "brand_rules_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brand_rules" ADD CONSTRAINT "brand_rules_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brand_rules" ADD CONSTRAINT "brand_rules_approved_by_members_id_fk" FOREIGN KEY ("approved_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "brand_rule_hits_rule" ON "brand_rule_hits" USING btree ("rule_id","created_at");--> statement-breakpoint
CREATE UNIQUE INDEX "brand_rule_hits_once" ON "brand_rule_hits" USING btree ("rule_id","version_id","source");--> statement-breakpoint
CREATE INDEX "brand_rules_space" ON "brand_rules" USING btree ("space_id");