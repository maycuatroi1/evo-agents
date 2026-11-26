CREATE TABLE "connector_calls" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"connector" text NOT NULL,
	"model" text NOT NULL,
	"slot" text,
	"space_id" uuid NOT NULL,
	"campaign_id" uuid,
	"status" text NOT NULL,
	"mode" text,
	"dlp_mode" text,
	"dlp_findings" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"excerpt" text,
	"cost_usd" double precision DEFAULT 0 NOT NULL,
	"duration_ms" integer,
	"reason" text,
	"message" text,
	"fallback_from" text,
	"asset_ids" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"created_by" text NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "connector_jobs" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"call_id" uuid NOT NULL,
	"connector" text NOT NULL,
	"model" text NOT NULL,
	"request" jsonb NOT NULL,
	"handle" text,
	"status" text DEFAULT 'queued' NOT NULL,
	"progress" double precision,
	"attempts" integer DEFAULT 0 NOT NULL,
	"next_poll_at" timestamp with time zone DEFAULT now() NOT NULL,
	"lease_until" timestamp with time zone,
	"lease_token" uuid,
	"webhook_token_hash" text,
	"error" text,
	"space_id" uuid NOT NULL,
	"campaign_id" uuid,
	"created_by" uuid,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "connector_keys" (
	"connector" text PRIMARY KEY NOT NULL,
	"box" text NOT NULL,
	"master_id" text NOT NULL,
	"added_by" text NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"rotated_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "connector_routes" (
	"slot" text PRIMARY KEY NOT NULL,
	"primary" jsonb,
	"fallback" jsonb,
	"max_level" text DEFAULT 'internal' NOT NULL,
	"monthly_cap_usd" double precision,
	"updated_by" text,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "connector_settings" (
	"connector" text PRIMARY KEY NOT NULL,
	"region" text,
	"retains_prompts" text,
	"trains_on_data" text,
	"ip_indemnity" text,
	"it_approval" jsonb,
	"legal_approval" jsonb,
	"region_approval" jsonb,
	"review_by" text,
	"monthly_cap_usd" double precision,
	"disabled" boolean DEFAULT false NOT NULL,
	"updated_by" text,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "connector_spaces" (
	"connector" text NOT NULL,
	"space_id" uuid NOT NULL,
	"enabled" boolean DEFAULT true NOT NULL,
	CONSTRAINT "connector_spaces_connector_space_id_pk" PRIMARY KEY("connector","space_id")
);
--> statement-breakpoint
ALTER TABLE "connector_calls" ADD CONSTRAINT "connector_calls_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_calls" ADD CONSTRAINT "connector_calls_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_jobs" ADD CONSTRAINT "connector_jobs_call_id_connector_calls_id_fk" FOREIGN KEY ("call_id") REFERENCES "public"."connector_calls"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_jobs" ADD CONSTRAINT "connector_jobs_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_jobs" ADD CONSTRAINT "connector_jobs_campaign_id_campaigns_id_fk" FOREIGN KEY ("campaign_id") REFERENCES "public"."campaigns"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_jobs" ADD CONSTRAINT "connector_jobs_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "connector_spaces" ADD CONSTRAINT "connector_spaces_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "connector_calls_connector" ON "connector_calls" USING btree ("connector","created_at");--> statement-breakpoint
CREATE INDEX "connector_calls_space" ON "connector_calls" USING btree ("space_id","created_at");--> statement-breakpoint
CREATE INDEX "connector_calls_slot" ON "connector_calls" USING btree ("slot","created_at");--> statement-breakpoint
CREATE INDEX "connector_jobs_due" ON "connector_jobs" USING btree ("status","next_poll_at");