CREATE TABLE "brain_drafts" (
	"space_id" uuid PRIMARY KEY NOT NULL,
	"brain" jsonb NOT NULL,
	"base" text NOT NULL,
	"status" text DEFAULT 'draft' NOT NULL,
	"source" text DEFAULT 'workspace' NOT NULL,
	"hub_version" integer,
	"valid_from" timestamp with time zone,
	"valid_until" timestamp with time zone,
	"created_by" uuid,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "knowledge_docs" (
	"id" uuid PRIMARY KEY DEFAULT gen_random_uuid() NOT NULL,
	"space_id" uuid NOT NULL,
	"asset_id" uuid,
	"drive_file_id" uuid,
	"title" text NOT NULL,
	"text" text DEFAULT '' NOT NULL,
	"text_status" text DEFAULT 'ok' NOT NULL,
	"status" text DEFAULT 'approved' NOT NULL,
	"valid_from" timestamp with time zone,
	"valid_until" timestamp with time zone,
	"reviewed_by" uuid,
	"reviewed_at" timestamp with time zone,
	"supersedes" uuid,
	"removed_at" timestamp with time zone,
	"created_by" uuid,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "assets" ADD COLUMN "text" text;--> statement-breakpoint
ALTER TABLE "assets" ADD COLUMN "text_status" text;--> statement-breakpoint
ALTER TABLE "assets" ADD COLUMN "text_extracted_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "approved_version" integer;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "status" text DEFAULT 'approved' NOT NULL;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "valid_from" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "valid_until" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "reviewed_by" uuid;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "reviewed_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "drive_files" ADD COLUMN "removed_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD COLUMN "status" text DEFAULT 'approved' NOT NULL;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD COLUMN "valid_from" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD COLUMN "valid_until" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD COLUMN "reviewed_by" uuid;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD COLUMN "reviewed_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "status" text DEFAULT 'approved' NOT NULL;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "valid_from" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "valid_until" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "reviewed_by" uuid;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD COLUMN "reviewed_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "unlicensed_policy" text DEFAULT 'warn' NOT NULL;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "default_rights" jsonb;--> statement-breakpoint
ALTER TABLE "brain_drafts" ADD CONSTRAINT "brain_drafts_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "brain_drafts" ADD CONSTRAINT "brain_drafts_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_docs" ADD CONSTRAINT "knowledge_docs_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_docs" ADD CONSTRAINT "knowledge_docs_asset_id_assets_id_fk" FOREIGN KEY ("asset_id") REFERENCES "public"."assets"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_docs" ADD CONSTRAINT "knowledge_docs_drive_file_id_drive_files_id_fk" FOREIGN KEY ("drive_file_id") REFERENCES "public"."drive_files"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_docs" ADD CONSTRAINT "knowledge_docs_reviewed_by_members_id_fk" FOREIGN KEY ("reviewed_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_docs" ADD CONSTRAINT "knowledge_docs_created_by_members_id_fk" FOREIGN KEY ("created_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "knowledge_docs_space" ON "knowledge_docs" USING btree ("space_id","status");--> statement-breakpoint
ALTER TABLE "drive_files" ADD CONSTRAINT "drive_files_reviewed_by_members_id_fk" FOREIGN KEY ("reviewed_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "knowledge_layers" ADD CONSTRAINT "knowledge_layers_reviewed_by_members_id_fk" FOREIGN KEY ("reviewed_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "pop_prompts" ADD CONSTRAINT "pop_prompts_reviewed_by_members_id_fk" FOREIGN KEY ("reviewed_by") REFERENCES "public"."members"("id") ON DELETE no action ON UPDATE no action;--> statement-breakpoint
-- The data before this keeps working: every layer, P.O.P version and Drive file was in use, so each is approved, and a
-- Drive file's approved version is the one it has now. Asset rights are not touched.
UPDATE "drive_files" SET "approved_version" = "current_version";
