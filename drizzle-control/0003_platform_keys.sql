CREATE TABLE "platform_keys" (
	"provider" text PRIMARY KEY NOT NULL,
	"sealed_key" text NOT NULL,
	"approved_by" text NOT NULL,
	"added_at" timestamp with time zone DEFAULT now() NOT NULL,
	"rotated_at" timestamp with time zone
);
--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "platform_keys_on" boolean DEFAULT true NOT NULL;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "platform_cap_usd" double precision DEFAULT 50 NOT NULL;