CREATE TYPE "public"."org_status" AS ENUM('pending_verification', 'pending_approval', 'active', 'suspended');--> statement-breakpoint
CREATE TABLE "orgs" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"slug" text NOT NULL,
	"name" text NOT NULL,
	"status" "org_status" DEFAULT 'pending_verification' NOT NULL,
	"database_url" text NOT NULL,
	"bucket" text NOT NULL,
	"hub_app" text NOT NULL,
	"hub_project" text,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE UNIQUE INDEX "orgs_slug_key" ON "orgs" USING btree ("slug");