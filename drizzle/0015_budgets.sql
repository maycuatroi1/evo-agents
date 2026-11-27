CREATE TABLE "budget_alerts" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"level" text NOT NULL,
	"subject" text NOT NULL,
	"period" text NOT NULL,
	"period_start" timestamp with time zone NOT NULL,
	"threshold" integer NOT NULL,
	"spent_usd" double precision NOT NULL,
	"limit_usd" double precision NOT NULL,
	"campaign_id" uuid,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "budget_overruns" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"level" text NOT NULL,
	"subject" text NOT NULL,
	"period" text NOT NULL,
	"period_start" timestamp with time zone NOT NULL,
	"amount_usd" double precision NOT NULL,
	"reason" text NOT NULL,
	"campaign_id" uuid,
	"requested_by" text NOT NULL,
	"status" text DEFAULT 'open' NOT NULL,
	"decided_by" text,
	"decided_at" timestamp with time zone,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "budgets" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"level" text NOT NULL,
	"subject" text NOT NULL,
	"period" text NOT NULL,
	"limit_usd" double precision NOT NULL,
	"thresholds" jsonb DEFAULT '[50,80,100]'::jsonb NOT NULL,
	"at_limit" text DEFAULT 'block' NOT NULL,
	"updated_by" text NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "hub_run_spend" (
	"project" text NOT NULL,
	"run_id" integer NOT NULL,
	"space_id" uuid NOT NULL,
	"campaign_id" uuid,
	"agent" text NOT NULL,
	"title" text NOT NULL,
	"login" text,
	"cost_usd" double precision DEFAULT 0 NOT NULL,
	"settled" boolean DEFAULT true NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "hub_run_spend_project_run_id_pk" PRIMARY KEY("project","run_id")
);
--> statement-breakpoint
ALTER TABLE "budget_alerts" ADD CONSTRAINT "budget_alerts_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "budget_overruns" ADD CONSTRAINT "budget_overruns_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "hub_run_spend" ADD CONSTRAINT "hub_run_spend_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "hub_run_spend" ADD CONSTRAINT "hub_run_spend_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
CREATE UNIQUE INDEX "budget_alerts_once" ON "budget_alerts" USING btree ("level","subject","period","period_start","threshold");--> statement-breakpoint
CREATE INDEX "budget_alerts_created" ON "budget_alerts" USING btree ("created_at");--> statement-breakpoint
CREATE INDEX "budget_overruns_budget" ON "budget_overruns" USING btree ("level","subject","period","period_start");--> statement-breakpoint
CREATE UNIQUE INDEX "budget_overruns_one_open" ON "budget_overruns" USING btree ("level","subject","period","period_start") WHERE status = 'open';--> statement-breakpoint
CREATE UNIQUE INDEX "budgets_level_subject_period" ON "budgets" USING btree ("level","subject","period");--> statement-breakpoint
CREATE INDEX "hub_run_spend_created" ON "hub_run_spend" USING btree ("created_at");--> statement-breakpoint
CREATE INDEX "hub_run_spend_open" ON "hub_run_spend" USING btree ("campaign_id") WHERE not "hub_run_spend"."settled";