CREATE TABLE "kg_docs" (
	"slug" text PRIMARY KEY NOT NULL,
	"space_id" uuid,
	"kind" text NOT NULL,
	"entity_id" text NOT NULL,
	"links" jsonb DEFAULT '{}'::jsonb NOT NULL,
	"level" text NOT NULL,
	"audience" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"hash" text NOT NULL,
	"version" integer NOT NULL,
	"synced_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "hub_chat_id" integer;--> statement-breakpoint
ALTER TABLE "spaces" ADD COLUMN "graph_synced_at" timestamp with time zone;--> statement-breakpoint
ALTER TABLE "kg_docs" ADD CONSTRAINT "kg_docs_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "kg_docs_space" ON "kg_docs" USING btree ("space_id");