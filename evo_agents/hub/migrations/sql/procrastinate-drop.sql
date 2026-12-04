-- Drops procrastinate's schema, whatever its release: its triggers, functions, tables and types, in that order (its
-- functions return the tables' row types and its triggers call its functions), the composite types before the enums. Revision 0285 runs it on the way
-- down, with no job in the queue, before it loads the schema of 3.10.0 again.
DO $$
DECLARE
    found record;
BEGIN
    FOR found IN
        SELECT t.tgname, t.tgrelid::regclass AS tab FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
         WHERE NOT t.tgisinternal AND c.relnamespace = current_schema()::regnamespace
           AND left(c.relname, 14) = 'procrastinate_'
    LOOP
        EXECUTE 'DROP TRIGGER ' || quote_ident(found.tgname) || ' ON ' || found.tab;
    END LOOP;
    FOR found IN
        SELECT oid::regprocedure AS proc FROM pg_proc
         WHERE pronamespace = current_schema()::regnamespace AND left(proname, 14) = 'procrastinate_'
    LOOP
        EXECUTE 'DROP FUNCTION ' || found.proc;
    END LOOP;
END
$$;
DROP TABLE procrastinate_events, procrastinate_periodic_defers, procrastinate_jobs, procrastinate_workers;
DO $$
DECLARE
    found record;
BEGIN
    FOR found IN
        SELECT oid::regtype AS type FROM pg_type
         WHERE typnamespace = current_schema()::regnamespace AND typtype IN ('e', 'c')
           AND left(typname, 14) = 'procrastinate_'
         ORDER BY typtype = 'e'  -- the composite types first: their fields may be of an enum
    LOOP
        EXECUTE 'DROP TYPE ' || found.type;
    END LOOP;
END
$$;
