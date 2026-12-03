ALTER TABLE "orgs" ADD COLUMN "data_key" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "sealed_database_url" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "bucket_access_key" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "sealed_bucket_secret_key" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "sealed_hub_app_secret" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "sealed_webhook_secret" text;--> statement-breakpoint
ALTER TABLE "orgs" ADD COLUMN "provisioned" text[] DEFAULT '{}'::text[] NOT NULL;--> statement-breakpoint
ALTER TABLE "orgs" DROP COLUMN "database_url";
